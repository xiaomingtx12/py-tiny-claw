# 千问 Provider 与 .env 配置

## 问题

千问提供 OpenAI 兼容接口，但用户配置时容易出现：

- 每个 Provider 各自一套环境变量名，难记
- API Key 写在 shell 历史里、散落在多处
- 真实 `.env` 不应提交到仓库，但需要给出 `.env.example` 引导

## 解决方案

复用 `OpenAICompatibleProvider`，新增面向千问的配置入口；同时增加轻量级 `.env` 加载器，不引入 `python-dotenv` 依赖。

```text
CLI --provider qwen
  -> qwen_config()
  -> OpenAICompatibleProvider(config)
  -> OpenAI 兼容协议请求千问 API
```

这样可以避免在 Provider 层复制一套 OpenAI 兼容消息翻译逻辑。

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

## .env 加载策略

轻量级 `.env` 加载器规则：

- 只读取项目根目录 `.env`
- 忽略空行和 `#` 注释
- 支持 `KEY=value`
- 不覆盖系统中已经存在的环境变量

`.env` 本身继续被 `.gitignore` 忽略，提供 `.env.example` 作为示例。

## 验证方式

```bash
python main.py
python main.py --provider mock --prompt "读取 README.md"
PYTHONPATH=src python -m pytest
```

千问真实调用需要有效 API Key，因此自动测试只验证配置和 Provider 创建路径，不发起远程请求。
