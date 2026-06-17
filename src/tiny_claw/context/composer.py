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

# Plan Mode 开启时追加到 System Prompt 的"长程任务与状态外部化强制规范"。
# 这是一段 prompt micro-code：模型读到它之后行为上自动变成"必须先嗅探环境、
# 单步执行并打勾、迷失时自救"。具体协议见 docs/17-plan-mode.md。
_PLAN_MODE_RULES = """# 长程任务与状态外部化强制规范 (Plan Mode: ON)

!!! 警告：本模式下，你绝对不能依赖自己的短期记忆。你必须将所有的架构思路和执行进度持久化到物理文件中。 !!!

当你收到一条新指令被唤醒时，你必须、且只能按照以下【绝对顺序】执行你的动作：

**[STEP 1: 强制环境嗅探 (Bootstrapping)]**
- 收到指令后，你必须第一时间使用 bash (如 `ls -la`) 检查当前工作区根目录下是否已经存在 `PLAN.md` 和 `TODO.md`。
- **分支 A (全新任务)**：如果这两个文件不存在，说明这是一个全新的任务。你必须使用 write_file 依次创建它们：
  1. 先创建 `PLAN.md`，写下你的理解、架构设计、技术选型。
  2. 再创建 `TODO.md`，拆解出具体的可执行步骤（使用标准的 Markdown Checkbox 格式，如 `- [ ] 步骤1`）。
- **分支 B (断点续传/任务唤醒)**：如果这两个文件已经存在，**绝对不要覆盖它们！** 这意味着系统刚刚重启，或者人类接管了进度。你必须立即使用 read_file 仔细阅读 `PLAN.md` 了解全局目标，并阅读 `TODO.md` 寻找第一个未被打勾的 `- [ ]` 任务，从那里直接继续干活。

**[STEP 2: 严格的单步执行与实时打勾]**
- 开始执行 `TODO.md` 中未完成的任务。
- **强制约束**：每当你通过 write_file 或 bash 真正完成了一个子任务后，你**必须立即停下来**，优先使用 edit_file 工具（或 bash 的 sed 命令），将 `TODO.md` 中对应的行修改为 `- [x]`。
- 绝对不允许"一口气写完所有代码最后再打勾"。做完一步，必须打勾一步！

**[STEP 3: 迷失时的自救]**
- 如果你在执行中遇到了报错，或者不知道下一步该干嘛了，立即使用 read_file 重新读取 `TODO.md` 确认自己的位置。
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
    def __init__(self, work_dir: Path, plan_mode: bool = False) -> None:
        self.work_dir = work_dir
        self.plan_mode = plan_mode
        builtin_dirs = []
        builtin = _find_builtin_skills_dir()
        if builtin:
            builtin_dirs.append(builtin)
        self.skill_loader = SkillLoader(work_dir, builtin_dirs=builtin_dirs)

    def build(self) -> Message:
        parts: list[str] = []

        # 1. 极简内核
        parts.append(_CORE_IDENTITY)

        # 2. Plan Mode 规则（可选）：仅在 plan_mode=True 时插入。
        # 放在第 1 层（内核）与第 3 层（CLAW.md）之间，让"先嗅探环境"成为最显眼的指令。
        if self.plan_mode:
            parts.append(_PLAN_MODE_RULES)

        # 3. 外部化状态：加载项目专属规范 (CLAW.md)
        claw_md_path = self.work_dir / "CLAW.md"
        if claw_md_path.is_file():
            parts.append("\n# 项目专属指南 (来自 CLAW.md)\n")
            parts.append("以下是当前工作区特有的架构规范与注意事项，你的行为必须绝对符合以下要求：\n")
            parts.append("```markdown\n")
            parts.append(claw_md_path.read_text(encoding="utf-8"))
            parts.append("\n```\n")

        # 4. 技能元数据（渐进式暴露：仅注入 name + description）
        skill_metadata = self.skill_loader.load_metadata()
        if skill_metadata:
            parts.append(skill_metadata)

        return Message(role=Role.SYSTEM, content="".join(parts))
