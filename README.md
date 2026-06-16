# py-tiny-claw

`py-tiny-claw` 是一个参考 `ref_docs` 教程逐步实现的 Python 版 Agent Harness 项目。

当前已经具备：

- 透明的 ReAct 风格主循环
- LLM Provider 抽象接口
- Tool Registry 工具注册与分发机制
- 工作区边界内的 `read_file` / `list_dir` 工具
- 为后续扩展准备的 `engine`、`schema`、`provider`、`tools`、`context`、`memory` 包结构

## 快速启动

推荐直接执行根目录入口：

```bash
python main.py
```

不传参数时默认执行 `列出文件`。读取文件示例：

```bash
python main.py --prompt "读取 README.md" --dir .
```

也可以使用标准包启动方式：

```bash
PYTHONPATH=src python -m tiny_claw --prompt "列出文件" --dir .
```

安装后可以使用命令行入口：

```bash
pip install -e .
claw --prompt "列出文件" --dir .
```

## 运行测试

```bash
PYTHONPATH=src python -m pytest
```

当前阶段使用 `MockProvider`，不需要配置 API Key。
