"""评测用例数据结构。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class TestCase:
    """定义一个需要 Agent 去完成并验证的独立任务。"""

    __test__ = False  # 防止 pytest 将其误认为测试类

    id: str
    name: str
    task_prompt: str
    validate_script: str  # exit 0 视为成功，其他视为失败
    setup_script: str = ""
    max_turns: int = 20


@dataclass
class TestResult:
    """单次跑分结果。"""

    __test__ = False  # 防止 pytest 将其误认为测试类

    test_case_id: str
    passed: bool
    total_cost_cny: float = 0.0
    duration_ms: int = 0
    error_msg: str = ""
