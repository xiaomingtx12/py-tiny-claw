# 06 极简工具集与 YOLO 执行哲学

本文对应 `ref_docs` 第 06 章：补齐 `write_file` 和 `bash` 两大核心工具，践行极度克制的最小工具集与 YOLO（You Only Live Once）执行哲学。

## 章节目标

第 05 章我们已经产出 `read_file` + `list_dir` 两个感知型工具。本章需要补齐 Agent 的"肌肉层"：

1. **write_file**：在工作区边界内创建/覆盖文件。
2. **bash**：在工作区执行任意 Shell 命令（YOLO 模式下的终极武器）。

## 背景：为什么工具越少越好

### Context Bloat 问题

如果给 Agent 挂载几十个专用工具（`git_commit`、`npm_install`、`grep_search`……），每次 API 请求都必须把所有这些工具的 JSON Schema 发送给模型。这会导致：

1. **成本与延迟飙升**：工具描述可能消耗数万 Token，每次请求都重复发送。
2. **注意力分散**：工具描述越多，模型对核心任务指令的注意力越弱，容易调用错误的工具。
3. **维护噩梦**：每个专用工具都需要维护反序列化和 API 请求代码。

### 图灵完备的四大原语

操作系统已经提供了终极接口——Shell。因此只需四个基础工具：

| 工具 | 用途 |
| --- | --- |
| `read_file` | 读取文件内容（获取环境信息） |
| `write_file` | 创建新文件或完全覆盖文件 |
| `edit_file` | 精准的局部代码替换（下一章实现） |
| `bash` | 执行任意 Shell 命令（终极执行器） |

`bash` 是"工具之母"——不做 `git_commit` / `grep_search` / `npm_install` 专用工具，Agent 通过 Shell 自己调用一切。

### YOLO 哲学

在本地开发环境中，默认全权信任模型，直接在工作区执行。不做前置的黑名单/正则拦截——因为只要允许运行代码，模型总能绕过静态检查。真正出错时交给 Git 回滚。

> 注意：后续第 16 章接入企业 IM 用于线上运维时，会在 Registry Middleware 中引入 Human-in-the-loop 人工审批。

## Python 模块映射

| ref_docs 概念 | Python 模块 | 说明 |
| --- | --- | --- |
| WriteFileTool | `tiny_claw.tools.write_file` | 工作区约束 + 自动 mkdir |
| BashTool（30s 超时） | `tiny_claw.tools.bash` | `subprocess.run(timeout=30)` |
| 注册全部工具 | `tiny_claw.cli` | 启动时注册 read_file / write_file / bash / list_dir |
| MockProvider 支持新工具 | `tiny_claw.provider.mock` | 识别 `write_file` / `bash` 关键字 |

## write_file 工具设计

### 接口

```python
class WriteFileTool(BaseTool):
    def __init__(self, work_dir: Path) -> None: ...
    def execute(self, arguments: dict[str, Any]) -> str: ...
```

### JSON Schema

| 参数 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `path` | string | 是 | 相对工作区的文件路径，如 `src/main.py` |
| `content` | string | 是 | 要写入的完整文件内容 |

### 执行流程

1. 校验 `path` 非空字符串。
2. 校验 `content` 为字符串。
3. 拼接工作区绝对路径，resolve 后检查是否在工作区内（防止路径穿越）。
4. 自动创建缺失的父目录（`mkdir(parents=True, exist_ok=True)`）。
5. 写入文件内容（UTF-8 编码）。
6. 返回成功消息。

### 安全边界

- **工作区约束**：`target.resolve()` 必须在 `work_dir` 子树内，否则抛出 `PermissionError`。
- **自动建目录**：避免模型需要先调 `bash mkdir` 再写文件，减少 Turn 数。

## bash 工具设计

### 接口

```python
class BashTool(BaseTool):
    def __init__(self, work_dir: Path, timeout: int = 30, max_chars: int = 8_000) -> None: ...
    def execute(self, arguments: dict[str, Any]) -> str: ...
```

### JSON Schema

| 参数 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `command` | string | 是 | 要执行的 shell 命令，如 `ls -la` 或 `pytest` |

### 四条物理防线

YOLO 是对意图的自由，不是对底层的放纵。`bash` 内建四条防线：

