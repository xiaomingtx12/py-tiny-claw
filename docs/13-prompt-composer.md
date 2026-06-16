# 13｜提示词组装：PromptComposer 与渐进式技能加载

## 概述

本文档对应 ref_docs/10，实现动态提示词组装系统。核心目标是将硬编码的 System Prompt 替换为模块化、可按需动态加载的 `PromptComposer`，并引入符合 Agent Skills 规范的**渐进式披露（Progressive Disclosure）**加载机制。

## 背景：为什么需要动态组装

在本讲之前，`AgentEngine` 的 System Prompt 只有两行硬编码中文：

```python
DEFAULT_SYSTEM_PROMPT = """你是 py-tiny-claw，一个极简的编程 Agent Harness。
你通过透明的 ReAct 循环解决任务，并且只能在配置的工作区内操作。
"""
```

同时 `load_system_prompt()` 虽然会尝试加载 `AGENTS.md`，但只是简单地拼接到末尾。这种方式的致命问题：

1. **上下文膨胀**：无论当前任务是否需要，所有规范一次性注入
2. **无法扩展**：新增技能意味着修改代码，无法由用户在工作区自行配置
3. **命名冲突**：`AGENTS.md` 是 Anthropic/Claude Code 的标准文件名，项目本身也需要这个文件给 Claude Code 读取，与 tiny-claw 引擎加载会产生冲突

解决方案：引入 **分层动态组装** + **渐进式披露**，并改用 `CLAW.md` 作为工作区规范文件名。

## 架构设计

### 分层加载策略

```
┌──────────────────────────────────────────┐
│  System Prompt (最终发给 LLM 的内容)      │
├──────────────────────────────────────────┤
│  3. Skills 元数据 (name + description)   │  ← 渐进式披露：仅注入元数据
│  2. CLAW.md (工作区根目录)                │  ← 项目规范：架构、代码风格等
│  1. 极简内核 (硬编码在 composer.py)       │  ← 核心身份 + 核心纪律
└──────────────────────────────────────────┘
```

1. **极简内核（Minimal Core）**：硬编码在 `_CORE_IDENTITY` 常量中，包含身份认知和 6 条核心纪律，约 300 Token
2. **工作区守则（CLAW.md）**：从 `--dir` 指定的工作区根目录读取，由用户维护项目专属规范
3. **技能元数据**：仅注入 name + description，每个 skill 约 30-50 tokens。模型判定需要时通过 `read_skill` 工具按需加载完整正文

### 渐进式披露（Progressive Disclosure）

这是 Agent Skills 规范的核心上下文管理哲学——不在启动时全量注入，而是分三层按需暴露：

```
┌─────────────────────────────────────────────────────┐
│  元数据层 (启动时注入 System Prompt)                  │
│  每个 Skill 仅 name + description，约 30-50 tokens   │
│  → 模型看到技能列表，知道有哪些能力可用               │
├─────────────────────────────────────────────────────┤
│  内容层 (模型调用 read_skill 工具时加载)              │
│  完整 SKILL.md 正文，通常 < 5k tokens                 │
│  → 模型判定任务匹配某技能时主动获取详细 SOP            │
├─────────────────────────────────────────────────────┤
│  扩展层 (后续可扩展)                                  │
│  references/、examples/、scripts/ 等附属资源          │
│  → 只在实际需要时加载                                 │
└─────────────────────────────────────────────────────┘
```

**对比 Eager Loading（旧方案）**：如果工作区有 50 个 skill，旧方案开局就消耗数万 Token，且大部分与当前任务无关。渐进式披露下，启动时仅消耗约 1500-2500 tokens 的元数据，正文按需加载。

### Skills 双层合并

引擎从两个来源加载 skills，工作区优先（同名覆盖内置）：

| 层级 | 路径 | 来源 | 优先级 |
|------|------|------|--------|
| 工作区 skills | `{work_dir}/.claw/skills/` | 被操作的项目自己定义 | 高（覆盖同名内置） |
| 内置 skills | py-tiny-claw 项目根目录的 `.claw/skills/` | 引擎自带，随包分发 | 低 |

### `.claw/skills/` 目录位置

`.claw/skills/` 位于 **Agent 的工作区根目录**，即 CLI 的 `--dir` 参数所指向的目录下。例如：

