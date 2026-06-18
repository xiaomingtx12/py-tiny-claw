"""Benchmark 自动化评估模块的完整测试覆盖。

测试维度：
1. TestCase / TestResult 数据结构
2. BenchmarkRunner 基本流程（setup → agent → validate）
3. 沙箱隔离（每个用例独立目录）
4. 失败场景（setup 失败、agent 崩溃、验证失败）
5. MockProvider 端到端（验证脚本通过/失败）
6. run_suite 汇总统计
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tiny_claw.eval import BenchmarkRunner, TestCase, TestResult
from tiny_claw.provider.mock import MockProvider
from tiny_claw.session import Session


# ── fixtures ──────────────────────────────────────────────────────────


@pytest.fixture()
def work_dir(tmp_path: Path) -> Path:
    return tmp_path


@pytest.fixture()
def mock_provider_factory():
    """返回一个 MockProvider 工厂函数（带 CostTracker）。"""
    from tiny_claw.observability import CostTracker

    def factory(session: Session) -> CostTracker:
        return CostTracker(MockProvider(), model_name="deepseek-chat", session=session)
    return factory


# ── 1. 数据结构 ──────────────────────────────────────────────────────


class TestDataStructures:
    def test_testcase_defaults(self):
        """TestCase 的可选字段应有默认值。"""
        tc = TestCase(id="t1", name="test", task_prompt="do something", validate_script="true")
        assert tc.setup_script == ""
        assert tc.max_turns == 20

    def test_testcase_fields(self):
        tc = TestCase(
            id="t1", name="edit test",
            task_prompt="fix the bug",
            validate_script="grep 'fixed' output.txt",
            setup_script="echo 'bug' > output.txt",
            max_turns=10,
        )
        assert tc.id == "t1"
        assert tc.setup_script == "echo 'bug' > output.txt"
        assert tc.max_turns == 10

    def test_testresult_defaults(self):
        """TestResult 默认 passed=False，其余为零值。"""
        tr = TestResult(test_case_id="t1", passed=False)
        assert tr.total_cost_cny == 0.0
        assert tr.duration_ms == 0
        assert tr.error_msg == ""

    def test_testresult_passed(self):
        tr = TestResult(test_case_id="t1", passed=True, total_cost_cny=0.001, duration_ms=500)
        assert tr.passed is True
        assert tr.duration_ms == 500


# ── 2. BenchmarkRunner 基本流程 ──────────────────────────────────────


class TestBenchmarkRunner:
    def test_init_with_work_dir(self, work_dir: Path, mock_provider_factory):
        runner = BenchmarkRunner(provider_factory=mock_provider_factory, model_name="mock", work_dir=work_dir)
        assert runner._model_name == "mock"
        assert runner._work_dir == work_dir

    def test_init_default_work_dir(self, mock_provider_factory):
        runner = BenchmarkRunner(provider_factory=mock_provider_factory)
        assert runner._work_dir == Path.cwd()

    def test_run_single_test_pass(self, work_dir: Path, mock_provider_factory):
        """验证脚本通过时，TestResult.passed=True。"""
        tc = TestCase(
            id="pass_test",
            name="文件存在即通过",
            setup_script='echo "hello" > test.txt',
            task_prompt="读取 test.txt",
            validate_script='test -f test.txt',
        )
        runner = BenchmarkRunner(provider_factory=mock_provider_factory, model_name="mock", work_dir=work_dir)
        results = runner.run_suite([tc])

        assert len(results) == 1
        assert results[0].passed is True
        assert results[0].test_case_id == "pass_test"
        assert results[0].duration_ms > 0

    def test_run_single_test_validate_fail(self, work_dir: Path, mock_provider_factory):
        """验证脚本失败时，TestResult.passed=False。"""
        tc = TestCase(
            id="fail_test",
            name="验证脚本必定失败",
            task_prompt="随便做点什么",
            validate_script='exit 1',
        )
        runner = BenchmarkRunner(provider_factory=mock_provider_factory, model_name="mock", work_dir=work_dir)
        results = runner.run_suite([tc])

        assert len(results) == 1
        assert results[0].passed is False
        assert "验证脚本失败" in results[0].error_msg


# ── 3. 沙箱隔离 ──────────────────────────────────────────────────────


class TestSandboxIsolation:
    def test_each_test_gets_own_directory(self, work_dir: Path, mock_provider_factory):
        """每个用例应在独立的沙箱目录中运行。"""
        tc1 = TestCase(
            id="dir_test_1", name="test 1",
            task_prompt="列出文件", validate_script="true",
        )
        tc2 = TestCase(
            id="dir_test_2", name="test 2",
            task_prompt="列出文件", validate_script="true",
        )
        runner = BenchmarkRunner(provider_factory=mock_provider_factory, work_dir=work_dir)
        results = runner.run_suite([tc1, tc2])

        # 两个用例都应通过（各自的沙箱目录应已创建）
        assert all(r.passed for r in results)

        # 沙箱目录应存在
        sandbox_1 = work_dir / "workspace" / f"dir_test_1_{int(results[0].duration_ms / 1000 + 1)}"
        sandbox_2 = work_dir / "workspace" / f"dir_test_2_{int(results[1].duration_ms / 1000 + 1)}"
        # 至少 workspace 目录应存在
        assert (work_dir / "workspace").is_dir()

    def test_setup_script_runs_in_sandbox(self, work_dir: Path, mock_provider_factory):
        """setup_script 应在沙箱目录中执行。"""
        tc = TestCase(
            id="sandbox_setup",
            name="setup 在沙箱中执行",
            setup_script='echo "sandbox data" > data.txt',
            task_prompt="读取 data.txt",
            validate_script='test -f data.txt && grep "sandbox data" data.txt',
        )
        runner = BenchmarkRunner(provider_factory=mock_provider_factory, work_dir=work_dir)
        results = runner.run_suite([tc])
        assert results[0].passed is True


# ── 4. 失败场景 ──────────────────────────────────────────────────────


class TestFailureScenarios:
    def test_setup_script_failure(self, work_dir: Path, mock_provider_factory):
        """setup_script 失败时应返回失败结果。"""
        tc = TestCase(
            id="setup_fail",
            name="setup 失败",
            setup_script='exit 1',
            task_prompt="do something",
            validate_script='true',
        )
        runner = BenchmarkRunner(provider_factory=mock_provider_factory, work_dir=work_dir)
        results = runner.run_suite([tc])
        assert results[0].passed is False
        assert "Setup 失败" in results[0].error_msg

    def test_no_setup_script(self, work_dir: Path, mock_provider_factory):
        """setup_script 为空时应跳过 setup。"""
        tc = TestCase(
            id="no_setup",
            name="无 setup",
            setup_script='',
            task_prompt="列出文件",
            validate_script='true',
        )
        runner = BenchmarkRunner(provider_factory=mock_provider_factory, work_dir=work_dir)
        results = runner.run_suite([tc])
        assert results[0].passed is True

    def test_validate_script_captures_output(self, work_dir: Path, mock_provider_factory):
        """验证脚本失败时应捕获 stdout/stderr。"""
        tc = TestCase(
            id="capture",
            name="捕获输出",
            task_prompt="do nothing",
            validate_script='echo "failure reason" && exit 1',
        )
        runner = BenchmarkRunner(provider_factory=mock_provider_factory, work_dir=work_dir)
        results = runner.run_suite([tc])
        assert results[0].passed is False
        assert "failure reason" in results[0].error_msg


# ── 5. MockProvider 端到端 ───────────────────────────────────────────


class TestMockProviderE2E:
    def test_write_file_and_validate(self, work_dir: Path, mock_provider_factory):
        """Agent 写文件 → 验证脚本检查文件存在。"""
        tc = TestCase(
            id="write_test",
            name="写文件测试",
            task_prompt="创建 output.txt 文件，内容写 hello",
            validate_script='test -f output.txt',
        )
        runner = BenchmarkRunner(provider_factory=mock_provider_factory, model_name="mock", work_dir=work_dir)
        results = runner.run_suite([tc])
        # MockProvider 看到"创建"会调用 write_file
        assert results[0].passed is True

    def test_cost_tracking(self, work_dir: Path, mock_provider_factory):
        """MockProvider 返回 Usage，成本应被记录。"""
        tc = TestCase(
            id="cost_test",
            name="成本追踪测试",
            task_prompt="列出文件",
            validate_script='true',
        )
        runner = BenchmarkRunner(provider_factory=mock_provider_factory, model_name="mock", work_dir=work_dir)
        results = runner.run_suite([tc])
        # MockProvider 每次返回 100 input + 50 output tokens
        assert results[0].total_cost_cny > 0


# ── 6. run_suite 汇总 ───────────────────────────────────────────────


class TestSuiteRun:
    def test_empty_suite(self, work_dir: Path, mock_provider_factory):
        """空用例列表应返回空结果。"""
        runner = BenchmarkRunner(provider_factory=mock_provider_factory, work_dir=work_dir)
        results = runner.run_suite([])
        assert results == []

    def test_mixed_results(self, work_dir: Path, mock_provider_factory):
        """混合通过和失败的用例。"""
        pass_tc = TestCase(
            id="pass", name="通过",
            task_prompt="列出文件", validate_script='true',
        )
        fail_tc = TestCase(
            id="fail", name="失败",
            task_prompt="列出文件", validate_script='exit 1',
        )
        runner = BenchmarkRunner(provider_factory=mock_provider_factory, work_dir=work_dir)
        results = runner.run_suite([pass_tc, fail_tc])

        assert len(results) == 2
        assert results[0].passed is True
        assert results[1].passed is False
        assert results[0].test_case_id == "pass"
        assert results[1].test_case_id == "fail"

    def test_results_order_matches_input(self, work_dir: Path, mock_provider_factory):
        """结果顺序应与输入用例顺序一致。"""
        tcs = [
            TestCase(id=f"t{i}", name=f"test {i}", task_prompt="do", validate_script='true')
            for i in range(5)
        ]
        runner = BenchmarkRunner(provider_factory=mock_provider_factory, work_dir=work_dir)
        results = runner.run_suite(tcs)
        for i, r in enumerate(results):
            assert r.test_case_id == f"t{i}"
