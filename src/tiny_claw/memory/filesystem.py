from __future__ import annotations

from pathlib import Path


class FileMemory:
    def __init__(self, root: Path) -> None:
        self.root = root

    def read_text(self, name: str) -> str:
        path = self.root / name
        if not path.is_file():
            return ""
        return path.read_text(encoding="utf-8")

    def write_text(self, name: str, content: str) -> None:
        (self.root / name).write_text(content, encoding="utf-8")
