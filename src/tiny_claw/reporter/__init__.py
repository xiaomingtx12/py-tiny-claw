from .base import Reporter
from .terminal import TerminalReporter

__all__ = ["Reporter", "TerminalReporter"]


def get_feishu_bot():
    """延迟导入 FeishuBot，避免未安装 lark-oapi 时模块加载失败。"""
    from .feishu_bot import FeishuBot

    return FeishuBot


def get_feishu_reporter():
    """延迟导入 FeishuReporter，避免未安装 lark-oapi 时模块加载失败。"""
    from .feishu_reporter import FeishuReporter

    return FeishuReporter

