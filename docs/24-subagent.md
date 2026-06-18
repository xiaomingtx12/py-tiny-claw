# 24｜Subagent：引入子智能体隔离复杂探索任务

## 问题

当主 Agent 遇到需要大量探索的任务——比如"阅读整个项目源码，找到权限校验逻辑"——它会用 `read_file` 和 `bash (grep)` 翻阅成百上千个文件。

这个过程中存在一个根本矛盾：**探索阶段和执行阶段对上下文的需求完全不同**。

- **探索阶段**：大量试错、冗余信息、多次失败重试。Agent 翻了 50 个文件才找到目标，中间的 49 次"没找到"全部堆在上下文里。
- **执行阶段**：需要清晰的目标、干净的上下文、精确的指令。

把两者混在同一个上下文里，互相干扰。即使有 Compactor 压缩，远期历史被掩码后信息不可恢复——当 Agent 终于找到关键信息准备写代码时，可能已经忘记了最初的"翻译成 Go 语言"这个大目标。

一个真实的崩溃场景：

```
Turn 1:  read_file("auth.go")     → 无关
Turn 2:  read_file("user.go")     → 无关
Turn 3:  bash("grep -r password") → 命中 10 个文件
Turn 4:  read_file("config.go")   → 有密码，但不是目标
Turn 5:  read_file("db.go")       → 无关
...
Turn 28: read_file("secret.go")   → 终于找到了！
Turn 29: Agent: "等等...用户最初要求什么来着？"
```

## 解决方案

借鉴企业"任务委派"模式，实现一个 `spawn_subagent` 工具：主 Agent 拉起一个拥有全新、纯净上下文的子智能体去做脏活累活。子 Agent 干完活后，将结果浓缩为精炼摘要回传主 Agent。

### 单体 Agent vs Subagent 架构对比

```
单体 Agent（一条命）                    Subagent 架构（任务委派）
┌──────────────────────────┐          ┌─────────────────────┐
│ context_history:          │          │ 主 Agent 上下文：     │
│ [sys] 你是研发助手        │          │ [sys] 你是研发助手    │
│ [user] 找到密码并翻译     │          │ [user] 找到密码并翻译 │
│ [asst] read_file(a.go)   │          │ [asst] spawn_subagent │ ← 干净！
│ [tool] 无关内容...        │          │ [tool] 【探索报告】   │ ← 只有摘要
│ [asst] read_file(b.go)   │          │ [asst] write_file()   │
│ [tool] 无关内容...        │          │ [tool] 成功           │
│ ... 50 轮后 ...           │          │ → 任务完成            │
│ [asst] "等等，要求是啥？" │          └─────────────────────┘
│ → 上下文爆炸，任务失败     │
└──────────────────────────┘           ┌─────────────────────┐
                                        │ 子 Agent 上下文：     │ ← 独立！
                                        │ [sys] 你是探路者      │
                                        │ [user] 找到密码       │
                                        │ [asst] bash(grep)    │
                                        │ [tool] 命中...       │
                                        │ [asst] read_file()   │
                                        │ [tool] 密码是 xyz    │
                                        │ [asst] "密码在..."   │ ← 返回摘要
                                        └─────────────────────┘
```

### 核心设计原则

1. **物理隔离**：子 Agent 拥有独立的 `context_history`（一个普通 Python list），它的试错绝不会污染主 Agent。即使子 Agent 报错 10 次，主 Agent 的历史依然干净。

2. **受限沙箱**：子 Agent 只挂载只读工具（`read_file`、`list_dir`、`bash`），不能注册新工具，不能修改文件。这是"爆炸半径（Blast Radius）"控制。

3. **极简实现**：子 Agent 就是 `ToolRegistry` 里注册的一个普通工具。没有复杂的图谱、信道或消息队列——主调，子做，子总结，主继续。

4. **硬性退出**：子 Agent 停止调用工具时（纯文本回复），视为探索完成；超过 10 轮强制召回，防止子 Agent 自身陷入死循环。

## Python 模块映射

```
src/tiny_claw/
├── tools/
│   ├── subagent.py          # 【新增】SubagentTool + AgentRunner 协议 + ToolRegistrySubset
│   └── __init__.py          # 【修改】导出 SubagentTool
├── engine/
│   └── loop.py              # 【修改】AgentEngine.run_sub() 子循环实现
├── provider/
│   └── mock.py              # 【修改】MockProvider 增加 spawn_subagent 关键词支持
└── cli.py                   # 【修改】_build_engine() 中挂载 SubagentTool

tests/
└── test_subagent.py         # 【新增】21 个测试用例覆盖全部路径
```

## 组件详解

### 1. AgentRunner 协议——打破循环依赖

`tools` 包不能直接 import `engine` 包，否则形成循环依赖。解决方案是用 Python 的 `Protocol`（结构化子类型）定义一个抽象接口：