```bash
uv run claw --dir /home/user/my-project --prompt "提交代码"
# 引擎会扫描: /home/user/my-project/.claw/skills/        (工作区)
#            py-tiny-claw/.claw/skills/                    (内置)
```

目录结构示例：

```
my-project/                    # ← --dir 指向这里（work_dir）
├── CLAW.md                    # 项目规范（可选）
├── .claw/
│   └── skills/
│       ├── git-workflow/
│       │   └── SKILL.md       # Git 提交流程 SOP
│       ├── code-review/
│       │   ├── SKILL.md       # Code Review 指南
│       │   └── references/    # 可选：参考文档
│       └── api-design/
│           └── SKILL.md       # API 设计规范
├── src/
└── ...
```

### AGENTS.md vs CLAW.md 的区分

| 文件 | 用途 | 读取者 |
|------|------|--------|
| `AGENTS.md` | 项目根目录的开发指南 | Claude Code（开发 tiny-claw 本身时使用） |
| `CLAW.md` | 工作区的项目规范 | tiny-claw 引擎（Agent 运行时使用） |

这样 Claude Code 在开发 tiny-claw 项目时可以正常读取 `AGENTS.md`，而 tiny-claw 引擎在工作区中只加载 `CLAW.md`，两者互不干扰。

### 新增/修改文件

```
src/tiny_claw/context/
├── __init__.py          # 【修改】导出 PromptComposer, Skill, SkillLoader
├── prompt.py            # 【修改】load_system_prompt 改为加载 CLAW.md
├── skill.py             # 【新增】Skill 数据结构、SkillLoader（含渐进式披露方法）
└── composer.py          # 【新增】PromptComposer 组装器（含内置 skills 发现）

src/tiny_claw/tools/
├── read_skill.py        # 【新增】ReadSkillTool，模型按需加载技能正文
└── __init__.py          # 【修改】导出 ReadSkillTool

src/tiny_claw/engine/
└── loop.py              # 【修改】AgentEngine 接受 PromptComposer 替代 system_prompt: str

src/tiny_claw/
└── cli.py               # 【修改】三种运行模式均注入 PromptComposer + 注册 ReadSkillTool

tests/
└── test_engine.py       # 【修改】build_engine 适配 + 新增 13 个相关测试
```

## 实现细节

### 1. Skill 数据结构 (`skill.py`)

```python
@dataclass(slots=True)
class Skill:
    name: str           # 技能名称（来自 YAML frontmatter 的 name 字段）
    description: str    # 触发条件描述（来自 YAML frontmatter 的 description 字段）
    body: str           # Markdown 正文指令（frontmatter 之后的所有内容）
    source_dir: Path    # SKILL.md 所在目录，用于后续扩展层加载
```

一个标准的 `SKILL.md` 文件格式：

```markdown
---
name: git-workflow
description: 当用户要求提交代码或执行 Git 操作时使用此技能
---

# Git 提交流程 SOP

1. 先使用 `bash` 调用 `git status` 确认当前改动
2. commit message 必须使用 Emoji 开头，如 `🚀 feat:` 或 `🐛 fix:`
3. 严禁 `git commit -am "update"` 这种敷衍提交
```

### 2. YAML Frontmatter 解析器 (`_parse_skill_md`)

为保持零外部依赖，手写了一个基于字符串切割的轻量解析器：

- 检测内容是否以 `---\n` 或 `---\r\n` 开头
- 按 `---` 分割出 frontmatter 块与 body 块
- 逐行解析 `name:` 和 `description:` 前缀的键值对
- 未匹配到 frontmatter 时返回默认值（`"Unknown Skill"` / `"No description provided."`）

解析流程：

```
输入: "---\nname: git\n---\n# Body"
  ↓
检测 prefix: "---\n" ✓
  ↓
按 "---" split → ["", "name: git", "# Body"]
  ↓
逐行解析 frontmatter → name="git"
  ↓
body = "# Body"
  ↓
输出: Skill(name="git", description="No description provided.", body="# Body")
```

### 3. SkillLoader (`skill.py`) — 渐进式披露核心

`SkillLoader` 提供三个关键方法，分别对应渐进式披露的三个层级：

#### `_discover()` — 内部缓存发现

