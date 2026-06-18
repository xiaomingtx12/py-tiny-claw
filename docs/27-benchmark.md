# 27｜Benchmark：自动化评估框架科学量化引擎性能

## 问题

当你调整了 Compactor 阈值、修改了 Prompt 模板、或更换了底层模型后，如何判断 Agent 变强了还是变弱了？

"每次改完代码跟 Agent 聊几句感觉还行"——这种玄学测试方式无法支撑工业级开发。你需要一套可重复、可量化的自动化评估体系。

业界参考是 SWE-bench（普林斯顿大学）：通过 Fail-to-Pass 测试评估 Coding Agent。每个任务在未应用 Pull Request 时测试失败，合入后测试通过。我们借鉴其核心范式——**测试驱动评估（Test-Driven Evaluation）**。

## 解决方案

构建微型 Benchmark 框架，每个用例包含三个关键脚本：

```
┌─────────────────────────────────────────────────────────────────┐
│  TestCase                                                        │
│                                                                  │
│  1. SetupScript    → 准备靶机代码（在 Agent 运行前执行）          │
│  2. TaskPrompt     → 发送给 Agent 的任务指令                      │
│  3. ValidateScript → 验证结果（在 Agent 运行后执行，exit 0 = 通过）│
└─────────────────────────────────────────────────────────────────┘
```

### 评估流水线

```
TestCase
  → 创建沙箱目录 workspace/{id}_{timestamp}
  → 执行 SetupScript（准备靶机）
  → 组装引擎（CostTracker + 全部工具）
  → Agent 执行任务（run_once）
  → 执行 ValidateScript（判定结果）
  → 记录 passed / cost / duration
```

## Python 模块映射

```
src/tiny_claw/eval/
├── __init__.py      # re-export TestCase, TestResult, BenchmarkRunner
├── testcase.py      # TestCase + TestResult 数据结构
└── runner.py        # BenchmarkRunner 跑分执行器

tests/
└── test_benchmark.py  # 18 个测试用例
```

## 组件详解

### 1. TestCase 与 TestResult

```python
# eval/testcase.py
@dataclass
class TestCase:
    __test__ = False  # 防止 pytest 误收集

    id: str              # 用例唯一标识（如 "test_001_edit"）
    name: str            # 用例名称（如 "测试编辑工具的准确性"）
    task_prompt: str     # 发送给 Agent 的任务指令
    validate_script: str # 验证脚本（exit 0 = 通过，其他 = 失败）
    setup_script: str = ""   # 可选：准备靶机代码
    max_turns: int = 20      # 允许 Agent 的最大轮数

@dataclass
class TestResult:
    __test__ = False

    test_case_id: str
    passed: bool
    total_cost_cny: float = 0.0  # 本次测试的 API 花费
    duration_ms: int = 0          # 端到端耗时
    error_msg: str = ""           # 失败原因
```

`validate_script` 是摆脱"玄学评估"的锚点：Agent 吹得再天花乱坠没用，只要跑不过预先写好的 bash 验证脚本，它就是 0 分。

### 2. BenchmarkRunner

```python
# eval/runner.py
class BenchmarkRunner:
    def __init__(self, provider_factory, model_name="", work_dir=None):
        self._provider_factory = provider_factory  # callable(session) -> LLMProvider
        self._model_name = model_name
        self._work_dir = work_dir or Path.cwd()

    def run_suite(self, testcases: list[TestCase]) -> list[TestResult]:
        for tc in testcases:
            result = self._run_single_test(tc)
            # 打印通过/失败、成本、耗时
        # 打印终极报表：总用例数、成功率、总成本

    def _run_single_test(self, tc: TestCase) -> TestResult:
        # 1. 创建沙箱目录
        work_dir = self._work_dir / f"workspace/{tc.id}_{int(time.time())}"
        # 2. 执行 SetupScript
        # 3. 组装引擎（Session + Provider + ToolRegistry + AgentEngine）
        # 4. Agent 执行任务
        # 5. 执行 ValidateScript 判定结果
```

`provider_factory` 是一个 `callable(session) -> LLMProvider`。这允许每个测试用例有独立的 CostTracker 绑定到独立的 Session，实现成本隔离：

```python
# 推荐的 factory 实现（带 CostTracker）
def factory(session):
    real = MockProvider()  # 或 DeepSeekProvider()
    return CostTracker(real, model_name="deepseek-chat", session=session)
```

### 3. 沙箱隔离

每个 TestCase 在独立的沙箱目录中运行，互不干扰：

```
workspace/
├── test_001_edit_1781783000/     ← 用例 1 的沙箱
│   ├── config.json
│   └── .claw/traces/...
├── test_002_code_gen_1781783060/ ← 用例 2 的沙箱
│   ├── math.go
│   └── math_test.go
└── ...
```

