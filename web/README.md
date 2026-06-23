# HeteroFuse Web 端

> 🚧 **当前为骨架（占位）** | 引擎版本：v4.1.0

与终端版共享同一个博弈引擎 `heterofuse_core`，提供图形化的提问界面与
模型状态仪表盘。

## 启动

```bash
# 1. 安装依赖（首次）
pip install -r web/requirements.txt

# 2. 启动
python web/app.py

# 3. 访问
# 浏览器打开 http://127.0.0.1:5000/
```

## 目录结构

```
web/
├── app.py                 # Flask 入口：主页 + /chat + /dashboard
├── requirements.txt       # Web 端依赖
├── templates/
│   └── index.html         # 主页（输入框 + 仪表盘）
└── static/                # （预留）CSS / JS / 图片
```

## API 文档

| 方法 | 路径            | 说明                            | 状态 |
|------|-----------------|---------------------------------|------|
| GET  | `/`             | 渲染主页 index.html             | ✅ |
| POST | `/chat`         | 接收问题 → 多模型博弈 → 返回答案 | 🚧 占位 |
| GET  | `/dashboard`    | 模型配置 + 功能开关实时状态      | ✅ 自动读取 core_info |
| GET  | `/api/status`   | 健康检查（探针用）                | ✅ |

## 启用完整博弈

当前 `/chat` 返回占位响应。要接入真实博弈，编辑 `app.py` 中 `/chat` 路由，
把这一段注释代码取消注释：

```python
events = []
result = hf_core.ask(prompt,
                     on_progress=lambda ev, payload: events.append(
                         {"event": ev, "data": payload}
                     ))
return jsonify({
    "status": result.get("status", "ok"),
    "answer": result.get("final_answer", ""),
    "events": events,
})
```

注意：`ask()` 是同步阻塞调用（耗时 10-60s）。生产环境推荐：
- 前端用 SSE（Server-Sent Events）流式接收 `on_progress` 事件
- 或用 Celery / RQ 把 `ask()` 丢到后台 worker，前端轮询

## 与终端版的关系

- **终端版** (`heterofuse_terminal.py`)：完整的交互式命令行，所有博弈逻辑、
  安全护栏、Skill 系统保持不变。
- **Web 端** (本目录)：图形化入口，调用同一个 `heterofuse_core` 引擎。
- 两者共享 `heterofuse_core.py`，不重复实现博弈逻辑。