```python
def _discover(self) -> dict[str, Skill]:
    """扫描两层 skills 目录，缓存结果。工作区优先，同名覆盖内置。"""
    if self._skills is not None:
        return self._skills  # 已缓存，直接返回

    dirs_to_scan: list[Path] = []
    work_skills = self.work_dir / ".claw" / "skills"
    if work_skills.is_dir():
        dirs_to_scan.append(work_skills)     # 先扫工作区
    dirs_to_scan.extend(self.builtin_dirs)   # 再扫内置

    self._skills = {}
    for skill_dir in dirs_to_scan:
        for root, _dirs, files in os.walk(skill_dir):
            for f in files:
                if f == "SKILL.md":
                    skill = _parse_skill_md(...)
                    skill.source_dir = Path(root)
                    if skill.name not in self._skills:  # 先扫到的优先
                        self._skills[skill.name] = skill
    return self._skills
```

#### `load_metadata()` — 元数据层

仅返回 name + description，注入 System Prompt：

```python
def load_metadata(self) -> str:
    skills = self._discover()
    if not skills:
        return ""

    parts.append("### 可用专业技能 (Agent Skills)\n")
    parts.append("以下技能可供使用。当任务匹配某个技能的触发条件时，"
                 "请调用 `read_skill` 工具加载完整指南：\n\n")
    for skill in skills.values():
        parts.append(f"- **{skill.name}**: {skill.description}\n")
    return "".join(parts)
```

输出示例（注入到 System Prompt）：

```
### 可用专业技能 (Agent Skills)
以下技能可供使用。当任务匹配某个技能的触发条件时，请调用 `read_skill` 工具加载完整指南：

- **git-workflow**: 当用户要求提交代码或执行 Git 操作时使用此技能
```

每个 skill 仅约 30-50 tokens，50 个 skill 也只需约 2500 tokens。

#### `load_skill_body()` — 内容层

按需加载指定技能的完整正文：

```python
def load_skill_body(self, name: str) -> str | None:
    skill = self._discover().get(name)
    if skill is None:
        return None
    return skill.body
```

容错设计：
- 目录不存在 → `load_metadata()` 返回空字符串（不影响引擎启动）
- 目录为空 → 无 skill 被发现，静默跳过
- 单个 SKILL.md 解析失败 → 使用默认 Skill 值继续
- 请求不存在的技能 → `load_skill_body()` 返回 None

### 4. ReadSkillTool (`tools/read_skill.py`)

新增工具 `read_skill`，模型在判定任务需要某技能时主动调用：

```python
class ReadSkillTool(BaseTool):
    def __init__(self, skill_loader: SkillLoader) -> None:
        self.skill_loader = skill_loader

    @property
    def name(self) -> str:
        return "read_skill"

    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="read_skill",
            description="加载指定技能的完整执行指南。"
                        "当任务匹配某个可用技能的触发条件时调用此工具获取详细 SOP。",
            input_schema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "技能名称，例如 git-workflow"}
                },
                "required": ["name"],
            },
        )

    def execute(self, arguments: dict[str, Any]) -> str:
        name = arguments.get("name")
        body = self.skill_loader.load_skill_body(name.strip())
        if body is None:
            available = self.skill_loader.list_skill_names()
            return f"未找到技能 '{name}'。可用技能: {', '.join(available)}"
        return body
```

#### 为什么 `read_skill` 必须是一个工具

在 ReAct 架构中，模型与外界交互的**唯一通道就是工具调用**。它不能自己读文件系统，不能发 HTTP 请求，也不知道技能的完整正文存在哪里——只能调用引擎暴露给它的工具。

这引出了一个设计决策：技能正文如何从文件系统到达模型上下文？有三种方案：

| 方案 | 机制 | 优势 | 劣势 |
|------|------|------|------|
| **Eager Loading（全量预加载）** | 启动时把所有技能正文塞进 System Prompt | 简单，模型一开始就能看到全部内容 | Token 爆炸（50 个 skill 可能消耗数万 Token），且大部分与当前任务无关 |
| **引擎侧关键词匹配** | 引擎根据用户输入做关键词匹配，自动注入匹配的技能正文 | 对模型透明 | 太粗糙，关键词匹配无法理解任务语义；"提交代码"匹配 git-workflow 容易，但"帮我把改动保存一下"就不一定了 |
| **工具式按需加载（当前方案）** | 启动时只注入 name + description，模型通过调用 `read_skill` 工具自行决定何时加载哪个技能 | 决策权交给最理解任务语义的模型，精准且省 Token | 多一次工具调用往返（通常 < 1s，可忽略） |

