from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(slots=True)
class Skill:
    name: str
    description: str
    body: str
    source_dir: Path | None = field(default=None, compare=False)


class SkillLoader:
    def __init__(self, work_dir: Path, builtin_dirs: list[Path] | None = None) -> None:
        self.work_dir = work_dir
        self.builtin_dirs = builtin_dirs or []
        self._skills: dict[str, Skill] | None = None

    def _discover(self) -> dict[str, Skill]:
        if self._skills is not None:
            return self._skills

        dirs_to_scan: list[Path] = []
        work_skills = self.work_dir / ".claw" / "skills"
        if work_skills.is_dir():
            dirs_to_scan.append(work_skills)
        dirs_to_scan.extend(self.builtin_dirs)

        self._skills = {}
        for skill_dir in dirs_to_scan:
            for root, _dirs, files in os.walk(skill_dir):
                for f in files:
                    if f == "SKILL.md":
                        content = Path(root, f).read_text(encoding="utf-8")
                        skill = _parse_skill_md(content)
                        skill.source_dir = Path(root)
                        if skill.name not in self._skills:
                            self._skills[skill.name] = skill
        return self._skills

    def load_metadata(self) -> str:
        """仅返回 name + description 元数据，用于渐进式暴露。"""
        skills = self._discover()
        if not skills:
            return ""

        parts: list[str] = []
        parts.append("\n### 可用专业技能 (Agent Skills)\n")
        parts.append("以下技能可供使用。当任务匹配某个技能的触发条件时，请调用 `read_skill` 工具加载完整指南：\n\n")
        for skill in skills.values():
            parts.append(f"- **{skill.name}**: {skill.description}\n")
        return "".join(parts)

    def load_skill_body(self, name: str) -> str | None:
        """按需加载指定技能的完整正文。"""
        skill = self._discover().get(name)
        if skill is None:
            return None
        return skill.body

    def list_skill_names(self) -> list[str]:
        return sorted(self._discover().keys())


def _parse_skill_md(content: str) -> Skill:
    skill = Skill(
        name="Unknown Skill",
        description="No description provided.",
        body=content,
    )

    stripped = content.lstrip()
    if stripped.startswith("---\n") or stripped.startswith("---\r\n"):
        after_first = stripped[3:].lstrip("\n").lstrip("\r\n")
        if "---" in after_first:
            idx = after_first.index("---")
            frontmatter = after_first[:idx]
            body = after_first[idx + 3:].strip()

            for line in frontmatter.split("\n"):
                line = line.strip()
                if line.startswith("name:"):
                    skill.name = line[len("name:"):].strip()
                elif line.startswith("description:"):
                    skill.description = line[len("description:"):].strip()

            skill.body = body

    return skill
