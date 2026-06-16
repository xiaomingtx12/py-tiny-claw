# 直接启动入口与中文化约定

本项目面向中文教程逐章实现，项目内用户可见内容统一使用中文。

## 目标

支持直接执行入口文件启动核心 Agent Loop，降低运行门槛：

```bash
python main.py
```

不传参数时默认执行 `列出文件`。也可以显式传入任务：

```bash
python main.py --prompt "列出文件" --dir .
```

同时继续保留标准包启动方式：

```bash
PYTHONPATH=src python -m tiny_claw --prompt "列出文件" --dir .
```

安装后也可以继续使用命令：

```bash
claw --prompt "列出文件" --dir .
```

## 入口设计

- `main.py`：根目录直接启动入口，负责把 `src` 加入 `sys.path`，然后调用 `tiny_claw.cli.main()`。
- `src/tiny_claw/cli.py`：CLI 组装逻辑，也支持直接执行。
- `src/tiny_claw/__main__.py`：保留 `python -m tiny_claw` 的标准包入口。

## 中文化范围

用户可见内容使用中文，包括：

- CLI 描述和参数帮助。
- 引擎运行日志。
- MockProvider 输出。
- 工具描述和错误信息。
- README 使用说明。

代码标识符、包名、Python 关键字、工具内部名称仍保持英文，例如 `AgentEngine`、`ToolRegistry`、`read_file`、`list_dir`。

## 验证方式

```bash
python main.py --prompt "列出文件" --dir .
PYTHONPATH=src python src/tiny_claw/cli.py --prompt "读取 README.md" --dir .
PYTHONPATH=src python -m pytest
```
