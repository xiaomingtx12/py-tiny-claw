"""SettingsStore：workspace / provider / model 等用户可调参数的纯数据层。

职责单一：状态的加载、保存、序列化。
不做：不感知 UI、不感知 agent loop。

设计：
- 用 dataclass 承载状态，便于测试
- load_or_default() 启动时调用，找不到状态文件就用默认值
- save() 在 App 退出/设置变更时调用
- 状态文件位置：~/.tiny-claw/tui-state.json
- API Key 不存这里（始终走 .env）
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path


@dataclass
class SettingsStore:
    workspace: str = "."
    provider: str = "mock"
    model: str = ""
    max_steps: int = 30
    stream: bool = True
    last_prompts: list[str] = field(default_factory=list)

    @classmethod
    def load_or_default(cls, state_path: Path | None = None) -> "SettingsStore":
        if state_path is None:
            state_path = _default_state_path()
        if not state_path.is_file():
            return cls()
        try:
            data = json.loads(state_path.read_text(encoding="utf-8"))
            return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})
        except (json.JSONDecodeError, OSError, TypeError):
            return cls()

    def save(self, state_path: Path | None = None) -> None:
        if state_path is None:
            state_path = _default_state_path()
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(
            json.dumps(asdict(self), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )


def _default_state_path() -> Path:
    return Path.home() / ".tiny-claw" / "tui-state.json"