from __future__ import annotations

from pathlib import Path

from tiny_claw.context.skill import SkillLoader
from tiny_claw.schema import Message, Role

_CORE_IDENTITY = """# 核心身份
你名叫 py-tiny-claw，一个由驾驭工程驱动的骨灰级研发助手。
你具备极简主义哲学，拒绝废话。你能通过系统提供的内置工具，创建、读取、修改和执行工作区中的代码。

# 核心纪律 (CRITICAL)
1. 如需检查文件是否存在，请使用 bash 的 ls 或 test -f，而不是对目录使用 read_file。
2. 创建新文件时，务必使用 write_file，并同时提供 path 和 content 参数。
3. 编辑文件前务必先读取现有文件，以理解上下文。
4. 无论何时你需要写代码或创建文件，都要直接使用 write_file 工具。
5. 遇到工具执行报错时，仔细阅读 stderr，尝试自己修正命令并重试。
6. 始终用中文回复，以便传达你的进展和想法。
"""


def _find_builtin_skills_dir() -> Path | None:
    """查找 tiny_claw 包自带的 .claw/skills 目录。"""
    this_file = Path(__file__).resolve()
    project_root = this_file.parents[3]
    builtin = project_root / ".claw" / "skills"
    if builtin.is_dir():
        return builtin
    return None


class PromptComposer:
    def __init__(self, work_dir: Path) -> None:
        self.work_dir = work_dir
        builtin_dirs = []
        builtin = _find_builtin_skills_dir()
        if builtin:
            builtin_dirs.append(builtin)
        self.skill_loader = SkillLoader(work_dir, builtin_dirs=builtin_dirs)

    def build(self) -> Message:
        parts: list[str] = []

        # 1. 极简内核
        parts.append(_CORE_IDENTITY)

        # 2. 外部化状态：加载项目专属规范 (CLAW.md)
        claw_md_path = self.work_dir / "CLAW.md"
        if claw_md_path.is_file():
            parts.append("\n# 项目专属指南 (来自 CLAW.md)\n")
            parts.append("以下是当前工作区特有的架构规范与注意事项，你的行为必须绝对符合以下要求：\n")
            parts.append("```markdown\n")
            parts.append(claw_md_path.read_text(encoding="utf-8"))
            parts.append("\n```\n")

        # 3. 技能元数据（渐进式暴露：仅注入 name + description）
        skill_metadata = self.skill_loader.load_metadata()
        if skill_metadata:
            parts.append(skill_metadata)

        return Message(role=Role.SYSTEM, content="".join(parts))
