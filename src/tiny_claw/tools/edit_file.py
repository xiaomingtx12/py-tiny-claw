from __future__ import annotations

from pathlib import Path
from typing import Any

from tiny_claw.schema import ToolDefinition

from .registry import BaseTool


def _fuzzy_replace(original: str, old_text: str, new_text: str) -> str:
    """四级容错降级替换算法。

    返回替换后的完整文本；匹配到多处或未找到时抛出 ValueError。
    """

    # L1: 精确匹配
    count = original.count(old_text)
    if count == 1:
        return original.replace(old_text, new_text, 1)
    if count > 1:
        raise ValueError(f"old_text 匹配到了 {count} 处，请提供更多的上下文代码以确保唯一性")

    # L2: 换行符归一化
    normalized = original.replace("\r\n", "\n")
    normalized_old = old_text.replace("\r\n", "\n")

    count = normalized.count(normalized_old)
    if count == 1:
        return normalized.replace(normalized_old, new_text, 1)
    if count > 1:
        raise ValueError(f"old_text 匹配到了 {count} 处，请提供更多的上下文代码以确保唯一性")

    # L3: Trim 首尾空白后匹配
    trimmed_old = normalized_old.strip()
    if trimmed_old:
        count = normalized.count(trimmed_old)
        if count == 1:
            return normalized.replace(trimmed_old, new_text, 1)
        if count > 1:
            raise ValueError(f"old_text 匹配到了 {count} 处，请提供更多的上下文代码以确保唯一性")

    # L4: 逐行去缩进匹配
    return _line_by_line_replace(normalized, normalized_old, new_text)


def _line_by_line_replace(content: str, old_text: str, new_text: str) -> str:
    """将文本按行切割，去除每行首尾空白后进行滑动窗口匹配。"""
    content_lines = content.split("\n")
    old_lines = [line.strip() for line in old_text.strip().split("\n")]

    if not old_lines or len(content_lines) < len(old_lines):
        raise ValueError("在文件中未找到 old_text，请先调用 read_file 仔细确认文件内容和缩进")

    match_count = 0
    match_start = -1
    match_end = -1

    for i in range(len(content_lines) - len(old_lines) + 1):
        if all(content_lines[i + j].strip() == old_lines[j] for j in range(len(old_lines))):
            match_count += 1
            match_start = i
            match_end = i + len(old_lines)

    if match_count == 0:
        raise ValueError("在文件中未找到 old_text，请先调用 read_file 仔细确认文件内容和缩进")
    if match_count > 1:
        raise ValueError(f"模糊匹配到了 {match_count} 处相似代码，请提供更多上下行代码以精确定位")

    # 提取原匹配块的基础缩进，自动补齐到 new_text 的每一行
    base_indent = ""
    for ch in content_lines[match_start]:
        if ch in (" ", "\t"):
            base_indent += ch
        else:
            break

    new_lines = new_text.split("\n")
    indented_new_lines = [base_indent + line if line.strip() else line for line in new_lines]

    result_lines = (
        content_lines[:match_start] + indented_new_lines + content_lines[match_end:]
    )
    return "\n".join(result_lines)


class EditFileTool(BaseTool):
    def __init__(self, work_dir: Path) -> None:
        self.work_dir = work_dir.resolve()

    @property
    def name(self) -> str:
        return "edit_file"

    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name=self.name,
            description=(
                "对现有文件进行局部的字符串替换。这比重写整个文件更安全、更快速。"
                "请提供足够的 old_text 上下文以确保匹配的唯一性。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "要修改的文件路径",
                    },
                    "old_text": {
                        "type": "string",
                        "description": (
                            "文件中原有的文本。必须包含足够的上下文（建议上下各多包含几行），"
                            "以确保在文件中的唯一性。"
                        ),
                    },
                    "new_text": {
                        "type": "string",
                        "description": "要替换成的新文本",
                    },
                },
                "required": ["path", "old_text", "new_text"],
            },
        )

    def execute(self, arguments: dict[str, Any]) -> str:
        raw_path = arguments.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise ValueError("path 必须是非空字符串")

        old_text = arguments.get("old_text", "")
        new_text = arguments.get("new_text", "")
        if not isinstance(old_text, str) or not isinstance(new_text, str):
            raise ValueError("old_text 和 new_text 必须是字符串")

        target = (self.work_dir / raw_path).resolve()
        if target != self.work_dir and self.work_dir not in target.parents:
            raise PermissionError("路径超出了工作区范围")
        if not target.is_file():
            raise FileNotFoundError(raw_path)

        original = target.read_text(encoding="utf-8")
        replaced = _fuzzy_replace(original, old_text, new_text)
        target.write_text(replaced, encoding="utf-8")
        return f"成功修改文件: {raw_path}"
