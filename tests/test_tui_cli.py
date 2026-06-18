"""TUI CLI 入口解析测试（不启动 Textual App）。"""

from __future__ import annotations

from tiny_claw.cli import build_parser


def test_tui_flag_parsed():
    args = build_parser().parse_args(["--tui"])
    assert args.tui is True


def test_tui_default_false():
    args = build_parser().parse_args(["--prompt", "hi"])
    assert args.tui is False


def test_dir_default():
    args = build_parser().parse_args(["--prompt", "hi"])
    assert args.dir == "."