#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# HeteroFuse - 全域异构熔断式多模型博弈迭代架构
# Copyright (c) 2025 HeteroFuse 项目作者
# 本作品不是开源软件。允许个人和学术使用，禁止商业用途。
# 详见项目根目录 LICENSE.txt

"""
HeteroFuse Web 端骨架（目标 4）
=================================

本模块是 Web 桌面版的 **最小可行骨架**，将来在终端版的基础上扩展图形化
交互。当前阶段只提供主页 + 两个占位 API 端点，确认前后端能通信即可。

与终端版的关系
--------------
- 终端版 `heterofuse_terminal.py` 仍然是完整的 GUI 入口，所有博弈逻辑、
  安全护栏、Skill 系统保持不变。
- 本 Web 端通过 `heterofuse_core` 模块与终端版共享同一个博弈引擎。
  `heterofuse_core` 已封装了所有核心函数（API 调用、批评/改进、熔断、
  缓存、报告生成、等），通过 `ask()` 入口可一行发起一次完整博弈。
- 当前骨架里的 `/chat` 与 `/dashboard` 暂只返回占位数据，留有清晰标注
  的接入位置，方便后续把 `heterofuse_core.ask()` 接上即可上线。

启动
----
    cd web
    pip install flask
    python app.py
    # 浏览器访问 http://127.0.0.1:5000/

作者：HeteroFuse 首席工程师
版本：4.1.0
License: MIT
"""

from __future__ import annotations

import os
import sys
import time
import logging
from typing import Any, Dict

from flask import Flask, jsonify, render_template, request

# ──────────────────────────────────────────────────────────────────────
# 把项目根目录加入 sys.path，这样才能 import heterofuse_core。
# 项目根目录 = 当前 web/ 目录的上一级。
# ──────────────────────────────────────────────────────────────────────
_PROJECT_ROOT: str = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

# 尝试导入共享的博弈核心模块。
# 如果导入失败（例如刚 clone 还没装依赖），Web 端仍能启动并返回占位。
_HETEROFUSE_CORE_OK: bool = False
try:
    import heterofuse_core as hf_core  # type: ignore

    _HETEROFUSE_CORE_OK = True
    logging.info("heterofuse_core 已加载，版本=%s", hf_core.core_info().get("version"))
except Exception as exc:  # noqa: BLE001
    hf_core = None  # type: ignore[assignment]
    logging.warning("heterofuse_core 加载失败（%s），Web 端将以占位模式运行。", exc)


# ──────────────────────────────────────────────────────────────────────
# Flask 应用工厂
# ──────────────────────────────────────────────────────────────────────
app = Flask(__name__, template_folder="templates", static_folder="static")
app.config["JSON_AS_ASCII"] = False  # 允许 JSON 直接返回中文

# 简单的请求计时（用于 /dashboard 显示服务在线时长）
_START_TIME: float = time.time()


# ══════════════════════════════════════════════════════════════════════
#  主页：渲染 index.html
# ══════════════════════════════════════════════════════════════════════
@app.route("/")
def index() -> Any:
    """主页：渲染前端入口页面。

    页面包含一个简单的输入框 + 提交按钮，POST 到 `/chat`。
    后续可以把这里改成一个完整的 SPA 或 React/Vue 前端。
    """
    return render_template(
        "index.html",
        core_available=_HETEROFUSE_CORE_OK,
        version=hf_core.core_info().get("version") if _HETEROFUSE_CORE_OK else "N/A",
    )


# ══════════════════════════════════════════════════════════════════════
#  /chat  API —— 用户提问 → 触发一次完整博弈迭代
# ══════════════════════════════════════════════════════════════════════
@app.route("/chat", methods=["POST"])
def chat() -> Any:
    """聊天接口：接收用户的问题，返回博弈引擎的最终答案。

    请求体（JSON）::

        {
            "prompt": "用户的问题",
            "skills": ["可选: 显式指定的 skill 函数列表"]
        }

    返回体（JSON）::

        {
            "status": "ok" | "placeholder" | "error",
            "answer": "最终答案（成功时）",
            "events": [ ... 各阶段事件日志 ... ],
            "elapsed": 耗时秒数,
            "models_used": ["Doubao", "Kimi", "DeepSeek"]
        }

    ────────────────────────────────────────────
    当前后端实现状态：**已接入 heterofuse_core.ask()**
    ────────────────────────────────────────────
    v4.2.0 起 /chat 调用 heterofuse_core.ask() 发起完整博弈迭代。
    ask() 内部已过四层安全护栏 + Prompt 注入检测，本端点不重复校验。
    进度事件通过 on_progress 回调收集进 events 一并返回。
    注意：ask() 同步阻塞（多模型并行但主线程等待），长问题耗时 10~60 秒；
    生产环境建议改为 Celery/RQ 后台 worker + SSE 流式推送进度。
    """
    data: Dict[str, Any] = request.get_json(silent=True) or {}
    prompt: str = (data.get("prompt") or "").strip()

    if not prompt:
        return jsonify({
            "status": "error",
            "message": "prompt 不能为空",
        }), 400

    # ─── 真实博弈调用（v4.2.0：接入 heterofuse_core.ask）──────────
    # ask() 内部已过四层安全护栏 + Prompt 注入检测，本端点不重复校验。
    if not _HETEROFUSE_CORE_OK:
        return jsonify({
            "status": "error",
            "message": "博弈引擎未加载，无法处理请求",
        }), 503

    events: list = []
    _chat_start = time.time()
    try:
        result = hf_core.ask(
            prompt,
            on_progress=lambda ev, payload: events.append(
                {"event": ev, "data": payload}
            ),
        )
    except Exception as exc:  # noqa: BLE001
        logging.exception("/chat 调用 ask() 异常: %s", exc)
        return jsonify({
            "status": "error",
            "message": "博弈引擎执行异常: " + str(exc),
            "elapsed": round(time.time() - _chat_start, 2),
        }), 500

    _elapsed = round(time.time() - _chat_start, 2)
    # 汇总各模型最新一次调用耗时（兼容 0.00(cached) 标注）
    try:
        _model_times = hf_core._latest_model_times()
    except Exception:  # noqa: BLE001
        _model_times = {}

    return jsonify({
        "status": result.get("status", "ok"),
        "msg": result.get("msg", ""),
        "answer": result.get("final_answer", ""),
        "model_scores": result.get("model_scores", {}),
        "model_times": _model_times,
        "cached": bool(result.get("cached", False)),
        "events": events,
        "elapsed": _elapsed,
        "core_available": _HETEROFUSE_CORE_OK,
        "models_detected": hf_core.core_info().get("models", []),
    })