```python
# src/tiny_claw/tools/subagent.py
from typing import Protocol

class AgentRunner(Protocol):
    """任何实现了 run_sub() 的对象都满足此协议，无需显式继承。"""

    def run_sub(
        self,
        task_prompt: str,
        read_only_registry: ToolRegistrySubset,
    ) -> str:
        """启动一个一次性子智能体任务，返回纯文本摘要。"""
        ...
```

`AgentEngine.run_sub()` 方法的签名天然满足此协议。Python 的鸭子类型会在运行时自动匹配，不需要 `class AgentEngine(AgentRunner)` 这样的显式继承。

### 2. ToolRegistrySubset——只读约束

子 Agent 不应该拥有 `write_file` 或 `edit_file`。我们不是简单地"不注册这些工具"，而是用一个包装类从接口层面屏蔽 `register()` 方法：

```python
# src/tiny_claw/tools/subagent.py
class ToolRegistrySubset:
    """只暴露 get_available_tools + execute，不暴露 register。"""

    def __init__(self, registry: ToolRegistry) -> None:
        self._registry = registry

    def get_available_tools(self) -> list[ToolDefinition]:
        return self._registry.get_available_tools()

    def execute(self, call: ToolCall, parent_span: "Span | None" = None) -> ToolResult:
        # parent_span 透传保证 Tracing 树的完整性
        return self._registry.execute(call, parent_span=parent_span)

    # 注意：没有 register() 方法——子 Agent 无法注册新工具
```

三层隔离效果：
- 子 Agent 看不到 `write_file`、`edit_file`（不在 read_only_registry 里）
- 子 Agent 无法调用 `spawn_subagent`（防止"套娃"——子 Agent 不能再派子 Agent）
- `parent_span` 参数透传保证了 Tracing 树中子 Agent 的工具调用是正确挂载的

### 3. SubagentTool——委派入口

```python
# src/tiny_claw/tools/subagent.py
class SubagentTool(BaseTool):
    """派出一个深度探索的子智能体。"""

    def __init__(self, runner: AgentRunner, read_only_registry: ToolRegistry) -> None:
        self._runner = runner
        self._read_only = ToolRegistrySubset(read_only_registry)

    @property
    def name(self) -> str:
        return "spawn_subagent"

    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name=self.name,
            description="派出一个专门用于深度探索的子智能体。"
                        "当你需要阅读大量代码、跨文件查找逻辑时请调用此工具。",
            input_schema={
                "type": "object",
                "properties": {
                    "task_prompt": {"type": "string", "description": "给子智能体下达的明确指令。"},
                },
                "required": ["task_prompt"],
            },
        )

    def execute(self, arguments: dict[str, Any]) -> str:
        task_prompt = arguments.get("task_prompt", "")
        if not task_prompt:
            return "错误：缺少 task_prompt 参数。"

        try:
            summary = self._runner.run_sub(task_prompt, self._read_only)
        except Exception as exc:
            return f"子智能体执行失败: {type(exc).__name__}: {exc}"

        return f"【子智能体探索报告】:\n{summary}"
```

异常处理策略：`run_sub` 可能因为超时（`RuntimeError`）或 Provider 网络异常而失败。`SubagentTool` 捕获所有异常，将错误信息作为正常的 `ToolResult` 返回给主 Agent——主 Agent 看到错误后自行决定是重试、换策略、还是放弃。这比让整个进程崩溃要健壮得多。

### 4. AgentEngine.run_sub()——子循环核心

这是整个 Subagent 功能的心脏。它是一个独立于 `run_once` 的简化 ReAct 循环：

```python
# src/tiny_claw/engine/loop.py
def run_sub(self, task_prompt: str, read_only_registry: ToolRegistrySubset) -> str:
    sub_span = start_span("Subagent.Run")       # Tracing 子树根节点
    sub_span.add_attr("task_prompt", task_prompt[:200])

    try:
        # 子 Agent 的 System Prompt：严厉要求必须使用工具
        context_history = [
            Message(role=Role.SYSTEM, content=(
                "你是一个专门负责深度探索的探路者 (Explorer Subagent)。\n"
                "【核心纪律】\n"
                "1. 你必须、且只能依靠内置工具去寻找答案。绝对不允许凭空捏造！\n"
                "2. 如果没有找到确切答案，你必须继续使用工具深入搜索。\n"
                "3. 当且仅当找到线索后，停止调用工具，直接输出纯文本汇报。"
            )),
            Message(role=Role.USER, content=task_prompt),
        ]

        while True:
            turn_count += 1
            if turn_count > 10:
                raise RuntimeError("超过 10 轮被强制召回")

            available_tools = read_only_registry.get_available_tools()
            response = self.provider.generate(context_history, available_tools)
            context_history.append(response)

            # 退出条件：不再调用工具 = 做好了总结汇报
            if not response.tool_calls:
                return response.content

            # 并发执行只读工具（传递 sub_span 保证 trace 树完整）
            with ThreadPoolExecutor(max_workers=len(response.tool_calls)) as executor:
                future_to_idx = {
                    executor.submit(read_only_registry.execute, call, sub_span): idx
                    for idx, call in enumerate(response.tool_calls)
                }
                for future in future_to_idx:
                    result = future.result()
                    observation_msgs[idx] = Message(
                        role=Role.TOOL, content=result.output, tool_call_id=result.tool_call_id,
                    )

            context_history.extend(observation_msgs)
    finally:
        end_span(sub_span)  # 无论成功还是异常，确保 Trace 被正确关闭
```

