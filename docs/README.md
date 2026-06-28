# py-tiny-claw Docs

这个目录用于沉淀项目实现文档。

本项目根据「从 0 开始构建 Agent Harness」教程逐章实现 Python 版 Agent Harness。后续每推进一个功能章节，先在 `docs/` 中写清楚对应设计与实现说明，再进入代码实现。

## 全局视角（推荐先看）

- **[how-to-build-a-harness.md](how-to-build-a-harness.md)** — 从零构建 Harness 系统的完整方法论：问题定义、OS 类比、六个构建阶段、关键设计原则与常见陷阱。
- **[32-harness-patterns.md](32-harness-patterns.md)** — 从 py-tiny-claw 提炼的 11 个可复用 Harness 设计模式，含问题/方案/实现位置/适用场景/模式组合速查表。
- **[README-flow.md](README-flow.md)** — 无章节编号的"系统入门 + 索引"：从全局视角梳理一次完整 Agent 推理循环，配图说明每个模块在哪一环介入。新增功能时直接查"插入点对照表"。
- **[31-harness-self-analysis.md](31-harness-self-analysis.md)** — 使用 Harness 8 维度框架对 py-tiny-claw 自身的深度分析：主循环、状态管理、上下文工程、Provider 抽象、工具系统、安全机制、可观测性、扩展性，含跨维度洞察与数据流全景。

## 展示系列文档

- **[local-harness-agent/](local-harness-agent/)** — **本地 Harness Agent 系列（10 篇）**。不用框架、不用云服务，从零构建本地 Agent Harness 的完整工程拆解。聚焦"为什么这样设计"和"有哪些可复用的工程模式"。含 Mermaid 架构图、设计权衡表、代码路径追踪。

## 分析工具

- **[harness-analysis-prompt.md](harness-analysis-prompt.md)** — 可复用的 Agent 提示词，用于对任意 Agent 系统进行 Harness 维度的深度分析，产出结构化文档。覆盖 8 个维度：主循环、状态管理、上下文工程、Provider 抽象、工具系统、安全机制、可观测性、扩展性。
- **[analyze-ai-system-skill](https://github.com/YOUR_USERNAME/analyze-ai-system-skill)** — 独立开源项目（`D:/open_code/analyze-ai-system-skill/`），通过 junction 链接到 `~/.claude/skills/`。支持分类驱动分析（7 种原型 × 9 个维度），通过 `/analyze-ai-system <path>` 调用。相比纯提示词版本增加了系统分类、维度权重、业务驱动 vs AI-native 视角、知识库（patterns/ + archive/）。

## 工作流程

1. 阅读教程中当前要实现的章节。
   > 教程原文为外部参考资料，不入库；以 `docs/` 下设计文档为准。
2. 在 `docs/` 中新增或更新对应文档，说明：
   - 本章节目标
   - Python 版本的模块映射
   - 关键接口与数据结构
   - 实现步骤
   - 验证方式
3. 根据文档实现代码。
4. 运行测试或 CLI smoke test 验证结果。

## 文档命名建议

使用章节编号和主题命名，例如：

- `01-architecture.md`
- `02-main-loop.md`
- `03-thinking.md`
- `04-provider.md`
- `05-tool-registry.md`