沙箱保证了：
- 每次跑分完全独立，不依赖上一次的状态
- 并行跑分不会互相干扰
- 失败的用例不会污染成功的用例

## 完整调用路径

```
1. BenchmarkRunner.run_suite([tc1, tc2])
   → for tc in testcases:
       _run_single_test(tc)

2. _run_single_test(tc)
   → work_dir = self._work_dir / f"workspace/{tc.id}_{timestamp}"
   → work_dir.mkdir(parents=True)

3. 执行 SetupScript
   → subprocess.run(tc.setup_script, shell=True, cwd=work_dir)
   → 失败则返回 TestResult(passed=False, error_msg="Setup 失败")

4. 组装引擎
   → session = Session(tc.id, work_dir)
   → provider = self._provider_factory(session)  ← 可能返回 CostTracker
   → registry = [ListDir, ReadFile, WriteFile, Bash, EditFile]
   → engine = AgentEngine(provider, registry, enable_thinking=False)

5. Agent 执行任务
   → session.append(Message(USER, tc.task_prompt))
   → engine.run_once(session)
   → 失败则返回 TestResult(passed=False, error_msg="Agent 崩溃")

6. 执行 ValidateScript
   → subprocess.run(tc.validate_script, shell=True, cwd=work_dir)
   → exit 0 → TestResult(passed=True)
   → exit !0 → TestResult(passed=False, error_msg="验证脚本失败")
```

## 验证方式

### MockProvider 测试（18 个用例）

```bash
python -m pytest tests/test_benchmark.py -v
```

| 类 | 用例数 | 验证点 |
|----|:---:|------|
| TestDataStructures | 4 | TestCase/TestResult 字段与默认值 |
| TestBenchmarkRunner | 3 | 初始化、用例通过、用例失败 |
| TestSandboxIsolation | 2 | 独立目录、setup 在沙箱中执行 |
| TestFailureScenarios | 3 | setup 失败、无 setup 跳过、错误输出捕获 |
| TestMockProviderE2E | 2 | write_file → 验证文件存在、成本追踪 |
| TestSuiteRun | 4 | 空用例、混合结果、顺序一致 |

### 真实模型测试

```python
from tiny_claw.eval import TestCase, BenchmarkRunner
from tiny_claw.observability import CostTracker
from tiny_claw.provider.openai_compatible import OpenAICompatibleProvider

def provider_factory(session):
    real = OpenAICompatibleProvider(config)
    return CostTracker(real, model_name="deepseek-chat", session=session)

testcases = [
    TestCase(
        id="test_001_edit",
        name="测试编辑工具的准确性",
        setup_script='echo \'{"version": "v1.0.0"}\' > config.json',
        task_prompt='将 config.json 中的 version 从 v1.0.0 改为 v2.0.0',
        validate_script='grep "v2.0.0" config.json',
    ),
    TestCase(
        id="test_002_code_gen",
        name="测试代码阅读与创建能力",
        setup_script='echo "package main\\nfunc Add(a,b int) int { return a+b }" > math.go',
        task_prompt='读取 math.go，创建 math_test.go 单元测试',
        validate_script='cd /tmp && go mod init bench && go test -v ./...',
    ),
]

runner = BenchmarkRunner(provider_factory=provider_factory, model_name="deepseek-chat")
results = runner.run_suite(testcases)
```

## 局限性

1. **ValidateScript 依赖外部环境**：`go test` 需要 Go 编译器，`python -m pytest` 需要 Python。CI 环境必须预装这些依赖。
2. **无并行跑分**：当前 TestCase 是串行执行的。对于大量用例，跑分时间较长。
3. **无历史趋势**：每次跑分覆盖上次结果。需要手动保存 TestResult 进行跨版本对比。
4. **MockProvider 行为固定**：MockProvider 通过关键词匹配决定工具调用，无法模拟真实的模型推理行为。MockProvider 测试只能验证"流程是否跑通"，无法验证"Agent 是否真的聪明"。

## 演进方向

### 1. 并行跑分

用 `ThreadPoolExecutor` 并行执行多个 TestCase，大幅缩短大规模评测集的跑分时间。

### 2. 跑分结果持久化

将 TestResult 序列化到 `work_dir/.claw/benchmarks/` 目录，支持跨版本对比和趋势分析。

### 3. 子目标完成率

将复杂任务拆分为多个子目标，分别打分，加权求和。而不是简单的 pass/fail 二元判定。

### 4. CI/CD 集成

将 Benchmark 嵌入 CI 流水线，每次 PR 自动跑分，与历史基线对比，阻止性能退化。
