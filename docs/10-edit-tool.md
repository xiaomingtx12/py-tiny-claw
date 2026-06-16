# 07 容错艺术：多级模糊匹配的 Edit 工具

本文对应 `ref_docs` 第 07 章：实现支持 L1-L4 降级的 `edit_file` 工具，解决大模型的缩进幻觉。

## 章节目标

`write_file` 全量覆盖在修改大文件时昂贵且易出错；`bash` + `sed` 对多行正则极不可靠。本讲实现 Agent 的"外科手术刀"——`edit_file`：

- 接收 `path`、`old_text`、`new_text`。
- 用四级模糊匹配链找到替换位置。
- 唯一性校验：匹配多于 1 处时报错，绝不盲目替换。

## 背景：大模型的"缩进幻觉"

对于一个理想的 `edit` 工具，底层实现无非是 `str.replace(old_text, new_text, 1)`。但在 AI Agent 的世界里，绝对不能这么写。

大模型在输出 `old_text` 时，经常犯一种极其顽固的错误——**格式幻觉**。

假设原始代码（前面有 8 个空格的缩进）：

```python
        if user is None:
            return err
```

大模型在返回的 JSON 参数中，为了节省字数或受限于注意力机制，吐出的 `old_text` 很可能是去掉了缩进的：

```python
if user is None:
    return err
```

如果使用精确匹配，`str.replace` 会直接失败。在没有容错机制的 Harness 中，Agent 会收到 `Error: old_text not found`，然后在下一个 Turn 拼命重试，依然不带缩进，最终陷入死循环。

## 解决方案：多级模糊匹配链

顶级引擎（如 Claude Code/OpenClaw）的做法是：**把容错做在底层工具里，吸收大模型的误差。**

我们不再要求精确匹配，而是实现一条四级降级管线：

```
L1 精确匹配 → L2 换行符归一化 → L3 Trim 匹配 → L4 逐行去空匹配
```

每一级匹配都遵循**唯一性校验**：如果 `count > 1`，返回错误并提示模型提供更多上下文。

## Python 模块映射

| ref_docs 概念 | Python 模块 | 说明 |
| --- | --- | --- |
| EditFileTool | `tiny_claw.tools.edit_file` | 四级模糊匹配 + 唯一性校验 |
| `fuzzyReplace` | 同上（`_fuzzy_replace`） | 降级管线入口 |
| `lineByLineReplace` | 同上（`_line_by_line_replace`） | L4 逐行去空 + 滑动窗口匹配 |

## 四级模糊匹配链详解

### L1：精确匹配

```python
count = original.count(old_text)
if count == 1:
    return original.replace(old_text, new_text, 1)
if count > 1:
    raise ValueError(f"old_text 匹配到了 {count} 处，请提供更多的上下文代码以确保唯一性")
```

最快路径。如果模型输出的 `old_text` 与文件内容完全一致且唯一，直接替换。

### L2：换行符归一化

```python
normalized = original.replace("\r\n", "\n")
normalized_old = old_text.replace("\r\n", "\n")
```

将 Windows 风格的 `\r\n` 统一转换为 Unix 风格的 `\n`，消除跨平台换行符差异。模型可能输出 `\n`，但文件实际是 `\r\n`（或反之）。

### L3：Trim 首尾空白后匹配

```python
trimmed_old = normalized_old.strip()
if trimmed_old:
    count = normalized.count(trimmed_old)
    if count == 1:
        return normalized.replace(trimmed_old, new_text, 1)
```

忽略 `old_text` 首尾的多余空行和空格。模型有时会在代码块前后多带或少带空行。

### L4：逐行去缩进匹配（核心容错）

```python
def _line_by_line_replace(content, old_text, new_text):
    content_lines = content.split("\n")
    old_lines = [line.strip() for line in old_text.strip().split("\n")]

    # 滑动窗口在原始文件中寻找匹配块
    for i in range(len(content_lines) - len(old_lines) + 1):
        if all(content_lines[i + j].strip() == old_lines[j] for j in range(len(old_lines))):
            match_count += 1
            match_start = i
            match_end = i + len(old_lines)
```

将 `old_text` 和原始文件都按行切分，去掉每一行的首尾空格（消除缩进差异），然后用滑动窗口比对。这是解决"缩进幻觉"的最强力手段。

**额外亮点——自动缩进补齐**：匹配成功后，提取原始代码块的第一行缩进前缀（空格/Tab），自动补齐到 `new_text` 的每一行：