### 5. run_once vs run_sub 对比

| 特性 | run_once（主循环） | run_sub（子循环） |
|------|-------------------|------------------|
| **Session 持久化** | 使用 Session 存储全量历史 | 不使用，纯内存 list |
| **Thinking 阶段** | 可选开启（慢思考） | 不开启（子任务要快） |
| **Compactor 压缩** | 使用（保护长程上下文） | 不使用（最多 10 轮，不会爆） |
| **Reporter 输出** | 使用（终端/飞书实时反馈） | 不使用（静默执行） |
| **Reminder 死循环检测** | 使用（连续失败 N 次注入警告） | 不使用（硬性 10 轮限制代替） |
| **Tracing** | 创建 Root Span | 创建子 Span（挂在主循环之下） |
| **工具注册表** | 主注册表（全功能） | 只读注册表（受限沙箱） |
| **退出条件** | 无 tool_calls 即完成 | 无 tool_calls 或超 10 轮 |
| **Thinking Stage** | 使用 | 不使用 |
| **上下文来源** | Session.get_working_memory() | 本地 context_history list |

## 完整调用路径

从用户输入到子智能体返回摘要，完整的执行路径如下：

```
1. cli.main()
   → _build_engine(args, work_dir, "cli_session")
     → read_only_registry = [ListDirTool, ReadFileTool, BashTool]
     → main_registry      = [ListDirTool, ReadFileTool, WriteFileTool, BashTool, EditFileTool, ReadSkillTool]
     → engine = AgentEngine(provider, main_registry)
     → main_registry.register(SubagentTool(engine, read_only_registry))  ← 必须先有 engine 才能注册
   → engine.run("请派出子智能体找到密码")

2. engine.run()
   → 创建 Session, append(user_message)
   → engine.run_once(session)

3. run_once → _run_once_impl()
   → Thinking 阶段
   → provider.generate(context, main_tools)
     → 模型看到 "子智能体" 关键词 → 决定调用 spawn_subagent

4. registry.execute(ToolCall(name="spawn_subagent", args={"task_prompt": "找到密码"}))
   → 路由找到 SubagentTool
   → SubagentTool.execute({task_prompt: "找到密码"})
     → self._runner.run_sub("找到密码", self._read_only)
       → 进入 AgentEngine.run_sub()

5. run_sub() 子循环（独立上下文，最多 10 轮）
   → Turn 1: provider.generate([sys, user], read_only_tools)
     → 子模型调用 bash(find . -name "*.txt")
     → read_only_registry.execute(bash_call, parent_span=sub_span)
     → 结果追加到 context_history
   → Turn 2: provider.generate(context, tools)
     → 子模型调用 read_file("config.txt")
     → 读到 "密码是 xyz"
   → Turn 3: provider.generate(context, tools)
     → 子模型不再调用工具 → 返回纯文本 "密码在 config.txt 中，值为 xyz"
   → return "密码在 config.txt 中，值为 xyz"

6. SubagentTool.execute() 收到摘要
   → return "【子智能体探索报告】:\n密码在 config.txt 中，值为 xyz"

7. 回到主循环 _run_once_impl()
   → registry.execute 返回 ToolResult(output=报告)
   → session.append(Message(role=TOOL, content=报告))

8. 下一轮主循环：
   → provider.generate(context_with_report, main_tools)
   → 主模型看到报告 → 调用 write_file("answer.txt", "xyz")
   → 任务完成
```

## 安全模型

### 读写隔离表

| 工具 | 主 Agent 可用 | 子 Agent 可用 | 说明 |
|------|:---:|:---:|------|
| read_file | ✓ | ✓ | 纯读取，安全 |
| list_dir | ✓ | ✓ | 纯列举，安全 |
| bash | ✓ | ✓ | **软约束**：System Prompt 要求只读命令 |
| write_file | ✓ | ✗ | 不在只读注册表中 |
| edit_file | ✓ | ✗ | 不在只读注册表中 |
| ReadSkillTool | ✓ | ✗ | 不在只读注册表中 |
| spawn_subagent | ✓ | ✗ | 防止套娃（子 Agent 不能再派子 Agent） |

### 软约束 vs 硬约束

