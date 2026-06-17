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

## Bug 主题分布（季度复盘用）

按"出现位置"分类：

- **协议层（OpenAI 兼容规范）**：2 个（Role.USER + Provider 异常）
- **正则 / pattern 假设**：1 个（pattern $ 锚定行尾）

按"测试盲区"分类：

- **测试只覆盖 MockProvider**：3 个**全部**（这是系统性问题，**所有 bug 的根因都是 MockProvider 不做协议校验**）

## 如何写新 bug 文档

参考 [docs/README.md](../README.md) 的工作流程，bug 文档命名 `YYYY-MM-DD-简短主题.md`。每份必含：

1. **症状**：用户视角看到的现象
2. **复现步骤**：最小复现命令
3. **根因**：代码层面的 bug 定位（最好带行号 + commit hash）
4. **修复**：具体改了什么
5. **教训**：为什么会发生 / 如何避免下次
6. **回归测试**：CI 必跑的防回归测试

模板见任何一份现有 bug 文档。
