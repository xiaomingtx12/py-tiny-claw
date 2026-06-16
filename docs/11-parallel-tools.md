# 08 并发提效：并行工具调用

本文对应 `ref_docs` 第 08 章：将 Main Loop 中的工具执行从串行重构为 Fork-Join 并行模式。

## 章节目标

当前引擎在单轮中收到多个 `ToolCall` 时，使用 `for` 循环串行执行。本讲将其重构为并行执行：

- 使用 `concurrent.futures.ThreadPoolExecutor` 并行执行工具调用。
- 预分配结果列表，通过索引保证结果顺序与请求顺序一致。
- 在 MockProvider 中新增多工具并行调用场景，便于测试。

## 背景：Parallel Tool Calling 的独立性假设

Claude、GLM 等前沿大模型原生支持在一次 Response 中返回多个 `ToolCall`。Harness 引擎的核心假设是：

> 如果大模型在同一个 Turn 中并行下发了多个工具调用，Harness 引擎必须假设这些调用是互不依赖、互相独立的。引擎应当无脑并行执行它们。

如果有强先后依赖的操作，模型会分两个 Turn 完成。如果模型犯错，YOLO 哲学下错误原样回传，模型会在下一轮自纠正。

## 实现方案：ThreadPoolExecutor

```python
from concurrent.futures import ThreadPoolExecutor, as_completed

results: list[Message] = [None] * len(response.tool_calls)

with ThreadPoolExecutor(max_workers=len(response.tool_calls)) as executor:
    future_to_idx = {
        executor.submit(self.registry.execute, call): idx
        for idx, call in enumerate(response.tool_calls)
    }
    for future in as_completed(future_to_idx):
        idx = future_to_idx[future]
        result = future.result()
        results[idx] = Message(
            role=Role.TOOL,
            content=result.output,
            tool_call_id=result.tool_call_id,
        )
```

### 为什么用 ThreadPoolExecutor 而非 asyncio

工具执行涉及磁盘 I/O（`read_file`、`write_file`）和子进程（`bash`），这些操作在 Python 中大多是同步阻塞的。`ThreadPoolExecutor` 天然适合 I/O 密集型任务，无需改造现有工具代码。

### 为什么预分配列表

通过 `idx` 写入各自专属的位置，无需加锁，同时保留了模型原始意图的工具调用顺序。

## 同场景 Java 方案对比

同一个 Fork-Join 模式，在 Java 中的等价实现：

```java
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

// 预分配固定长度的结果列表
List<Message> results = Arrays.asList(new Message[toolCalls.size()]);

ExecutorService executor = Executors.newFixedThreadPool(toolCalls.size());
try {
    for (int i = 0; i < toolCalls.size(); i++) {
        final int idx = i;
        final ToolCall call = toolCalls.get(i);
        executor.submit(() -> {
            ToolResult result = registry.execute(call);
            // 通过索引写入，避免共享状态加锁
            results.set(idx, new Message(Role.TOOL, result.getOutput(), result.getToolCallId()));
        });
    }
    // 等待所有线程执行完毕 (等价于 Python 的 as_completed 收集)
    executor.shutdown();
    executor.awaitTermination(Long.MAX_VALUE, TimeUnit.SECONDS);
}
```

Java 的优势在于：
- **`ExecutorService` + `awaitTermination`** 是 Java 并发库中最经典的 Fork-Join 等待模式，语义清晰。
- **`final int idx`** 是 Java 匿名内部类 / lambda 的闭包约束，强制开发者传参，恰好规避了闭包变量捕获陷阱。
- **JVM 无 GIL**：Java 线程是真正的操作系统级线程，不受 GIL 限制，I/O 并行度更高。但这也意味着 `results.set(idx, ...)` 不是单条原子指令——不过由于每个线程写入不同的 `idx`，仍无数据竞争。
- 如果后续引入**并发数量控制**，Java 的 `Semaphore` 或 `ThreadPoolExecutor` 内置的 `maximumPoolSize` 可以直接限制，实现比 Python 更简洁。

## 并发安全分析

### 安全的部分

**1. 预分配列表 + 索引写入 — 无数据竞争**

每个线程通过 `idx` 写入互不重叠的列表位置。线程 0 写 `results[0]`，线程 1 写 `results[1]`，不存在 write-write 冲突。在 CPython 的 GIL 保护下，`results[idx] = value` 是单条字节码指令（`STORE_SUBSCR`），天然原子。

