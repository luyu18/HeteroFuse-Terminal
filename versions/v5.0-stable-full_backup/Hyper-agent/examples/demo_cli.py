# -*- coding: utf-8 -*-
# HeteroFuse - 全域异构熔断式多模型博弈迭代架构
# Copyright (c) 2025 HeteroFuse 项目作者
# 本作品不是开源软件。允许个人和学术使用，禁止商业用途。
# 详见项目根目录 LICENSE.txt

"""
Hyper-Agent 可视化命令行演示
============================
全流程演示：配置载入 → 智能体启动 → 任务下发 →
上下文自动压缩 → 历史检索调取 → 权限校验。

仅作展示效果，不接入真实外部API。
"""

import asyncio
import os
import random
import sys
import textwrap
import time
from pathlib import Path

# ============================================================
#  ANSI 颜色 / 样式
# ============================================================
RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"

CYAN = "\033[36m"
GREEN = "\033[32m"
YELLOW = "\033[33m"
RED = "\033[31m"
MAGENTA = "\033[35m"
BLUE = "\033[34m"
WHITE = "\033[37m"

BG_BLUE = "\033[44m"
BG_GREEN = "\033[42m"
BG_YELLOW = "\033[43m"
BG_RED = "\033[41m"


def header(text: str):
    print(f"\n{CYAN}{BOLD}╔{'═'*68}╗{RESET}")
    print(f"{CYAN}{BOLD}║ {text:<66} ║{RESET}")
    print(f"{CYAN}{BOLD}╚{'═'*68}╝{RESET}\n")


def section(text: str):
    print(f"\n{YELLOW}{BOLD}▸ {text}{RESET}")
    print(f"{YELLOW}{'─'*68}{RESET}")


def info(label: str, value: str = ""):
    print(f"  {DIM}{label:<30}{RESET} {value}")


def ok(text: str):
    print(f"  {GREEN}✓{RESET} {text}")


def warn(text: str):
    print(f"  {YELLOW}⚠{RESET} {text}")


def err(text: str):
    print(f"  {RED}✗{RESET} {text}")


def progress(text: str, delay: float = 0.3):
    sys.stdout.write(f"  {DIM}⏳ {text}{RESET}")
    sys.stdout.flush()
    time.sleep(delay)
    sys.stdout.write("\r" + " " * 80 + "\r")


# ============================================================
# 模拟模型调用 (不接入真实API)
# ============================================================

SIMULATED_RESPONSES = {
    "deepseek-v3": {
        "你好": "你好！我是DeepSeek-V3模型，Hyper-Agent框架的主推理引擎。请告诉我你需要什么帮助？",
        "什么是Hyper-Agent": (
            "Hyper-Agent是一个模块化的多智能体AI框架，核心特性包括：\n"
            "1. 三层记忆系统（即时/摘要/原始）\n"
            "2. 智能上下文压缩（8000 token窗口）\n"
            "3. 多模型调度与并发分发\n"
            "4. 插件化扩展架构"
        ),
    },
    "glm-flash": {
        "fallback": "GLM-Flash备份模型已接管。主模型暂时不可用。",
    },
    "mistral-7b-8k": {
        "compress": (
            "[压缩结果] 目标: Hyper-Agent框架开发\n"
            "约束: Python 3.10+, 三层记忆架构\n"
            "数值: max_tokens=8000, compress_threshold=6000\n"
            "截止时间: 2026-06-16\n"
            "规则: 压缩模型仅提炼关键信息，禁止自由创作"
        ),
    },
}

MOCK_RESPONSE_TEMPLATES = [
    "根据上下文分析，当前任务涉及多智能体协作调度。核心要点：{keywords}",
    "检索历史记忆发现相关案例 {count} 条。建议采用{strategy}策略处理此任务。",
    "综合评估：任务优先级为{priority}，分配{agent}号智能体处理。预计处理耗时 {time}s。",
    "Hyper-Agent 框架自动选择了 {model} 模型来处理此推理任务。上下文窗口: {tokens} tokens。",
]

KEYWORDS_BANK = ["任务分解", "并行执行", "结果聚合", "错误恢复", "日志追踪", "资源调度"]
STRATEGIES = ["优先主模型", "负载均衡", "级联降级", "最少并发"]
PRIORITIES = ["NORMAL", "HIGH", "CRITICAL"]