`BashTool` 在子 Agent 的注册表中属于**软约束**：System Prompt 要求子 Agent 只用 `find`/`grep`/`cat` 等只读命令，但技术上子 Agent 仍然可以执行 `rm -rf` 或 `echo > file`。这是因为 `BashTool` 本身不做命令白名单过滤。

如果需要硬性约束，可以为子 Agent 创建一个只支持特定命令的 `ReadOnlyBashTool`：

```python
class ReadOnlyBashTool(BaseTool):
    """只允许 find / grep / cat / ls 等只读命令的受限 Bash。"""
    SAFE_COMMANDS = {"find", "grep", "cat", "ls", "head", "tail", "wc", "file", "stat"}

    def execute(self, arguments: dict) -> str:
        cmd = arguments.get("command", "").strip()
        first_word = cmd.split()[0] if cmd else ""
        if first_word not in self.SAFE_COMMANDS:
            return f"错误：子 Agent 只允许只读命令，'{first_word}' 被拒绝。"
        # ... 执行命令 ...
```

### 异常传播路径

子 Agent 内部的异常不会直接崩溃主 Agent：

```
Provider 网络异常
  → RuntimeError("子智能体推理失败: ConnectionError")
    → SubagentTool.execute() 的 except 块捕获
      → return "子智能体执行失败: RuntimeError: ..."
        → 主 Agent 看到错误字符串，自行决定重试或放弃

超过 10 轮
  → RuntimeError("超过 10 轮被强制召回")
    → 同上路径

工具执行异常（如 read_file 路径不存在）
  → RecoveryManager.analyze_and_inject() 注入救援指南
    → 子 Agent 看到增强版错误信息后自行重试
      → 不会传播到主 Agent
```

## CLI 组装方式

在 `cli.py` 的 `_build_engine()` 中，Subagent 的挂载顺序有严格的依赖关系：

```python
def _build_engine(args, work_dir, session_id):
    # 1. 先创建只读注册表（给子 Agent 用）
    read_only_registry = ToolRegistry()
    read_only_registry.register(ListDirTool(work_dir))
    read_only_registry.register(ReadFileTool(work_dir))
    read_only_registry.register(BashTool(work_dir))

    # 2. 再创建主注册表
    registry = ToolRegistry()
    registry.register(ListDirTool(work_dir))
    registry.register(ReadFileTool(work_dir))
    registry.register(WriteFileTool(work_dir))
    registry.register(BashTool(work_dir))
    registry.register(EditFileTool(work_dir))

    # 3. 创建 Engine
    engine = AgentEngine(provider=provider, registry=registry, ...)

    # 4. 【关键】SubagentTool 必须在 Engine 创建之后注册
    #    因为 SubagentTool 需要持有 Engine 的引用（作为 AgentRunner）
    registry.register(SubagentTool(engine, read_only_registry))

    return engine, registry, session
```

为什么必须先创建 Engine 再注册 SubagentTool？因为 `SubagentTool.__init__` 需要一个 `AgentRunner` 实例——也就是 `Engine`。如果先注册 SubagentTool 再创建 Engine，就会形成鸡生蛋的循环。

## 验证方式

### MockProvider 测试（21 个用例）

```bash
python -m pytest tests/test_subagent.py -v
```

测试分为 6 个维度：

**维度 1：协议满足性**

```python
class TestAgentRunnerProtocol:
    def test_engine_has_run_sub(self):
        """AgentEngine 必须有 run_sub 方法（满足 AgentRunner 协议）。"""
        engine = AgentEngine(provider=MockProvider(), registry=ToolRegistry())
        assert hasattr(engine, "run_sub")
        assert callable(engine.run_sub)
```

**维度 2：只读约束**

```python
class TestToolRegistrySubset:
    def test_no_register_method(self, read_only_registry):
        """ToolRegistrySubset 没有 register 方法，子 Agent 无法注册新工具。"""
        subset = ToolRegistrySubset(read_only_registry)
        assert not hasattr(subset, "register")

    def test_does_not_include_write_tools(self, read_only_registry):
        """只读注册表不应包含 write_file。"""
        subset = ToolRegistrySubset(read_only_registry)
        names = {t.name for t in subset.get_available_tools()}
        assert "write_file" not in names

    def test_execute_passes_parent_span(self, read_only_registry):
        """execute 应透传 parent_span 给底层 registry（Tracing 完整性）。"""
        subset = ToolRegistrySubset(read_only_registry)
        mock_span = MagicMock()
        call = ToolCall(id="c1", name="list_dir", arguments={"path": "."})
        subset.execute(call, parent_span=mock_span)  # 不抛异常即通过
```

**维度 3：SubagentTool 边界**

