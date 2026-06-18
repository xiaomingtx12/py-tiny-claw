"""自动化 Benchmark 跑分框架：科学量化 Harness 引擎性能。

参考 ref_docs/20｜科学度量：如何构建Benchmark自动化评估脚本.md。
"""

from .runner import BenchmarkRunner
from .testcase import TestCase, TestResult

__all__ = ["BenchmarkRunner", "TestCase", "TestResult"]