# ══════════════════════════════════════════════════════════════════════
#  /dashboard API —— 模型状态 + 功能开关仪表盘
# ══════════════════════════════════════════════════════════════════════
@app.route("/dashboard", methods=["GET"])
def dashboard() -> Any:
    """仪表盘接口：返回当前所有模型配置与功能开关状态。

    返回体（JSON）::

        {
            "status": "ok" | "placeholder",
            "engine": {"version": "4.1.0", "available": true/false},
            "models": [
                {"name": "Doubao", "configured": true, "weight": 0.4},
                ...
            ],
            "feature_flags": {"S1_PARALLEL": false, ...},
            "uptime_seconds": 123.4
        }

    ────────────────────────────────────────────
    当前后端实现状态：**占位**
    ────────────────────────────────────────────
    当 `heterofuse_core` 可用时，本接口自动返回真实的 core_info() 数据；
    不可用时返回占位模型列表。
    """
    if _HETEROFUSE_CORE_OK:
        try:
            info: Dict[str, Any] = hf_core.core_info()
            # 把 Boolean flags 与模型名分开返回，方便前端图表化
            return jsonify({
                "status": "ok",
                "engine": {
                    "version": info.get("version", "?"),
                    "available": True,
                },
                "models": [
                    {"name": m, "configured": True}
                    for m in info.get("models", [])
                ],
                "feature_flags": info.get("feature_flags", {}),
                "uptime_seconds": round(time.time() - _START_TIME, 2),
            })
        except Exception as exc:  # noqa: BLE001
            logging.exception("dashboard 读取 core_info 失败: %s", exc)

    # 占位数据
    return jsonify({
        "status": "placeholder",
        "engine": {"available": False, "version": "N/A"},
        "models": [
            {"name": "Doubao", "configured": False},
            {"name": "Kimi", "configured": False},
            {"name": "DeepSeek", "configured": False},
        ],
        "feature_flags": {},
        "uptime_seconds": round(time.time() - _START_TIME, 2),
        "message": "heterofuse_core 未加载，仅返回占位数据。",
    })


# ══════════════════════════════════════════════════════════════════════
#  /api/status 简易健康检查（供 nginx / k8s 探针用）
# ══════════════════════════════════════════════════════════════════════
@app.route("/api/status", methods=["GET"])
def api_status() -> Any:
    """健康检查端点：返回 200 + 时间戳，表示 Web 进程存活。"""
    return jsonify({"status": "alive", "time": time.time()})


# ══════════════════════════════════════════════════════════════════════
#  入口
# ══════════════════════════════════════════════════════════════════════
if __name__ == "__main__":
    # 端口可通过环境变量 HETEROFUSE_WEB_PORT 覆盖，默认 5000
    port: int = int(os.environ.get("HETEROFUSE_WEB_PORT", "5000"))
    # 开发模式开启 debug + 热重载；生产请用 gunicorn / uwsgi
    debug: bool = bool(os.environ.get("HETEROFUSE_WEB_DEBUG", "1") in ("1", "true"))
    print(f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
    print(f"  HeteroFuse Web 骨架启动")
    print(f"  引擎可用: {_HETEROFUSE_CORE_OK}")
    print(f"  访问地址: http://127.0.0.1:{port}/")
    print(f"  debug   : {debug}")
    print(f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
    app.run(host="0.0.0.0", port=port, debug=debug)
else:
    # 被作为 WSGI 模块导入时（如 gunicorn），打印一行启动日志
    logging.getLogger(__name__).info(
        "HeteroFuse Web 模块已加载（engine=%s）",
        _HETEROFUSE_CORE_OK,
    )