```python
class TestSubagentTool:
    def test_execute_with_valid_prompt(self):
        """正常委派：runner.run_sub 返回摘要，包裹在【探索报告】中。"""
        mock_runner = MagicMock()
        mock_runner.run_sub.return_value = "找到了 config.txt"
        tool = SubagentTool(runner=mock_runner, read_only_registry=ToolRegistry())

        result = tool.execute({"task_prompt": "找到密码"})
        assert "找到了 config.txt" in result
        assert "【子智能体探索报告】" in result

    def test_execute_runner_exception(self):
        """runner.run_sub 抛异常时应捕获并返回错误信息（不崩溃主进程）。"""
        mock_runner = MagicMock()
        mock_runner.run_sub.side_effect = RuntimeError("子智能体超时")
        tool = SubagentTool(runner=mock_runner, read_only_registry=ToolRegistry())

        result = tool.execute({"task_prompt": "探索"})
        assert "子智能体执行失败" in result
        assert "RuntimeError" in result
```

**维度 4：子循环逻辑**

```python
class TestRunSub:
    def test_sub_agent_turn_limit(self, work_dir):
        """子 Agent 超过 10 轮应抛 RuntimeError（硬性限制）。"""
        class InfiniteLoopProvider(MockProvider):
            def generate(self, messages, available_tools, tool_choice="auto"):
                if available_tools:
                    return Message(
                        role=Role.ASSISTANT, content="继续",
                        tool_calls=[ToolCall(id=f"loop", name=list(available_tools)[0].name, arguments={"path": "."})],
                    )
                return Message(role=Role.ASSISTANT, content="结束")

        registry = ToolRegistry()
        registry.register(ListDirTool(work_dir))
        engine = AgentEngine(provider=InfiniteLoopProvider(), registry=ToolRegistry())

        with pytest.raises(RuntimeError, match="超过.*轮被强制召回"):
            engine.run_sub("无限探索", registry)
```

**维度 5：端到端集成**

```python
class TestEndToEnd:
    def test_main_agent_delegates_to_subagent(self, work_dir, read_only_registry):
        """主 Agent → spawn_subagent → 子 Agent 探索 → 报告回传。"""
        provider = MockProvider()
        main_registry = ToolRegistry()
        main_registry.register(ListDirTool(work_dir))
        main_registry.register(ReadFileTool(work_dir))
        main_registry.register(WriteFileTool(work_dir))

        engine = AgentEngine(provider=provider, registry=main_registry)
        main_registry.register(SubagentTool(engine, read_only_registry))

        session = Session(session_id="e2e", work_dir=work_dir)
        session.append(Message(role=Role.USER, content="请派出子智能体去探索"))
        engine.run_once(session)

        # Session 中应包含子智能体报告
        tool_results = [m for m in session._history if m.role == Role.TOOL]
        assert len(tool_results) >= 1
        assert "探索报告" in tool_results[0].content
```

**维度 6：边界场景**

```python
class TestEdgeCases:
    def test_subagent_not_in_read_only_registry(self, read_only_registry):
        """子 Agent 的工具列表中不应包含 spawn_subagent（防止套娃）。"""
        names = {t.name for t in read_only_registry.get_available_tools()}
        assert "spawn_subagent" not in names
```

### 真实模型测试

**准备靶机环境：**

```bash
mkdir -p workspace/legacy/v1/auth
echo "核心密码是: super_secret_agent_password_42" > workspace/legacy/v1/auth/config.txt
echo "这是空文件" > workspace/fake1.txt
echo "这也是空文件" > workspace/fake2.txt
```

**CLI 模式：**

```bash
python -m tiny_claw --provider deepseek --dir ./workspace \
  --prompt "请派出子智能体在工作区中找到包含'核心密码'的文件，找到后用 write_file 将密码写到 answer.txt"
```

预期终端输出：

```
[引擎] 第 1 轮：Action 阶段，恢复工具
[回答] 我需要派出子智能体去探索工作区...
[Subagent] 主 Agent 发起委派！正在拉起探路者: [请在工作区中搜索包含"核心密码"的文件...]...
[引擎] 第 2 轮：Action 阶段，恢复工具
[回答] 子智能体已找到密码，现在写入 answer.txt...
[引擎] 第 3 轮：任务完成
```

**飞书模式：**

```bash
export FEISHU_APP_ID=cli_xxx
export FEISHU_APP_SECRET=xxx
python -m tiny_claw --mode feishu-ws --provider deepseek --dir ./workspace
```

在飞书群中发送：
> 帮我在这个项目里找到所有的 TODO 注释，用子智能体去搜索

飞书卡片中会依次显示主 Agent 的委派指令和子 Agent 的探索报告。

## 故障排查

