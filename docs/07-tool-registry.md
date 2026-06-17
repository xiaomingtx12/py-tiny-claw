# 05 Tool Registry 与工具分发机制

## 问题

临时把工具直接写在 `main.py` 里会很快失控：核心引擎被迫认识每个工具的参数解析、文件 IO、错误细节，工具越多循环越乱。

需要让：

- 引擎只接收模型产生的 `ToolCall`，不关心具体工具
- 工具能力可以动态注册、统一暴露 schema、运行时路由分发
- 未知工具或工具异常要返回统一的 `ToolResult(is_error=True)`，让模型有机会自纠错

## 解决方案

把工具能力收敛到 `ToolRegistry`：

- `tiny_claw.tools.registry.BaseTool`：所有工具的统一接口
- `tiny_claw.tools.registry.ToolRegistry`：工具注册、schema 暴露、调用分发
- `tiny_claw.tools.read_file.ReadFileTool`：工作区内文本文件读取工具
- `tiny_claw.cli`：启动时创建 registry，并挂载具体工具

## 关键契约

`BaseTool` 必须提供：

- `name`：全局唯一工具名，模型通过它发起调用
- `definition()`：返回给 Provider 的工具描述与 JSON Schema
- `execute(arguments)`：接收模型参数并执行真实动作

`ToolRegistry.execute(call)` 负责：

1. 按 `call.name` 查找已注册工具
2. 找不到时返回 `ToolResult(is_error=True)`，让模型有机会自纠错
3. 捕获工具执行异常并包装为统一的错误结果
4. 成功时返回普通 `ToolResult`

## `read_file` 工具

`ReadFileTool` 只允许读取工作区边界内的文件：

- `path` 必须是非空字符串
- 目标路径 resolve 后必须位于 `work_dir` 内
- 目标必须是文件
- 文本内容超过阈值时截断返回，避免单次工具输出撑爆上下文

## 验证方式

- 单元测试覆盖工具注册、未知工具错误、工具异常包装、文件读取、路径穿越拦截和截断
- CLI smoke test：

```bash
python main.py --provider mock --no-thinking --prompt "读取 README.md" --dir .
```