**2. ToolRegistry 只读操作**

`self.registry.execute()` 内部只是 `dict.get()` 查找工具 + 调用 `tool.execute()`。dict 的只读访问在 GIL 保护下是线程安全的。

**3. GIL 在 I/O 时释放**

`read_file` 的磁盘读取、`bash` 的子进程调用在底层 C 代码执行时会释放 GIL，多个线程可以真正并行 I/O，不会互相阻塞。

**4. 实际执行模型更安全**

`as_completed` 的迭代体和 `results[idx] = ...` 都运行在**主线程**中——`future.result()` 阻塞等待工作线程完成 I/O，但赋值操作本身在主线程。工作线程只负责执行 `self.registry.execute(call)`，不碰 `results`。因此即使没有 GIL 的原子性保证，也不存在数据竞争。

### 需要警惕的部分

**1. 文件级竞争（最大风险）**

两个线程同时 `edit_file` 同一个文件，或者一个 `read_file` 一个 `write_file` 同时操作同一个文件，会导致读脏数据或写覆盖。这是"独立性假设"覆盖的范围——引擎层无脑并行，依赖模型分 Turn 处理依赖关系。如果要在引擎层防御，需要在 ToolRegistry 引入文件路径级别的 `RWMutex`，或采用"只读并发、涉写串行"的批次级调度策略。

**2. print 输出交织**

多个线程同时 `print()` 会导致日志行交错，属于观感问题，不影响正确性。

## 引擎改造点

`AgentEngine.run()` 中工具执行部分，从：

```python
for call in response.tool_calls:
    result = self.registry.execute(call)
    messages.append(...)
```

改为 ThreadPoolExecutor 并行执行。

## MockProvider 扩展

新增多工具并行调用场景：当用户输入包含 `列出所有`、`所有文件`、`多个文件` 等关键字时，MockProvider 返回 3 个并行的 `read_file` 调用（分别读取 `a.txt`、`b.txt`、`c.txt`），模拟文档中的并发读取测试场景。

同时扩展了多工具结果的聚合逻辑：当收到多个 TOOL 消息时，用 `---` 分隔合并到最终回答中，确保所有并行结果都出现在上下文里。

## 验证方式

### 单元测试（MockProvider）

```bash
python -m pytest tests/ -v
```

新增测试用例：

| 测试 | 覆盖点 |
| --- | --- |
| `test_parallel_tool_execution` | 引擎并行执行多个工具调用，验证结果保序 |
| `test_parallel_tool_results_preserved_in_context` | 并行结果完整保留在上下文中，最终回答包含所有文件内容 |

### CLI Smoke Test（MockProvider）

```bash
# 创建测试文件
echo "这是文件A" > a.txt && echo "这是文件B" > b.txt && echo "这是文件C" > c.txt
# 触发并行读取
python main.py --provider mock --no-thinking --prompt "所有文件" --dir .
```

### 真实模型测试

确保 `.env` 中已配置对应 Provider 的 API Key，然后创建测试文件并运行：

```bash
# 1. 创建测试文件
echo "这是文件A，记录了前端的报错日志。" > a.txt
echo "这是文件B，记录了后端的接口响应时间。" > b.txt
echo "这是文件C，写着今天的日期是周五。" > c.txt

# 2. 用真实模型测试（选其一）

# 智谱 GLM
python main.py --provider openai-compatible --model glm-4.5-air \
  --prompt "请同时一次性读取 a.txt、b.txt、c.txt 这三个文件，然后告诉我它们分别记录了哪方面的信息。"

# 千问
python main.py --provider qwen \
  --prompt "请同时一次性读取 a.txt、b.txt、c.txt 这三个文件，然后告诉我它们分别记录了哪方面的信息。"

# Anthropic
python main.py --provider anthropic \
  --prompt "请同时一次性读取 a.txt、b.txt、c.txt 这三个文件，然后告诉我它们分别记录了哪方面的信息。"
```

**关键观察点**：日志中出现 `"并发执行 3 个工具调用"` 即表示并行生效。如果三个文件的内容都出现在最终回答中，说明并行读取 + 结果聚合均正常。

> 注意：真实模型不一定每次都返回多个并行的 ToolCall，取决于模型自身判断。prompt 中带上"同时""一次性"等关键词可提高触发概率。如果某次只返回了一个调用，换个说法重试即可。
