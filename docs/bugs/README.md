# Bug 记录

> 这目录按"发现日期 + 简短主题"记录 bug。每份文档包含**症状、复现、根因、修复、教训、回归测试**。
>
> **写 bug 文档的三个目的**：
> 1. **当下**：让未来遇到类似症状的人能快速定位（grep 关键词直达）
> 2. **回顾**：让团队做季度复盘时能看到"哪些类型的 bug 反复出现"（比如"协议层 bug 占 60%"）
> 3. **预防**：bug 文档的"教训"小节是 CI / 新人 onboarding 必读

## 索引

| 日期 | 主题 | 文档 | 严重度 |
|------|------|------|--------|
| 2026-06-17 | [ToolResult 错用 Role.USER 违反 OpenAI 协议](2026-06-17-tool-message-role.md) | DeepSeek 400 错误 | 🔴 高 |
| 2026-06-17 | [Provider 异常导致 Engine 整体崩溃](2026-06-17-engine-no-exception-handler.md) | DeepSeek 400 → 进程崩 | 🟡 中 |
| 2026-06-17 | [DEFAULT_RULES pattern 用 $ 锚定行尾无法匹配 JSON 串](2026-06-17-permissions-pattern-anchor.md) | Middleware 不拦截 | 🟡 中 |
| 2026-06-18 | [DeepSeek Thinking 阶段输出 DSML 污染 Action 上下文](2026-06-18-thinking-pollutes-action-context.md) | 飞书群发"可以"无回复 | 🔴 高 |
| 2026-06-18 | [默认 rm 规则只覆盖 -rf，普通 rm 静默放行](2026-06-18-default-rm-rule-gaps.md) | 删除 b.txt 没弹审批卡 | 🔴 高 |
| 2026-06-18 | [StreamingFeishuReporter 全程静默](2026-06-18-streaming-reporter-silent.md) | 流式状态无法排查 | 🟡 中 |
| 2026-06-18 | [working_memory 孤儿检测只覆盖 Role.USER，长会话 400 死循环](2026-06-18-working-memory-orphan-detect.md) | DeepSeek 反复 400 | 🔴 高 |

## Bug 主题分布（季度复盘用）

按"出现位置"分类：

- **协议层（OpenAI 兼容规范）**：2 个（Role.USER + Provider 异常）
- **正则 / pattern 假设**：2 个（pattern $ 锚定行尾 + 默认 rm 规则集不全）
- **上下文污染 / 阶段衔接 + 协议层 hack**：1 个（DeepSeek DSML 字符串污染 Action）
- **可观测性**：1 个（流式 reporter 静默）
- **schema 改动未同步引用方**：1 个（Role.USER→TOOL 后 working_memory 孤儿检测未跟进）
- **重构遗留 / 死代码**：1 个（commit 4330853 拆分 `messages` → `context_history + session._history`，
  `context_history.append(response)` 在新语义下是死代码）

按"测试盲区"分类：

- **测试只覆盖 MockProvider**：6 个**全部**（MockProvider 不做协议校验 + 不模拟阶段间影响 + 不模拟飞书调用）

## 如何写新 bug 文档

参考 [docs/README.md](../README.md) 的工作流程，bug 文档命名 `YYYY-MM-DD-简短主题.md`。每份必含：

1. **症状**：用户视角看到的现象
2. **复现步骤**：最小复现命令
3. **根因**：代码层面的 bug 定位（最好带行号 + commit hash）
4. **修复**：具体改了什么
5. **教训**：为什么会发生 / 如何避免下次
6. **回归测试**：CI 必跑的防回归测试

模板见任何一份现有 bug 文档。