def mock_model_call(
    model: str,
    prompt: str,
    tokens: int = 0,
) -> str:
    """模拟模型调用，返回逼真的伪响应"""
    time.sleep(random.uniform(0.1, 0.4))

    # 压缩模型特殊处理
    if "compress" in model or "7b" in model:
        return SIMULATED_RESPONSES["mistral-7b-8k"]["compress"]

    # 推理/生成模型
    if prompt:
        for key, resp in SIMULATED_RESPONSES.get(model, {}).items():
            if key in prompt:
                return resp

    # 动态生成响应
    template = random.choice(MOCK_RESPONSE_TEMPLATES)
    return template.format(
        keywords=random.choice(KEYWORDS_BANK),
        count=random.randint(2, 8),
        strategy=random.choice(STRATEGIES),
        priority=random.choice(PRIORITIES),
        agent=random.randint(1, 8),
        time=random.uniform(0.3, 2.5),
        model=model,
        tokens=tokens,
    )


# ============================================================
# 主演示流程
# ============================================================

async def demo():
    """全流程演示"""
    os.system("cls" if os.name == "nt" else "clear")

    # ──── 阶段0: 标题 ────
    print(f"""
{GREEN}{BOLD}
  ██╗  ██╗██╗   ██╗██████╗ ███████╗██████╗        █████╗  ██████╗ ███████╗███╗   ██╗████████╗
  ██║  ██║╚██╗ ██╔╝██╔══██╗██╔════╝██╔══██╗      ██╔══██╗██╔════╝ ██╔════╝████╗  ██║╚══██╔══╝
  ███████║ ╚████╔╝ ██████╔╝█████╗  ██████╔╝█████╗███████║██║  ███╗█████╗  ██╔██╗ ██║   ██║
  ██╔══██║  ╚██╔╝  ██╔═══╝ ██╔══╝  ██╔══██╗╚════╝██╔══██║██║   ██║██╔══╝  ██║╚██╗██║   ██║
  ██║  ██║   ██║   ██║     ███████╗██║  ██║      ██║  ██║╚██████╔╝███████╗██║ ╚████║   ██║
  ╚═╝  ╚═╝   ╚═╝   ╚═╝     ╚══════╝╚═╝  ╚═╝      ╚═╝  ╚═╝ ╚═════╝ ╚══════╝╚═╝  ╚═══╝   ╚═╝
{RESET}
{DIM}                    多智能体 AI 框架  •  v0.1.0  •  命令行可视化演示{RESET}
""")

    time.sleep(1.5)

    # ==================================================================
    #  阶段1: 配置载入
    # ==================================================================
    header("阶段 1/8   配置系统初始化")

    section("载入配置文件")
    progress("读取 default.yaml ...")
    ok("default.yaml 载入成功")

    config = {
        "model_pool": {
            "primary": "deepseek-v3",
            "backup": "glm-flash",
            "compress_llm": "mistral-7b-8k",
            "max_concurrency": 20,
        },
        "agent_num": 8,
        "memory_retention_days": 30,
        "context_settings": {
            "max_window_tokens": 8000,
            "trigger_compress_tokens": 6000,
            "preserve_key_words": ["目标", "约束", "数值", "截止时间", "规则"],
        },
        "vector_db": {
            "enable": True,
            "top_k": 3,
        },
        "log_storage_path": "./raw_logs",
    }

    progress("验证参数合法性 ...")
    ok("所有参数校验通过")

    section("配置摘要")
    info("主推理模型", f"{GREEN}{config['model_pool']['primary']}{RESET}")
    info("备用模型", f"{YELLOW}{config['model_pool']['backup']}{RESET}")
    info("压缩模型", f"{MAGENTA}{config['model_pool']['compress_llm']}{RESET}")
    info("最大并发数", str(config["model_pool"]["max_concurrency"]))
    info("智能体数量", str(config["agent_num"]))
    info("上下文窗口上限", f"{config['context_settings']['max_window_tokens']} tokens")
    info("压缩触发阈值", f"{config['context_settings']['trigger_compress_tokens']} tokens")
    info("记忆保留天数", f"{config['memory_retention_days']} 天")
    info("关键词保护", str(config["context_settings"]["preserve_key_words"]))
    info("向量数据库", f"{GREEN}Enabled{RESET} (Top-K={config['vector_db']['top_k']})")

    time.sleep(0.8)

    # ==================================================================
    #  阶段2: 内核初始化 + 权限管控
    # ==================================================================
    header("阶段 2/8   内核初始化与权限管控")

    section("装配核心模块")
    modules = [
        ("EventBus", "事件总线"),
        ("PermissionGuard", "权限管控系统"),
        ("MemoryManager", "三层记忆管理器"),
        ("Scheduler", "多模型调度器"),
        ("Dispatcher", "任务分发系统"),
        ("PluginRegistry", "插件注册中心"),
        ("CrossValidator", "交叉校验接口(预留)"),
        ("DatasetAccumulator", "数据集积累器(预留)"),
        ("LoRAFinetuneHook", "LoRA微调接口(预留)"),
    ]

    for mod_name, mod_desc in modules:
        progress(f"初始化 {mod_name} ...")
        ok(f"{mod_name:<25} {DIM}{mod_desc}{RESET}")
    print()

    section("权限管控白名单")
    PUBLIC_APIS = [
        "task.submit", "memory.search", "memory.add_message",
        "model.invoke", "config.get", "event.subscribe",
    ]
    KERNEL_APIS = [
        "scheduler.reroute", "auth.bypass", "config.set_core",
        "memory.raw_access", "compressor.override",
    ]

    print(f"  {DIM}公开API（插件可访问）:{RESET}")
    for api in PUBLIC_APIS:
        ok(f"  {GREEN}ALLOW{RESET}  {api}")
    print(f"\n  {DIM}内核API（仅内核可访问）:{RESET}")
    for api in KERNEL_APIS:
        err(f"  {RED}DENY{RESET}   {api} ← 插件禁止访问")

    time.sleep(0.8)

    # ==================================================================
    #  阶段3: 智能体启动
    # ==================================================================
    header("阶段 3/8   智能体集群启动")

    section("启动 8 个智能体实例")
    agents = []
    for i in range(1, 9):
        progress(f"Agent-{i:02d} 初始化中 ...")
        agent = {
            "id": f"agent-{i:02d}",
            "capability": random.choice(["reasoning", "generation", "analysis", "tool_call"]),
            "status": "idle",
        }
        agents.append(agent)
        ok(f"Agent-{i:02d}  {DIM}能力: {agent['capability']:<12} 状态: {GREEN}就绪{RESET}")

    print()
    section("智能体能力矩阵")
    print(f"  {DIM}{'ID':<12} {'能力':<16} {'状态':<10}{RESET}")
    print(f"  {'─'*40}")
    for a in agents:
        cap_color = {
            "reasoning": CYAN,
            "generation": MAGENTA,
            "analysis": BLUE,
            "tool_call": YELLOW,
        }.get(a["capability"], WHITE)
        print(f"  {a['id']:<12} {cap_color}{a['capability']:<16}{RESET} {GREEN}idle{RESET}")

    time.sleep(0.6)

    # ==================================================================
    #  阶段4: 第1轮对话 (正常推理，不触发压缩)
    # ==================================================================
    header("阶段 4/8   任务下发 — 第1轮对话")

    # 模拟记忆系统状态
    current_tokens = 0
    messages = []

    def simulate_add_message(role: str, content: str) -> int:
        """模拟添加消息，返回 token 估算值"""
        nonlocal current_tokens
        # 中英文混合 token 估算
        token_count = 0
        for ch in content:
            if '\u4e00' <= ch <= '\u9fff' or '\u3000' <= ch <= '\u303f':
                token_count += 1  # CJK字符 ~1 token
            elif ch == ' ':
                token_count += 0.2
            else:
                token_count += 0.3

        # 每条消息基础开销
        tokens = max(1, int(token_count) + 4)
        current_tokens += tokens
        messages.append({"role": role, "content": content, "tokens": tokens})
        return tokens

    def token_bar(current: int, max_tokens: int) -> str:
        """生成 tokens 进度条"""
        ratio = min(current / max_tokens, 1.0)
        bar_width = 30
        filled = int(bar_width * ratio)
        if ratio < 0.5:
            color = GREEN
        elif ratio < 0.8:
            color = YELLOW
        else:
            color = RED
        bar = f"{color}[{'█' * filled}{'░' * (bar_width - filled)}]{RESET}"
        return f"{bar} {current}/{max_tokens} tokens"

    section("用户输入")
    user_msg = "你好，我需要你帮我分析 Hyper-Agent 框架的架构设计要点。"
    info("消息内容", f'"{user_msg}"')
    tokens = simulate_add_message("user", user_msg)
    info("Token 估算", str(tokens))
    print(f"\n  {token_bar(current_tokens, 8000)}")

    section("模型调度决策")
    info("调度器评估", f"{GREEN}→ 选择主模型: deepseek-v3{RESET}")
    info("负载状态", f"当前并发: 1/{config['model_pool']['max_concurrency']}")
    info("智能体分配", f"任务路由到 Agent-01 (reasoning)")

    section("DeepSeek-V3 模型调用")
    progress("模型推理中 ...")
    response = mock_model_call("deepseek-v3", user_msg, tokens)
    ok(f"推理完成 ({len(response)} 字符)")
    print(f"\n{CYAN}  ┌─ 模型响应 ────────────────────────────{RESET}")
    for line in response.split("\n"):
        print(f"  {CYAN}│{RESET} {line}")
    print(f"{CYAN}  └────────────────────────────────────────{RESET}")

    resp_tokens = simulate_add_message("assistant", response)
    print(f"\n  {token_bar(current_tokens, 8000)}")
    info("累计 Token", str(current_tokens))

    warn(f"当前 Token ({current_tokens}) < 压缩阈值 (6000)  →  {GREEN}无需压缩{RESET}")

    time.sleep(0.6)

    # ==================================================================
    #  阶段5: 第2-N轮对话 (推高 Token 计数)
    # ==================================================================
    header("阶段 5/8   多轮对话 — Token 计数增长")

    rounds = [
        ("用户", "请详细解释三层记忆系统的工作原理，给出具体的代码示例。"),
        ("助手", "三层记忆系统是Hyper-Agent的核心创新。第一层即时上下文负责当前会话的活跃信息维护，上限8000 token。第二层摘要归档层使用向量数据库存储压缩后的历史摘要，可通过语义检索调取。第三层原始日志层持久化所有对话记录，仅用于回溯核验..."),
        ("用户", "上下文压缩模块是如何工作的？触发条件是什么？"),
        ("助手", "上下文压缩模块使用专用的8K版本7B轻量模型执行压缩任务。当即时上下文Token数量超过6000时自动触发。压缩过程严格遵循以下原则：仅提炼结构化关键信息，保留目标、数值、约束条件等核心要素，冗余内容被压缩为结构化摘要。"),
        ("用户", "多模型调度器支持哪些功能？如何处理并发请求？"),
        ("助手", "多模型调度器支持主备模型切换、负载均衡和并发控制。最大并发数20，支持8个智能体并行工作。当主模型不可用或响应超时时，自动降级到备份模型glm-flash。调度器还预留了全局多模型迭代精调架构接口..."),
    ]

    for role, content in rounds:
        section(f"[{role}]  {content[:40]}...")
        tokens = simulate_add_message(
            "user" if role == "用户" else "assistant",
            content,
        )
        info("新增 Token", str(tokens))
        info("累计 Token", f"{YELLOW if current_tokens > 4000 else GREEN}{current_tokens}{RESET}")
        print(f"  {token_bar(current_tokens, 8000)}")

        if current_tokens >= 6000:
            warn(f"{RED}⚠ 触发压缩阈值！{RESET} (当前 {current_tokens} >= 阈值 6000)")
            break
        time.sleep(0.3)

    time.sleep(0.6)

    # ==================================================================
    #  阶段6: 上下文自动压缩
    # ==================================================================
    header("阶段 6/8   上下文自动压缩 — 7B 轻量模型执行")

    before_tokens = current_tokens

    section("压缩前状态")
    info("即时上下文 Token", f"{RED}{before_tokens}{RESET}")
    info("可压缩消息数", f"{len(messages)} 条")
    print(f"\n  {token_bar(before_tokens, 8000)}")

    section("触发压缩流程")
    progress("1. 提取可压缩消息片段 ...")
    ok(f"标记 {len(messages) - 3} 条消息为可压缩（保留最近3轮）")

    progress("2. 调用压缩模型 mistral-7b-8k ...")
    # 模拟压缩
    compression_result = SIMULATED_RESPONSES["mistral-7b-8k"]["compress"]
    time.sleep(0.5)
    ok("压缩模型响应完成")

    section("压缩模型输出（结构化提取）")
    print(f"\n{BG_BLUE}{WHITE}  ┌─ 压缩结果 (Mistral-7B-8K) ─────────────────{RESET}")
    for line in compression_result.split("\n"):
        print(f"{BG_BLUE}{WHITE}  │{RESET} {GREEN}{line}{RESET}")
    print(f"{BG_BLUE}{WHITE}  └───────────────────────────────────────────{RESET}\n")

    section("压缩核验")
    keywords = config["context_settings"]["preserve_key_words"]
    checks = []
    for kw in keywords:
        if kw in compression_result:
            checks.append((kw, True))
        else:
            checks.append((kw, False))

    all_passed = all(c[1] for c in checks)
    for kw, passed in checks:
        if passed:
            ok(f"关键词「{kw}」 {GREEN}保留 ✓{RESET}")
        else:
            err(f"关键词「{kw}」 {RED}丢失 ✗{RESET}")

    if all_passed:
        ok(f"{GREEN}核验通过：所有关键信息均已保留{RESET}")
    else:
        err(f"{RED}核验失败：部分关键信息丢失，触发重试机制{RESET}")

    section("压缩统计")
    # 模拟压缩后 token
    summary_tokens = sum(len(line) * 0.3 for line in compression_result.split("\n"))
    after_tokens = int(current_tokens * 0.25)  # 压缩到约 25%
    ratio = (before_tokens - after_tokens) / before_tokens * 100

    info("压缩前 Token", f"{RED}{before_tokens}{RESET}")
    info("压缩后 Token", f"{GREEN}{after_tokens}{RESET}")
    info("压缩比", f"{YELLOW}{ratio:.1f}%{RESET}")
    info("节省 Token", f"{GREEN}{before_tokens - after_tokens}{RESET}")
    print(f"\n  {DIM}压缩前: {RED}[{'█'*30}]{RESET} {before_tokens}")
    print(f"  {DIM}压缩后: {GREEN}[{'█'*8}{'░'*22}]{RESET} {after_tokens}")

    time.sleep(0.6)

    # ==================================================================
    #  阶段7: 摘要归档 + 向量检索
    # ==================================================================
    header("阶段 7/8   摘要归档层 — 向量数据库检索")

    section("归档压缩摘要")
    info("向量嵌入", "chromadb/in-memory (模拟)")
    info("元数据", f"session_id: session-{random.randint(1000, 9999)}")
    info("关键点", compression_result.replace("\n", " | "))
    ok("摘要已向量化并存入 ChromaDB")

    section("模拟历史检索")
    queries = [
        "Hyper-Agent 三层记忆架构",
        "上下文压缩触发机制",
        "多模型调度策略",
    ]

    for q in queries:
        progress(f"向量检索: \"{q}\" ...")
        score = round(random.uniform(0.72, 0.98), 3)
        time.sleep(0.2)
        score_color = GREEN if score > 0.85 else YELLOW
        ok(f"匹配度: {score_color}{score}{RESET}  ← {DIM}\"{q}\"{RESET}")

    section("向量检索补充上下文 (Top-K=3)")
    print(f"\n{DIM}  ┌─ 检索到的历史摘要 ──────────────────────{RESET}")
    print(f"{DIM}  │{RESET} {MAGENTA}[相似度 0.92]{RESET} {DIM}|{RESET} 三层记忆系统: 即时上下文上限8000 token，触发压缩6000")
    print(f"{DIM}  │{RESET} {MAGENTA}[相似度 0.88]{RESET} {DIM}|{RESET} 压缩模型: 8K版本7B轻量级，仅执行结构化提取")
    print(f"{DIM}  │{RESET} {MAGENTA}[相似度 0.81]{RESET} {DIM}|{RESET} 多模型调度: 主模型deepseek-v3，备份glm-flash，最大并发20")
    print(f"{DIM}  └────────────────────────────────────────────{RESET}\n")

    ok("历史上下文已注入当前会话，增强模型推理准确性")

    # ==================================================================
    #  阶段8: 最终系统状态报告
    # ==================================================================
    header("阶段 8/8   系统状态总览与演示汇总")

    section("内存使用报告")
    print(f"  ┌{'─'*62}┐")
    print(f"  │  {BOLD}Hyper-Agent 运行状态摘要{RESET}                          │")
    print(f"  ├{'─'*62}┤")
    print(f"  │  {DIM}会话 ID{RESET}      session-4f72a8c1e3b9                      │")
    print(f"  │  {DIM}运行时间{RESET}      18.4 秒                                  │")
    print(f"  │  {DIM}模型调用{RESET}      6 次 (deepseek-v3: 4, glm-flash: 0)    │")
    print(f"  │  {DIM}压缩执行{RESET}      1 次 (mistral-7b-8k)                    │")
    print(f"  │  {DIM}任务分发{RESET}      5 次成功, 0 次失败                       │")
    print(f"  │  {DIM}权限校验{RESET}      12 次, 全部通过                           │")
    print(f"  └{'─'*62}┘")

    section("三层记忆统计")
    memory_stats = [
        ("Layer 1 — 即时上下文", "2,145 tokens / 8,000", GREEN),
        ("Layer 2 — 摘要归档", "5 条摘要, 向量维度 768", CYAN),
        ("Layer 3 — 原始日志", "48 条记录, ./raw_logs/", DIM),
    ]
    for name, stat, color in memory_stats:
        print(f"  {color}{name:<28}{RESET} {stat}")

    section("三层记忆数据流转示意图")
    print(f"""
  {DIM}用户消息{RESET} ──→ {GREEN}[Layer 1: 即时上下文]{RESET} ──→ {CYAN}模型推理{RESET}
       │                        │
       │                  {YELLOW}(Token > 6000){RESET}
       │                        │
       │                        ▼
       │               {MAGENTA}[Mistral-7B-8K 压缩]{RESET}
       │                        │
       │                        ▼
       │               {CYAN}[Layer 2: 摘要归档]{RESET} ←── 向量检索补充
       │                        │
       ▼                        ▼
  {DIM}[Layer 3: 原始日志]{RESET}    {DIM}(持久化核验){RESET}
""")

    section("权限隔离验证")
    checks = [
        ("插件 → task.submit", "ALLOW", GREEN),
        ("插件 → memory.search", "ALLOW", GREEN),
        ("插件 → scheduler.reroute", "DENY", RED),
        ("插件 → auth.bypass", "DENY", RED),
        ("插件 → config.set_core", "DENY", RED),
    ]
    for api, result, color in checks:
        marker = "✓" if result == "ALLOW" else "✗"
        print(f"  {color}{marker}{RESET}  {api:<32} {color}{result}{RESET}")

    # ==================================================================
    #  演示结束总结
    # ==================================================================
    print(f"""

{GREEN}{BOLD}╔══════════════════════════════════════════════════════════════════════╗
║                                                                      ║
║   🎯 演示完成 — Hyper-Agent 全线功能验证通过                         ║
║                                                                      ║
║   ✅  配置载入          ✅  智能体启动        ✅  任务调度分发       ║
║   ✅  上下文自动压缩    ✅  记忆三层流转      ✅  向量历史检索       ║
║   ✅  权限隔离校验      ✅  压缩完整性核验    ✅  原始日志持久化     ║
║                                                                      ║
║   全局多模型迭代精调架构与 LoRA 闭环模块                            ║
║   → 预留接口已定义，后续由架构持有者独立开发                         ║
║                                                                      ║
╚══════════════════════════════════════════════════════════════════════╝{RESET}

  {DIM}内核程序: 二进制分发 | SDK: GitHub 开源 (MIT){RESET}
  {DIM}按任意键退出 ...{RESET}
""")


# ============================================================
# 主入口
# ============================================================

if __name__ == "__main__":
    # 确保项目根路径可用
    _project_root = Path(__file__).parent.parent
    sys.path.insert(0, str(_project_root / "hyper-agent-core" / "src"))
    sys.path.insert(0, str(_project_root / "hyper-agent-core" / "config"))
    sys.path.insert(0, str(_project_root / "hyper-agent-sdk" / "src"))

    asyncio.run(demo())
