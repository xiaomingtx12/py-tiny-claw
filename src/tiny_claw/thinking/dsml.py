"""从 thinking content 中提取/清洗工具意图。

DeepSeek / Qwen 等 OpenAI 兼容模型在 Thinking 阶段（不传 tools）时，会主动把
"打算调什么工具"写成 DSML 字符串塞进 content：

    <｜｜DSML｜｜tool_calls>
    <｜｜DSML｜｜invoke name="bash">
    <｜｜DSML｜｜parameter name="command" string="true">rm hello.py</｜｜DSML｜｜parameter>
    </｜｜DSML｜｜invoke>
    </｜｜DSML｜｜tool_calls>

这个格式污染了 thinking content，导致 Action 阶段 LLM 看到"上一轮 Assistant 已经写完了"。
本模块负责：

1. **提取**：从 content 抽出 (tool_name, args_dict) 列表
2. **清洗**：返回脱掉 DSML 标记后的纯文本（用于 Session 历史持久化，可读性更好）

为什么这个模块独立：
- 多种 DSML 变体（DeepSeek / Qwen / 其他）有不同标记
- 未来如果加 Claude / Gemini 的 thinking 解析，这里也是扩展点
"""

from __future__ import annotations

import re
from typing import Any

from tiny_claw.schema import ToolCall

# DSML 标记正则（兼容 DeepSeek / Qwen 的格式）
# 标记是 <｜｜DSML｜｜...> 形式（双 fullwidth vertical bar）
# 字符类 [｜|] 允许单 fullwidth bar（更宽松的容错）；实际 DSML 总是双 bar
_INVOKE_PATTERN = re.compile(
    r'<[｜|][｜|]DSML[｜|][｜|]invoke\s+name="(?P<name>[^"]+)"\s*>(?P<body>.*?)</[｜|][｜|]DSML[｜|][｜|]invoke>',
    re.DOTALL,
)
# 匹配 <｜｜DSML｜｜parameter name="xxx" string="true|false">VALUE</｜｜DSML｜｜parameter>
_PARAMETER_PATTERN = re.compile(
    r'<[｜|][｜|]DSML[｜|][｜|]parameter\s+name="(?P<key>[^"]+)"\s+string="(?P<is_string>true|false)"\s*>'
    r"(?P<value>.*?)"
    r"</[｜|][｜|]DSML[｜|][｜|]parameter>",
    re.DOTALL,
)
# 整个 DSML 块（含外层 <｜｜DSML｜｜tool_calls> ... </｜｜DSML｜｜tool_calls>）
_DSML_BLOCK_PATTERN = re.compile(
    r"<[｜|][｜|]DSML[｜|][｜|]tool_calls>.*?</[｜|][｜|]DSML[｜|][｜|]tool_calls>",
    re.DOTALL,
)


def extract_planned_tool_calls(content: str) -> list[ToolCall]:
    """从 thinking content 里提取结构化 tool call 列表。

    返回：
    - list[ToolCall]：提取出的工具调用意图（id 临时生成 "plan_xxx"）
    - 空 list：content 里没 DSML 标记
    """
    plans: list[ToolCall] = []
    for invoke_match in _INVOKE_PATTERN.finditer(content):
        tool_name = invoke_match.group("name")
        body = invoke_match.group("body")
        arguments = _parse_parameters(body)
        plans.append(
            ToolCall(
                id=f"plan_{len(plans)}",
                name=tool_name,
                arguments=arguments,
            )
        )
    return plans


def strip_dsml(content: str) -> str:
    """返回脱掉 DSML 标记后的纯文本。

    用法：把 thinking.content 喂给 Session 历史前先 strip，保留可读性。
    """
    if not content:
        return content
    return _DSML_BLOCK_PATTERN.sub("", content).strip()


def _parse_parameters(body: str) -> dict[str, Any]:
    """解析 <parameter> 标签列表，组装成 dict。

    规则：
    - string="true" 的 value 当字符串
    - string="false" 的 value 尝试 JSON 解析（数字 / bool / 嵌套对象）
    - 解析失败就当字符串
    """
    import json

    arguments: dict[str, Any] = {}
    for param_match in _PARAMETER_PATTERN.finditer(body):
        key = param_match.group("key")
        is_string = param_match.group("is_string") == "true"
        value = param_match.group("value").strip()
        if is_string:
            arguments[key] = value
        else:
            try:
                arguments[key] = json.loads(value)
            except (json.JSONDecodeError, ValueError):
                arguments[key] = value
    return arguments
