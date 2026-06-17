# 直接启动入口与中文化约定

## 问题

教程面向中文使用者，且 `pyproject.toml` 把项目安装为包后，运行命令应该是 `claw` 或 `python -m tiny_claw`，但开发者第一次 clone 下来时更习惯于直接 `python main.py` 跑起来。

## 解决方案

提供三层启动入口，向后兼容，行为一致：

```bash
# 直接启动入口（最低门槛）
python main.py

# 不传参数时默认执行 "列出文件"。显式传入任务：
python main.py --prompt "列出文件" --dir .

# 标准包启动
PYTHONPATH=src python -m tiny_claw --prompt "列出文件" --dir .

# 安装后的命令
claw --prompt "列出文件" --dir .
```

## 入口设计

- `main.py`：根目录直接启动入口，负责把 `src` 加入 `sys.path`，然后调用 `tiny_claw.cli.main()`
- `src/tiny_claw/cli.py`：CLI 组装逻辑，也支持直接执行
- `src/tiny_claw/__main__.py`：保留 `python -m tiny_claw` 的标准包入口

## 中文化范围

用户可见内容使用中文，包括：

- CLI 描述和参数帮助
- 引擎运行日志
- MockProvider 输出
- 工具描述和错误信息
- README 使用说明

代码标识符、包名、Python 关键字、工具内部名称仍保持英文，例如 `AgentEngine`、`ToolRegistry`、`read_file`、`list_dir`。不要为了中文化而修改工具内部协议名或 schema 字段名。

## 验证方式

```bash
python main.py --prompt "列出文件" --dir .
PYTHONPATH=src python src/tiny_claw/cli.py --prompt "读取 README.md" --dir .
PYTHONPATH=src python -m pytest
```
