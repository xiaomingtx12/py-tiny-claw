"""TUI 终端交互界面。

包内模块职责单一：
- app.py        Textual App 装配入口
- reporter.py   TUIReporter（实现 Reporter 协议，跨线程 post_message）
- runner.py     TuiRunner（在线程里跑 agent loop）
- settings.py   SettingsStore（状态读写 + JSON 持久化）
- widgets/      纯渲染组件（不感知 App）
- screens/      弹层（settings 等）

调用方只需：
    from tiny_claw.tui import TUIApp
    TUIApp.from_args(args).run()
"""

from .app import TUIApp

__all__ = ["TUIApp"]