| 防线 | 实现 | 目的 |
| --- | --- | --- |
| 工作区约束 | `subprocess.run(cwd=str(work_dir))` | 命令默认在用户指定的工作区执行 |
| 超时控制 | `timeout=30` | 防止 `top`、`npm run dev` 等命令卡死阻塞 Loop |
| 错误原样回传 | `returncode != 0` 时不抛异常，返回 stdout+stderr | 利用模型自纠错能力分析报错 |
| 长度截断 | 输出超过 8000 字符则截断 | 防止 `cat huge.log` 撑爆 Context |

### 执行流程

1. 校验 `command` 非空字符串。
2. `subprocess.run(command, shell=True, capture_output=True, text=True, cwd=work_dir, timeout=30)`。
3. 如果 `TimeoutExpired`：返回超时警告，提示模型尝试后台运行。
4. 合并 stdout 和 stderr。
5. 如果 `returncode != 0`：返回 `执行报错 (exit code N):\n<output>`，不抛异常。
6. 如果输出为空：返回 `命令执行成功，无终端输出。`。
7. 如果输出超过 `max_chars`：截断并附加提示。
8. 否则返回完整输出。

### 为什么错误不抛异常

传统编程思维是 `if err != nil { return err }`。但在 Agent Harness 中，bash 命令失败（如 `grep` 没找到匹配、`git` 报错）是正常的业务反馈，不应该中断整个 Loop。把错误信息原样回传给模型，模型可以在下一轮分析原因并调整命令——这就是 Self-Correction 自愈机制。

## MockProvider 行为扩展

MockProvider 在 `generate()` 中新增对 `write_file` 和 `bash` 的识别：

| 用户输入关键字 | 触发工具 | 参数 |
| --- | --- | --- |
| `write` / `写入` / `写` / `创建` | `write_file` | `path="output.txt"`, `content="mock output"` |
| `bash` / `shell` / `命令` / `执行` / `运行` / `run` | `bash` | `command="echo hello"` |

## 验证方式

### 单元测试

```bash
python -m pytest
```

新增 8 个测试用例：

| 测试 | 覆盖点 |
| --- | --- |
| `test_write_file_tool_creates_file` | 基本写入，验证文件内容正确 |
| `test_write_file_tool_auto_creates_dirs` | 自动创建多层父目录 `a/b/c/` |
| `test_write_file_tool_blocks_path_escape` | `../outside.txt` 被拒绝 |
| `test_bash_tool_executes_command` | `echo hello-world` 正常执行 |
| `test_bash_tool_respects_timeout` | `sleep 5` 在 1s 超时后被终止 |
| `test_bash_tool_reports_command_failure` | `exit 1` 返回"执行报错"而非异常 |
| `test_bash_tool_truncates_long_output` | 超长输出被截断 |
| `test_mock_engine_writes_file` / `test_mock_engine_runs_bash` | MockProvider 集成测试 |

### CLI Smoke Test

```bash
# 测试 write_file（通过 MockProvider）
python main.py --provider mock --no-thinking --prompt "写一个文件" --dir .

# 测试 bash（通过 MockProvider）
python main.py --provider mock --no-thinking --prompt "执行echo hello" --dir .
```

预期日志中能看到：

```text
[引擎] 第 1 轮：Action 阶段，恢复工具
[工具:write_file] 参数={'path': 'output.txt', 'content': 'mock output'}
[工具:write_file] 成功，输出 N 个字符
...
[引擎] 第 2 轮：任务完成
```

## 设计决策

### 为什么 write_file 不做 diff/patch

`write_file` 是全量覆盖，适合创建新文件或小文件的全量重写。对于大文件的局部修改，下一章会实现 `edit_file`（外科手术式替换）。两者各司其职：

- `write_file`：创建/覆盖，简单可靠。
- `edit_file`：局部替换，节省 Token。

### 为什么 bash 用 shell=True

`shell=True` 允许模型使用管道（`|`）、重定向（`>`）、链式命令（`&&`）等 Shell 特性。虽然官方文档警告 `shell=True` 有安全风险，但在 YOLO 模式下，模型本身就有权执行任意命令，`shell=True` 只是让它更方便地使用 Shell 语法。

### 为什么超时设为 30 秒

30 秒是一个经验值：足够完成大多数编译、测试、文件操作，但不会让 `npm run dev` 这样的常驻进程永久阻塞 Loop。后续可以考虑让模型通过 `nohup` / `&` 显式启动后台任务。
