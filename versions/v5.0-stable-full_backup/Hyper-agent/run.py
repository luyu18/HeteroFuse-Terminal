# -*- coding: utf-8 -*-
# HeteroFuse - 全域异构熔断式多模型博弈迭代架构
# Copyright (c) 2025 HeteroFuse 项目作者
# 本作品不是开源软件。允许个人和学术使用，禁止商业用途。
# 详见项目根目录 LICENSE.txt

"""Hyper-Agent 便捷入口 — 直接 python run.py 即可启动（无需 -m）"""
import sys
from pathlib import Path

# 确保项目根目录在 sys.path 中
_project_root = Path(__file__).resolve().parent
if str(_project_root) not in sys.path:
    sys.path.insert(0, str(_project_root))

# 强制 UTF-8 输出，解决 Windows CMD 编码问题
import io
if sys.stdout.encoding != "utf-8":
    try:
        sys.stdout = io.TextIOWrapper(
            sys.stdout.buffer, encoding="utf-8", errors="replace"
        )
    except Exception:
        pass

# 解析参数并启动
mode = sys.argv[1] if len(sys.argv) > 1 else "demo"

if mode == "test":
    from hyper_agent.main import run_tests
    ok = run_tests()
    sys.exit(0 if ok else 1)
elif mode == "info":
    print("\nHyper-Agent v0.1.0 -- 多智能体 AI 框架")
    print("\n架构总览:")
    print("  内核: EventBus -> PermissionGuard -> MemoryManager")
    print("            -> Scheduler -> Dispatcher -> PluginRegistry")
    print("  预留: CrossValidator / DatasetAccumulator / LoRAFinetuneHook")
    print("  SDK:  PluginBase -> Adapters / Drivers / Tools / Workflows")
    print("\n启动方式:")
    print("  python run.py              -> 可视化演示")
    print("  python run.py test         -> 运行测试")
    print("  python run.py info         -> 架构信息")
    print("  python -m hyper_agent.main -> 模块模式（同样可用）")
    print()
else:
    import asyncio
    from hyper_agent.main import run_demo
    print("\n启动 Hyper-Agent 可视化演示...\n")
    asyncio.run(run_demo())