采用工具式按需加载的核心原因：**把"何时加载哪个技能"的决策权交给模型本身**。模型是唯一能真正理解任务语义的角色——它知道用户说"帮我保存一下改动"和"提交代码"是同一回事，但关键词匹配很难覆盖所有表达方式。

同时这也符合 Agent Skills 规范中 Progressive Disclosure 的设计意图：元数据在 System Prompt 中作为"目录"，内容通过工具调用按需展开，就像操作系统的懒加载机制。

### 5. PromptComposer (`composer.py`)

负责按固定顺序组装 System Prompt，第三层改用 `load_metadata()` 实现渐进式披露：

```python
class PromptComposer:
    def __init__(self, work_dir: Path) -> None:
        self.work_dir = work_dir
        builtin_dirs = []
        builtin = _find_builtin_skills_dir()
        if builtin:
            builtin_dirs.append(builtin)
        self.skill_loader = SkillLoader(work_dir, builtin_dirs=builtin_dirs)

    def build(self) -> Message:
        parts: list[str] = []
        parts.append(_CORE_IDENTITY)                         # 第 1 层：内核
        # 第 2 层：CLAW.md
        claw_md_path = self.work_dir / "CLAW.md"
        if claw_md_path.is_file():
            parts.append("\n# 项目专属指南 (来自 CLAW.md)\n...")
            parts.append(claw_md_path.read_text(encoding="utf-8"))
        # 第 3 层：技能元数据（仅 name + description）
        skill_metadata = self.skill_loader.load_metadata()
        if skill_metadata:
            parts.append(skill_metadata)
        return Message(role=Role.SYSTEM, content="".join(parts))
```

`_find_builtin_skills_dir()` 从 `composer.py` 位置向上查找项目根目录的 `.claw/skills/`：

```
composer.py → context/ → tiny_claw/ → src/ → 项目根/.claw/skills/
```

极简内核内容（`_CORE_IDENTITY`）：

- 核心身份：声明自身为 py-tiny-claw，极简主义研发助手
- 6 条核心纪律（CRITICAL）：
  1. 文件存在性检查用 bash ls/test -f
  2. 创建文件用 write_file 并提供完整参数
  3. 编辑前先读取现有文件
  4. 写代码直接用 write_file
  5. 工具报错时自行诊断 stderr 并重试
  6. 始终用中文回复

### 6. 引擎改造 (`loop.py`)

变更前：

```python
class AgentEngine:
    def __init__(self, ..., system_prompt: str, ...):
        self.system_prompt = system_prompt  # 裸字符串

    def run(self, user_prompt, reporter=None):
        messages = [
            Message(role=Role.SYSTEM, content=self.system_prompt),  # 固定注入
            Message(role=Role.USER, content=user_prompt),
        ]
```

变更后：

```python
class AgentEngine:
    def __init__(self, ..., composer: PromptComposer, ...):
        self.composer = composer  # 组装器实例

    def run(self, user_prompt, reporter=None):
        system_msg = self.composer.build()  # 每次 run 动态组装
        messages = [
            system_msg,
            Message(role=Role.USER, content=user_prompt),
        ]
```

关键变化：System Prompt 从构造时固定的字符串变为每次 `run()` 调用时动态组装。

### 7. CLI 适配 (`cli.py`)

三种运行模式（CLI / Feishu Webhook / Feishu WebSocket）统一变更：

```python
# 变更前
engine = AgentEngine(
    ...,
    system_prompt=load_system_prompt(work_dir),  # 字符串
    ...,
)

# 变更后
composer = PromptComposer(work_dir)
registry.register(ReadSkillTool(composer.skill_loader))  # 注册 read_skill 工具
engine = AgentEngine(
    ...,
    composer=composer,  # 组装器实例
    ...,
)
```

### 8. 向后兼容

旧的 `load_system_prompt()` 函数保留在 `prompt.py` 中，改为加载 `CLAW.md`。`DEFAULT_SYSTEM_PROMPT` 常量保持不变，供外部调用者继续使用。

## 数据流全景