```python
base_indent = ""
for ch in content_lines[match_start]:
    if ch in (" ", "\t"):
        base_indent += ch
    else:
        break

new_lines = new_text.split("\n")
indented_new_lines = [base_indent + line if line.strip() else line for line in new_lines]
```

这样即使模型输出的 `new_text` 不带缩进，替换后的代码也能保持正确的缩进层级。这解决了文档思考题中提到的"替换后格式变丑"的问题。

## EditFileTool 接口

### JSON Schema

| 参数 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `path` | string | 是 | 要修改的文件路径 |
| `old_text` | string | 是 | 文件中原有的文本，必须包含足够上下文以确保唯一性 |
| `new_text` | string | 是 | 要替换成的新文本 |

### 执行流程

1. 校验 `path` 非空字符串，`old_text` 和 `new_text` 为字符串。
2. 拼接工作区绝对路径，检查路径在工作区内且目标为文件。
3. 读取原文件内容。
4. 调用 `_fuzzy_replace(original, old_text, new_text)` 执行四级降级匹配。
5. 将替换后的内容写回文件。
6. 返回成功消息。

### 安全边界

- **工作区约束**：`target.resolve()` 必须在 `work_dir` 子树内。
- **唯一性校验**：每一级匹配都检查 `count`，`> 1` 时报错。
- **未找到时报错**：所有四级都失败时抛出 `ValueError`，提示模型先调用 `read_file` 确认内容。

## MockProvider 行为扩展

MockProvider 新增对 `edit_file` 的识别：

| 用户输入关键字 | 触发工具 | 参数 |
| --- | --- | --- |
| `edit` / `修改` / `替换` / `replace` | `edit_file` | `path="dummy.txt"`, `old_text="old"`, `new_text="new"` |

## 验证方式

### 单元测试

```bash
python -m pytest
```

新增 6 个测试用例：

| 测试 | 覆盖点 |
| --- | --- |
| `test_edit_file_exact_match` | L1 精确匹配：`b = 2` → `b = 999`，验证文件内容正确 |
| `test_edit_file_newline_normalization` | L2 换行符归一化：文件 `\r\n`，old_text 用 `\n` |
| `test_edit_file_trim_match` | L3 Trim 匹配：old_text 带首尾空格，文件有额外空行 |
| `test_edit_file_line_by_line_no_indent` | L4 逐行匹配：模型丢了 8 空格缩进，验证自动补齐 |
| `test_edit_file_rejects_multiple_matches` | 唯一性校验：`x = 1` 出现两次，应报错 |
| `test_edit_file_reports_not_found` | 未找到：四级全部失败，应报错提示 read_file |

### CLI Smoke Test

```bash
# 通过 MockProvider 测试 edit_file
python main.py --provider mock --no-thinking --prompt "修改文件" --dir .
```

### 手动验证 L4 容错

```python
from pathlib import Path
from tiny_claw.tools.edit_file import EditFileTool
import tempfile

with tempfile.TemporaryDirectory() as d:
    wd = Path(d)
    # 创建带 8 空格缩进的文件
    (wd / "test.py").write_text("        if a:\n            do()\n")
    tool = EditFileTool(wd)
    # 模拟模型丢失缩进
    result = tool.execute({
        "path": "test.py",
        "old_text": "if a:\ndo()",       # 没有缩进！
        "new_text": "if b:\n    run()"    # new_text 也没有 8 空格缩进
    })
    print(result)
    # 输出: 成功修改文件: test.py
    print(repr((wd / "test.py").read_text()))
    # 输出: '        if b:\n            run()\n'  ← 自动补齐了 8 空格缩进！
```

## 设计决策

### 为什么 L3 替换可能破坏格式

L3 使用 `trimmed_old` 匹配成功后，直接用 `new_text` 替换 `trimmed_old`。如果 `new_text` 没有正确的缩进，替换后格式可能不美观。但**这总比直接报错让 Agent 死循环要好**——这是容错优先于美观的权衡。L4 通过自动缩进补齐解决了这个问题。

### 为什么 L4 不直接用 difflib

Python 标准库的 `difflib.SequenceMatcher` 可以做模糊匹配，但它不保证唯一性校验，且行为不够可控。手写四级降级管线让我们对每一级的匹配逻辑和错误信息有完全的控制权。

### 为什么匹配到多处时报错而不是选第一个

如果模糊匹配到多处相似代码，盲目选择第一个可能改错位置，导致文件损坏。把错误信息原样返回给模型，利用模型的 Self-Correction 能力让它提供更多上下文——这是驾驭工程中"让模型自己解决问题"的哲学。
