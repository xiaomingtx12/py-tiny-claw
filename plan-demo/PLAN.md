# 极简 Python HTTP 服务

## 项目目标
使用 Python 标准库 http.server 实现一个极简的 HTTP 服务，提供两个端点：
- `GET /ping` - 返回 `pong`
- `GET /time` - 返回当前时间（ISO 8601 格式）

## 技术选型
- **HTTP 服务**: Python 标准库 `http.server` + `socketserver`
- **语言**: Python 3.7+
- **依赖**: 无外部依赖，仅使用标准库

## 架构设计
```
.
├── server.py      # HTTP 服务器实现
├── README.md      # 项目说明文档
├── requirements.txt # 依赖声明（标准库，留空）
└── PLAN.md        # 本文件
```

## 实现思路
1. 继承 `http.server.SimpleHTTPRequestHandler` 或 `http.server.BaseHTTPRequestHandler`
2. 重写 `do_GET` 方法，根据路径分发请求：
   - `/ping` → 返回 `pong`
   - `/time` → 返回 `datetime.now().isoformat()`
   - 其他路径 → 返回 404
3. 使用 `socketserver.ThreadingTCPServer` 支持并发
4. 默认监听端口 8000

## 运行方式
```bash
python server.py
```

## 测试验证
```bash
curl http://localhost:8000/ping   # 期望: pong
curl http://localhost:8000/time   # 期望: 当前时间
```