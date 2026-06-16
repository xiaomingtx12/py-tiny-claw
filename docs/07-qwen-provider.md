# 千问 Provider 与 .env 配置

本文说明如何在项目中加入通义千问（Qwen）模型 Provider，并通过 `.env` 文件配置 API Key。

## 目标

千问提供 OpenAI 兼容接口，因此本项目不需要重新实现一套协议翻译逻辑，而是复用 `OpenAICompatibleProvider`，新增一个面向千问的配置入口。

本阶段目标：

- 新增 `--provider qwen`。
- 新增 `QWEN_API_KEY`、`QWEN_BASE_URL`、`QWEN_MODEL` 配置。
- 项目启动时自动读取根目录 `.env`。
- 提供 `.env.example`，真实 `.env` 继续被 `.gitignore` 忽略。

## 环境变量

复制示例文件：

```bash
cp .env.example .env
```

然后填写：

```dotenv
QWEN_API_KEY=你的千问 API Key
QWEN_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
QWEN_MODEL=qwen-plus
```

## 启动方式

默认 mock 仍然无需 API Key：

```bash
python main.py
```

使用千问：

```bash
python main.py --provider qwen --prompt "列出文件"
```

指定模型：

```bash
python main.py --provider qwen --model qwen-max --prompt "读取 README.md"
```

## 实现设计

```text
CLI --provider qwen
  -> qwen_config()
  -> OpenAICompatibleProvider(config)
  -> OpenAI 兼容协议请求千问 API
```

这样可以避免在 Provider 层复制一套 OpenAI 兼容消息翻译逻辑。

## .env 加载策略

项目新增轻量级 `.env` 加载器，不额外引入 `python-dotenv` 依赖。

加载规则：

- 只读取项目根目录 `.env`。
- 忽略空行和 `#` 注释。
- 支持 `KEY=value`。
- 不覆盖系统中已经存在的环境变量。

## 验证方式

```bash
python main.py
python main.py --provider mock --prompt "读取 README.md"
PYTHONPATH=src python -m pytest
```

千问真实调用需要有效 API Key，因此自动测试只验证配置和 Provider 创建路径，不发起远程请求。