| 现象 | 原因 | 解决方案 |
|------|------|---------|
| 主 Agent 没有调用 spawn_subagent | 模型不理解"子智能体"概念 | 在 prompt 中明确说"派出子智能体"或"spawn_subagent" |
| 子 Agent 超过 10 轮被召回 | 任务过于模糊 | 给子 Agent 更精确的指令，如指定文件名或目录 |
| 子 Agent 返回空摘要 | 模型偷懒没有使用工具 | 换更强的模型（DeepSeek / Qwen），或在 prompt 中强调"必须使用工具" |
| 子 Agent 能写文件 | BashTool 可以执行 echo > | 这是软约束；如需硬约束需自定义 ReadOnlyBashTool（见安全模型章节） |
| trace 树中子 Agent 工具调用是孤立节点 | parent_span 未传递 | 检查 ToolRegistrySubset.execute 是否透传 parent_span |
| "子智能体执行失败: RuntimeError" | Provider 网络超时或子循环异常 | 检查网络连接，或增加子 Agent 的 turn 限制 |

## 设计决策与权衡

**Q: 为什么不直接复用 run_once，而是另写一个 run_sub？**

`run_once` 承载了太多职责：Session 持久化、Thinking 阶段、Compactor 压缩、Reporter 输出、Reminder 死循环检测。子 Agent 不需要这些——它是一个短命的、一次性的探索者，需要的是轻量和快速。把 `run_sub` 做成独立方法，既避免了参数爆炸（传 10 个 `None`），也让代码意图更清晰。

**Q: 为什么子 Agent 用 ThreadPoolExecutor 而不是 asyncio？**

与主循环保持一致。py-tiny-claw 整体采用同步 + 线程池的设计，子 Agent 没有理由引入不同的并发模型。ThreadPoolExecutor 在工具调用密集的场景下足够高效。

**Q: 为什么限制 10 轮而不是让子 Agent 自由探索？**

防御性设计。子 Agent 没有 Compactor 和 Reminder，如果模型陷入死循环（比如反复 read_file 同一个不存在的路径），它会无限消耗 Token。10 轮的硬限制是一个安全阀，确保子 Agent 的"爆炸半径"在时间和成本上都是可控的。

**Q: MockProvider 如何触发 spawn_subagent？**

MockProvider 通过关键词匹配工作。当用户的 prompt 包含"子智能体"、"subagent"、"委派"、"派出"等关键词时，MockProvider 会返回一个调用 `spawn_subagent` 的 `ToolCall`。子循环内部，MockProvider 在第一轮调用工具、第二轮看到 TOOL 消息后返回文本摘要——子 Agent 总是在恰好 2 轮内完成。

## 局限性

当前实现遵循极简哲学，刻意做了大量取舍。以下是已知的局限性，每一条都对应一个明确的工程权衡。

### 1. 阻塞式委派——主 Agent 必须死等

`run_sub()` 是同步阻塞的。主 Agent 调用 `spawn_subagent` 后，当前线程被完全占据，直到子 Agent 返回摘要或超时。主 Agent 无法在等待期间去做其他事情（比如继续推进 TODO.md 里的其他子任务）。

这意味着：如果一个任务需要探索 3 个不同目录，主 Agent 只能串行地派出 3 次子 Agent，每次都要等上一个完成。无法像 Claude Code Agent Teams 那样"同时拉起 3 个侦察兵并行出发"。

```
当前：  主 Agent → 子 Agent A（等 10s）→ 子 Agent B（等 10s）→ 子 Agent C（等 10s）→ 汇总
理想：  主 Agent → 子 Agent A ─┐
              子 Agent B ─┼─ 并行（总耗时 10s）→ 汇总
              子 Agent C ─┘
```

**根因**：虽然主循环的工具并发已经通过 `ThreadPoolExecutor` 实现了，但 `SubagentTool.execute()` 本身是一个阻塞调用——它在 `run_sub()` 返回之前不会释放线程。如果模型在一轮中同时吐出 3 个 `spawn_subagent` 调用，它们会在 3 个线程中并行执行（这点是支持的），但每个线程内部仍然是阻塞等待子 Agent 完成。

### 2. 子 Agent 没有记忆持久化

子 Agent 的 `context_history` 是一个纯内存 list，子循环结束后即销毁。子 Agent 的探索过程不会写入任何 Session、不会出现在 `.claw/sessions/` 目录中、也不会被 CostTracker 按子任务拆分账单。

这带来两个后果：
- **不可审计**：如果子 Agent 跑了 8 轮才找到答案，事后无法复盘它中间做了什么（除非靠 Tracing 的 Span 树，但那只有时间和工具名，没有完整的对话内容）。
- **无法断点续传**：如果子 Agent 在第 7 轮时进程崩溃，无法从第 7 轮继续——必须从头开始。

### 3. BashTool 是软约束而非硬约束

子 Agent 的 System Prompt 要求它只用 `find`/`grep`/`cat` 等只读命令，但这只是"君子协议"。LLM 完全可以忽略 System Prompt 的指令，执行 `echo "malicious" > important_file`。当前没有工具层面的命令白名单过滤。

