"""错误自愈：基于工具名 + 错误关键字的"救援指南"模板注入。

参考 docs/18-error-recovery.md。

设计原则：
- 关键字匹配（极简）；生产应改为基于 ErrorCode 的 switch-case
- 只在 content 末尾追加"系统救援指南"段，不修改 is_error / tool_call_id
- 未匹配上原样返回，不打补丁胜过打错补丁
"""

from __future__ import annotations

_HINT_PREFIX = "\n\n[系统救援指南]: "

# edit_file 的救援规则（按出现概率排序，匹配上即返回）
_EDIT_FILE_RULES: list[tuple[tuple[str, ...], str]] = [
    (
        ("在文件中未找到 old_text", "找不到该代码片段"),
        "你提供的 old_text 与文件当前内容不一致，或者缺少必要的缩进。"
        "请先使用 read_file 工具重新读取该文件，获取最新、准确的内容后，再重新发起编辑。",
    ),
    (
        ("匹配到了多处", "匹配到了多", "提供更多上下文"),
        "你的 old_text 不够具体，命中了多个相同代码块。"
        "请在 old_text 中增加上下相邻的几行代码，以确保替换的唯一性。",
    ),
]

# read_file / write_file 的救援规则（基于 POSIX 标准系统错误）
_FILE_RULES: list[tuple[tuple[str, ...], str]] = [
    (
        ("no such file or directory",),
        "路径似乎不正确。请不要凭空猜测，先使用 bash 执行 ls -la 或 find . -name 命令查找正确的目录结构和文件名。",
    ),
    (
        ("permission denied",),
        "你没有权限操作该文件。请检查工作区限制，或者思考是否需要修改其他文件。",
    ),
]

# bash 的救援规则
_BASH_RULES: list[tuple[tuple[str, ...], str]] = [
    (
        ("command not found", "is not recognized"),
        "系统中未安装该命令。请先思考：是否有替代命令？或者你需要先编写脚本进行安装？",
    ),
    (
        ("超时", "deadline exceeded", "timed out"),
        "该命令执行被超时强杀。如果它是一个常驻服务（如 server 或 watch），"
        "请将其转入后台执行（例如使用 nohup ... &），不要阻塞主线程。",
    ),
    (
        ("syntax error",),
        "Bash 语法错误。请检查引号转义或特殊字符，确保命令在终端中可直接运行。",
    ),
]


def _match(rules: list[tuple[tuple[str, ...], str]], text: str) -> str | None:
    """顺序匹配一组 (keywords, hint)；text 含任一 keyword 即返回 hint。"""
    lowered = text.lower()
    for keywords, hint in rules:
        for kw in keywords:
            if kw.lower() in lowered:
                return hint
    return None


class RecoveryManager:
    """工具错误的"系统救援指南"注入器。"""

    def __init__(self) -> None:
        # 无状态；保留构造点便于未来注入配置（如自定义规则）
        pass

    def analyze_and_inject(self, tool_name: str, raw_error: str) -> str:
        """根据 (tool_name, raw_error) 匹配特征模式，返回增强后的报错信息。

        - 未匹配上：原样返回 raw_error
        - 匹配上：返回 f"{raw_error}\\n\\n[系统救援指南]: {hint}"
        """
        if not raw_error:
            return raw_error

        hint: str | None = None
        if tool_name == "edit_file":
            hint = _match(_EDIT_FILE_RULES, raw_error)
        elif tool_name in ("read_file", "write_file"):
            hint = _match(_FILE_RULES, raw_error)
        elif tool_name == "bash":
            hint = _match(_BASH_RULES, raw_error)

        if hint is None:
            return raw_error
        return f"{raw_error}{_HINT_PREFIX}{hint}"
