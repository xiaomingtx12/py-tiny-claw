"""Benchmark 跑分执行器：遍历 TestCase，每个在独立沙箱中运行。

参考 ref_docs/20｜科学度量：如何构建Benchmark自动化评估脚本.md。

核心思想：
- Test-Driven Evaluation：通过 SetupScript + ValidateScript 实现确定性评估
- 每个 TestCase 在独立沙箱目录中运行，互不干扰
- 统计通过率、成本、耗时等指标
"""

from __future__ import annotations

import logging
import subprocess
import time
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from .testcase import TestCase, TestResult

if TYPE_CHECKING:
    from tiny_claw.provider import LLMProvider
    from tiny_claw.session import Session

logger = logging.getLogger(__name__)


class BenchmarkRunner:
    """自动化跑分执行器：遍历 TestCase，每个在独立沙箱中运行。"""

    def __init__(
        self,
        provider_factory: Callable[["Session"], "LLMProvider"],
        model_name: str = "",
        work_dir: Path | None = None,
    ) -> None:
        """provider_factory: callable(session) -> LLMProvider，每次测试创建一个新 Provider。"""
        self._provider_factory = provider_factory
        self._model_name = model_name
        self._work_dir = work_dir or Path.cwd()

    def run_suite(self, testcases: list[TestCase]) -> list[TestResult]:
        logger.info("=" * 50)
        logger.info("启动自动化 Harness Benchmark 评估... | 模型: %s", self._model_name)
        logger.info("=" * 50)

        results: list[TestResult] = []
        passed_count = 0
        total_cost = 0.0

        for tc in testcases:
            logger.info(">>> 正在执行用例 [%s]: %s", tc.id, tc.name)
            result = self._run_single_test(tc)
            results.append(result)

            if result.passed:
                passed_count += 1
                logger.info(
                    ">>> 用例 [%s] 测试通过! | 耗时: %dms | 花费: %.6f 元",
                    tc.id, result.duration_ms, result.total_cost_cny,
                )
            else:
                logger.info(
                    ">>> 用例 [%s] 测试失败! | 错误: %s",
                    tc.id, result.error_msg,
                )
            total_cost += result.total_cost_cny

        logger.info("=" * 50)
        logger.info("================ 跑分终极报告 ================")
        logger.info(
            "总用例数: %d | 成功数: %d | 成功率: %.2f%%",
            len(testcases), passed_count,
            float(passed_count) / len(testcases) * 100 if testcases else 0,
        )
        logger.info("总消耗成本: %.6f 元", total_cost)
        logger.info("=" * 50)

        return results

    def _run_single_test(self, tc: TestCase) -> TestResult:
        start_time = time.time()

        # 1. 为每个用例创建沙箱目录
        work_dir = self._work_dir / f"workspace/{tc.id}_{int(time.time())}"
        work_dir.mkdir(parents=True, exist_ok=True)

        try:
            return self._execute_test(tc, work_dir, start_time)
        finally:
            # 清理沙箱（可选：保留用于调试时注释掉）
            pass

    def _execute_test(self, tc: TestCase, work_dir: Path, start_time: float) -> TestResult:
        # 2. 执行 Setup 脚本准备靶机代码
        if tc.setup_script:
            setup_result = subprocess.run(
                tc.setup_script, shell=True, cwd=str(work_dir),
                capture_output=True, text=True, timeout=30,
            )
            if setup_result.returncode != 0:
                return TestResult(
                    test_case_id=tc.id, passed=False,
                    error_msg=f"靶机 Setup 失败: {setup_result.stderr}",
                )

        # 3. 组装引擎
        from tiny_claw.engine import AgentEngine
        from tiny_claw.schema import Message, Role
        from tiny_claw.session import Session
        from tiny_claw.tools import (
            BashTool, EditFileTool, ListDirTool,
            ReadFileTool, ToolRegistry, WriteFileTool,
        )

        session = Session(session_id=tc.id, work_dir=work_dir)
        provider = self._provider_factory(session)

        registry = ToolRegistry()
        registry.register(ListDirTool(work_dir))
        registry.register(ReadFileTool(work_dir))
        registry.register(WriteFileTool(work_dir))
        registry.register(BashTool(work_dir))
        registry.register(EditFileTool(work_dir))

        eng = AgentEngine(
            provider=provider,
            registry=registry,
            enable_thinking=False,
        )

        # 4. 让 Agent 开始干活
        session.append(Message(role=Role.USER, content=tc.task_prompt))
        try:
            eng.run_once(session, reporter=None)
        except Exception as exc:
            duration = int((time.time() - start_time) * 1000)
            return TestResult(
                test_case_id=tc.id, passed=False,
                error_msg=f"Agent 崩溃: {exc}",
                total_cost_cny=session.total_cost_cny,
                duration_ms=duration,
            )

        # 5. 核心断言：运行验证脚本
        validate_result = subprocess.run(
            tc.validate_script, shell=True, cwd=str(work_dir),
            capture_output=True, text=True, timeout=30,
        )

        duration = int((time.time() - start_time) * 1000)

        if validate_result.returncode != 0:
            return TestResult(
                test_case_id=tc.id, passed=False,
                error_msg=f"验证脚本失败: {validate_result.stdout} {validate_result.stderr}",
                total_cost_cny=session.total_cost_cny,
                duration_ms=duration,
            )

        return TestResult(
            test_case_id=tc.id, passed=True,
            total_cost_cny=session.total_cost_cny,
            duration_ms=duration,
        )