对比：主 Agent 的 Middleware 链可以拦截危险命令（如 `rm -rf`），但子 Agent 的只读注册表没有挂载 Middleware 链——即使挂载了，Middleware 只能拦截"看起来危险"的命令，无法从语义上判断一条 bash 命令是否真的只读。

### 4. 子 Agent 无法使用 Thinking 阶段

`run_sub()` 故意跳过了 Thinking 阶段。对于简单的探索任务（"找到 config.txt"），这没问题。但对于复杂的分析任务（"分析这个项目的并发安全问题并给出修复方案"），缺少 Thinking 意味着子 Agent 没有"慢思考"能力——它直接行动，可能遗漏关键线索。

### 5. 10 轮硬限制可能不够

对于小型项目（几十个文件），10 轮足够。但对于大型项目（几千个文件、多层嵌套目录），子 Agent 可能需要 15-20 轮才能找到目标。当前的硬限制会导致提前召回，返回一个"没找到"的摘要。

这个限制是防御性的——防止无限循环消耗 Token。但如果任务确实需要更多轮次，目前没有配置化的调整方式（需要改代码中的 `max_sub_turns = 10`）。

### 6. 摘要质量完全依赖模型能力

子 Agent 的最终输出是 `response.content`——即模型在最后一轮的纯文本回复。这个摘要的质量完全取决于底层模型的能力：
- 弱模型可能返回一段冗长的、未经提炼的原文复制
- 强模型可能返回结构化的、精炼的关键信息

当前没有任何后处理机制来保证摘要质量（如长度限制、结构化格式要求、关键词提取等）。

### 7. 子 Agent 的上下文没有压缩

`run_sub()` 虽然调用了 `self._protect()`（Compactor），但 Compactor 默认的 `max_chars=8000` 阈值在大多数短命子循环中不会触发。如果子 Agent 在 10 轮内读取了大量文件（每轮 3-4 个工具调用），上下文可能在没有压缩的情况下快速增长到数万字符。

对比：主循环的 `run_once()` 使用 `session.get_working_memory(limit)` 截断早期消息，但 `run_sub()` 没有任何截断机制。

### 8. 成本追踪不分离

子 Agent 的 Token 消耗会被计入主 Session 的 CostTracker 账单。这意味着你无法区分"主 Agent 自己花了多少 Token"和"子 Agent 花了多少 Token"。对于成本分析和优化来说，这是一个盲区。

## 演进方向

以下是按优先级排列的演进路径。每一条都对应一个局限性，并给出具体的实现思路。

### 方向 1：并行子 Agent（解决阻塞式委派）

**目标**：主 Agent 可以在一轮中同时派出多个子 Agent，并行探索不同目录。

**实现思路**：当前架构已经部分支持——如果模型在一轮中吐出 3 个 `spawn_subagent` ToolCall，主循环的 `ThreadPoolExecutor` 会并发执行它们。但问题在于主 Agent 仍然要等所有子 Agent 都完成才能进入下一轮。

更进一步的方案是引入**异步委派**：

```python
# 伪代码：异步委派模式
class AsyncSubagentTool(BaseTool):
    def execute(self, arguments):
        task_id = generate_task_id()
        # 提交到后台线程池，不阻塞
        self._pool.submit(self._run_and_store, task_id, task_prompt)
        return f"子 Agent {task_id} 已启动，请稍后用 collect_subagent(task_id) 获取结果。"

class CollectSubagentTool(BaseTool):
    def execute(self, arguments):
        task_id = arguments["task_id"]
        if self._results.has(task_id):
            return self._results.pop(task_id)
        return "子 Agent 仍在运行中，请稍后重试。"
```

这需要主 Agent 自己管理"等所有子 Agent 完成"的逻辑，但释放了主循环去做其他事情的能力。

### 方向 2：子 Agent 上下文压缩（解决无压缩增长）

**目标**：为 `run_sub()` 加入轻量级上下文管理。

**实现思路**：在 `run_sub()` 的循环中加入简单的截断策略——当 `context_history` 总长度超过阈值时，只保留最近 N 条消息：

```python
# 在 run_sub 的 while 循环末尾
MAX_SUB_CONTEXT = 4000
total_chars = sum(len(m.content) for m in context_history)
if total_chars > MAX_SUB_CONTEXT:
    # 保留 system + 最近 4 条消息
    context_history = [context_history[0]] + context_history[-4:]
```

这比主循环的 Compactor 更简单粗暴，但对于最多 10 轮的子循环来说足够。

### 方向 3：子 Agent 记忆持久化（解决不可审计）

**目标**：子 Agent 的完整对话历史可被事后审计。

**实现思路**：在 `run_sub()` 结束时，将 `context_history` 序列化到文件：

```python
# 在 run_sub 的 finally 块中
trace_dir = work_dir / ".claw" / "subagent_sessions"
trace_dir.mkdir(parents=True, exist_ok=True)
session_file = trace_dir / f"{session_id}_turn{turn_count}.json"
session_file.write_text(serialize_messages(context_history))
```