```
用户启动: claw --dir /path/to/project --prompt "提交代码"
  │
  ▼
cli.py: work_dir = Path("/path/to/project")
cli.py: composer = PromptComposer(work_dir)
cli.py: registry.register(ReadSkillTool(composer.skill_loader))
cli.py: engine = AgentEngine(provider, registry, composer, work_dir)
  │
  ▼
engine.run(user_prompt)
  │
  ▼
composer.build()
  ├─ _CORE_IDENTITY                              (硬编码，始终存在)
  ├─ work_dir / "CLAW.md"  → 读取文件内容         (可选)
  └─ skill_loader.load_metadata()
       ├─ work_dir / ".claw" / "skills" / */SKILL.md  → 仅 name + description
       └─ 项目根 / ".claw" / "skills" / */SKILL.md    → 仅 name + description
  │
  ▼
Message(role=SYSTEM, content="内核 + CLAW.md + 技能元数据列表")
  │
  ▼
发送给 LLM Provider → 模型推理
  │
  ├─ 模型判定需要 git-workflow 技能
  │   └─ 调用 read_skill(name="git-workflow")
  │       └─ skill_loader.load_skill_body("git-workflow")
  │           └─ 返回完整 SKILL.md 正文
  │
  └─ 模型按 SOP 执行任务
```

## 验证方式

### 1. 单元测试（MockProvider）

```bash
uv run python -m pytest tests/test_engine.py -v -k "skill or composer or engine_uses or read_skill"
```

新增 13 个测试用例：

| 测试 | 验证内容 |
|------|---------|
| `test_parse_skill_md_with_frontmatter` | YAML frontmatter 正确解析 name/description/body |
| `test_parse_skill_md_no_frontmatter` | 无 frontmatter 时使用默认值 |
| `test_skill_loader_empty_dir` | 无 `.claw/skills/` 目录时 `load_metadata()` 返回空 |
| `test_skill_loader_metadata` | `load_metadata()` 仅含 name + description，不含 body 正文 |
| `test_skill_loader_load_body` | `load_skill_body()` 按需返回完整正文 |
| `test_skill_loader_load_body_missing` | 请求不存在的技能返回 None |
| `test_read_skill_tool` | `read_skill` 工具正确按需加载正文 |
| `test_read_skill_tool_missing` | 请求不存在的技能返回错误提示 |
| `test_read_skill_tool_definition` | 工具定义包含正确的 name 和 input_schema |
| `test_prompt_composer_builds_core` | 无 CLAW.md 无 skills 时仅返回内核 |
| `test_prompt_composer_includes_agents_md` | CLAW.md 存在时被包含 |
| `test_prompt_composer_includes_skills` | skills 存在时仅注入元数据（不含 body），提示使用 read_skill |
| `test_engine_uses_composer_system_prompt` | 引擎实际使用 Composer 生成的 System Prompt |

### 2. CLI Smoke Test（MockProvider）

```bash
# 准备测试工作区
mkdir -p /tmp/test-workspace/.claw/skills/git-workflow

# 创建项目规范
cat > /tmp/test-workspace/CLAW.md << 'EOF'
# 测试项目规范
- 所有 API 返回 JSON 格式
- 错误信息必须使用中文
EOF

# 创建技能文件
cat > /tmp/test-workspace/.claw/skills/git-workflow/SKILL.md << 'EOF'
---
name: git-workflow
description: 当用户要求提交代码时使用此技能
---

# Git 提交流程
1. 先 git status 确认改动
2. commit message 使用 Emoji 开头
EOF

# 运行（MockProvider 不需要 API Key）
uv run claw --dir /tmp/test-workspace --provider mock --prompt "列出文件"
```

观察点：引擎正常启动，无报错。System Prompt 中包含技能元数据列表（name + description），但不包含技能正文。

### 3. 真实模型测试

```bash
# 使用智谱 GLM 模型（需要 ZHIPU_API_KEY 环境变量）
uv run claw --dir /tmp/test-workspace \
    --provider openai-compatible \
    --model glm-4.5-air \
    --prompt "帮我创建一个 ping.go 提供 HTTP ping 接口，然后用 git 提交"
```

关键观察点：
- Agent 生成的代码应符合 CLAW.md 规范（返回 JSON 格式、中文错误信息）
- Agent 在提交代码前应主动调用 `read_skill(name="git-workflow")` 获取 Git SOP
- git commit message 应遵循 git-workflow 技能规范（Emoji 前缀如 `🚀 feat:`）
- 终端输出显示完整的 ReAct 循环过程（Thinking → Action → Tool Call → Tool Result）
