# py-tiny-claw Docs

这个目录用于沉淀项目实现文档。

本项目会参考 `ref_docs` 中的教程，逐步实现 Python 版 Agent Harness。后续每推进一个功能章节，先在 `docs/` 中写清楚对应设计与实现说明，再进入代码实现。

## 全局视角（推荐先看）

- **[README-flow.md](README-flow.md)** — 无章节编号的"系统入门 + 索引"：从全局视角梳理一次完整 Agent 推理循环，配图说明每个模块在哪一环介入。新增功能时直接查"插入点对照表"。

## 工作流程

1. 阅读 `ref_docs` 中当前要实现的章节。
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