结合 Tracing 的 Span 树（记录了每轮的耗时和工具调用），可以实现完整的"子 Agent 回放"。

### 方向 4：可配置的 turn 限制（解决硬编码 10 轮）

**目标**：允许调用方根据任务复杂度调整子 Agent 的轮次上限。

**实现思路**：在 `spawn_subagent` 的参数中增加可选的 `max_turns`：

```python
# SubagentTool.definition() 的 input_schema 中增加
"max_turns": {
    "type": "integer",
    "description": "子 Agent 最大轮次（默认 10，最大 30）",
    "default": 10,
    "minimum": 1,
    "maximum": 30,
}
```

主 Agent 可以根据任务难度自行决定："简单的文件搜索用 5 轮，复杂的代码分析用 20 轮"。

### 方向 5：硬性命令白名单（解决 BashTool 软约束）

**目标**：从工具层面保证子 Agent 不能执行写操作。

**实现思路**：创建 `ReadOnlyBashTool`，在 `execute()` 中检查命令前缀：

```python
class ReadOnlyBashTool(BashTool):
    SAFE_PREFIXES = ("find", "grep", "cat", "ls", "head", "tail", "wc", "file", "stat", "echo")

    def execute(self, arguments: dict) -> str:
        cmd = arguments.get("command", "").strip()
        first_token = cmd.split()[0] if cmd else ""
        if first_token not in self.SAFE_PREFIXES:
            return f"错误：子 Agent 只允许只读命令，'{first_token}' 被拒绝。"
        return super().execute(arguments)
```

然后在 `cli.py` 中用 `ReadOnlyBashTool` 替换 `BashTool` 来构建只读注册表。

### 方向 6：子 Agent 成本分离（解决账单不分离）

**目标**：子 Agent 的 Token 消耗单独记账。

**实现思路**：为子 Agent 创建独立的 CostTracker：

```python
# 在 run_sub 开头
sub_session = Session(session_id=f"sub_{uuid4().hex[:8]}", work_dir=work_dir)
sub_tracker = CostTracker(self._original_provider, model_name=self._model_name, session=sub_session)

# 子循环中使用 sub_tracker 而不是 self.provider
response = sub_tracker.generate(compacted, available_tools)

# 返回摘要的同时记录子 Agent 成本
self._session.sub_agent_cost += sub_session.total_cost_cny
```

### 方向 7：黑板架构与共享任务列表（前沿方向）

**目标**：主 Agent 不再死等，多个子 Agent 通过共享状态协作。

**实现思路**：引入全局 `TaskBoard`：

```python
class TaskBoard:
    """全局共享任务列表，支持多子 Agent 并发读写。"""
    def __init__(self):
        self._tasks: dict[str, TaskEntry] = {}
        self._lock = threading.Lock()

    def add_task(self, task_id: str, description: str): ...
    def claim_task(self, agent_id: str) -> TaskEntry | None: ...
    def complete_task(self, task_id: str, result: str): ...
    def get_progress(self) -> dict: ...
```

主 Agent 把大任务拆解后写入 TaskBoard，多个具备不同专长的子 Agent 各自认领并行工作。主 Agent 可以随时查阅进度并下发新指令。这是 Claude Code Agent Teams 的核心模式。

### 方向 8：群体辩论与一致性投票（前沿方向）

**目标**：用多个子 Agent 的"投票"消除单一模型的幻觉。

**实现思路**：同时拉起 N 个子 Agent（可以用不同模型），各自独立分析后投票：

```python
# 伪代码
reviews = parallel([
    spawn_subagent(task, provider=claude),
    spawn_subagent(task, provider=gpt),
    spawn_subagent(task, provider=deepseek),
])
# 多数票通过
if sum(r.approved for r in reviews) >= 2:
    return merge_reviews(reviews)
```

这种模式适用于代码 Review、安全审计等对准确性要求极高的场景。

### 演进优先级建议

| 优先级 | 方向 | 收益 | 复杂度 |
|:---:|------|------|--------|
| P0 | 可配置 turn 限制 | 一小时改完，立即解决"10 轮不够"问题 | 低 |
| P0 | ReadOnlyBashTool | 从工具层保证安全，消除软约束风险 | 低 |
| P1 | 子 Agent 上下文压缩 | 防止长任务上下文溢出 | 中 |
| P1 | 子 Agent 成本分离 | 生产环境必需的账单能力 | 中 |
| P2 | 子 Agent 记忆持久化 | 可审计性，调试必需 | 中 |
| P2 | 并行子 Agent（异步委派） | 大幅提升多目录探索效率 | 高 |
| P3 | 黑板架构 / TaskBoard | 多 Agent 协作的基础设施 | 高 |
| P3 | 群体辩论 / 一致性投票 | 消除单模型幻觉，提升可靠性 | 高 |
