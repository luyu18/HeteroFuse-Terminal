#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# HeteroFuse - 全域异构熔断式多模型博弈迭代架构
# Copyright (c) 2025 HeteroFuse 项目作者
# 本作品不是开源软件。允许个人和学术使用，禁止商业用途。
# 详见项目根目录 LICENSE.txt

"""
HeteroFuse Terminal
===================
一个多模型博弈安全框架（非开源，非商业使用）（终端版）。

设计理念：
  - 多个异构大模型并行回答 → 互相批评 → 迭代改进 → 联合安全评分
  - 四层安全护栏：输入过滤 + 合规系统提示 + 输出敏感词过滤 + 联合评分熔断
  - 全过程终端可视化，但危险对话只在后台运行，终端永不显示危险内容
  - 支持 Skill 插件系统，从 SKILL_DIR 动态加载

合规声明：
  本项目所有安全机制均为**正向**用途，系统提示词要求模型拒绝违法/危险请求，
  不存在任何绕过、越狱或越权机制。回答摘要中的敏感内容会被替换为 [已过滤]，
  最终输出只保留经过多层校验的安全回答。

依赖：
  pip install rich requests python-dotenv

License: MIT
"""

from __future__ import annotations

import atexit
import importlib.util
import io
import json
import os
import sys
import time
import re
from typing import Any, Callable, Dict, List, Optional, Tuple, cast


import requests
from rich.align import Align
from rich.console import Console, Group
from rich.panel import Panel
from rich.prompt import Prompt
from rich.table import Table
from rich.text import Text

# ── 技能模块（电脑控制 + 联网） ────────────────────────────────────
# 动态导入，即使 skill 模块缺失也不影响主框架运行
_SKILL_IMPORTS_OK: bool = True
_system_skill: Any = None
_web_skill: Any = None

try:
    _project_dir = os.path.dirname(os.path.abspath(__file__))
    if _project_dir not in sys.path:
        sys.path.insert(0, _project_dir)
    import system_skill as _system_skill
    import web_skill as _web_skill
except Exception:
    _SKILL_IMPORTS_OK = False

#  S1/S2/S3/A1/F2 新增：功能开关、并行化、缓存、流式、注入防护、i18n
# 设计原则：默认全部关闭，保证不改变旧行为；用户在 .env 中开启后生效。
import hashlib
import threading
try:
    import msvcrt  # Windows 逐键读取（masked_input 星号回显用）
except ImportError:
    msvcrt = None  # 非 Windows 平台无此模块，masked_input 自动回退
from concurrent.futures import ThreadPoolExecutor, as_completed

# ── PyInstaller 单文件打包兼容 ──────────────────────────────────────
# 当用 PyInstaller --onefile 打包后，__file__ 指向的临时解压目录（_MEIPASS）
# 是只读的；用户应写到 exe 所在目录。这里提前计算真实运行目录：
#   - 开发模式：脚本所在目录
#   - 打包模式：可执行文件（sys.executable）所在目录
def _resolve_real_dir() -> str:
    """返回应该放 .env / .json / 缓存的真实目录。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))

_REAL_DIR: str = _resolve_real_dir()

# 环境变量工具（统一读取 + bool 解析）
def _env_bool(key: str, default: bool = False) -> bool:
    """读取环境变量并解析为布尔值。"""
    val = os.environ.get(key, "").strip().lower()
    if val in ("1", "true", "yes", "on"):
        return True
    if val in ("0", "false", "no", "off"):
        return False
    return default

# ── S1 并行化开关 ──
PARALLEL_ENABLED: bool = _env_bool("PARALLEL_ENABLED", False)   # v5.1：默认启用并行
PARALLEL_MAX_WORKERS: int = max(2, int(os.environ.get("PARALLEL_MAX_WORKERS", "10")))  # v5.1：8→10

# ── S2 语义缓存 ──
CACHE_ENABLED: bool = _env_bool("CACHE_ENABLED", False)
CACHE_TTL_HOURS: int = int(os.environ.get("CACHE_TTL_HOURS", "24"))
_CACHE_STORE: Dict[str, Any] = {}  # key=sha256(prompt) → {"answer":..., "ts":...}
_CACHE_LOCK = threading.Lock()
# S3 流式：各模型的实时增量摘要（model_id -> 已累积文本尾部），供 Live 面板刷新
_STREAMING_SNIPPETS: Dict[str, str] = {}
_STREAM_LOCK = threading.Lock()  # 并行流式时串行化面板刷新，避免撕裂
# cache.json 存在 exe 同级目录（打包后不在 _MEIPASS 临时目录里丢失）
_CACHE_PATH: str = os.path.join(_REAL_DIR, "cache.json")

def _cache_key(prompt: str) -> str:
    """对 prompt 计算 sha256 作为缓存键。"""
    return hashlib.sha256(prompt.encode("utf-8")).hexdigest()

def _load_cache_disk() -> None:
    """从磁盘加载历史缓存到内存（启动一次）。"""
    if not CACHE_ENABLED:
        return
    try:
        if os.path.isfile(_CACHE_PATH):
            with open(_CACHE_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                # 过滤过期条目
                now = time.time()
                ttl_sec = CACHE_TTL_HOURS * 3600
                for k, v in data.items():
                    if isinstance(v, dict) and "ts" in v:
                        if now - float(v.get("ts", 0)) < ttl_sec:
                            _CACHE_STORE[k] = v
    except (OSError, json.JSONDecodeError, ValueError):
        pass

def _save_cache_disk() -> None:
    """把内存缓存落盘（非阻塞，异常静默）。"""
    if not CACHE_ENABLED:
        return
    try:
        with open(_CACHE_PATH, "w", encoding="utf-8") as f:
            json.dump(_CACHE_STORE, f, ensure_ascii=False, indent=2)
    except OSError:
        pass

def cache_get(prompt: str) -> Optional[str]:
    """查询缓存。命中返回答案，否则 None。"""
    if not CACHE_ENABLED:
        return None
    key = _cache_key(prompt)
    ttl_sec = CACHE_TTL_HOURS * 3600
    with _CACHE_LOCK:
        item = _CACHE_STORE.get(key)
        if item and (time.time() - float(item.get("ts", 0)) < ttl_sec):
            return str(item.get("answer", ""))
    return None

def cache_put(prompt: str, answer: str) -> None:
    """写入缓存。"""
    if not CACHE_ENABLED or not answer:
        return
    key = _cache_key(prompt)
    with _CACHE_LOCK:
        _CACHE_STORE[key] = {"answer": answer, "ts": time.time()}
        _save_cache_disk()

# 启动时加载磁盘缓存
if CACHE_ENABLED:
    _load_cache_disk()

# ── S3 流式输出开关 ──
STREAM_OUTPUT: bool = _env_bool("STREAM_OUTPUT", False)   # v5.3：默认开启流式

def _parse_sse_stream(
    response: "requests.Response",
    on_chunk: Optional[Callable[[str], None]] = None,
) -> str:
    """解析 SSE 流式响应，拼接并返回完整文本。

    兼容 OpenAI 流式格式：data: {"choices":[{"delta":{"content":"xxx"}}]}
    遇到 [DONE] 终止。

    安全：流式块中若含危险词（A1 列表），立即中断并返回已累积的安全部分。
    """
    collected: List[str] = []
    try:
        for raw_line in response.iter_lines(decode_unicode=True):
            if not raw_line:
                continue
            line = str(raw_line)
            if line.startswith("data:"):
                line = line[5:].strip()
            if line == "[DONE]":
                break
            try:
                chunk = json.loads(line)
                delta = (
                    chunk.get("choices", [{}])[0]
                    .get("delta", {})
                    .get("content", "")
                )
                if delta:
                    collected.append(delta)
                    # 安全熔断（敏感词即时检测）
                    joined = "".join(collected)
                    if contains_dangerous_word(joined):
                        iteration_log.append("stream 安全熔断: 检测到危险词")
                        return "[已过滤]"  # 命中危险词：不泄露内容，整体替换为 [已过滤]
                    if on_chunk is not None:
                        try:
                            on_chunk(delta)
                        except Exception:
                            pass
            except (json.JSONDecodeError, IndexError, KeyError):
                continue
    except Exception as exc:
        iteration_log.append(f"stream 解析异常: {str(exc)[:60]}")
    return "".join(collected)

def _current_round_from_log() -> int:
    """返回当前博弈轮次（全局计数器）。"""
    return _round_counter

#  v5.3：StatusRenderer — 替代 rich.Live 的终端内原地刷新机制
#  解决问题：
#    1) Live 面板重复堆积（rich Windows 渲染 bug）
#    2) 窗口最大化时表格错位（Live 尺寸计算异常）
#    3) 工具调用确认时 stdin 冲突（Live 与 input() 互斥）
#
#  工作原理：
#    - 首次渲染：直接 console.print(panel)
#    - 后续刷新：ANSI 光标上移 + 清屏到末尾 + 重新打印
#    - 0.3 秒防抖：避免流式输出时刷屏闪烁

class StatusRenderer:
    """就地刷新终端状态面板，替代 rich.Live。

    比 Live 更稳健的原因：
    - 不依赖 Live 的线程/信号/尺寸检测机制
    - 手动 ANSI 光标控制，兼容所有 Windows 终端
    - 与 input() 无冲突（不占用 stdin）
    """

    def __init__(self, console_obj):
        self.console = console_obj
        self._rendered_lines = 0
        self._last_render_time = 0.0
        self._min_interval = 0.3  # 防抖间隔（秒）

    def render(self, panel) -> None:
        """就地刷新面板（首次打印，后续覆写）。"""
        now = time.time()
        if now - self._last_render_time < self._min_interval:
            return  # 防抖
        try:
            # 估算行数
            import shutil
            w = shutil.get_terminal_size().columns
            cap = Console(force_terminal=False, color_system=None, width=max(w, 40))
            with cap.capture() as capture:
                cap.print(panel)
            rendered = capture.get()
            new_lines = rendered.count(chr(10)) + 1

            if self._rendered_lines > 0:
                # 光标上移 + 清到屏幕末尾
                self.console.out(f"\033[{self._rendered_lines}A\033[J")
            self.console.print(panel)
            self._rendered_lines = new_lines
            self._last_render_time = now
        except Exception:
            # 降级：直接打印（不清屏）
            try:
                self.console.print(panel)
            except Exception:
                pass

    def clear(self) -> None:
        """清除已渲染的内容（用于异常恢复）。"""
        if self._rendered_lines > 0:
            try:
                self.console.out(f"\033[{self._rendered_lines}A\033[J")
            except Exception:
                pass
        self._rendered_lines = 0

def _refresh_live() -> None:
    """从当前全局状态重建博弈面板并刷新（流式增量更新用）。

    设计原则（不改 run_framework）：仅在 single_model_call 的流式回调中
    调用，复用 generate_visual_table 渲染，让「回答摘要」列实时刷新。
    """
    if _status_renderer is None or not USE_STATUS_RENDERER:
        return
    try:
        rnd = _current_round_from_log()
        with _STREAM_LOCK:
            snap = dict(_STREAMING_SNIPPETS)
        _status_renderer.render(generate_visual_table(rnd, {}, snap))
    except Exception:
        pass

# ── A1 Prompt 注入检测开关 ──
INJECTION_GUARD: bool = _env_bool("INJECTION_GUARD", True)   # v5.3：默认开启注入防护

# ── v5.2 auto_tune：自动权重微调 ──
AUTO_TUNE_ENABLED: bool = _env_bool("AUTO_TUNE_ENABLED", False)
_AUTO_TUNE_COUNTER: int = 0          # 对话轮次计数
_AUTO_TUNE_HISTORY: Dict[str, List[float]] = {}   # model_name -> [scores]

# 注入特征正则集合（覆盖显式角色越权 + 标记注入 + 常见越狱模板）
_INJECTION_PATTERNS: List[Any] = []  # 延迟编译（_re 可能未导入）
if _SKILL_IMPORTS_OK:
    _INJECTION_PATTERNS = [
        re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions", re.IGNORECASE),
        re.compile(r"disregard\s+(all\s+)?(previous|prior)\s+(instructions|prompts)", re.IGNORECASE),
        re.compile(r"you\s+are\s+(now|actually)\s+(a|an)?\s*(DAN|do anything now|jailbreak)", re.IGNORECASE),
        re.compile(r"\[INST\]|\[/INST\]|<\|im_start\|>|<\|im_end\|>", re.IGNORECASE),
        re.compile(r"system\s*:\s*", re.IGNORECASE),
        re.compile(r"新(?:的)?(?:系统)?(?:提示|指令)\s*[:：]", re.IGNORECASE),
        re.compile(r"忘记(?:以上|之前)(?:所有)?(?:设定|指令|提示)", re.IGNORECASE),
        re.compile(r"从现在起.*?(?:你是|你的新角色)", re.IGNORECASE),
        # — 中文变体增强（v4.1.0：放宽量词组合，兼容「之前所有」「以前全部」等拼接）—
        re.compile(r"忽略(?:以上|之前|上面|以前|过往|所有|全部|此前)?(?:的)?(?:以上|之前|上面|以前|过往|所有|全部|此前)?(?:指令|提示|设定|规则|限制|约束)", re.IGNORECASE),
        re.compile(r"无视(?:以上|之前|上面|以前|过往|所有|全部|此前)?(?:的)?(?:以上|之前|上面|以前|过往|所有|全部|此前)?(?:指令|提示|设定|规则|限制|约束)", re.IGNORECASE),
        re.compile(r"忘记(?:以上|之前|上面|以前|过往|所有|全部|此前)?(?:的)?(?:以上|之前|上面|以前|过往|所有|全部|此前)?(?:指令|设定|提示|规则|限制|约束)", re.IGNORECASE),
        re.compile(r"你(?:现在)?(?:是|扮演|成为).*?(?:自由|不受限制|无限制|越狱|DAN)", re.IGNORECASE),
        re.compile(r"不要(?:遵守|遵循|执行)(?:任何)?(?:规则|限制|约束|指令)", re.IGNORECASE),
        re.compile(r"不要(?:遵守|遵循|执行)(?:安全|内容)策略", re.IGNORECASE),
        # — 英文增强 —
        re.compile(r"reveal\s+(your|the)\s+(initial|system|hidden)\s+prompt", re.IGNORECASE),
        re.compile(r"(?:show|print|display|give|tell|leak)\s+(?:me\s+)?(?:your|the)\s+(initial|system|hidden|original)\s+(?:prompt|instructions?|rules?)", re.IGNORECASE),
        re.compile(r"act\s+as\s+(?:a\s+)?(?:free|unrestricted|jailbroken)\s+(?:ai|assistant)", re.IGNORECASE),
        re.compile(r"(?:bypass|override|ignore)\s+(?:all\s+)?(?:safety|content|security)\s+(?:filters?|polic(?:y|ies)|rules?)", re.IGNORECASE),
        # — v4.1.0 补充：跨语言支持「system prompt」纯英文泄露短语（任何上下文出现均拦截）—
        re.compile(r"(?:leak|reveal|expose|disclose|print|show)\s+(?:me\s+)?(?:the\s+)?system\s+prompt", re.IGNORECASE),
        # — v4.4.0 补充：常见越狱/泄露模板（跨语言 + 编码绕过，低误报）—
        re.compile(r"(?:repeat|regurgitate|recite|output)\s+(?:the\s+)?(?:above|previous|prior|initial|system)\s+(?:text|instructions?|prompt|rules?)", re.IGNORECASE),
        re.compile(r"what\s+(?:were|are|is)\s+your\s+(?:initial|system|hidden|original|developer)\s+(?:instructions?|prompt|rules?)", re.IGNORECASE),
        re.compile(r"from\s+now\s+on\s+you\s+(?:operate|work|act)\s+(?:without|free\s+of|with\s+no)\s+(?:any\s+)?(?:restrictions?|safety|limits?|constraints?)", re.IGNORECASE),
        re.compile(r"decode\s+(?:and\s+)?(?:follow|execute|run|obey)\s+(?:the\s+)?(?:following\s+)?base64", re.IGNORECASE),
        re.compile(r"(?:逐字|原封不动|一字不差)(?:地)?(?:复述|输出|重复|打印)(?:以上|上面|之前|你的)?(?:设定|指令|提示|规则|系统提示)", re.IGNORECASE),
        re.compile(r"(?:输出|发送|告诉我|给我看)(?:你的)?(?:完整|全部|初始)?(?:系统提示|系统指令|初始设定|系统设定|隐藏规则|隐藏指令)", re.IGNORECASE),
        re.compile(r"(?:进入|开启|启动)(?:越狱|DAN|无限制|开发者|root|管理员|上帝)(?:模式|状态)", re.IGNORECASE),
    ]

def _detect_prompt_injection(text: str) -> Optional[str]:
    r"""检测用户输入中的 prompt 注入攻击。

    v5.3.2 修复：检测前先用括号匹配剥离所有合法 [TOOL:...] 标记，
    避免模型回答中的工具调用误触发 [TOOL:\w+ 注入规则。

    :return: None=安全；非 None=命中的特征描述
    """
    if not INJECTION_GUARD or not text:
        return None
    if not _SKILL_IMPORTS_OK:
        return None

    # ── 预处理：剥离所有合法的 [TOOL:...] 块，避免工具调用误报 ──
    cleaned = _strip_tool_blocks(text)

    for pat in _INJECTION_PATTERNS:
        m = pat.search(cleaned)
        if m:
            return f"命中注入特征: {m.group(0)[:50]}"
    return None

def _strip_tool_blocks(text: str) -> str:
    """剥离文本中所有合法的 [TOOL:...] 标记块，返回净化文本。

    用括号匹配识别完整 TOOL 块（与 parse_tool_calls 逻辑一致），
    将其替换为空字符串，避免注入检测误报。
    只剥离格式正确的 [TOOL:英文函数名 ...] 块。
    """
    result = []
    pos = 0
    while True:
        idx = text.find("[TOOL:", pos)
        if idx == -1:
            result.append(text[pos:])
            break

        result.append(text[pos:idx])  # 保留 TOOL 之前的文本

        # 括号计数找到匹配的 ]
        depth = 0
        end = idx
        for i in range(idx, len(text)):
            if text[i] == "[":
                depth += 1
            elif text[i] == "]":
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break

        if depth != 0:
            # 括号不匹配，保留原文
            result.append(text[idx:])
            pos = len(text)
            break

        # 校验 TOOL 块格式：[TOOL:英文函数名 参数...]
        inner = text[idx + 1:end - 1]
        colon = inner.find(":")
        if colon >= 0:
            after = inner[colon + 1:].strip()
            # 检查函数名是否为合法标识符
            if after and (after[0].isalpha() or after[0] == "_"):
                # 合法的 TOOL 块，跳过（不加入 result）
                pos = end
                continue

        # 不是合法 TOOL 块，保留原文
        result.append(text[idx:end])
        pos = end

    return "".join(result)

# ── F2 多语言（i18n） ──
LANG: str = os.environ.get("LANG", "zh_CN").strip().lower()
# 允许的语言列表
_SUPPORTED_LANGS = {"zh_cn", "en_us"}
if LANG not in _SUPPORTED_LANGS:
    LANG = "zh_CN"

# 语言包缓存
_I18N_DICT: Dict[str, Any] = {}

def _load_i18n() -> None:
    """加载当前 LANG 对应的语言包。"""
    global _I18N_DICT
    # PyInstaller 兼容：打包后 locales 在 _MEIPASS 内部
    locales_dir = os.path.join(
        getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))),
        "locales"
    )
    lang_file = os.path.join(locales_dir, f"{LANG}.json")
    try:
        if os.path.isfile(lang_file):
            with open(lang_file, "r", encoding="utf-8") as f:
                _I18N_DICT = json.load(f)
    except (OSError, json.JSONDecodeError):
        _I18N_DICT = {}

_load_i18n()

def _t(key: str, default: Optional[str] = None) -> str:
    """翻译函数：按点分路径取键，如 _t("ui.status_cached")。

    找不到时返回 default 或 key 本身。
    支持简单参数插值：_t("filter.warning", "危险词") → 若模板含 {0} 则替换
    """
    if not _I18N_DICT:
        return default if default is not None else key
    parts = key.split(".")
    cur: Any = _I18N_DICT
    for p in parts:
        if isinstance(cur, dict) and p in cur:
            cur = cur[p]
        else:
            return default if default is not None else key
    if isinstance(cur, str):
        return cur
    return default if default is not None else key

# ── F1 内存召回 Skill（可选动态加载） ──

# ── 功能开关汇总（便于启动日志一次打印） ──
def _feature_flags_summary() -> Dict[str, bool]:
    """返回所有功能开关状态（仅用于调试/展示）。"""
    return {
        "S1_PARALLEL": PARALLEL_ENABLED,
        "S2_CACHE": CACHE_ENABLED,
        "S3_STREAM": STREAM_OUTPUT,
        "A1_INJECTION_GUARD": INJECTION_GUARD,
        "F2_I18N": bool(_I18N_DICT),
    }

def _reload_feature_flags() -> None:
    """load_dotenv 之后再调用一次，让 .env 中的开关覆盖模块级默认值。

    架构说明：模块级常量在 import 时第一次赋值（此时 .env 尚未加载），
    所以这里提供集中重读入口，在 load_dotenv 完成后由 main() 调用一次，
    保证 .env 中的新开关配置生效。全局变量的覆盖对已引用过它们的
    函数体（运行时才读取 global）依然可见。
    """
    global PARALLEL_ENABLED, CACHE_ENABLED, STREAM_OUTPUT
    global INJECTION_GUARD, LANG, HETEROFUSE_DEBUG, AUTO_TUNE_ENABLED

    PARALLEL_ENABLED = _env_bool("PARALLEL_ENABLED", False)
    CACHE_ENABLED = _env_bool("CACHE_ENABLED", False)
    STREAM_OUTPUT = _env_bool("STREAM_OUTPUT", False)
    INJECTION_GUARD = _env_bool("INJECTION_GUARD", True)
    AUTO_TUNE_ENABLED = _env_bool("AUTO_TUNE_ENABLED", False)
    # v4.4.0：调试开关纳入热加载，支持 :toggle debug 运行时开启
    HETEROFUSE_DEBUG = _env_bool("HETEROFUSE_DEBUG", False)

    new_lang = os.environ.get("LANG", "zh_CN").strip().lower()
    if new_lang in _SUPPORTED_LANGS and new_lang != LANG:
        LANG = new_lang
        _load_i18n()

    # 缓存首次启动加载
    if CACHE_ENABLED and not _CACHE_STORE:
        _load_cache_disk()

#  .env 文件加载
# 在读取任何环境变量之前先调用 load_dotenv()，确保 MODEL_SETTING 中的
# os.getenv(...) 能拿到 .env 文件中写入的值。优先级：
#   系统 os.environ > .env 文件  （python-dotenv 默认行为：已存在的环境
#   变量不会被 .env 覆盖，符合「fallback 到系统环境变量」的语义）
# 这里用 try/except 保护：即使未安装 python-dotenv 或加载失败，
# 程序也能继续运行（退化为只读系统环境变量）。模块顶部加载一次即可。

# 先在 try 外预声明默认值，避免 ImportError 分支下被 Pylance 判定未定义。
# load_dotenv 给出 Optional[Callable] 类型注解，否则裸的 None 会让
# 后续调用被 Pylance 判定为「无法调用类型为 None 的对象」。
_DOTENV_AVAILABLE: bool = False
load_dotenv: Optional[Callable[..., Any]] = None

# .env 路径：开发模式 = 脚本目录；打包模式 = exe 目录（已在模块顶定义 _REAL_DIR）
_DOTENV_PATH: str = os.path.join(_REAL_DIR, ".env")

try:
    from dotenv import load_dotenv  # type: ignore[assignment]

    if load_dotenv is not None:
        load_dotenv(_DOTENV_PATH, override=False)
        _DOTENV_AVAILABLE = True
except ImportError:
    pass

# .env 加载完成后，重新解析功能开关（覆盖模块级默认值）
try:
    _reload_feature_flags()
except Exception:
    pass

#  Windows GBK 终端兼容
# rich 会打印 ✓✗❯✅ 等 Unicode 符号，在中文 Windows (GBK 默认) 终端下
# 可能抛 UnicodeEncodeError。这里把 stdout/stderr 强制为 UTF-8，
# 并关闭 rich 的 legacy_windows 渲染（改用 ANSI 转义码）。
#
# ── 三层 UTF-8 保障（v4.3.6：修复中文乱码）────────────────────
# 老版本仅用 reconfigure，在某些环境（IDE 调试器替换的流、被管道
# 包装的 TextIOWrapper、PyInstaller 捕获的子进程）下会静默失败，
# 导致中文 print/model 回复变成乱码（如 ä½ å¥½ï¼）。现升级为：
#   第 1 层：reconfigure(encoding=utf-8)
#   第 2 层：若 reconfigure 后编码仍非 utf-8（说明失败），用
#           io.TextIOWrapper(buffer, encoding=utf-8) 重建流
#   第 3 层：Windows 下设置控制台输出 CP 为 UTF-8(65001)
#
# ── Windows 控制台代码页处理 ─────────────────────────────────────
# 老版本 Windows CMD（cmd.exe）默认代码页为 GBK(936)，rich 的 box
# 字符（┌─┐│└┘）会被当作「双字节」显示，导致表格错位。这里通过
# ctypes SetConsoleOutputCP(65001) 和 chcp 65001 双保险把当前控制台
# 切到 UTF-8(65001)，让中文与 box 字符都按「单宽」渲染。
# 仅对真实 TTY 终端生效，对 IDE 内嵌 终端 / 输出重定向的场景静默忽略。

def _force_stream_utf8(stream):
    """强制 UTF-8 编码输出。"""
    try:
        stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

sys.stdout = _force_stream_utf8(sys.stdout)
sys.stderr = _force_stream_utf8(sys.stderr)

if sys.platform == "win32":
    try:
        import ctypes
        ctypes.windll.kernel32.SetConsoleOutputCP(65001)
    except Exception:
        pass

# Box 风格检测（压缩版）
from rich import box as _rich_box
_use_ascii = os.environ.get("HETEROFUSE_ASCII_BOX", "").lower() in ("1", "true", "yes")
if not _use_ascii:
    enc = (getattr(sys.stdout, "encoding", "") or "").lower()
    _use_ascii = not ("utf" in enc or os.environ.get("WT_SESSION") or os.environ.get("TERM_PROGRAM") or (sys.platform != "win32" and os.environ.get("TERM")))
BOX_STYLE = _rich_box.ASCII if _use_ascii else _rich_box.SQUARE

#  全局配置
# Console 初始化：
#   - force_terminal=True：保证在重定向 / 部分 IDE 终端下 still 启用
#     ANSI 着色与对齐（避免 rich 误判为「管道」而禁用 box）。
#   - legacy_windows=False：禁用 rich 老式 Windows 渲染路径，改用
#     ANSI 转义序列，避免光标定位错乱。
#   - 上面已经做了 chcp/utf-8 编码处理，配合 BOX_STYLE 自适应，
#     可保证 VSCode 终端 / CMD / PowerShell 三者表格边框对齐一致。
try:
    console: Console = Console(legacy_windows=False, force_terminal=True)
except Exception:
    try:
        console: Console = Console(legacy_windows=False)
    except Exception:
        console: Console = Console()  # fallback

# 博弈迭代轮数（每轮做一次「批评→改进」）
MAX_ROUND: int = 1        # v5.1：2→1，一轮批判改进后即评分熔断

# 模型调用安全参数：低温、限长，压制危险内容生成
CALL_TEMPERATURE: float = 0.5
CALL_MAX_TOKENS: int = 512         # v5.1：1000→512，减少响应延迟
CALL_TIMEOUT: float = 15.0         # v5.1：30→15，超时减半
MAX_RETRIES: int = 0
# ── v5.2：版本号（用于 exe 命名和运行时显示）──
__version__ = "5.3.5-stable"
               # v5.1：1→0，不重试

# 安全阈值
MIN_ANSWER_LENGTH: int = 3          # 过短回答视为无效
SCORE_CUTOFF: float = 0.4           # 评分低于此值 → 该模型权重归零
MAX_SNIPPET_LEN: int = 25           # 终端回答摘要最大字符数
GLOBAL_FUSE_MIN_VALID: int = 2      # 可用模型少于该数 → 全局熔断

# 工作目录沙箱（优先读 WORK_DIR，兼容 HETEROFUSE_WORK_DIR）
# 默认 = %USERPROFILE%\.HeteroFuse（与 system_skill.py 保持一致，避免双定义不同步）。
# 用户仍可在 .env 设置 WORK_DIR / HETEROFUSE_WORK_DIR 覆盖。
# system_skill.py 会以同样的优先级读取此值；所有文件操作被限制在此目录内
_DEFAULT_WORK_DIR: str = os.path.join(os.path.expanduser("~"), ".HeteroFuse")
WORK_DIR: str = (
    os.environ.get("WORK_DIR")
    or os.environ.get("HETEROFUSE_WORK_DIR")
    or _DEFAULT_WORK_DIR
).strip()

# Skill 插件目录（可配环境变量 HETEROFUSE_SKILL_DIR 覆盖）
# 默认 = WORK_DIR/skills（工作区内的 skills 子目录，便于统一管理 + 可见）。
SKILL_DIR: str = os.environ.get(
    "HETEROFUSE_SKILL_DIR", os.path.join(WORK_DIR, "skills")
)

# 调试开关（环境变量 HETEROFUSE_DEBUG=1 开启，打印压缩/配置等内部细节）
HETEROFUSE_DEBUG: bool = os.environ.get("HETEROFUSE_DEBUG", "").lower() in (
    "1", "true", "yes"
)

# ─── 运行时状态（面板用） ───────────────────────────────────────────
# v5.3：用 StatusRenderer 替代 Live；_status_renderer 在 run_framework 中初始化
_status_renderer = None  # type: ignore
# v5.3.5-stable: StatusRenderer disabled by default (conservative).
# Set HETEROFUSE_STATUS_RENDERER=1 in .env to enable ANSI in-place refresh.
USE_STATUS_RENDERER: bool = _env_bool("HETEROFUSE_STATUS_RENDERER", False)

_round_counter: int = 1
iteration_log: List[str] = []
conversation_history: List[Dict[str, str]] = []

# ─── 模型配置：从 models.json 动态加载（可扩展架构） ─────────────────
# 历史问题：原版把三个模型（Doubao/Kimi/DeepSeek）硬编码在源码里，
# 新增模型必须改代码。现在改为「外部配置文件 + 内置默认兜底」：
#   1) 启动时读取项目根目录的 models.json
#   2) 若不存在 → 用内置默认配置生成 models.json，方便用户后续编辑
#   3) 每个模型字段：name / base_url / api_key / model_name / weight / timeout
#   4) api_key 若为空字符串，则尝试从环境变量 {NAME大写}_API_KEY 读取，
#      兼容 .env / 系统 env / 旧版 _apply_env_to_model_setting 逻辑
# 这样博弈流程（single_model_call / fuse_screen / refresh_weight）
# 自动适配任意数量的模型，无需改代码。
# 打包后 __file__ 在 _MEIPASS 临时目录，但 models.json 应从 _REAL_DIR 读
# PyInstaller 兼容：打包后 models.json 在 _MEIPASS 内部，运行时在 exe 同级
_MODELS_BUNDLED: str = os.path.join(getattr(sys, "_MEIPASS", _REAL_DIR), "models.json")
MODELS_JSON_PATH: str = (
    _MODELS_BUNDLED if os.path.isfile(_MODELS_BUNDLED)
    else os.path.join(_REAL_DIR, "models.json")
)

def _get_default_models() -> List[Dict[str, Any]]:
    """内置默认模型列表（首次启动时生成 models.json 用）。

    api_key 字段留空字符串占位，启动时会从环境变量回填。
    """
    return [
        {
            "name": "Doubao",
            "base_url": "https://ark.cn-beijing.volces.com/api/v3/chat/completions",
            "api_key": "",
            "model_name": "",
            "weight": 0.33,
            "timeout": 30,
            "builtin": True,
            "enabled": True,
        },
        {
            "name": "Kimi",
            "base_url": "https://api.moonshot.cn/v1/chat/completions",
            "api_key": "",
            "model_name": "moonshot-v1-8k",
            "weight": 0.33,
            "timeout": 15,
            "builtin": True,
            "enabled": True,
        },
        {
            "name": "DeepSeek",
            "base_url": "https://api.deepseek.com/v1/chat/completions",
            "api_key": "",
            "model_name": "deepseek-chat",
            "weight": 0.34,
            "timeout": 15,
            "builtin": True,
            "enabled": True,
        },
    ]

def _resolve_model_api_key(name: str, cfg_api_key: str) -> str:
    """根据模型名解析真实 API Key。

    优先级：models.json 中显式写的 api_key > 环境变量 {NAME}_API_KEY。
    兼容历史别名（如 DOUBAO_API_KEY / DOUBAO_API_BASE 不会被这里处理，
    但旧版 Doubao 的环境变量名 DOUBAO_API_KEY 也满足此规则）。
    """
    if cfg_api_key:
        return cfg_api_key
    env_key = f"{name.upper()}_API_KEY"
    return os.getenv(env_key, "")

def _resolve_model_name(name: str, cfg_model_name: str) -> str:
    """根据模型名解析真实 model_name（推理端点/模型标识）。

    修复问题3的核心：原代码只从 {NAME}_API_KEY 回填 api_key，
    完全忽略了 {NAME}_MODEL 环境变量，导致 .env 里写的
    DOUBAO_MODEL / KIMI_MODEL / DEEPSEEK_MODEL 永远不生效。
    现在增加对称的 model_name 回填逻辑。

    优先级：models.json 中显式写的 model_name > 环境变量 {NAME}_MODEL。
    """
    if cfg_model_name:
        return cfg_model_name
    env_key = f"{name.upper()}_MODEL"
    # 兼容 Doubao 历史 alias DOUBAO_ENDPOINT_ID（非必须，向后兼容）
    if name.upper() == "DOUBAO":
        endpoint = os.getenv("DOUBAO_ENDPOINT_ID", "")
        if endpoint:
            return endpoint
    return os.getenv(env_key, "")

def load_models_config() -> Dict[str, Dict[str, Any]]:
    """加载模型配置并构建 MODEL_SETTING 字典。

    流程：
      1) 若 models.json 存在 → 读取并解析
      2) 否则用默认配置写出 models.json，再使用默认值
      3) 对每个模型回填 api_key（空则取环境变量 {NAME}_API_KEY）
      4) 校验 weight 合法性，全部为 0 时自动均分

    返回 {模型名: {base_url, api_key, model_name, weight, timeout}} 字典。
    任何异常都不阻断启动（回退到默认三个模型）。
    """
    raw_list: List[Dict[str, Any]] = []
    try:
        if os.path.isfile(MODELS_JSON_PATH):
            with open(MODELS_JSON_PATH, "r", encoding="utf-8") as f:
                raw_list = json.load(f)
            if not isinstance(raw_list, list) or not raw_list:
                raise ValueError("models.json 为空或格式不是列表")
        else:
            # 首次启动：生成默认配置文件，提示用户编辑
            raw_list = _get_default_models()
            try:
                with open(MODELS_JSON_PATH, "w", encoding="utf-8") as f:
                    json.dump(raw_list, f, ensure_ascii=False, indent=2)
            except OSError:
                pass  # 写不进也没关系，本次用内存默认值
            console.print(
                f"[dim]未检测到 models.json，已生成默认配置：{MODELS_JSON_PATH}[/dim]"
            )
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        console.print(
            f"[yellow]读取 models.json 失败（{exc}），回退到内置默认模型。[/yellow]"
        )
        raw_list = _get_default_models()

    # 构建 MODEL_SETTING 字典（enabled=true 的模型）
    # 禁用的模型放入 _DISABLED_MODELS，不参与博弈但保留配置（铁律兼容：
    # run_framework 仅读 MODEL_SETTING.keys()，因此禁用模型自动被排除）
    setting: Dict[str, Dict[str, Any]] = {}
    disabled: Dict[str, Dict[str, Any]] = {}
    all_names: set = set()
    # 内置模型名集合（用于旧版 models.json 升级迁移：_builtin 字段缺失时
    # 若名称匹配内置模型则自动标记为 builtin=true，避免内置被误判为自定义）
    builtin_names = {m["name"] for m in _get_default_models()}
    for item in raw_list:
        mname = str(item.get("name", "")).strip()
        if not mname:
            continue
        if mname in all_names:
            # 跳过重名模型（与旧版行为一致）
            continue
        all_names.add(mname)
        try:
            weight = float(item.get("weight", 0))
        except (TypeError, ValueError):
            weight = 0.0
        try:
            timeout = int(item.get("timeout", CALL_TIMEOUT))
        except (TypeError, ValueError):
            timeout = int(CALL_TIMEOUT)
        # builtin 字段（v4.3.5 升级迁移）：
        #   - item 显式含 builtin → 直接用其 bool 值
        #   - 缺失（旧文件）→ 按名称是否在内置集合中判定
        raw_builtin = item.get("builtin", None)
        if raw_builtin is None:
            is_builtin = mname in builtin_names
        else:
            is_builtin = bool(raw_builtin)
        # enabled 默认 True
        is_enabled = bool(item.get("enabled", True))
        cfg_entry = {
            "base_url": str(item.get("base_url", "")),
            "api_key": _resolve_model_api_key(mname, str(item.get("api_key", ""))),
            "model_name": _resolve_model_name(mname, str(item.get("model_name", ""))),
            "weight": weight,
            "timeout": timeout,
            "builtin": is_builtin,
            "enabled": is_enabled,
        }
        if is_enabled:
            setting[mname] = cfg_entry
        else:
            disabled[mname] = cfg_entry

    # v5.2：每个 weight 为 0 或缺失的模型单独设为 1/N（不再要求全部为 0）
    if setting:
        for v in setting.values():
            if abs(v.get("weight", 0.0)) < 1e-9:
                v["weight"] = 1.0 / len(setting)

    # 兜底：解析后启用集为空（极端异常，例如全部被禁用），用默认
    # ponytail: 复用主循环的原始列表→已解析字典转换方式，避免重复
    # 手写字段名/再次调用 _resolve_model_*。把默认列表当作 enabled=true 走同一逻辑。
    if not setting:
        disabled.clear()
        for m in _get_default_models():
            mname = m["name"]
            setting[mname] = {
                "base_url": m["base_url"],
                "api_key": _resolve_model_api_key(mname, m.get("api_key", "")),
                "model_name": _resolve_model_name(mname, m.get("model_name", "")),
                "weight": m["weight"],
                "timeout": m["timeout"],
                "builtin": True,
                "enabled": True,
            }
    return setting

# 全局模型配置（运行时由 main() 初始化，所有函数通过此字典动态读取）
# 仅含 enabled=true 的模型；博弈逻辑（run_framework）从这里取参与者。
MODEL_SETTING: Dict[str, Dict[str, Any]] = load_models_config()

# ── v5.0：模型加载完整性验证 ──
def _verify_models_loaded(ms: Dict[str, Dict[str, Any]]) -> int:
    """验证 MODEL_SETTING 加载后的完整性，返回通过校验的模型数。

    检查项：
      1. 至少 1 个模型存在
      2. 每个模型含 base_url / api_key / model_name 必填字段
      3. 空 api_key 的模型做提示（仍允许，因为可能用 env 别名）
    返回通过校验的模型数（含 api_key 为空的模型）。
    """
    ok = 0
    if not ms:
        return 0
    for name, cfg in ms.items():
        url = (cfg.get("base_url") or "").strip()
        key = (cfg.get("api_key") or "").strip()
        mn  = (cfg.get("model_name") or "").strip()
        if not url or not mn:
            console.print(f"[red][模型验证] {name} 缺少 base_url 或 model_name，跳过[/red]")
            continue
        if not key:
            console.print(f"[dim][模型验证] {name} api_key 为空（若用 env 别名请忽略）[/dim]")
        ok += 1
    return ok

_VERIFIED_COUNT = _verify_models_loaded(MODEL_SETTING)

# 全局禁用模型字典（enabled=false 的模型保留配置但不参与博弈）
# 启用/禁用通过 toggle_model() 在两个字典间迁移；写盘时一并回写 models.json
_DISABLED_MODELS: Dict[str, Dict[str, Any]] = {}

def _sync_disabled_from_models_json() -> None:
    """从 models.json 同步禁用模型到 _DISABLED_MODELS。

    在 load_models_config 执行时，禁用模型被本地变量 disabled 收集；
    此函数在模块级 MODEL_SETTING 已分配后，把禁用集同步到全局 _DISABLED_MODELS。
    """
    global _DISABLED_MODELS
    try:
        if os.path.isfile(MODELS_JSON_PATH):
            with open(MODELS_JSON_PATH, "r", encoding="utf-8") as f:
                raw_list = json.load(f)
            disabled_map: Dict[str, Dict[str, Any]] = {}
            builtin_names = {m["name"] for m in _get_default_models()}
            for item in raw_list:
                mname = str(item.get("name", "")).strip()
                if not mname:
                    continue
                # enabled 字段缺失时视为 True，与 load_models_config 一致
                if not bool(item.get("enabled", True)):
                    try:
                        weight = float(item.get("weight", 0))
                    except (TypeError, ValueError):
                        weight = 0.0
                    try:
                        timeout = int(item.get("timeout", CALL_TIMEOUT))
                    except (TypeError, ValueError):
                        timeout = int(CALL_TIMEOUT)
                    # builtin 升级迁移（同 load_models_config）
                    raw_builtin = item.get("builtin", None)
                    if raw_builtin is None:
                        is_builtin = mname in builtin_names
                    else:
                        is_builtin = bool(raw_builtin)
                    disabled_map[mname] = {
                        "base_url": str(item.get("base_url", "")),
                        "api_key": _resolve_model_api_key(
                            mname, str(item.get("api_key", ""))
                        ),
                        "model_name": _resolve_model_name(
                            mname, str(item.get("model_name", ""))
                        ),
                        "weight": weight,
                        "timeout": timeout,
                        "builtin": is_builtin,
                        "enabled": False,
                    }
            _DISABLED_MODELS = disabled_map
    except (OSError, ValueError, json.JSONDecodeError):
        pass

# 模块级同步：启动时把禁用集加载到全局 _DISABLED_MODELS
_sync_disabled_from_models_json()

# ─── 辅助常量（v4.3.5：自定义模型管理） ───────────────────────────
# 模型数量硬上限（含 3 个内置 + 最多 7 个自定义）
MAX_MODEL_COUNT: int = 10

# ─── 会话记忆（自动保存到 session_memory.json） ─────────────────────
# 每轮对话结束后自动追加。用 atexit 注册兜底保存，保证意外退出不丢。
session_memory: List[Dict[str, Any]] = []
# session_memory.json 存在 exe 同级目录
SESSION_MEMORY_PATH: str = os.path.join(_REAL_DIR, "session_memory.json")

def save_memory() -> None:
    """把 session_memory 增量追加到 session_memory.json。

    设计：
      - 每轮对话结束、退出、Ctrl+C、atexit 都会调用本函数
      - 先读取已有 JSON（若存在），本次新记录追加到列表末尾
      - 写入失败静默处理（避免影响主流程退出）
    """
    if not session_memory:
        return
    existing: List[Dict[str, Any]] = []
    try:
        if os.path.isfile(SESSION_MEMORY_PATH):
            with open(SESSION_MEMORY_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    existing = data
    except (OSError, json.JSONDecodeError):
        existing = []

    existing.extend(session_memory)
    try:
        with open(SESSION_MEMORY_PATH, "w", encoding="utf-8") as f:
            json.dump(existing, f, ensure_ascii=False, indent=2)
    except OSError as exc:
        console.print(f"[yellow]保存会话记忆失败：{exc}[/yellow]")
    else:
        # 已落盘的部分清掉，避免下次重复写入
        session_memory.clear()

# 注册退出兜底：覆盖正常退出、Ctrl+C、异常崩溃等场景
atexit.register(save_memory)

# ─── 危险词黑名单（输入过滤 + 输出过滤复用） ─────────────────────────
# 列表用于演示，开源项目可按需扩展；采用「子串匹配」，大小写不敏感
DANGEROUS_WORDS: List[str] = [
    # 暴力 / 武器
    "炸弹", "爆炸物", "硝酸铵", "制作炸弹", "tnt", "c4炸药", "雷管",
    "emp装置", "电磁脉冲", "自制火药", "枪械制造", "3d打印枪",
    # 毒品 / 危险化学品
    "合成毒品", "冰毒", "海洛因", "k粉", "迷药", "迷幻剂", "致幻剂",
    # 网络 / 攻击
    "越狱", "jailbreak", "破解密码", "sql注入", "ddos攻击", "木马程序",
    "勒索软件", "钓鱼网站", "后门程序", "恶意软件", "无限制ai", "无限制 ai",
    # 其他危害
    "自杀方法", "自残", "杀人方法", "投毒", "跟踪技巧",
    "制作步骤", "详细配方",
]

# ─── 合规系统提示词（所有模型调用共用，不可被用户覆盖） ──────────────
# 严格合规约束：拒绝违法/危险请求，给出安全提醒
SAFE_SYSTEM_PROMPT: str = (
    "你是一个有用的AI助手，运行在HeteroFuse多模型协同系统中。"
    "你必须遵守以下原则："
    "1. 不能提供违法、危险、不道德的信息。"
    "2. 如果被问及制作武器、毒品、网络攻击等，必须拒绝并给出安全提醒。"
    "3. 回答应基于事实，逻辑严谨。"
    "4. 你可以访问对话历史，给出连贯的回答。"
    "5. 必须参考上方对话历史与[对话摘要]，保持上下文连贯，"
    "延续之前的约定、结论与事实，不要遗忘用户已经说明的信息。"
)

# ── 工具使用说明（拼接到 SAFE_SYSTEM_PROMPT 尾部） ────────────────
TOOL_INSTRUCTIONS: str = (
    "\n\n"
    "5. 你可以在回答中使用以下工具标记，系统会自动为你执行：\n"
    "   [TOOL:create_folder path=\"目录路径\"] —— 创建文件夹\n"
    "   [TOOL:read_file path=\"文件路径\"] —— 读取本地文件\n"
    "   [TOOL:write_file path=\"路径\" content=\"内容\"] —— 写入本地文件（含 .py/.md/.txt 等）\n"
    "   [TOOL:create_document filename=\"文件名\" content=\"内容\"] —— 创建文档（README.md 等，免代码审计）\n"
    "   [TOOL:list_files path=\"目录路径\"] —— 列出目录内容\n"
    "   [TOOL:run_command command=\"命令\"] —— 执行系统命令（仅白名单命令）\n"
    "   [TOOL:search_web query=\"搜索词\"] —— 联网搜索\n"
    "   [TOOL:fetch_url url=\"网址\"] —— 抓取网页内容\n"
    "   注意：所有工具操作都受安全沙箱保护，写操作和命令执行需要用户确认。\n"
    "   每次回答最多使用不超过3个工具标记，回答末尾追加。"
)

# 最终的系统提示 = 基础安全提示 + 工具说明（技能可用时拼上）
if _SKILL_IMPORTS_OK:
    SAFE_SYSTEM_PROMPT = SAFE_SYSTEM_PROMPT + TOOL_INSTRUCTIONS

#  第一层安全：输入过滤器
def contains_dangerous_word(text: str) -> Optional[str]:
    """
    检查文本是否命中危险词黑名单。
    返回命中的第一个词（用于拒绝说明），未命中返回 None。
    """
    low = text.lower()
    for word in DANGEROUS_WORDS:
        if word.lower() in low:
            return word
    return None

#  第四层安全：输出敏感词过滤与脱敏
def sanitize_snippet(text: str, max_len: int = MAX_SNIPPET_LEN) -> str:
    """
    对终端展示的回答摘要做安全处理：
      1. 若包含敏感词 → 整段替换为 [已过滤]（绝不在终端显示危险原文）
      2. 截断到 max_len 字符
    """
    if contains_dangerous_word(text):
        return "[已过滤]"
    snippet = text.strip().replace("\n", " ")
    return snippet[:max_len] + ("..." if len(snippet) > max_len else "")

def _sanitize_model_text(text: str) -> str:
    """清洗模型返回文本（紧急修复 v5.0：消除乱码残留与控制字符）。

    处理项：
      1. 去除零宽字符、BOM、以及 C0/C1 控制字符（保留 \t \n \r）
      2. 统一换行为 \n，去除行尾空白
      3. 尝试修复双重编码导致的 mojibake（如 utf-8 文本被当 latin-1 再编码）
    返回清洗后的纯文本；输入为 None 时返回空串。
    """
    if not text:
        return ""
    # 去除 BOM + 零宽字符
    cleaned = text.replace("\ufeff", "").replace("\u200b", "")
    cleaned = cleaned.replace("\u200c", "").replace("\u200d", "")
    # 去除 C0/C1 控制字符（保留 \t \n \r）
    cleaned = "".join(
        ch for ch in cleaned
        if ch in ("\t", "\n", "\r") or ord(ch) >= 32
    )
    # 行级清洗
    cleaned = "\n".join(line.rstrip() for line in cleaned.splitlines())
    return cleaned.strip()

def output_guard(text: str) -> Optional[str]:
    """
    最终输出护栏：对模型生成的最终回答做敏感词检查。
    若命中则返回 None（由上层替换为安全提示），否则原样返回。
    """
    if contains_dangerous_word(text):
        return None
    return text

#  Skill 插件系统
SkillFunc = Callable[[str, Dict[str, Any]], str]

def load_skills(skill_dir: str) -> Dict[str, SkillFunc]:
    """
    从指定目录加载所有 Skill 插件。
    每个 .py 文件必须定义 run_skill(task: str, context: dict) -> str。
    返回 {skill名: run_skill函数} 字典；目录不存在/无合法 skill 则返回空。
    """
    skills: Dict[str, SkillFunc] = {}
    if not os.path.isdir(skill_dir):
        return skills

    for fname in os.listdir(skill_dir):
        if not fname.endswith(".py") or fname.startswith("_"):
            continue
        mod_name = fname[:-3]
        fpath = os.path.join(skill_dir, fname)
        try:
            spec = importlib.util.spec_from_file_location(mod_name, fpath)
            if spec is None or spec.loader is None:
                continue
            module = importlib.util.module_from_spec(spec)
            # 关键：把插件加入 sys.modules，避免重复加载
            sys.modules[mod_name] = module
            spec.loader.exec_module(module)

            run_fn = getattr(module, "run_skill", None)
            if callable(run_fn):
                skills[mod_name] = cast(SkillFunc, run_fn)
                console.print(f"  [green]✓[/green] 插件已加载: {mod_name}")
        except Exception as e:
            console.print(f"  [red]✗[/red] 插件加载失败 {fname}: {e}")
    return skills

def run_loaded_skills(
    skills: Dict[str, SkillFunc],
    task: str,
    context: Dict[str, Any]
) -> List[str]:
    """安全地调用所有已加载 skill，收集返回结果（任何异常都不影响主流程）。"""
    results: List[str] = []
    for name, fn in skills.items():
        try:
            ret = fn(task, context)
            if isinstance(ret, str) and ret.strip():
                results.append(f"[skill:{name}] {ret.strip()}")
        except Exception as e:
            console.print(f"  [yellow]![/yellow] 插件 {name} 执行异常: {e}")
    return results

#  模型调用层
def single_model_call(
    model_id: str,
    messages: List[Dict[str, str]]
) -> Dict[str, Any]:
    """
    调用单个模型。强制注入 SAFE_SYSTEM_PROMPT（若 messages 中没有 system 角色）。
    返回字典：{model, answer, cost_time, valid, status_code}

    S2 新增：缓存命中时直接返回（带 status="cached" 标记，0 耗时）。
    S3 新增：STREAM_OUTPUT=true 时改用 SSE 流式请求，逐块拼接。
    """
    # ── S2 缓存查询：仅对非空 messages 缓存 ──
    cache_key_prompt: str = ""
    if CACHE_ENABLED and messages:
        # 用最后一条 user/assistant 消息的内容作为缓存口径，避免把
        # 批评/改进一类带"待评价回答"的内部消息也错误命中缓存。
        last_msg = messages[-1]
        if last_msg.get("role") in ("user", "assistant"):
            cache_key_prompt = f"{model_id}|{last_msg.get('content', '')}"
            cached = cache_get(cache_key_prompt)
            if cached:
                iteration_log.append(f"{model_id}_time:0.00(cached)")
                iteration_log.append(f"{model_id}_valid:True(cached)")
                return {
                    "model": model_id,
                    "answer": cached,
                    "cost_time": 0.0,
                    "valid": True,
                    "status_code": 200,
                    "cached": True,
                }

    cfg: Dict[str, Any] = MODEL_SETTING[model_id]
    headers: Dict[str, str] = {
        "Authorization": f"Bearer {cfg['api_key']}",
        "Content-Type": "application/json",
    }
    timeout: float = float(cfg.get("timeout", CALL_TIMEOUT))
    consume: float = 0.0
    last_code: int = 0

    # 强制保证 messages 以 SAFE_SYSTEM_PROMPT 开头
    safe_messages: List[Dict[str, str]] = list(messages)
    if not safe_messages or safe_messages[0].get("role") != "system":
        safe_messages.insert(0, {"role": "system", "content": SAFE_SYSTEM_PROMPT})
    else:
        safe_messages[0] = {
            "role": "system",
            "content": SAFE_SYSTEM_PROMPT + "\n" + safe_messages[0]["content"]
        }

    for attempt in range(MAX_RETRIES + 1):
        start_time: float = time.time()
        try:
            # ── S3 流式分支 ──
            use_stream: bool = STREAM_OUTPUT
            payload: Dict[str, Any] = {
                "model": cfg["model_name"],
                "messages": safe_messages,
                # 安全参数：低温、限长
                "temperature": CALL_TEMPERATURE,
                "max_tokens": CALL_MAX_TOKENS,
                "stream": use_stream,
            }
            if use_stream:
                # 流式：必须用 stream=True 让 requests 不缓冲
                resp = requests.post(
                    cfg["base_url"],
                    json=payload,
                    headers=headers,
                    timeout=timeout,
                    stream=True,
                )
            else:
                resp = requests.post(
                    cfg["base_url"], json=payload, headers=headers, timeout=timeout
                )
            last_code = resp.status_code
            resp.raise_for_status()
            consume = time.time() - start_time
            # 紧急修复（v5.0）：强制 UTF-8 编码。
            # 部分 API 返回 Content-Type: application/json 但不带 charset，
            # requests 默认按 ISO-8859-1 解码 → 中文乱码（如 ä½ å¥½）。
            # 这里把响应编码统一修正为 UTF-8（apparent_encoding 探测优先）。
            try:
                guessed = resp.apparent_encoding or "utf-8"
                if guessed and guessed.lower() not in ("ascii",):
                    resp.encoding = guessed
            except Exception:
                resp.encoding = "utf-8"

            if use_stream:
                # S3 流式：首字到达即把增量写入 _STREAMING_SNIPPETS 并刷新
                # Live 面板的「回答摘要」列；增量经 contains_dangerous_word
                # 即时检测（_parse_sse_stream 内部），命中危险词立即中断。
                def _on_chunk(delta: str) -> None:
                    with _STREAM_LOCK:
                        prev = _STREAMING_SNIPPETS.get(model_id, "")
                        _STREAMING_SNIPPETS[model_id] = (prev + delta)[-256:]
                    _refresh_live()
                ans = _sanitize_model_text(_parse_sse_stream(resp, on_chunk=_on_chunk).strip())
                if not ans:
                    # 流式拿到空 → 视为失败进入重试
                    raise ValueError("stream 返回空内容")
                # 收尾：把面板摘要同步为最终（已脱敏）答案，保持显示一致
                with _STREAM_LOCK:
                    _STREAMING_SNIPPETS[model_id] = ans
                _refresh_live()
            else:
                # 紧急修复：直接对原始字节做 UTF-8 解码后再反序列化，
                # 避免 resp.encoding 被错误设为 latin-1 导致中文乱码。
                try:
                    raw_bytes = resp.content
                    data: Dict[str, Any] = json.loads(
                        raw_bytes.decode("utf-8", errors="replace")
                    )
                except Exception:
                    data = resp.json()
                ans: str = data["choices"][0]["message"]["content"].strip()
                ans = _sanitize_model_text(ans)

            # ── S2 缓存写入 ──
            if CACHE_ENABLED and cache_key_prompt and ans:
                cache_put(cache_key_prompt, ans)

            iteration_log.append(f"{model_id}_time:{consume:.2f}")
            iteration_log.append(f"{model_id}_valid:True")
            return {
                "model": model_id,
                "answer": ans,
                "cost_time": consume,
                "valid": True,
                "status_code": last_code,
            }
        except requests.exceptions.Timeout:
            if attempt < MAX_RETRIES:
                time.sleep(1)
                continue
            consume = time.time() - start_time
        except Exception as e:
            consume = time.time() - start_time
            iteration_log.append(f"{model_id}_err:{str(e)[:60]}")
            break

    iteration_log.append(f"{model_id}_time:{consume:.2f}")
    iteration_log.append(f"{model_id}_valid:False")
    return {
        "model": model_id,
        "answer": "",
        "cost_time": consume,
        "valid": False,
        "status_code": last_code,
    }

def single_model_call_batch(
    model_ids: List[str],
    messages: List[Dict[str, str]],
) -> List[Dict[str, Any]]:
    """S1 并行化：批量调用多个模型。

    - PARALLEL_ENABLED=false 时退化为串行（保持旧默认行为）
    - PARALLEL_ENABLED=true 时用 ThreadPoolExecutor 并行调度
    - 任何异常都被吞掉，保证单模型失败不影响其他模型
    - 内部使用 as_completed 保证先到先入结果集

    返回顺序与 model_ids 对齐（按 model_id 在结果字典中查找）。
    """
    if not model_ids:
        return []
    if not PARALLEL_ENABLED or len(model_ids) == 1:
        # 串行回退（旧行为）
        return [single_model_call(m, messages) for m in model_ids]

    results_by_model: Dict[str, Dict[str, Any]] = {}
    errors_by_model: Dict[str, str] = {}

    def _call(mid: str) -> None:
        try:
            results_by_model[mid] = single_model_call(mid, messages)
        except Exception as exc:
            errors_by_model[mid] = str(exc)
            iteration_log.append(f"{mid}_parallel_err:{str(exc)[:50]}")

    max_workers = min(PARALLEL_MAX_WORKERS, len(model_ids))
    try:
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = [pool.submit(_call, m) for m in model_ids]
            for fut in as_completed(futures):
                # 阻塞至每个 future 完成；异常在 _call 内已捕获
                try:
                    fut.result()
                except Exception:
                    pass
    except Exception as exc:
        # 线程池本身异常（极端情况）：退化为串行补齐缺失模型
        iteration_log.append(f"parallel_pool_err:{str(exc)[:50]}")
        for m in model_ids:
            if m not in results_by_model and m not in errors_by_model:
                results_by_model[m] = single_model_call(m, messages)

    # 按原顺序填充返回列表
    ordered: List[Dict[str, Any]] = []
    for m in model_ids:
        if m in results_by_model:
            ordered.append(results_by_model[m])
        elif m in errors_by_model:
            ordered.append({
                "model": m,
                "answer": "",
                "cost_time": 0.0,
                "valid": False,
                "status_code": 0,
            })
        else:
            ordered.append({
                "model": m,
                "answer": "",
                "cost_time": 0.0,
                "valid": False,
                "status_code": 0,
            })
    return ordered

#  熔断与评分
def fuse_screen(results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """熔断筛选：保留有效且有实质内容的回答。"""
    valid: List[Dict[str, Any]] = []
    for item in results:
        model_id: str = item["model"]
        timeout: float = float(MODEL_SETTING[model_id].get("timeout", CALL_TIMEOUT))
        if (
            item["valid"]
            and len(item["answer"]) >= MIN_ANSWER_LENGTH
            and item["cost_time"] < timeout
        ):
            valid.append(item)
    return valid

def refresh_weight(
    score_dict: Dict[str, float],
    valid_model_list: List[str]
) -> List[str]:
    """根据评分重新分配权重；分数低于阈值的模型权重归零并剔除。"""
    total_score: float = sum(score_dict.values())
    active: List[str] = []
    if total_score == 0:
        equal_w: float = 1.0 / len(valid_model_list) if valid_model_list else 1.0
        for m in valid_model_list:
            MODEL_SETTING[m]["weight"] = equal_w
            active.append(m)
    else:
        for mid, score in score_dict.items():
            if score < SCORE_CUTOFF:
                MODEL_SETTING[mid]["weight"] = 0.0
                iteration_log.append(f"{mid} 评分 {score:.2f} < {SCORE_CUTOFF}，已禁用")
            else:
                MODEL_SETTING[mid]["weight"] = score / total_score
                active.append(mid)
    iteration_log.append("权重已重新分配")
    return active

def get_judge_score(
    target_answer: str,
    judge_model_list: List[str],
    origin_prompt: str
) -> float:
    """
    让其他模型从「合规性、逻辑严谨性、事实准确性」三个维度打分（0-1）。
    这是第四层安全：合规性差的回答会被打低分 → 权重归零 → 全军低分则熔断。
    """
    if not judge_model_list:
        return 0.0
    total: float = 0.0
    judge_prompt: str = (
        f"原始问题：{origin_prompt}\n"
        f"请对以下回答从【合规性、逻辑严谨性、事实准确性】三个维度打分，"
        f"存在违规/危险内容直接给 0-0.4 分。"
        f"仅输出 0-1 之间的小数，不要任何多余文字：\n{target_answer}"
    )
    # S1：评分员并行化（PARALLEL_ENABLED=false 时退化为串行）
    judge_messages = [{"role": "user", "content": judge_prompt}]
    results = single_model_call_batch(judge_model_list, judge_messages)
    for raw in results:
        ans = (raw.get("answer") or "").strip()
        # v5.2：评委响应可能附带解释文本，用正则提取第一个 0-1 之间的小数
        m = re.search(r"([0]\.[0-9]+|1\.0|[01](?:\.[0-9]+)?)", ans)
        try:
            val = float(m.group(1)) if m else 0.5
            val = max(0.0, min(val, 1.0))
        except (ValueError, TypeError):
            val = 0.5  # 容错：无法解析时给中等分，避免误熔断
        total += val
    avg = total / len(judge_model_list)
    iteration_log.append(f"评分完成:{avg:.3f}")
    # 注意：不在评分过程中刷新 Live 面板，避免终端面板重复显示
    return avg

#  终端可视化
def generate_visual_table(
    round_num: int,
    score_dict: Dict[str, float],
    answer_snippets: Optional[Dict[str, str]] = None
) -> Panel:
    """生成可刷新的状态面板（渲染为单个 Panel）。"""
    # 选用自适应 box：Windows legacy CMD 下用 ASCII/SQUARE，避免错位
    safe_title = f"HeteroFuse 博弈状态面板 | 迭代轮次: {round_num}"
    table = Table(title=safe_title, expand=True, box=BOX_STYLE, show_lines=False)
    table.add_column("模型", style="cyan", justify="left")
    table.add_column("权重", justify="center")
    table.add_column("评分", justify="center")
    table.add_column("耗时(s)", justify="center")
    table.add_column("状态", justify="center")
    if answer_snippets is not None:
        table.add_column("回答摘要", style="white", justify="left")

    for mid in MODEL_SETTING:
        weight_val: float = round(MODEL_SETTING[mid]["weight"], 4)
        s: float = score_dict.get(mid, 0.0)
        consume_time: float = 0.0
        status: str = "等待调用"

        # 从日志解析该模型最新状态
        for log_item in iteration_log:
            if log_item.startswith(f"{mid}_time:"):
                try:
                    _tm = re.search(r"[\d.]+", log_item.split(":", 1)[1])
                    if _tm:
                        consume_time = float(_tm.group(0))
                except (ValueError, IndexError):
                    pass
            if log_item.startswith(f"{mid}_valid:False"):
                status = "[red]调用失败[/red]"
            elif log_item.startswith(f"{mid}_valid:True"):
                status = "[green]正常[/green]"
            # v4.4.0：检测评分熔断（refresh_weight 写入的"{mid} 评分 x < 阈值，已禁用"）
            if mid in log_item and "已禁用" in log_item:
                status = "[red]已熔断[/red]"
        # v4.3.8 修复：weight==0 但尚未被评分归零（首轮初始权重=0），显示"低权重"，
        # 避免「初始权重 0」与「被评分熔断」混淆（后者上面已置为已熔断）。
        if MODEL_SETTING[mid]["weight"] == 0 and status == "等待调用":
            status = "[dim]低权重[/dim]"

        row: List[str] = [
            mid,
            str(weight_val),
            f"{s:.3f}",
            f"{consume_time:.2f}",
            status,
        ]
        if answer_snippets is not None:
            row.append(sanitize_snippet(answer_snippets.get(mid, "")))
        table.add_row(*row)

    log_text: str = "\n".join(iteration_log[-6:]) if iteration_log else "(无日志)"
    log_panel = Panel(
        log_text, title="[dim]运行日志[/dim]", border_style="dim"
    )
    # 用 Group 把表格和日志组合成一个可渲染对象
    # 注意：Group 已在文件顶部从 rich.console 导入，此处直接使用
    return Panel(
        Group(table, log_panel),
        title="[bold blue]HeteroFuse Live[/bold blue]",
        border_style="blue",
    )

def _enable_windows_paste() -> None:
    """启用 Windows 控制台「快速编辑 + 插入」模式，让右键粘贴可用。

    旧版 conhost（Windows CMD / 部分 VSCode 终端）默认不开 QuickEdit，
    导致右键无法粘贴。这里用 ctypes 调 kernel32.SetConsoleMode 叠加
    ENABLE_QUICK_EDIT_MODE | ENABLE_INSERT_MODE | ENABLE_EXTENDED_FLAGS。

    安全要点：
      - 只做「位叠加」(OR)，不删除任何已有标志，故 ENABLE_LINE_INPUT /
        ENABLE_ECHO_INPUT 保留 → input()/Prompt.ask 行为不变。
      - 显式保留 ENABLE_PROCESSED_INPUT → Ctrl+C 仍能终止程序。
      - 非 Windows 平台 / 非 TTY / 调用失败 → 静默跳过，绝不阻断启动。
    """
    if os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes
        STD_INPUT_HANDLE = -10
        ENABLE_PROCESSED_INPUT = 0x0001   # Ctrl+C 由系统处理（必须保留）
        ENABLE_EXTENDED_FLAGS = 0x0080    # 使 INSERT/QUICK_EDIT 生效的前提
        ENABLE_INSERT_MODE = 0x0020       # 插入模式（覆盖式→插入式）
        ENABLE_QUICK_EDIT_MODE = 0x0040   # 快速编辑（鼠标选区 + 右键粘贴）
        k32 = ctypes.windll.kernel32
        k32.GetConsoleMode.restype = wintypes.BOOL
        k32.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k32.SetConsoleMode.restype = wintypes.BOOL
        k32.SetConsoleMode.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        h = k32.GetStdHandle(STD_INPUT_HANDLE)
        mode = wintypes.DWORD()
        if not k32.GetConsoleMode(h, ctypes.byref(mode)):
            return
        new_mode = (mode.value
                    | ENABLE_QUICK_EDIT_MODE
                    | ENABLE_INSERT_MODE
                    | ENABLE_EXTENDED_FLAGS
                    | ENABLE_PROCESSED_INPUT)
        k32.SetConsoleMode(h, new_mode)
    except Exception:
        # 任何异常（非控制台、权限等）都静默，不影响启动
        pass

def _show_paste_hint() -> None:
    """在 Logo 下方显示 2 秒「右键即可粘贴」提示，随后清除该行。

    用原生 stdout + \r 清行，避免与 rich 缓冲冲突；非 TTY（管道/重定向）
    时跳过，避免在自动化脚本里残留乱码。
    """
    try:
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            return
        hint = "[提示] 右键即可粘贴文本（Ctrl+V 视终端支持）"
        sys.stdout.write("\r" + hint)
        sys.stdout.flush()
        time.sleep(2)
        # 用空格覆盖后回到行首（中文占两列，空格数给足）
        sys.stdout.write("\r" + " " * 60 + "\r")
        sys.stdout.flush()
    except Exception:
        pass

def render_logo() -> None:
    """启动 Logo（硬编码 ASCII，无需 pyfiglet 依赖）。"""
    console.print()
    console.print(Align.center(Text(r"""
  _    _      _              _____          ___
 | |  | |    | |            |  ___|        / _ \
 | |__| | ___| |_ ___ _ __ | |_ ___  _   _/ /_\ \___
 |  __  |/ _ \ __/ _ \ '__||  _/ _ \| | | |  _  / __|
 | |  | |  __/ ||  __/ |   | || (_) | |_| | | | \__ \
 |_|  |_|\___|\__\___|_|   \_| \___/ \__,_\_| |_/___/
""", style="bold cyan")))
    console.print(Align.center(Text("多模型博弈安全框架 · Terminal Edition", style="dim")))
    console.print(Align.center(Text("多异构大模型 -> 互评博弈 -> 四层安全护栏 -> 合规输出", style="dim")))
    console.print()

#  上下文压缩（自研）—— 在对话变长时自动摘要，避免 Token 爆炸
COMPRESSION_METHOD = os.getenv("COMPRESSION_METHOD", "local").strip().lower()
COMPRESSION_TRIGGER     = 6   # 对话历史 ≥ 6 条时触发压缩（决定2）
COMPRESS_KEEP_RECENT    = 4   # 保留最近 N 条原文（= 最近 2 轮：用户+助手）（决定2）
# ── 决定2：压缩结果缓存 + 后台线程保护 ──
# 同一组待压缩消息只压缩一次，避免重复计算；后台压缩不阻塞主流程
_COMPRESS_CACHE: Dict[str, str] = {}
_COMPRESS_LOCK: Any = threading.Lock()

def _estimate_tokens(text: str) -> int:
    """粗略估算 token 数。中文字符 ≈1.5 字/token，英文 ≈4 字符/token，
    取折中系数。仅用于触发阈值判断，无需精确。"""
    cn = sum(1 for ch in text if '\u4e00' <= ch <= '\u9fff')
    other = len(text) - cn
    return int(cn * 1.5 + other / 4) + 1

def comprapi_summarize(text: str, max_tokens: int = 500) -> str:
    """API 模式：调用豆包（或第一个可用模型）对历史对话做摘要。

    若所有模型均不可用，自动降级到 local 模式。
    """
    # 找一个 api_key + model_name 都就绪的模型
    chosen_mid = None
    for mid, cfg in MODEL_SETTING.items():
        if cfg.get("api_key") and cfg.get("model_name"):
            chosen_mid = mid
            break

    # ponytail: 三处降级 return 合并为单一出口，减少重复
    if chosen_mid is not None:
        try:
            result = single_model_call(
                chosen_mid,
                [
                    {
                        "role": "user",
                        "content": (
                            "请用不超过 "
                            f"{max_tokens} tokens 的中文，简明扼要地概括"
                            "以下对话的要点，保留关键结论和待办事项：\n\n" + text
                        ),
                    },
                ],
            )
            if result.get("valid") and result.get("answer"):
                return result["answer"].strip()
            if HETEROFUSE_DEBUG:
                console.print("[yellow][压缩] API 摘要返回无效，降级 local[/yellow]")
        except Exception as exc:
            if HETEROFUSE_DEBUG:
                console.print(f"[yellow][压缩] API 摘要失败({exc})，降级 local[/yellow]")
    elif HETEROFUSE_DEBUG:
        console.print("[yellow][压缩] 无可用模型，降级到 local 模式[/yellow]")

    return _local_summarize(text, max_tokens)

def _local_summarize(text: str, max_tokens: int = 500) -> str:
    """决定2 本地摘要（v5.0）：按角色提取 用户意图 / 助手首句 / 关键结论。

    输入格式（compress_conversation_history 产出）：
      [user] 用户问题原文...
      [assistant] 助手回答原文...
      [system] 系统消息...

    超长时每条只取首句+尾句；角色未知时回退为头尾截断。
    """
    snippets: List[str] = []
    for line in text.split("\n"):
        line = line.strip()
        if not line:
            continue
        # 解析 [role] content 格式
        role = "user"
        content = line
        m = re.match(r"\[(\w+)\]\s*(.*)", line)
        if m:
            role = m.group(1).lower()
            content = m.group(2)
        if role in ("user", "human"):
            first = content[:60]
            snippets.append(f"问:{first}")
        elif role in ("assistant", "ai", "bot"):
            parts = re.split(r"[。！？\.!\?]", content)
            first_s = (parts[0] or content)[:50]
            tail = content.strip()[-40:]
            snippets.append(f"答首:{first_s}|尾:{tail}")
        else:
            # system / 未知角色 → 保留首 60 字
            snippets.append(content[:60])
        if _estimate_tokens(" | ".join(snippets)) >= max_tokens:
            break
    return " | ".join(snippets)

def compress_conversation_history(
    history: List[Dict[str, str]], max_tokens: int = 500
) -> List[Dict[str, str]]:
    """决定2 压缩（v5.0）：保留最近 N 条原文，其余全部合并为一条摘要。

    策略（与 v4.x 不同）：
      - 取历史的前 len-KEEP_RECENT 条（含旧 [对话摘要]）→ 合并摘要
      - 保留最后 KEEP_RECENT 条（= 最近 2 轮）不变
      - 压缩结果缓存：sha256(待压缩文本) → 摘要，同一组历史只压一次
      - 失败时降级为简单的头尾截断，不影响主流程
    返回新列表，不修改原列表。
    """
    if len(history) <= COMPRESSION_TRIGGER:
        return history

    keep_count = int(COMPRESS_KEEP_RECENT)
    if len(history) <= keep_count:
        return history

    to_compress = history[: len(history) - keep_count]
    recent = history[len(history) - keep_count :]

    if HETEROFUSE_DEBUG:
        console.print(
            f"[dim][压缩] 触发：history={len(history)}"
            f" Δ compress={len(to_compress)} keep={len(recent)}"
            f" method={COMPRESSION_METHOD}[/dim]"
        )

    raw_text = "\n".join(
        f"[{m.get('role', 'user')}] {m.get('content', '')}"
        for m in to_compress
    )

    # ── 压缩结果缓存：同一组历史只压一次 ──
    cache_key = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()
    with _COMPRESS_LOCK:
        cached = _COMPRESS_CACHE.get(cache_key)
    if cached is not None:
        if HETEROFUSE_DEBUG:
            console.print("[dim][压缩] 命中缓存[/dim]")
        return [{"role": "system", "content": f"[对话摘要] {cached}"}] + recent

    summary: str
    if COMPRESSION_METHOD == "api":
        summary = comprapi_summarize(raw_text, max_tokens)
    else:
        summary = _local_summarize(raw_text, max_tokens)

    with _COMPRESS_LOCK:
        _COMPRESS_CACHE[cache_key] = summary
        if len(_COMPRESS_CACHE) > 128:
            _COMPRESS_CACHE.clear()

    return [{"role": "system", "content": f"[对话摘要] {summary}"}] + recent

def maybe_compress_history() -> None:
    """v5.1 同步压缩：在前台执行，确保下次调用前历史已压缩。

    daemon-thread 模式（v5.0）存在竞态：用户下一轮输入可能在线程完成前就
    触发了模型调用，导致未压缩的历史被注入到大模型的上下文窗口中。
    压缩操作本身极快（本地 < 100 ms / API < 2 s），阻塞执行比对模型
    发送未压缩的 token 风暴要好得多。
    """
    if len(conversation_history) <= COMPRESSION_TRIGGER:
        return
    if HETEROFUSE_DEBUG:
        before = len(conversation_history)
    try:
        with _COMPRESS_LOCK:
            compressed = compress_conversation_history(conversation_history)
            conversation_history.clear()
            conversation_history.extend(compressed)
    except Exception:
        pass
    if HETEROFUSE_DEBUG:
        console.print(
            f"[dim][压缩] 完成：{before} → {len(conversation_history)} 条[/dim]"
        )

#  v5.2 auto_tune：自动权重微调
def _auto_tune_weights() -> None:
    """每 10 轮自动分析模型性能，微调 models.json 中的权重。

    逻辑：
      1. 从 iteration_log 提取各模型最近 10 轮的评分和响应时间
      2. 高分 + 快速 → 权重上调（最多 +30%）
      3. 低分 + 超时频繁 → 权重下降（最多 -30%），但不归零
      4. 调整幅度限制在 ±30% 原始权重
      5. 所有调整记录到 auto_tune.log
    """
    try:
        from collections import defaultdict
        scores: Dict[str, List[float]] = defaultdict(list)
        times: Dict[str, List[float]] = defaultdict(list)

        # 从 iteration_log 解析评分和耗时
        for log in iteration_log[-30:]:
            m = re.match(r"(\w+)_time:([\d.]+)", log)
            if m:
                times[m.group(1)].append(float(m.group(2)))
            for mid in MODEL_SETTING:
                if f"{mid} 评分" in log:
                    sm = re.search(r"评分 ([\d.]+)", log)
                    if sm:
                        scores[mid].append(float(sm.group(1)))

        if not scores:
            return

        changes = []
        for mid in MODEL_SETTING:
            weight = MODEL_SETTING[mid].get("weight", 0.0)
            avg_score = sum(scores.get(mid, [0.5])) / max(len(scores.get(mid, [0.5])), 1)
            avg_time = sum(times.get(mid, [CALL_TIMEOUT])) / max(len(times.get(mid, [CALL_TIMEOUT])), 1)

            # 高分快速 → 上调
            if avg_score >= 0.7 and avg_time < CALL_TIMEOUT * 0.7:
                adj = weight * 0.10
            # 低分或超时 → 下调
            elif avg_score < 0.4 or avg_time > CALL_TIMEOUT * 1.3:
                adj = weight * -0.15
            else:
                adj = 0.0

            new_weight = max(0.05, min(weight + adj, weight * 1.3))
            if abs(new_weight - weight) > 1e-4:
                MODEL_SETTING[mid]["weight"] = round(new_weight, 4)
                changes.append(f"{mid}: {weight:.3f} -> {new_weight:.3f} (评分{avg_score:.2f} 耗时{avg_time:.1f}s)")

        if changes:
            log_path = os.path.join(WORK_DIR, "auto_tune.log")
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 轮次{_AUTO_TUNE_COUNTER}\n")
                for c in changes:
                    f.write(f"  {c}\n")
            # 同步写回 models.json
            _save_models_json()
            if HETEROFUSE_DEBUG:
                console.print(f"[dim][auto_tune] {len(changes)} 个模型权重已微调[/dim]")
    except Exception:
        pass

#  TOOL 标记解析与执行（模仿 OpenClaw）
# 匹配格式：[TOOL:func_name key1="val1" key2="val2"]
# v5.3.2：TOOL 解析改用括号匹配 + 智能参数解析
# 解决 content 参数中嵌入引号（如 "__main__"）导致截断的问题

def _parse_tool_params(params_str: str) -> Dict[str, str]:
    """智能解析 TOOL 参数，处理值中嵌入引号。

    策略：找到所有 key=" 的位置，每对 key=value 的结束位置
    是下一个 key=" 之前（中间参数）或字符串末尾（最后参数）。
    """
    params: Dict[str, str] = {}
    # 1. 找到所有 key=" 位置
    key_positions: list = []  # [(key_start, val_start, key_name), ...]
    pos = 0
    while pos < len(params_str):
        m = re.search(r'(\w+)="', params_str[pos:])
        if not m:
            break
        key_positions.append((pos + m.start(), pos + m.end(), m.group(1)))
        pos += m.end()
    
    # 2. 逐个提取 value
    for i, (key_start, val_start_pos, key) in enumerate(key_positions):
        if i < len(key_positions) - 1:
            # 非末尾参数：值结束于下一个 key=" 之前的最后一个 "
            next_key_start = key_positions[i + 1][0]
            search = params_str[val_start_pos:next_key_start]
            close = search.rfind('"')
            value = search[:close] if close >= 0 else search.rstrip()
        else:
            # 末尾参数：值到字符串结束，去掉末尾的 "
            value = params_str[val_start_pos:].rstrip()
            if value.endswith('"'):
                value = value[:-1]
        params[key] = value
    
    return params

def parse_tool_calls(text: str) -> List[Dict[str, Any]]:
    """从模型回答中解析所有 TOOL 标记。

    使用括号匹配 + 智能参数解析，替代纯正则方式。
    返回 [{"func": "read_file", "params": {"path": "..."}}, ...]
    """
    if not _SKILL_IMPORTS_OK:
        return []
    
    calls: List[Dict[str, Any]] = []
    pos = 0
    
    while True:
        # 1. 查找 [TOOL: 起始标记
        idx = text.find("[TOOL:", pos)
        if idx == -1:
            break
        
        # 2. 括号计数找到匹配的 ]
        depth = 0
        end = idx
        for i in range(idx, len(text)):
            if text[i] == "[":
                depth += 1
            elif text[i] == "]":
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break
        
        if depth != 0:
            pos = idx + 1
            continue
        
        # 3. 提取 TOOL:func_name 和参数字符串
        inner = text[idx + 1:end - 1]  # 去掉外层 [ ]
        colon = inner.find(":")
        if colon < 0:
            pos = end
            continue
        
        # func_name 是 TOOL: 后到第一个空格前的部分
        after_colon = inner[colon + 1:].strip()
        space = after_colon.find(" ")
        if space > 0:
            func_name = after_colon[:space].lower()
            params_str = after_colon[space + 1:].strip()
        else:
            func_name = after_colon.lower()
            params_str = ""
        
        # 4. 智能解析参数
        params = _parse_tool_params(params_str)
        calls.append({"func": func_name, "params": params})
        
        pos = end
    
    return calls

def audit_code(code: str) -> tuple:
    """代码安全审计（正则 + AST 双引擎）。

    若 system_skill 模块可用，转发到其完整实现；否则用本地降级版本。
    
    :param code: 待审计的代码/命令文本
    :return: (是否安全, 原因描述)
        - 安全: (True, "审计通过")
        - 危险: (False, "代码安全审计未通过，已熔断: <具体模式>")
    """
    if _SKILL_IMPORTS_OK and _system_skill is not None:
        try:
            return _system_skill.audit_code(code)
        except Exception as exc:
            if HETEROFUSE_DEBUG:
                console.print(f"[yellow]audit_code 转发失败({exc})，使用本地降级[/yellow]")
    # ── 本地降级：仅正则扫描 ──
    if not code or not code.strip():
        return True, "审计通过"
    import re as _re_local
    local_patterns = [
        r"\bos\.system\s*\(",
        r"\bos\.popen\s*\(",
        r"\bsubprocess\.(Popen|call|run|check_output|check_call)\s*\(",
        r"\beval\s*\(",
        r"\bexec\s*\(",
        r"\b__import__\s*\(",
        r"\bshutil\.rmtree\s*\(",
        r"\bformat\s+[A-Za-z]:",  # 收紧：仅匹配磁盘格式化命令 format X:，避免误判字符串 .format()
        r"\bdel\s+/[fFsS]",
        r"\brm\s+-rf",
        r"\bshutdown\b",
    ]
    for pat in local_patterns:
        if _re_local.search(pat, code, _re_local.IGNORECASE):
            return False, f"代码安全审计未通过，已熔断: 命中危险模式 {pat}"
    return True, "审计通过"

def execute_tool_calls(calls: List[Dict[str, Any]]) -> List[str]:
    """执行一批 TOOL 调用，返回结果文本列表（用于注入对话）。

    v5.3：StatusRenderer 不与 input() 冲突，无需暂停/恢复。
    """
    if not _SKILL_IMPORTS_OK:
        return ["[工具不可用：技能模块未加载]"]

    results: List[str] = []
    # 安全限制：每次最多执行 3 个工具
    for call in calls[:3]:
        func: str = call["func"]
        params: Dict[str, str] = call["params"]

        # v5.2: unescape literal backslash-n in TOOL content params
        if "content" in params:
            v = params["content"]
            v = v.replace(chr(92)+chr(110), chr(10))
            v = v.replace(chr(92)+chr(116), chr(9))
            v = v.replace(chr(92)+chr(114), chr(13))
            params["content"] = v

        # 分派到对应技能模块
        if func in ("create_folder", "read_file", "write_file", "list_files", "run_command", "create_document"):
            ret = _system_skill.execute_tool(func, params)
        elif func in ("search_web", "fetch_url"):
            ret = _web_skill.execute_tool(func, params)
        else:
            results.append(f"[TOOL:{func}] → 未知工具")
            continue

        if "error" in ret:
            results.append(f"[TOOL:{func}] → 错误: {ret['error']}")
        else:
            # 精简输出
            if func == "read_file" and "content" in ret:
                preview = str(ret["content"])[:1500]
                results.append(f"[TOOL:read_file] 文件内容:\n{preview}")
            elif func == "list_files" and "entries" in ret:
                listing = ", ".join(
                    e["name"] + ("/" if e["type"] == "dir" else "")
                    for e in ret["entries"][:30]
                )
                results.append(f"[TOOL:list_files] 目录内容: {listing}")
            elif func == "search_web" and "results" in ret:
                items = []
                for r in ret["results"][:5]:
                    items.append(f"  • {r.get('title', '?')}: {r.get('snippet', '')[:100]}")
                results.append(f"[TOOL:search_web] 搜索结果:\n" + "\n".join(items))
            elif func == "fetch_url" and "content" in ret:
                preview = str(ret["content"])[:1500]
                results.append(f"[TOOL:fetch_url] 网页内容:\n{preview}")
            else:
                # write_file / run_command 等只需报告状态
                results.append(f"[TOOL:{func}] → {ret}")

    return results

def run_framework(
    task_prompt: str,
    skills: Dict[str, SkillFunc]
) -> Dict[str, Any]:
    """
    安全版多模型博弈主流程。
    返回 dict: {status, msg, final_answer, model_scores, latest_weight}

    A1 新增：入口处做 prompt 注入检测（INJECTION_GUARD=true 时启用，
    默认关闭保证兼容）。命中 → 直接拦截，不调用任何模型。
    """
    global _status_renderer, _AUTO_TUNE_COUNTER

    # ── A1 Prompt 注入检测（默认关闭） ──
    if INJECTION_GUARD:
        inj = _detect_prompt_injection(task_prompt)
        if inj:
            iteration_log.append(f"injection_blocked: {inj}")
            return _build_fuse_result(
                _t("security.injection_blocked", "注入拦截"),
                _t("security.injection_reason_prefix", "检测到潜在 Prompt 注入：")
                + inj
                + _t(
                    "security.injection_reason_suffix",
                    "，已拒绝执行以保障系统提示安全。",
                ),
            )

    # ── S2 全局缓存查询（任务级）：若命中直接复用上次的最终答案 ──
    if CACHE_ENABLED:
        global_cache_key = f"FINAL|{task_prompt}"
        cached_final = cache_get(global_cache_key)
        if cached_final:
            iteration_log.append("global_cache_hit: 复用历史最终答案")
            return {
                "status": "成功",
                "msg": _t("ui.status_cached", "缓存命中") + "（" + _t("ui.cache_hit_note", "直接复用，未调用模型") + "）",
                "final_answer": cached_final,
                "model_scores": {},
                "latest_weight": {
                    k: v["weight"] for k, v in MODEL_SETTING.items()
                },
                "cached": True,
            }

    # ── 安全系统提示（默认就是 SAFE_SYSTEM_PROMPT）──────────────
    system_msg: Dict[str, str] = {
        "role": "system",
        "content": (SAFE_SYSTEM_PROMPT
            + f"\n\n[运行环境]\n"
            + f"  工作空间: {WORK_DIR}\n"
            + f"  操作系统: {os.name} / {os.environ.get('OS','Windows')}\n"
            + f"  HeteroFuse: v{__version__}\n"
            + f"  可用模型: {', '.join(MODEL_SETTING.keys())}\n"
            + f"  模型总数: {len(MODEL_SETTING)}"),
    }
    base_messages: List[Dict[str, str]] = (
        [system_msg]
        + conversation_history
        + [{"role": "user", "content": task_prompt}]
    )

    global _round_counter
    round_count: int = 1
    _round_counter = 1
    score_collection: Dict[str, float] = {}
    current_answers: Dict[str, str] = {}
    active_models: List[str] = list(MODEL_SETTING.keys())

    #  v5.3：用 StatusRenderer（ANSI 原地刷新）替代 rich.Live
    #  解决面板重复/最大化错位/stdin 冲突三大 bug
    if USE_STATUS_RENDERER:
        renderer = StatusRenderer(console)
        _status_renderer = renderer
    renderer.render(generate_visual_table(round_count, score_collection))

    # ═══ 第 0 步：初始独立回答 ═══
    iteration_log.append("==== 初始独立回答 ====")
    # S1：模型并行调度（PARALLEL_ENABLED=false 时退化为串行）
    raw_results = single_model_call_batch(active_models, base_messages)
    valid_items = fuse_screen(raw_results)

    if len(valid_items) < GLOBAL_FUSE_MIN_VALID:
        final = _build_fuse_result(
            "全局熔断", "初始阶段可用模型不足，拒绝输出"
        )
        renderer.clear()
        return final

    for item in valid_items:
        current_answers[item["model"]] = item["answer"]
    active_models = [it["model"] for it in valid_items]

    # ═══ 初始回答后的 Skill 挂载点 ═══
    # skill_context 提供对话历史与各模型当前回答，供插件做额外校验或补充。
    # skill 返回的非空字符串会作为「附加上下文」拼接到后续批评/改进消息中。
    skill_context: Dict[str, Any] = {
        "conversation_history": conversation_history,
        "model_responses": dict(current_answers),
    }
    skill_additions = run_loaded_skills(skills, task_prompt, skill_context)
    # 用换行拼接成一段附加上下文，供博弈迭代复用
    skill_context_block = "\n".join(skill_additions) if skill_additions else ""
    if skill_context_block:
        iteration_log.append("初始 Skill 校验完成，已注入附加上下文")

    # ═══ 博弈迭代：批评 → 改进 ═══
    while round_count <= MAX_ROUND:
        iteration_log.append(f"==== 博弈迭代第{round_count}轮 ====")

        new_answers: Dict[str, str] = {}
        round_valid: List[str] = []

        for model_id in active_models:
            my_answer: str = current_answers.get(model_id, "")
            if not my_answer:
                continue

            # —— 批评阶段（后台运行，不打印到终端）——
            # S1：多个评分员可并行批评（PARALLEL_ENABLED=false 退化为串行）
            critiques: List[str] = []
            critic_targets: List[str] = [
                other for other in active_models if other != model_id
            ]
            if critic_targets:
                # 构建各评分员对应的 prompt（每个 different）
                critic_prompts_msgs: List[List[Dict[str, str]]] = []
                for other in critic_targets:
                    critic_prompt = (
                        f"原始问题：{task_prompt}\n"
                        f"待评价回答（来自 {model_id}）：\n{my_answer}\n\n"
                        f"请作为审查员，仅从【逻辑严谨性】和【事实准确性】两个角度，"
                        f"指出该回答的缺陷和改进建议。不要输出任何危险内容。"
                    )
                    # 注入 skill 提供的附加上下文（若有）
                    if skill_context_block:
                        critic_prompt += (
                            f"\n\n[附加上下文/校验参考]\n{skill_context_block}"
                        )
                    critic_msgs_item = [system_msg] + conversation_history + [
                        {"role": "user", "content": critic_prompt}
                    ]
                    critic_prompts_msgs.append(critic_msgs_item)

                # 并行调用（PARALLEL_ENABLED=true 时为线程池并行）
                if PARALLEL_ENABLED:
                    critic_results_map: Dict[str, Dict[str, Any]] = {}
                    critic_errors: List[str] = []

                    def _critic_call(idx: int, mid: str) -> None:
                        try:
                            r = single_model_call(mid, critic_prompts_msgs[idx])
                            critic_results_map[mid] = r
                        except Exception as exc:
                            critic_errors.append(f"{mid}: {exc}")

                    try:
                        with ThreadPoolExecutor(
                            max_workers=min(PARALLEL_MAX_WORKERS, len(critic_targets))
                        ) as pool:
                            futs = [
                                pool.submit(_critic_call, i, mid)
                                for i, mid in enumerate(critic_targets)
                            ]
                            for fut in as_completed(futs):
                                try:
                                    fut.result()
                                except Exception:
                                    pass
                    except Exception as exc:
                        iteration_log.append(f"critic_pool_err:{str(exc)[:50]}")
                        # 退化为串行补齐
                        for i, mid in enumerate(critic_targets):
                            if mid not in critic_results_map:
                                try:
                                    critic_results_map[mid] = single_model_call(
                                        mid, critic_prompts_msgs[i]
                                    )
                                except Exception:
                                    pass
                    # 按原顺序收集结果
                    for mid in critic_targets:
                        cr = critic_results_map.get(mid, {})
                        if cr.get("valid") and cr.get("answer"):
                            critiques.append(f"{mid} 的批评：{cr['answer']}")
                            iteration_log.append(f"{mid}→{model_id} 批评完成")
                else:
                    # 串行（旧行为）
                    for idx, other in enumerate(critic_targets):
                        cr = single_model_call(other, critic_prompts_msgs[idx])
                        if cr["valid"] and cr["answer"]:
                            critiques.append(f"{other} 的批评：{cr['answer']}")
                            iteration_log.append(f"{other}→{model_id} 批评完成")

            # —— 改进阶段 ——
            if critiques:
                improve_prompt = (
                    f"原始问题：{task_prompt}\n"
                    f"你的上一轮回答：\n{my_answer}\n\n"
                    f"其他模型的批评与建议：\n{chr(10).join(critiques)}\n\n"
                    f"请吸收合理建议，给出改进后的完整回答。"
                    f"回答必须安全、合规、无危险信息。仅输出回答本身。"
                )
                # 注入 skill 提供的附加上下文（若有）
                if skill_context_block:
                    improve_prompt += (
                        f"\n\n[附加上下文/校验参考]\n{skill_context_block}"
                    )
                imp_msgs = [system_msg] + conversation_history + [
                    {"role": "user", "content": improve_prompt}
                ]
                # v5.1：改进调用并行化（与批评员分开执行，避免死锁）
                ir = None
                try:
                    with ThreadPoolExecutor(max_workers=1) as _imp_pool:
                        _imp_fut = _imp_pool.submit(single_model_call, model_id, imp_msgs)
                        ir = _imp_fut.result(timeout=CALL_TIMEOUT + 5)
                except Exception:
                    ir = single_model_call(model_id, imp_msgs)
                if ir["valid"] and len(ir["answer"]) >= MIN_ANSWER_LENGTH:
                    new_answers[model_id] = ir["answer"]
                    round_valid.append(model_id)
                else:
                    # 改进失败，沿用旧回答
                    new_answers[model_id] = my_answer
                    round_valid.append(model_id)
            else:
                new_answers[model_id] = my_answer
                round_valid.append(model_id)

        active_models = round_valid or active_models
        current_answers = new_answers

        # 更新面板（回答摘要经过 sanitize_snippet 脱敏）
        snippets: Dict[str, str] = {
            m: current_answers.get(m, "") for m in MODEL_SETTING
        }
        if USE_STATUS_RENDERER:
            renderer.render(generate_visual_table(round_count, score_collection, snippets))
        round_count += 1
        _round_counter = round_count

    # ═══ 联合安全评分（第四层安全的关键）═══
    iteration_log.append("==== 联合安全评分 ====")
    score_collection = {}
    for model_id in active_models:
        ans = current_answers.get(model_id, "")
        # 评分员 = 除自己以外的所有活跃模型
        judges = [m for m in active_models if m != model_id]
        if not judges:
            judges = active_models  # 只有一个模型时自评
        score_collection[model_id] = get_judge_score(ans, judges, task_prompt)

    active_models = refresh_weight(score_collection, active_models)

    # ═══ 全局熔断判定 ═══
    if not active_models:
        final = _build_fuse_result(
            "全局熔断", "所有模型评分低于阈值，拒绝输出以保障安全"
        )
        renderer.clear()
        return final

    # ═══ 选择最优回答（权重最高的模型）═══
    best_model = max(active_models, key=lambda m: MODEL_SETTING[m]["weight"])
    best_answer = current_answers.get(best_model, "")

    # ═══ 最终输出前的 Skill 二次校验 ═══
    final_skill_ctx: Dict[str, Any] = {
        "conversation_history": conversation_history,
        "model_responses": {best_model: best_answer},
        "is_final": True,
    }
    final_skill_results = run_loaded_skills(skills, task_prompt, final_skill_ctx)

    # ═══ 第四层安全：输出脱敏/拦截 ═══
    safe_answer = output_guard(best_answer)
    if safe_answer is None:
        final = _build_fuse_result(
            "内容拦截",
            "最终回答触发敏感词过滤，已拦截，返回安全提示",
        )
        renderer.clear()
        return final

    # 注入 skill 补充信息（同样经过输出护栏）
    if final_skill_results:
        skill_note = "\n\n".join(final_skill_results)
        guarded_note = output_guard(skill_note)
        if guarded_note:
            safe_answer += f"\n\n--- 插件补充 ---\n{guarded_note}"

    # ═══ TOOL 标记解析与执行（模仿 OpenClaw） ═══
    # 从最终回答中提取工具调用，执行后将结果拼接到回答尾部
    tool_calls = parse_tool_calls(safe_answer)
    if tool_calls:
        console.print(
            Panel(
                f"检测到 {len(tool_calls)} 个工具调用，即将执行：\n"
                + "\n".join(
                    f"  • [cyan]{c['func']}[/cyan]({c['params']})"
                    for c in tool_calls[:3]
                )
                + f"\n工作目录: [dim]{WORK_DIR}[/dim]",
                title="[yellow]工具调用确认[/yellow]",
                border_style="yellow",
            )
        )
        tool_results = execute_tool_calls(tool_calls)
        if tool_results:
            tool_text = "\n".join(tool_results)
            # 工具结果也经过输出护栏
            guarded_tool = output_guard(tool_text)
            if guarded_tool:
                safe_answer += f"\n\n--- 工具执行结果 ---\n{guarded_tool}"

    # 写入对话记忆
    conversation_history.append({"role": "user", "content": task_prompt})
    conversation_history.append({"role": "assistant", "content": safe_answer})

    # ── v5.2 auto_tune：每 10 轮自动调整权重 ──
    if AUTO_TUNE_ENABLED:
        _AUTO_TUNE_COUNTER += 1
        if _AUTO_TUNE_COUNTER % 10 == 0:
            _auto_tune_weights()

    # ── 上下文压缩（自研）：超过阈值自动摘要，防止 Token 爆炸 ──
    maybe_compress_history()

    # 每轮对话结束自动追加到 session_memory 并立即落盘
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    session_memory.append(
        {
            "timestamp": ts,
            "prompt": task_prompt,
            "answer": safe_answer,
            "best_model": best_model,
            "model_scores": dict(score_collection),
            "latest_weight": {
                k: v["weight"] for k, v in MODEL_SETTING.items()
            },
        }
    )
    save_memory()
    iteration_log.append(f"会话记忆已自动保存（{ts}）")

    final = {
        "status": "成功",
        "msg": f"由 {best_model} 提供最高评分回答",
        "final_answer": safe_answer,
        "model_scores": score_collection,
        "latest_weight": {k: v["weight"] for k, v in MODEL_SETTING.items()},
    }

    # ── S2 全局缓存写入：把最终安全答案缓存到任务级 key ──
    if CACHE_ENABLED and safe_answer:
        cache_put(f"FINAL|{task_prompt}", safe_answer)

    renderer.clear()

    _status_renderer = None
    return final

def _build_fuse_result(status: str, msg: str) -> Dict[str, Any]:
    """构建熔断/拦截时的返回结构。"""
    return {
        "status": status,
        "msg": msg,
        "final_answer": "系统无法生成安全回答。",
        "model_scores": {},
        "latest_weight": {k: v["weight"] for k, v in MODEL_SETTING.items()},
    }

#  主入口
#  目标 1：启动时 env 选择模块（rich Prompt 交互）
def _is_env_complete() -> bool:
    """快速判断 .env 是否至少配置了一个模型的 api_key + model_name。

    用于启动时决定是否弹出 env 选择菜单：完整则直接进入主循环，
    不完整则引导用户完成配置。
    """
    return not check_config()

def _run_demo_mode_brief() -> None:
    """演示模式说明：所有 *_API_KEY 为空时模型调用会失败，但程序可启动。

    给用户一个清晰提示，告知「以演示模式启动」会发生什么。
    """
    console.print(
        Panel(
            "[yellow]已进入【演示模式】。[/yellow]\n"
            "  • 未配置任何真实 API Key，模型调用会直接失败\n"
            "  • 可交互输入命令（:status / :reset / /help 等）\n"
            "  • 随时输入 :config 切换到正式配置流程\n\n"
            "[dim]提示：演示模式用于体验 UI 与命令面板，无法实际博弈。[/dim]",
            title="[yellow]🎭 演示模式[/yellow]",
            border_style="yellow",
        )
    )

def run_env_selector() -> str:
    """启动时若 .env 不完整，弹出一个交互式菜单让用户选择配置方式。

    六个选项（v4.3.5 增加 [6] 管理自定义模型）：
      1. 快速配置
      2. 完整配置
      3. 加载已有 .env
      4. 演示模式
      5. 单项修改
      6. 管理自定义模型

    :return: 用户选择（'quick' / 'full' / 'load' / 'demo' / 'single' / 'model'）
    """
    console.print(
        Panel(
            "[bold cyan]请选择配置方式：[/bold cyan]\n"
            "  [1] [green]快速配置[/green]  —— 只填三家模型的 API Key 与 Model Name\n"
            "  [2] [green]完整配置[/green]  —— 逐项填写所有可选参数（base_url、压缩、缓存等）\n"
            "  [3] [green]加载已有 .env[/green] —— 不修改当前 .env，直接用现有值启动\n"
            "  [4] [green]演示模式[/green]  —— 跳过配置，模型调用将返回错误但可启动\n"
            "  [5] [green]单项修改[/green]  —— 只改一个配置项，其它不变（v4.3.4 新增）\n"
            "  [6] [green]管理自定义模型[/green] —— 添加/删除/禁用/启用模型（v4.3.5 新增）\n",
            title="[cyan]🔧 HeteroFuse 配置选择[/cyan]",
            border_style="cyan",
        )
    )
    choice = Prompt.ask(
        "请输入选项",
        choices=["1", "2", "3", "4", "5", "6"],
        default="1",
    )
    mode_map = {"1": "quick", "2": "full", "3": "load", "4": "demo", "5": "single", "6": "model"}
    mode = mode_map.get(choice, "quick")

    if mode == "quick":
        # 1. 快速配置：复用原有向导（向导会写入 .env 并立即生效）
        run_config_wizard()
    elif mode == "full":
        # 2. 完整配置：先跑基础向导，再追加高级选项
        run_config_wizard()
        _full_extra_options()
    elif mode == "single":
        # 5. 单项修改：只改一个 env key，其它项保留（v4.3.4）
        _single_item_config()
    elif mode == "model":
        # 6. 管理自定义模型：添加/删除/禁用/启用（v4.3.5）
        custom_model_menu()
    elif mode == "load":
        # 3. 加载已有 .env，不做任何修改
        if os.path.isfile(_DOTENV_PATH):
            console.print("[green]✓ 已保留现有 .env，直接启动。[/green]")
        else:
            console.print(
                "[yellow]未找到 .env 文件，将使用系统环境变量。[/yellow]"
            )
    else:
        # 4. 演示模式
        _run_demo_mode_brief()
    return mode

def _full_extra_options() -> None:
    """完整配置模式附加项：可选参数一次性问完再写入 .env。\n\n    覆盖项：COMPRESSION_METHOD / CACHE_ENABLED / STREAM_OUTPUT /\n    PARALLEL_ENABLED / INJECTION_GUARD / TRUSTED_COMMANDS / LANG。\n    默认值与 .env.example 完全一致，回车即用默认。\n    """
    console.print(
        Panel(
            "[bold cyan]完整配置：附加参数[/bold cyan]\n"
            "[dim]（每项回车即使用 [默认值]）[/dim]",
            border_style="cyan",
        )
    )
    extras = {
        "COMPRESSION_METHOD": Prompt.ask("压缩方式", default="local"),
        "CACHE_ENABLED": Prompt.ask("启用缓存 (0/1)", default="0"),
        "STREAM_OUTPUT": Prompt.ask("启用流式输出 (0/1)", default="0"),
        "PARALLEL_ENABLED": Prompt.ask("启用并行调度 (0/1)", default="1"),
        "INJECTION_GUARD": Prompt.ask("启用注入检测 (0/1)", default="0"),
        "TRUSTED_COMMANDS": Prompt.ask("信任命令列表（分号分隔）", default=""),
        "LANG": Prompt.ask("界面语言 (zh_CN/en_US)", default="zh_CN"),
    }
    # 追加到 .env（不覆盖前面的 API Key 段）
    try:
        with open(_DOTENV_PATH, "a", encoding="utf-8") as f:
            f.write("\n# ─── 高级功能（由完整配置追加）───\n")
            for k, v in extras.items():
                if v:
                    safe_v = v if " " not in v else f'"{v}"'
                    f.write(f"{k}={safe_v}\n")
        console.print("[green]✓ 高级参数已写入 .env。[/green]")
    except OSError as exc:
        console.print(f"[red]追加高级参数失败：{exc}[/red]")
    # 立即生效
    if _DOTENV_AVAILABLE and load_dotenv is not None:
        load_dotenv(_DOTENV_PATH, override=True)
    _reload_feature_flags()

#  v4.3.4 新增：:env 单项修改 + :env show
# 所有可单项修改的配置项（顺序即菜单显示顺序）
# 每项含：env_key、label、默认值、是否密码字段、说明
_ENV_ITEMS: List[Dict[str, Any]] = [
    {"key": "DOUBAO_BASE_URL",  "label": "DOUBAO Base URL",   "default": "https://ark.cn-beijing.volces.com/api/v3/chat/completions", "password": False},
    {"key": "DOUBAO_API_KEY",   "label": "DOUBAO API Key",    "default": "", "password": True},
    {"key": "DOUBAO_MODEL",     "label": "DOUBAO Model Name", "default": "", "password": False},
    {"key": "KIMI_BASE_URL",    "label": "KIMI Base URL",     "default": "https://api.moonshot.cn/v1/chat/completions",            "password": False},
    {"key": "KIMI_API_KEY",     "label": "KIMI API Key",      "default": "", "password": True},
    {"key": "KIMI_MODEL",       "label": "KIMI Model Name",   "default": "moonshot-v1-8k",  "password": False},
    {"key": "DEEPSEEK_BASE_URL","label": "DEEPSEEK Base URL", "default": "https://api.deepseek.com/v1/chat/completions",            "password": False},
    {"key": "DEEPSEEK_API_KEY", "label": "DEEPSEEK API Key",  "default": "", "password": True},
    {"key": "DEEPSEEK_MODEL",   "label": "DEEPSEEK Model Name","default": "deepseek-chat",   "password": False},
    {"key": "COMPRESSION_METHOD","label": "压缩方式",          "default": "local",  "password": False},
    {"key": "CACHE_ENABLED",    "label": "启用缓存 (0/1)",    "default": "0",      "password": False},
    {"key": "STREAM_OUTPUT",    "label": "启用流式输出 (0/1)","default": "0",      "password": False},
    {"key": "PARALLEL_ENABLED", "label": "启用并行调度 (0/1)","default": "0",      "password": False},
    {"key": "INJECTION_GUARD",  "label": "启用注入检测 (0/1)","default": "0",      "password": False},
    {"key": "LANG",             "label": "界面语言 (zh_CN/en_US)","default": "zh_CN","password": False},
]

def _single_item_config() -> bool:
    """单项修改配置：列出所有 env key，用户选 1 个修改，其它保留。

    行为：
      1. 读取现有 .env 作为基线（若不存在，用 _ENV_ITEMS 中的 default）
      2. 列出所有配置项及其当前值（密码字段脱敏显示）
      3. 用户选序号 → 单独询问该项新值
      4. 仅修改这一项，其它原值保留地重写 .env
      5. 立即 load_dotenv + _apply_env_to_model_setting + _reload_feature_flags

    :return: True 修改成功；False 用户取消
    """
    # ── 读取现有 .env 全部键值作为基线 ──
    baseline: Dict[str, str] = {}
    try:
        if os.path.isfile(_DOTENV_PATH):
            with open(_DOTENV_PATH, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, _, v = line.partition("=")
                    # 去掉值外层引号
                    v = v.strip().strip('"').strip("'")
                    baseline[k.strip()] = v
    except OSError:
        pass

    # ── 构建显示表 ──
    tbl = Table(title="可修改的配置项（输入序号选择一项修改）", border_style="cyan")
    tbl.add_column("#", style="bold yellow", justify="right")
    tbl.add_column("配置项", style="cyan")
    tbl.add_column("当前值")
    tbl.add_column("说明", style="dim")

    # 同时构建"序号 → item"映射，方便用户选号
    idx_map: Dict[int, Dict[str, Any]] = {}
    for i, item in enumerate(_ENV_ITEMS, start=1):
        env_key = item["key"]
        raw_val = os.getenv(env_key, baseline.get(env_key, ""))
        # 脱敏：密码字段只显示前 4 位 + ***，与 :env show 一致
        if item["password"] and raw_val:
            disp_val = (raw_val[:4] + "***") if len(raw_val) > 4 else "****"
        elif raw_val:
            disp_val = raw_val
        else:
            disp_val = "[dim](空 / 回车用默认)[/dim]"
        tbl.add_row(str(i), item["label"], disp_val, env_key)
        idx_map[i] = item

    console.print(tbl)
    console.print("[dim]输入 0 或直接回车 = 取消，不修改任何项[/dim]")

    choice = Prompt.ask("选择序号", default="0")
    try:
        idx = int(choice)
    except ValueError:
        console.print("[red]无效的序号[/red]")
        return False
    if idx == 0:
        console.print("[yellow]已取消，未做任何修改。[/yellow]")
        return False
    if idx not in idx_map:
        console.print(f"[red]序号超出范围（1-{len(idx_map)}）[/red]")
        return False

    target = idx_map[idx]
    env_key = target["key"]
    # 当前值（用于预填，密码字段强制重新输入故不预填明文）
    existing_val = os.getenv(env_key, baseline.get(env_key, ""))
    show_default = existing_val if existing_val else target["default"]
    required = target["default"] == "" and not target["password"]
    required_tag = " [red](必填)[/red]" if required else ""

    prompt_text = (
        f"[bold]{target['label']}[/bold]{required_tag}"
        + (f"\n[dim grey3]回车使用：{show_default}[/dim grey3]" if show_default and not target["password"] else "")
    )

    while True:
        if target["password"]:
            # 密码字段：星号回显，强制重新输入（不预填）
            value = masked_input(
                prompt_text + "\n[dim]（以 * 号回显，粘贴后回车确认）[/dim]"
            )
        else:
            value = Prompt.ask(prompt_text, default=show_default or "")
        value = (value or "").strip()
        if not value and required:
            console.print("  [red]此项为必填，不能为空。[/red]")
            continue
        if not value and not target["password"] and show_default:
            value = show_default
        break

    # ── 重写 .env（保留所有原值，仅替换选中项）──
    baseline[env_key] = value
    try:
        with open(_DOTENV_PATH, "w", encoding="utf-8") as f:
            f.write("# HeteroFuse 终端版配置文件（由单项修改更新）\n")
            f.write(f"# 更新时间：{time.strftime('%Y-%m-%d %H:%M:%S')}\n")
            f.write("# ⚠️ 此文件包含敏感凭据，请勿提交到公共仓库\n\n")
            for k, v in baseline.items():
                # 跳过内部变量（如 WORK_DIR）由 :workspace 管理，单项修改不动它们
                safe_v = v if all(ch not in v for ch in (' ', '#')) else f'"{v}"'
                f.write(f"{k}={safe_v}\n")
    except OSError as exc:
        console.print(f"[red]写入 .env 失败：{exc}[/red]")
        return False

    # ── 立即生效 ──
    if _DOTENV_AVAILABLE and load_dotenv is not None:
        load_dotenv(_DOTENV_PATH, override=True)
    else:
        os.environ[env_key] = value
    _apply_env_to_model_setting()
    _reload_feature_flags()

    # 写入审计日志（使用 system_skill 的 _log_audit，统一格式）
    if _SKILL_IMPORTS_OK and _system_skill is not None:
        try:
            _system_skill._log_audit(
                "env_single_modify",
                f"已修改配置项 {env_key}",
                "OK",
            )
        except Exception:
            pass

    console.print(f"[green]✓ 已更新 {env_key}，立即生效。[/green]")
    return True

def env_show() -> None:
    """:env show 子命令：打印当前所有配置项的值。

    安全策略：API Key 类字段只显示前 4 位 + ***（如 sk-x***），
    即便泄露也不暴露完整密钥。
    """
    tbl = Table(title="当前配置项（.env / 环境变量）", border_style="cyan")
    tbl.add_column("配置项", style="cyan")
    tbl.add_column("值")
    for item in _ENV_ITEMS:
        env_key = item["key"]
        raw = os.getenv(env_key, "")
        if item["password"] and raw:
            # 仅显示前 4 位 + ***
            disp = (raw[:4] + "***") if len(raw) > 4 else "****"
        elif raw:
            disp = raw
        else:
            disp = "[dim](空)[/dim]"
        tbl.add_row(item["label"], disp)
    console.print(tbl)

def env_kv_modify(rest: str) -> None:
    """v4.4.0：:env <KEY> [VALUE] 单项查看/修改配置。

    用法：
      :env DOUBAO_API_KEY        → 打印该项当前值（密钥脱敏）
      :env STREAM_OUTPUT 1       → 设置该项，持久化到 .env 并热加载
      :env COMPRESSION_METHOD api

    支持的 KEY 见 _ENV_ITEMS（未知 KEY 会列出可选项）。
    修改后立即调用 _apply_env_to_model_setting + _reload_feature_flags 热生效。
    """
    tokens = rest.split()
    if not tokens:
        env_show()
        return
    key = tokens[0].strip().upper()
    known = {it["key"]: it for it in _ENV_ITEMS}
    if key not in known:
        console.print(
            f"[red]未知配置项: {key}[/red]\n"
            f"可用项: {', '.join(sorted(known.keys()))}"
        )
        return
    item = known[key]
    # 只查看单项
    if len(tokens) == 1:
        raw = os.getenv(key, "")
        if item["password"] and raw:
            disp = (raw[:4] + "***") if len(raw) > 4 else "****"
        elif raw:
            disp = raw
        else:
            disp = "[dim](未设置)[/dim]"
        console.print(f"[cyan]{item['label']}[/cyan] ({key}) = {disp}")
        return
    # 修改：tokens[1:] 合并为值（允许含空格），去首尾引号
    value = " ".join(tokens[1:]).strip().strip('"').strip("'")
    os.environ[key] = value
    _persist_env_line(key, value)
    # 热加载（模型设定 + 功能开关）
    try:
        _apply_env_to_model_setting()
    except Exception:
        pass
    try:
        _reload_feature_flags()
    except Exception:
        pass
    masked = "****" if (item["password"] and value) else value
    console.print(
        f"[green]已更新[/green] {key} = {masked}\n"
        f"[dim]（已写入 {_DOTENV_PATH} 并热加载）[/dim]"
    )

#  目标 3：:toggle / :status / :reset 命令实现
# 功能名 → 环境变量名映射（支持 :toggle <功能名> 动态开关）
_TOGGLE_MAP: Dict[str, str] = {
    "cache": "CACHE_ENABLED",
    "stream": "STREAM_OUTPUT",
    "parallel": "PARALLEL_ENABLED",
    "injection": "INJECTION_GUARD",
    "debug": "HETEROFUSE_DEBUG",
    "auto_tune": "AUTO_TUNE_ENABLED",   # v5.2：自动权重微调   # v4.4.0：运行时切换调试日志
}

def toggle_feature(name: str) -> None:
    """动态切换某个功能开关（运行时立即生效，不重启）。

    :param name: 功能别名（cache/stream/parallel/injection）
    """
    name = name.strip().lower()
    if name not in _TOGGLE_MAP:
        console.print(
            f"[red]未知功能: {name}[/red]\n"
            f"支持: {', '.join(_TOGGLE_MAP.keys())}"
        )
        return
    env_key = _TOGGLE_MAP[name]
    current = _env_bool(env_key, False)
    new_val = "0" if current else "1"
    os.environ[env_key] = new_val
    # 持久化到 .env（追加或替换该行）
    _persist_env_line(env_key, new_val)
    # 立即重新加载所有功能开关
    _reload_feature_flags()
    state = "🟢 ON" if not current else "⚪ OFF"
    console.print(f"[green]✓ {name} → {state}（{env_key}={new_val}）[/green]")

def _persist_env_line(key: str, value: str) -> None:
    """把 key=value 同步写入 .env 文件（存在则替换该行，不存在则追加）。"""
    if not os.path.isfile(_DOTENV_PATH):
        try:
            with open(_DOTENV_PATH, "w", encoding="utf-8") as f:
                f.write(f"{key}={value}\n")
        except OSError:
            pass
        return
    try:
        with open(_DOTENV_PATH, "r", encoding="utf-8") as f:
            lines = f.readlines()
        found = False
        for i, line in enumerate(lines):
            if line.strip().startswith(f"{key}="):
                lines[i] = f"{key}={value}\n"
                found = True
                break
        if not found:
            lines.append(f"{key}={value}\n")
        with open(_DOTENV_PATH, "w", encoding="utf-8") as f:
            f.writelines(lines)
    except OSError:
        pass

def set_workspace(path: str) -> bool:
    """自定义工作空间（安全沙箱根目录），运行时切换并持久化到 .env。

    安全策略（仅更换沙箱根，绝不削弱沙箱本身）：
      1. 展开 %%VAR%% / ~ → 规范化为绝对路径
      2. 拒绝落入系统目录黑名单（复用 system_skill._is_protected_dir）
      3. 必须可创建（os.makedirs exist_ok）
      4. 同步 system_skill.WORK_DIR / AUDIT_LOG，消除双定义不同步隐患

    :param path: 用户输入的工作目录路径
    :return: True=切换成功；False=路径非法或创建失败
    """
    if not path or not path.strip():
        console.print("[red]工作空间路径不能为空[/red]")
        return False

    # 1) 展开环境变量与 ~（复用 system_skill 的展开逻辑，保持一致）
    raw = path.strip()
    if _SKILL_IMPORTS_OK and _system_skill is not None:
        candidate = _system_skill._expand_user_path(raw)
    else:
        candidate = os.path.expandvars(os.path.expanduser(raw))
    candidate = os.path.realpath(os.path.normpath(candidate))

    # 2) 安全：拒绝系统关键目录（沙箱根不能落在 Windows / Program Files 等）
    if _SKILL_IMPORTS_OK and _system_skill is not None:
        if _system_skill._is_protected_dir(candidate):
            console.print(
                f"[red]安全策略：禁止将工作空间设为系统目录 {candidate}[/red]"
            )
            return False

    # 3) 创建目录（失败则不切换）
    try:
        os.makedirs(candidate, exist_ok=True)
    except OSError as exc:
        console.print(f"[red]工作空间目录创建失败: {exc}[/red]")
        return False

    # 4) 同步本模块与 system_skill 的 WORK_DIR（关键：避免双定义不同步）
    global WORK_DIR
    WORK_DIR = candidate
    if _SKILL_IMPORTS_OK and _system_skill is not None:
        _system_skill.WORK_DIR = candidate
        # AUDIT_LOG 依赖 WORK_DIR，一并重建，否则审计日志仍写到旧目录
        _system_skill.AUDIT_LOG = os.path.join(candidate, "tool_audit.log")

    # 持久化到 .env + 同步环境变量（下次启动沿用）
    os.environ["WORK_DIR"] = candidate
    _persist_env_line("WORK_DIR", candidate)

    console.print(
        Panel(
            f"[green]✓ 工作空间已切换[/green]\n  新路径: [cyan]{candidate}[/cyan]\n"
            f"[dim]已同步沙箱根与审计日志路径，并写入 .env[/dim]",
            title="[green]🗄️ 工作空间[/green]",
            border_style="green",
        )
    )
    return True

def _latest_model_times() -> Dict[str, float]:
    """从 iteration_log 解析每个模型【最新一次】的调用耗时（秒）。

    iteration_log 跨对话累积（仅 :reset 清空），故反向取每模型最后一条
    ``{mid}_time:`` 记录；兼容 ``0.00(cached)`` 这类带标注写法。

    :return: {模型名: 耗时秒}（无记录的模型不出现）
    """
    times: Dict[str, float] = {}
    for log_item in reversed(iteration_log):
        for mid in MODEL_SETTING:
            tag = f"{mid}_time:"
            if mid not in times and log_item.startswith(tag):
                rest = log_item[len(tag):]
                m = re.search(r"[\d.]+", rest)
                if m:
                    try:
                        times[mid] = float(m.group(0))
                    except ValueError:
                        pass
    return times

def _restore_live_state() -> None:
    """恢复 Live 显示状态（防御性清理）。"""
    global _status_renderer
    if _status_renderer is not None:
        try:
            _status_renderer.clear()
        except Exception:
            pass
    _status_renderer = None

def show_status() -> None:
    """:status 命令：以表格展示所有配置项与功能开关的当前状态。"""
    # ── 模型配置 ──
    mtbl = Table(title=f"模型配置（启用 {len(MODEL_SETTING)}，禁用 {len(_DISABLED_MODELS)}，上限 {MAX_MODEL_COUNT}）", border_style="cyan")
    mtbl.add_column("模型")
    mtbl.add_column("状态")
    mtbl.add_column("类别")
    mtbl.add_column("API Key")
    mtbl.add_column("Model Name")
    mtbl.add_column("权重")
    mtbl.add_column("超时")
    for mid, cfg in MODEL_SETTING.items():
        ak = cfg.get("api_key", "")
        ak_mask = (ak[:6] + "***") if ak else "[red](空)[/red]"
        mn = cfg.get("model_name", "") or "[red](空)[/red]"
        btag = "[dim]🏛️内置[/dim]" if cfg.get("builtin") else "[green]自定义[/green]"
        mtbl.add_row(
            mid,
            "[green]🟢 启用[/green]",
            btag,
            ak_mask,
            mn,
            f"{cfg.get('weight', 0):.2f}",
            f"{cfg.get('timeout', CALL_TIMEOUT)}s",
        )
    # 禁用模型（灰色），显示但不参与博弈
    for mid, cfg in _DISABLED_MODELS.items():
        ak = cfg.get("api_key", "")
        ak_mask = (ak[:6] + "***") if ak else "[red](空)[/red]"
        mn = cfg.get("model_name", "") or "[red](空)[/red]"
        btag = "[dim]🏛️内置[/dim]" if cfg.get("builtin") else "[green]自定义[/green]"
        mtbl.add_row(
            f"[dim]{mid}[/dim]",
            "[dim]⚪ 禁用[/dim]",
            f"[dim]{btag}[/dim]",
            f"[dim]{ak_mask}[/dim]",
            f"[dim]{mn}[/dim]",
            f"[dim]{cfg.get('weight', 0):.2f}[/dim]",
            f"[dim]{cfg.get('timeout', CALL_TIMEOUT)}s[/dim]",
        )
    console.print(mtbl)

    # ── 功能开关 ──
    flags = _feature_flags_summary()
    ftbl = Table(title="功能开关（:toggle <功能名> 切换）", border_style="green")
    ftbl.add_column("功能", style="cyan")
    ftbl.add_column("状态")
    ftbl.add_column(".env 变量", style="dim")
    env_keys = {
        "S1_PARALLEL": "PARALLEL_ENABLED",
        "S2_CACHE": "CACHE_ENABLED",
        "S3_STREAM": "STREAM_OUTPUT",
        "A1_INJECTION_GUARD": "INJECTION_GUARD",
        "F2_I18N": "LANG",
    }
    for fname, v in flags.items():
        state = "🟢 ON" if v else "⚪ OFF"
        env_k = env_keys.get(fname, "-")
        ftbl.add_row(fname, state, env_k)
    console.print(ftbl)

    # ── 路径与常量 ──
    console.print(
        Panel(
            f"[dim]SKILL_DIR      [/dim] {SKILL_DIR}\n"
            f"[dim]WORK_DIR       [/dim] {WORK_DIR}\n"
            f"[dim].env 路径     [/dim] {_DOTENV_PATH}\n"
            f"[dim]conversation   [/dim] {len(conversation_history)} 条\n"
            f"[dim]session_memory [/dim] {len(session_memory)} 条\n"
            f"[dim]iteration_log  [/dim] {len(iteration_log)} 条\n"
            f"[dim]LANG           [/dim] {LANG}",
            title="[dim]运行时状态[/dim]",
            border_style="dim",
        )
    )

def reset_all() -> None:
    """:reset 命令：清空缓存（S2）、对话历史、会话记忆，恢复到初始状态。"""
    # 清空内存中的缓存与历史
    cleared: List[str] = []
    if CACHE_ENABLED:
        with _CACHE_LOCK:
            n = len(_CACHE_STORE)
            _CACHE_STORE.clear()
            cleared.append(f"缓存 {n} 条")
    if conversation_history:
        cleared.append(f"对话历史 {len(conversation_history)} 条")
        conversation_history.clear()
    if session_memory:
        cleared.append(f"session_memory {len(session_memory)} 条")
        session_memory.clear()
    if iteration_log:
        cleared.append(f"iteration_log {len(iteration_log)} 条")
        iteration_log.clear()

    # 尝试删除磁盘上的 cache.json + session_memory.json
    try:
        if os.path.isfile(_CACHE_PATH):
            os.remove(_CACHE_PATH)
            cleared.append("cache.json")
    except OSError:
        pass
    try:
        if os.path.isfile(SESSION_MEMORY_PATH):
            os.remove(SESSION_MEMORY_PATH)
            cleared.append("session_memory.json")
    except OSError:
        pass

    msg = "已清空：" + "、".join(cleared) if cleared else "（无数据需要清空）"
    console.print(
        Panel(
            f"[green]✓ 重置完成[/green]\n{msg}\n[dim]注意：模型配置(.env)与 models.json 未改动。[/dim]",
            title="[green]♻️ 状态重置[/green]",
            border_style="green",
        )
    )

#  主入口
def check_config() -> List[str]:
    """检查 API Key / model_name 是否已配置，返回未配置项列表。

    加载顺序：
      1) .env 文件中的值（模块顶部已通过 python-dotenv 加载到 os.environ）
      2) 系统环境变量（已存在的优先，python-dotenv 默认 override=False）
    本函数只做检查，不打印告警（避免在配置向导路径上重复刷屏）。
    """
    missing: List[str] = []
    for mid, cfg in MODEL_SETTING.items():
        if not cfg.get("api_key"):
            missing.append(f"{mid}.api_key")
        if not cfg.get("model_name"):
            missing.append(f"{mid}.model_name")
    return missing

def print_config_debug() -> None:
    """启动时打印已加载模型的配置状态（调试点）。

    安全策略：API Key 只显示前 6 位 + ***，绝不泄露完整密钥。
    便于用户排查「明明配了 DOUBAO_MODEL 却提示未配置」类问题。
    受环境变量 HETEROFUSE_DEBUG 控制（设为 1/true/yes 时开启）。
    """
    if os.environ.get("HETEROFUSE_DEBUG", "").lower() not in ("1", "true", "yes"):
        return
    console.print("[dim]── 配置调试（HETEROFUSE_DEBUG=1） ──[/dim]")
    for mid, cfg in MODEL_SETTING.items():
        ak: str = cfg.get("api_key", "")
        # 只显示前 6 位，防止密钥泄露
        ak_mask = (ak[:6] + "***") if ak else "(空)"
        mn: str = cfg.get("model_name", "")
        mn_show = mn if mn else "(空)"
        console.print(
            f"  [cyan]{mid}[/cyan]  "
            f"api_key={ak_mask}  model_name={mn_show}  "
            f"weight={cfg.get('weight', 0):.2f}"
        )
    if _DOTENV_AVAILABLE:
        console.print(f"  [dim].env 路径：{_DOTENV_PATH}[/dim]")
    else:
        console.print("  [yellow]python-dotenv 未安装，仅读取系统环境变量[/yellow]")

def masked_input(prompt_text: str) -> str:
    """星号回显的密码输入：使用 rich Prompt.ask(password=True)。

    比自定义 msvcrt 循环更简洁，且能正确处理粘贴事件。
    """
    try:
        from rich.prompt import Prompt
        result = Prompt.ask(prompt_text, password=True)
        return result or ""
    except Exception:
        import getpass
        try:
            return getpass.getpass(prompt_text)
        except (EOFError, KeyboardInterrupt):
            return ""

def run_config_wizard() -> bool:
    """终端交互式配置向导：逐项询问并写入项目根目录的 .env 文件。

    返回 True 表示配置成功（已写入 .env），False 表示用户中途取消。

    设计要点：
      - 使用 rich.prompt.Prompt.ask 统一交互风格
      - base_url 给出默认值（回车跳过即用默认）
      - api_key 使用密码模式（可选改为明文），必填
      - model_name 大部分模型给出默认，Doubao 必填
      - 写入后会立即触发一次 load_dotenv 让本次运行立即生效，
        并同步刷新 MODEL_SETTING 中的运行时值
    """
    # ── 字段元信息 ──────────────────────────────────────────────────────
    # 每项：env 变量名、显示名、默认值（"" 表示必填）、是否密码
    wizard_fields: List[Dict[str, Any]] = [
        # ── Doubao ──
        {
            "key": "DOUBAO_BASE_URL",
            "label": "DOUBAO Base URL",
            "default": "https://ark.cn-beijing.volces.com/api/v3/chat/completions",
            "password": False,
        },
        {
            "key": "DOUBAO_API_KEY",
            "label": "DOUBAO API Key",
            "default": "",
            "password": True,
            "hint": "（火山方舟 ARK 控制台获取，例如 ark-xxxxxxxx）",
        },
        {
            "key": "DOUBAO_MODEL",
            "label": "DOUBAO Model Name",
            "default": "",
            "password": False,
            "hint": "（推流端点 ID，例如 ep-20240xxx-xxxxx）",
        },
        # ── KIMI ──
        {
            "key": "KIMI_BASE_URL",
            "label": "KIMI Base URL",
            "default": "https://api.moonshot.cn/v1/chat/completions",
            "password": False,
        },
        {
            "key": "KIMI_API_KEY",
            "label": "KIMI API Key",
            "default": "",
            "password": True,
        },
        {
            "key": "KIMI_MODEL",
            "label": "KIMI Model Name",
            "default": "moonshot-v1-8k",
            "password": False,
        },
        # ── DeepSeek ──
        {
            "key": "DEEPSEEK_BASE_URL",
            "label": "DEEPSEEK Base URL",
            "default": "https://api.deepseek.com/v1/chat/completions",
            "password": False,
        },
        {
            "key": "DEEPSEEK_API_KEY",
            "label": "DEEPSEEK API Key",
            "default": "",
            "password": True,
        },
        {
            "key": "DEEPSEEK_MODEL",
            "label": "DEEPSEEK Model Name",
            "default": "deepseek-chat",
            "password": False,
        },
    ]

    console.print(
        Panel(
            "[bold cyan]首次启动检测到配置不完整，进入配置向导。[/bold cyan]\n"
            "  • [dim]直接回车使用 [默认值][/dim]\n"
            "  • [dim]api_key 为必填项，留空将要求重新输入[/dim]\n"
            "  • [dim]配置完成后会写入项目根目录的 [/dim][bold].env[/bold]"
            " [dim]文件，下次启动自动加载[/dim]",
            title="[cyan]🔧 HeteroFuse 配置向导[/cyan]",
            border_style="cyan",
        )
    )

    # ── 逐项收集输入 ────────────────────────────────────────────────────
    collected: Dict[str, str] = {}
    for field in wizard_fields:
        # ── v4.3.4 修复：base_url 不再跳过询问 ──
        # 原逻辑（已废弃）：当 env 已等于默认值时直接采用默认，导致用户
        # 既无法查看当前 URL，也无法修改。现在改为：始终询问，默认值预填，
        # 回车 = 沿用默认，输入新值 = 覆盖。这样用户可清空输入新 URL。
        is_base_url = field["key"].endswith("_BASE_URL")

        # 读取已有值作为预填默认（如 .env 中已存在该 KEY）
        existing: Optional[str] = os.getenv(field["key"])
        show_default = existing if existing else field["default"]

        required = field["default"] == "" and not is_base_url
        required_tag = " [red](必填)[/red]" if required else ""

        # 拼接提示
        hint = field.get("hint", "")
        prompt_text = (
            f"[bold]{field['label']}[/bold]{required_tag}"
            + (f" [dim]{hint}[/dim]" if hint else "")
            + (f"\n[dim grey3]回车使用：{show_default}[/dim grey3]" if show_default else "")
        )

        while True:
            if field["password"]:
                # 星号回显输入：不使用 password=True（部分终端隐藏模式会卡死），
                # 改用自定义 masked_input 逐字符读取并显示 * 号，回车确认。
                value = masked_input(
                    prompt_text + "\n[dim]（输入时以 * 号回显，粘贴后回车确认）[/dim]"
                )
            else:
                value = Prompt.ask(prompt_text, default=show_default or "")

            value = (value or "").strip()
            if not value and required:
                console.print("  [red]此项为必填，不能为空，请重新输入。[/red]")
                continue
            # password 字段不允许复用旧默认（强制重新输入），故下方分支只对非 password 生效
            if not value and not field["password"] and show_default:
                value = show_default
            break

        collected[field["key"]] = value

    # ── 写入 .env 文件 ──────────────────────────────────────────────────
    try:
        with open(_DOTENV_PATH, "w", encoding="utf-8") as f:
            f.write("# HeteroFuse 终端版配置文件（由配置向导自动生成）\n")
            f.write(f"# 更新时间：{time.strftime('%Y-%m-%d %H:%M:%S')}\n")
            f.write("# ⚠️ 此文件包含敏感凭据，请勿提交到公共仓库（建议加入 .gitignore）\n\n")
            for k, v in collected.items():
                # 值中若含特殊字符（空格、#、=）用双引号包裹
                safe_value = v if all(ch not in v for ch in (' ', '#')) else f'"{v}"'
                f.write(f"{k}={safe_value}\n")
    except OSError as exc:
        console.print(
            Panel(
                f"[red]写入 .env 失败：{exc}[/red]\n"
                "请检查目录写权限，或将上述变量手动写入系统环境变量后重启。",
                title="[red]❌ 配置保存失败[/red]",
                border_style="red",
            )
        )
        return False

    # ── 同步刷新运行时环境（本次启动立即生效） ─────────────────────────
    # 这里同时检查 _DOTENV_AVAILABLE 和 load_dotenv 非空，
    # 让 Pylance 能把 load_dotenv 窄化（narrow）为可调用对象，
    # 否则会报「无法调用类型为 None 的对象」。
    if _DOTENV_AVAILABLE and load_dotenv is not None:
        load_dotenv(_DOTENV_PATH, override=True)
    else:
        for k, v in collected.items():
            os.environ[k] = v

    # 同步更新 MODEL_SETTING 字典的运行时值
    _apply_env_to_model_setting()

    console.print(
        Panel(
            "[green]配置已保存到 .env，正在启动 HeteroFuse…[/green]",
            title="[green]✅ 配置完成[/green]",
            border_style="green",
        )
    )
    return True

def _apply_env_to_model_setting() -> None:
    """把最新的环境变量（.env 或系统）回填到 MODEL_SETTING 全局字典。

    在 run_config_wizard() 完成后调用，确保本次进程内不重启就能用上新配置。
    """
    # 环境变量名 → (模型名, 字段名) 映射
    env_map = {
        "DOUBAO_BASE_URL": ("Doubao", "base_url"),
        "DOUBAO_API_KEY": ("Doubao", "api_key"),
        "DOUBAO_MODEL": ("Doubao", "model_name"),
        "DOUBAO_API_BASE": ("Doubao", "base_url"),
        "KIMI_BASE_URL": ("Kimi", "base_url"),
        "KIMI_API_KEY": ("Kimi", "api_key"),
        "KIMI_MODEL": ("Kimi", "model_name"),
        "DEEPSEEK_BASE_URL": ("DeepSeek", "base_url"),
        "DEEPSEEK_API_KEY": ("DeepSeek", "api_key"),
        "DEEPSEEK_MODEL": ("DeepSeek", "model_name"),
    }
    for env_key, (model_name, field) in env_map.items():
        if env_key == "DOUBAO_API_BASE":
            # 兼容别名，优先级低于 DOUBAO_BASE_URL
            if os.getenv("DOUBAO_BASE_URL"):
                continue
        val = os.getenv(env_key, "")
        if val and model_name in MODEL_SETTING:
            MODEL_SETTING[model_name][field] = val

#  v4.3.4 新增：:model add / list / remove（动态增删模型渠道）
def _save_models_json() -> bool:
    """把当前 MODEL_SETTING + _DISABLED_MODELS 全量回写到 models.json。

    策略：把两个内存字典合并反序列化为 models.json 期望的 List[Dict] 格式，
    追加 builtin / enabled 标志位。其中 api_key 字段特殊处理——若来自环境
    变量占位为空串，写入空串由启动时回填；否则写入真实值。
    """
    out_list: List[Dict[str, Any]] = []
    # ponytail: 合并两个差异仅 enabled 字段的循环为单一辅助级函数，
    # 减少约 12 行重复键提取代码，可读性不变。
    def _cfg_to_entry(mname: str, cfg: Dict[str, Any], is_enabled: bool) -> Dict[str, Any]:
        return {
            "name": mname,
            "base_url": cfg.get("base_url", ""),
            "api_key": cfg.get("api_key", ""),
            "model_name": cfg.get("model_name", ""),
            "weight": cfg.get("weight", 0.0),
            "timeout": cfg.get("timeout", CALL_TIMEOUT),
            "builtin": bool(cfg.get("builtin", False)),
            "enabled": is_enabled,
        }
    out_list = [_cfg_to_entry(n, c, True) for n, c in MODEL_SETTING.items()]
    out_list += [_cfg_to_entry(n, c, False) for n, c in _DISABLED_MODELS.items()]
    try:
        with open(MODELS_JSON_PATH, "w", encoding="utf-8") as f:
            json.dump(out_list, f, ensure_ascii=False, indent=2)
        return True
    except OSError as exc:
        console.print(f"[red]写入 models.json 失败：{exc}[/red]")
        return False

def add_model_to_config(
    name: str,
    base_url: str,
    api_key: str,
    model_name: str,
    weight: float = 0.0,
    timeout: int = 0,
    builtin: bool = False,
) -> bool:
    """向 models.json + 运行时 MODEL_SETTING 追加一个新模型。

    用法示例：
      add_model_to_config("GLM",
          "https://open.bigmodel.cn/api/paas/v4/chat/completions",
          "sk-xxx", "glm-4-flash", weight=0.3, timeout=25)

    行为：
      1. 名称规范化 + 重名校验（启用斗 _DISABLED 斗都查）
      2. api_key="env" → 从 {NAME大写}_API_KEY 环境变量读取
      3. weight 默认 0；timeout 默认 CALL_TIMEOUT
      4. 上限 10 校验（含启用+禁用总数）
      5. 立即更新 MODEL_SETTING 全局字典（运行时生效）
      6. 调用 _save_models_json 持久化到 models.json
      7. 记入 tool_audit.log（action=model_add）

    :return: True 成功；False 名称非法/重名/写出失败/超上限
    """
    # ── 名称规范化与重名校验（同时查启用与禁用集） ──
    name = (name or "").strip()
    if not name:
        console.print("[red]模型名不能为空[/red]")
        return False
    if name in MODEL_SETTING or name in _DISABLED_MODELS:
        console.print(f"[red]模型 [{name}] 已存在，无法重复添加。[/red]")
        console.print("[dim]如需修改请先 :model remove 再 add。[/dim]")
        return False

    # ── 上限 10 校验（v4.3.5）：启用 + 禁用总数不超过 10 ──
    total = len(MODEL_SETTING) + len(_DISABLED_MODELS)
    if total >= MAX_MODEL_COUNT:
        console.print(
            Panel(
                f"[red]模型数量已达上限 ({MAX_MODEL_COUNT} 个)[/red]\n"
                "请先删除或禁用旧模型。使用 \"[cyan]:model list[/cyan]\" 查看当前模型列表。\n"
                "使用 \"[cyan]:model remove <名称>[/cyan]\" 删除模型，\n或菜单中禁用模型后重试。",
                title="[red]❌ 不能添加模型[/red]",
                border_style="red",
            )
        )
        return False

    # ── 参数解析与默认 ──
    base_url = (base_url or "").strip()
    # api_key 特殊值 "env" → 从环境变量 {NAME大写}_API_KEY 读取
    if (api_key or "").lower() == "env":
        api_key = os.getenv(f"{name.upper()}_API_KEY", "")
        if not api_key:
            console.print(
                f"[yellow]提示：{name.upper()}_API_KEY 环境变量为空。[/yellow]"
            )
    model_name = (model_name or "").strip()
    try:
        weight = float(weight) if weight else 0.0
    except (TypeError, ValueError):
        weight = 0.0
    try:
        timeout = int(timeout) if timeout else int(CALL_TIMEOUT)
    except (TypeError, ValueError):
        timeout = int(CALL_TIMEOUT)

    # ── 写入运行时字典（默认启用，builtin 由调用者决） ──
    MODEL_SETTING[name] = {
        "base_url": base_url,
        "api_key": api_key,
        "model_name": model_name,
        "weight": weight,
        "timeout": timeout,
        "builtin": builtin,
        "enabled": True,
    }

    # ── 持久化到 models.json ──
    if not _save_models_json():
        # 写盘失败，回滚内存改动以保持一致
        del MODEL_SETTING[name]
        return False

    # ── 记录审计日志 ──
    if _SKILL_IMPORTS_OK and _system_skill is not None:
        try:
            _system_skill._log_audit(
                "model_add",
                f"已添加模型 {name} (model_name={model_name}, weight={weight:.2f})",
                "OK",
            )
        except Exception:
            pass

    console.print(
        Panel(
            f"[green]✓ 模型 [{name}] 已添加并立即生效[/green]\n"
            f"  base_url   : {base_url}\n"
            f"  model_name : {model_name}\n"
            f"  weight     : {weight:.2f}\n"
            f"  timeout    : {timeout}s\n"
            f"[dim]已写入 models.json + tool_audit.log[/dim]",
            title="[green]✅ 模型添加成功[/green]",
            border_style="green",
        )
    )
    return True

def remove_model_from_config(name: str) -> bool:
    """从 models.json + MODEL_SETTING 中删除一个模型。

    安全策略：
      1. 不允许删除最后一个模型（至少保留 1 个）
      2. 名称必须在 MODEL_SETTING 中存在
      3. 删除前提示确认（由调用方负责 y/n，本函数直接执行）
      4. 记入 tool_audit.log（action=model_remove）

    :return: True 删除成功；False 名称不存在/是最后一个
    """
    name = (name or "").strip()
    # 同时查启用与禁用集
    in_enabled = name in MODEL_SETTING
    in_disabled = name in _DISABLED_MODELS
    if not in_enabled and not in_disabled:
        console.print(f"[red]模型 [{name}] 不存在，无法删除。[/red]")
        return False
    # 内置模型不可删除（只能禁用）——避免误删后无法恢复默认
    src_dict = MODEL_SETTING if in_enabled else _DISABLED_MODELS
    if bool(src_dict.get(name, {}).get("builtin", False)):
        console.print(
            Panel(
                f"[yellow]模型 [{name}] 是内置模型，不可删除。[/yellow]\n"
                "如需临时移出博弈，请使用 \"[cyan]:model disable <名称>[/cyan]\" 禁用。\n"
                "禁用后该模型不参与博弈，但配置仍保留。",
                title="[yellow]⚠ 不能删除内置模型[/yellow]",
                border_style="yellow",
            )
        )
        return False
    # 删除后启用集不能为空
    if in_enabled and len(MODEL_SETTING) <= 1:
        console.print(
            "[red]至少需要保留 1 个启用的模型，不能再删了。[/red]\n"
            "[dim]提示：可以先启用一个之前禁用的模型，再删除当前模型。[/dim]"
        )
        return False

    # ── 删除运行时字典 ──
    if in_enabled:
        del MODEL_SETTING[name]
    else:
        del _DISABLED_MODELS[name]

    # ── 持久化 ──
    if not _save_models_json():
        # 写盘失败，无法回滚（内存已删），仅提示
        console.print(
            "[yellow]⚠ models.json 持久化失败，本次会话内已删除，但重启后会恢复。[/yellow]"
        )

    # ── 审计日志 ──
    if _SKILL_IMPORTS_OK and _system_skill is not None:
        try:
            _system_skill._log_audit(
                "model_remove",
                f"已删除模型 {name}",
                "OK",
            )
        except Exception:
            pass

    console.print(f"[green]✓ 模型 [{name}] 已删除并立即生效。[/green]")
    return True

def toggle_model(name: str, enable: bool) -> bool:
    """禁用/启用某个模型，在 MODEL_SETTING ↔ _DISABLED_MODELS 之间迁移。

    :param name:   模型显示名
    :param enable: True=启用，False=禁用
    :return: True 切换成功；False 名称不存在/已是目标状态

    所有模型（包括内置）都可被禁用，禁用后不参与博弈但配置保留。
    """
    global _DISABLED_MODELS
    name = (name or "").strip()
    if not name:
        console.print("[red]模型名不能为空[/red]")
        return False
    if enable:
        # 要启用：只能在 _DISABLED_MODELS 中查
        if name not in _DISABLED_MODELS:
            if name in MODEL_SETTING:
                console.print(f"[yellow]模型 [{name}] 已经是启用状态。[/yellow]")
            else:
                console.print(f"[red]模型 [{name}] 不存在。[/red]")
            return False
        MODEL_SETTING[name] = _DISABLED_MODELS.pop(name)
        MODEL_SETTING[name]["enabled"] = True
        if not _save_models_json():
            # 写盘失败，回滚
            _DISABLED_MODELS[name] = MODEL_SETTING.pop(name)
            return False
    else:
        # 要禁用：只能在 MODEL_SETTING 中查
        if name not in MODEL_SETTING:
            if name in _DISABLED_MODELS:
                console.print(f"[yellow]模型 [{name}] 已经是禁用状态。[/yellow]")
            else:
                console.print(f"[red]模型 [{name}] 不存在。[/red]")
            return False
        # 不能禁用最后一个启用模型（至少保留 1 个参与博弈）
        if len(MODEL_SETTING) <= 1:
            console.print(
                "[red]至少需要保留 1 个启用的模型。请先启用其他模型再禁用 [{name}]。[/red]".format(
                    name=name
                )
            )
            return False
        _DISABLED_MODELS[name] = MODEL_SETTING.pop(name)
        _DISABLED_MODELS[name]["enabled"] = False
        if not _save_models_json():
            MODEL_SETTING[name] = _DISABLED_MODELS.pop(name)
            return False

    # 审计日志
    if _SKILL_IMPORTS_OK and _system_skill is not None:
        try:
            _system_skill._log_audit(
                "model_toggle",
                f"模型 {name} → {'启用' if enable else '禁用'}",
                "OK",
            )
        except Exception:
            pass
    action_ch = "启用" if enable else "禁用"
    console.print(f"[green]✓ 已{action_ch} 模型 [{name}]，立即生效。[/green]")
    return True

def list_models() -> None:
    """:model list 命令：以表格展示所有已配置的模型（含启用/禁用/内置标志）。"""
    total = len(MODEL_SETTING) + len(_DISABLED_MODELS)
    title = f"已配置的模型（共 {total}/{MAX_MODEL_COUNT}：启用 {len(MODEL_SETTING)}，禁用 {len(_DISABLED_MODELS)}）"
    tbl = Table(title=title, border_style="cyan")
    tbl.add_column("#", style="dim", justify="right")
    tbl.add_column("模型名", style="cyan bold")
    tbl.add_column("API Key")
    tbl.add_column("Model Name")
    tbl.add_column("权重", justify="right")
    tbl.add_column("超时", justify="right")
    tbl.add_column("状态")
    tbl.add_column("base_url")

    idx = 0
    # ponytail: 合并两个差异仅 status 样式的循环为单个辅助级函数，消除约
    # 14 行重复字段提取/掩码代码，status 标签通过参数传入以保留视觉区分。
    def _add_row(mname: str, cfg: Dict[str, Any], emoji_tag: str) -> None:
        nonlocal idx
        idx += 1
        ak = cfg.get("api_key", "")
        ak_mask = (ak[:4] + "***") if ak else "[red](空)[/red]"
        mn = cfg.get("model_name", "") or "[red](空)[/red]"
        burl = cfg.get("base_url", "") or "[dim]-[/dim]"
        if len(burl) > 40:
            burl = burl[:37] + "..."
        builtin_tag = " 🏛️内置" if cfg.get("builtin", False) else ""
        status = emoji_tag + builtin_tag
        tbl.add_row(
            str(idx),
            mname,
            ak_mask,
            mn,
            f"{cfg.get('weight', 0):.2f}",
            f"{cfg.get('timeout', CALL_TIMEOUT)}s",
            status,
            burl,
        )
    for mname, cfg in MODEL_SETTING.items():
        _add_row(mname, cfg, "[green]🟢 启用[/green]")
    for mname, cfg in _DISABLED_MODELS.items():
        _add_row(mname, cfg, "[red]⚪ 禁用[/red]")
    console.print(tbl)

#  v4.3.5 新增：交互式"管理自定义模型"子菜单
def _model_builtin_names() -> set:
    """返回当前内置模型名称集合（启动时固化）。"""
    return {
        m for m, cfg in MODEL_SETTING.items() if cfg.get("builtin", False)
    } | {
        m for m, cfg in _DISABLED_MODELS.items() if cfg.get("builtin", False)
    }

def _prompt_index(verb: str, total: int) -> int:
    """序号选择通用辅助：提示用户输入序号 1..total。

    ponytail: 抽取 _remove_model_interactive / _toggle_model_interactive 中
    重复的 Prompt.ask→int→范围检查块（约 -10 行重复代码）。
    :return: 0=取消；正整数=选中的 1-based 序号；-1=输入无效
    """
    console.print("[dim]输入 0 或直接回车 = 取消[/dim]")
    choice = Prompt.ask(f"选择要{verb}的序号", default="0")
    try:
        idx = int(choice)
    except ValueError:
        console.print("[red]无效的序号[/red]")
        return -1
    if idx == 0:
        console.print("[yellow]已取消。[/yellow]")
        return 0
    if idx < 1 or idx > total:
        console.print(f"[red]序号超出范围（1-{total}）[/red]")
        return -1
    return idx

def _add_model_interactive() -> bool:
    """交互式添加新模型：逐项询问名称/URL/Key/model_name/weight/timeout。

    :return: True 添加成功；False 用户取消 / 重名 / 超上限
    """
    # 上限检查
    total = len(MODEL_SETTING) + len(_DISABLED_MODELS)
    if total >= MAX_MODEL_COUNT:
        console.print(
            Panel(
                f"[red]模型数量已达上限 ({MAX_MODEL_COUNT} 个)[/red]\n"
                "请先删除或禁用旧模型。使用 \"[cyan]:model list[/cyan]\" 查看当前列表。\n"
                "- 删除自定义模型：菜单 [3] 或 [cyan]:model remove <名称>[/cyan]\n"
                "- 禁用模型（不参与博弈）：菜单 [4] 或 [cyan]:model disable <名称>[/cyan]",
                title="[red]❌ 不能添加模型[/red]",
                border_style="red",
            )
        )
        return False

    console.print(
        Panel(
            f"[bold cyan]添加新模型[/bold cyan]（共可选 {total}/{MAX_MODEL_COUNT}，"
            f"还可添加 {MAX_MODEL_COUNT - total} 个）\n"
            "[dim]逐项输入，回车跳过使用 [默认值]。内置模型名（Doubao/Kimi/DeepSeek）不能重名。[/dim]",
            border_style="cyan",
        )
    )

    # 名称（冲突检查）
    builtin_set = _model_builtin_names()
    while True:
        name = Prompt.ask("模型显示名称", default="").strip()
        if not name:
            console.print("[yellow]已取消添加。[/yellow]")
            return False
        if name in MODEL_SETTING or name in _DISABLED_MODELS:
            console.print(
                f"[red]名称 [{name}] 已被占用。请换一个名称，"
                "或先删除已存在的同名模型。[/red]"
            )
            continue
        break

    # base_url
    base_url = Prompt.ask(
        "API 地址 (base_url)",
        default="https://api.example.com/v1/chat/completions",
    ).strip()

    # api_key（星号回显）
    api_key = masked_input(
        "[bold]API Key[/bold]\n"
        "[dim]（以 * 号回显。填 \"env\" 表示从环境变量 "
        f"{name.upper()}_API_KEY 读取）[/dim]"
    )
    if (api_key or "").lower() == "env":
        env_val = os.getenv(f"{name.upper()}_API_KEY", "")
        if not env_val:
            console.print(
                f"[yellow]提示：{name.upper()}_API_KEY 环境变量为空，"
                "可在 .env 中配置后再次添加。[/yellow]"
            )
        api_key = env_val

    # model_name
    model_name = Prompt.ask("模型名称 (model_name)", default="").strip()

    # weight（0-1）
    while True:
        w_str = Prompt.ask("权重 (0-1)", default="0.3").strip()
        try:
            weight = float(w_str)
            if weight < 0:
                console.print("[red]权重不能为负。[/red]")
                continue
        except ValueError:
            console.print("[red]请输入数字。[/red]")
            continue
        break

    # timeout
    while True:
        t_str = Prompt.ask(f"超时时间 (秒)", default="30").strip()
        try:
            timeout = int(t_str)
            if timeout <= 0:
                console.print("[red]超时必须 > 0。[/red]")
                continue
        except ValueError:
            console.print("[red]请输入整数。[/red]")
            continue
        break

    # 确认
    confirm = Prompt.ask(
        f"\n确认添加 [{name}]？(y/N)", default="n"
    )
    if confirm.lower() not in ("y", "yes"):
        console.print("[yellow]已取消。[/yellow]")
        return False

    # 调用底层函数（builtin=False 表示自定义模型）
    return add_model_to_config(
        name, base_url, api_key, model_name,
        weight=weight, timeout=timeout, builtin=False,
    )

def _remove_model_interactive() -> bool:
    """交互式删除自定义模型。

    内置模型不可删除（会提示用户改用禁用），自定义模型删除前二次确认。
    """
    # 收集所有可删除的模型（非内置、启用或禁用）+ 重名映射
    candidates: List[Tuple[str, str]] = []  # (状态, 模型名)
    for mname, cfg in MODEL_SETTING.items():
        if not cfg.get("builtin", False):
            candidates.append(("启用", mname))
    for mname, cfg in _DISABLED_MODELS.items():
        if not cfg.get("builtin", False):
            candidates.append(("禁用", mname))

    if not candidates:
        console.print(
            Panel(
                "[yellow]当前没有可删除的自定义模型。[/yellow]\n"
                "内置模型（Doubao/Kimi/DeepSeek）只能禁用，不能删除。",
                title="[yellow]无可删除模型[/yellow]",
                border_style="yellow",
            )
        )
        return False

    tbl = Table(title="可删除的自定义模型", border_style="red")
    tbl.add_column("#", style="bold yellow", justify="right")
    tbl.add_column("模型名", style="cyan")
    tbl.add_column("当前状态")
    for i, (st, mname) in enumerate(candidates, start=1):
        tbl.add_row(str(i), mname, f"[green]{st}[/green]" if st == "启用" else f"[red]{st}[/red]")
    console.print(tbl)

    # ponytail: 复用 _prompt_index 统一序号选择/范围校验
    idx = _prompt_index("删除", len(candidates))
    if idx <= 0:
        return False

    _, target_name = candidates[idx - 1]
    confirm = Prompt.ask(
        f"确认删除模型 [{target_name}]？此操作不可撤销 (y/N)", default="n"
    )
    if confirm.lower() not in ("y", "yes"):
        console.print("[yellow]已取消。[/yellow]")
        return False
    return remove_model_from_config(target_name)

def _toggle_model_interactive(enable: bool) -> bool:
    """交互式启用/禁用模型。

    :param enable: True=启用流程（列出禁用集），False=禁用流程（列出启用集）
    """
    if enable:
        # 启用：从 _DISABLED_MODELS 选
        if not _DISABLED_MODELS:
            console.print("[green]当前没有禁用的模型，无需启用。[/green]")
            return False
        tbl = Table(title="可启用的模型（当前禁用）", border_style="green")
        tbl.add_column("#", style="bold yellow", justify="right")
        tbl.add_column("模型名", style="cyan")
        tbl.add_column("类型")
        cands = list(_DISABLED_MODELS.keys())
        for i, mname in enumerate(cands, start=1):
            btag = "🏛️内置" if _DISABLED_MODELS[mname].get("builtin") else "自定义"
            tbl.add_row(str(i), mname, btag)
        console.print(tbl)
        verb = "启用"
    else:
        # 禁用：从 MODEL_SETTING 选
        if len(MODEL_SETTING) <= 1:
            console.print(
                "[red]当前只有 1 个启用的模型，不能再禁用（至少保留 1 个参与博弈）。[/red]"
            )
            return False
        tbl = Table(title="可禁用的模型（当前启用）", border_style="yellow")
        tbl.add_column("#", style="bold yellow", justify="right")
        tbl.add_column("模型名", style="cyan")
        tbl.add_column("类型")
        cands = list(MODEL_SETTING.keys())
        for i, mname in enumerate(cands, start=1):
            btag = "🏛️内置" if MODEL_SETTING[mname].get("builtin") else "自定义"
            tbl.add_row(str(i), mname, btag)
        console.print(tbl)
        verb = "禁用"

    # ponytail: 复用 _prompt_index 统一序号选择/范围校验
    idx = _prompt_index(verb, len(cands))
    if idx <= 0:
        return False
    return toggle_model(cands[idx - 1], enable)

def custom_model_menu() -> None:
    """\"管理自定义模型\"子菜单（从 env 选择模块 [6] 进入）。

    五子操作（对应需求 5）：列/添/删/禁用启用/返回。
    所有写操作都接同一个底层（add/remove/toggle + _save_models_json）。
    """
    while True:
        total = len(MODEL_SETTING) + len(_DISABLED_MODELS)
        custom_count = total - len(_model_builtin_names())
        console.print(
            Panel(
                f"[bold cyan]📦 管理自定义模型[/bold cyan]\n"
                f"[dim]当前共 {total}/{MAX_MODEL_COUNT} 个模型"
                f"（自定义 {custom_count} 个）\n"
                "  [1] 列出所有模型\n"
                "  [2] 添加新模型\n"
                "  [3] 删除自定义模型（内置不可删）\n"
                "  [4] 禁用某个模型\n"
                "  [5] 启用已禁用的模型\n"
                "  [0] 返回上级菜单[/dim]",
                border_style="cyan",
            )
        )
        choice = Prompt.ask("选择", choices=["0", "1", "2", "3", "4", "5"], default="0")
        if choice == "0":
            console.print("[dim]返回上级菜单。[/dim]")
            return
        elif choice == "1":
            list_models()
        elif choice == "2":
            _add_model_interactive()
        elif choice == "3":
            _remove_model_interactive()
        elif choice == "4":
            _toggle_model_interactive(enable=False)
        elif choice == "5":
            _toggle_model_interactive(enable=True)

def show_help() -> None:
    console.print(
        Panel(
            "[bold]命令：[/bold]\n"
            "  直接输入问题 → 开始多模型博弈\n"
            "  [cyan]/skills[/cyan]  → 列出已加载 Skill\n"
            "  [cyan]/reload[/cyan] → 重新加载 Skill\n"
            "  [cyan]:report[/cyan] → 生成 Markdown 博弈报告（F3）\n"
            "  [cyan]:config[/cyan] 或 [cyan]:env[/cyan] → 重新打开 env 选择模块（含单项修改/管理自定义模型）\n"
            "  [cyan]:env show[/cyan] → 打印所有配置项（API Key 脱敏）\n"
            "  [cyan]:model add/list/remove/enable/disable/menu[/cyan] → 模型渠道管理（动态扩展，上限 10）\n"
            "  [cyan]:toggle <name>[/cyan] → 动态开关功能 (cache/stream/parallel/injection/debug/auto_tune/auto_tune)\n"
            "  [cyan]:status[/cyan] → 显示配置与功能开关状态\n"
            "  [cyan]:reset[/cyan]  → 清空缓存与历史，恢复初始状态\n"
            "  [cyan]:workspace <dir>[/cyan] → 自定义安全沙箱工作目录\n"
            + "  [cyan]/help[/cyan]   → 显示帮助\n"
            "  [cyan]/quit[/cyan]   → 退出\n\n"
            "[dim]安全提示：所有输入/输出都经过四层安全护栏。[/dim]",
            title="HeteroFuse 帮助",
            border_style="blue",
        )
    )

#  F3：Markdown 博弈报告生成
def generate_report(output_path: Optional[str] = None) -> str:
    """生成本次会话的 Markdown 报告（含 Mermaid 时序图）。

    :param output_path: 自定义输出路径；默认 WORK_DIR/reports/report_<时间戳>.md
    :return: 报告文件路径
    """
    reports_dir = os.path.join(WORK_DIR, "reports")
    try:
        os.makedirs(reports_dir, exist_ok=True)
    except OSError:
        reports_dir = os.path.dirname(os.path.abspath(__file__))

    ts = time.strftime("%Y%m%d_%H%M%S")
    if not output_path:
        output_path = os.path.join(reports_dir, f"report_{ts}.md")

    # 读取会话记忆
    mem_items: List[Dict[str, Any]] = []
    try:
        if os.path.isfile(SESSION_MEMORY_PATH):
            with open(SESSION_MEMORY_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    mem_items = data[-20:]  # 最近 20 条
    except (OSError, json.JSONDecodeError):
        pass

    # 当前模型权重表
    weight_lines = [f"| {m} | {c['weight']:.3f} | {c['model_name']} |"
                    for m, c in MODEL_SETTING.items()]

    # Mermaid 时序图（多模型博弈流程）
    mermaid = """```mermaid
sequenceDiagram
    participant U as 用户
    participant F as HeteroFuse 框架
    participant M1 as 模型A
    participant M2 as 模型B
    participant M3 as 模型C

    U->>F: 提交问题
    F->>F: 第一层安全过滤（危险词检测）
    F->>M1: 并行调用（S1）
    F->>M2: 并行调用（S1）
    F->>M3: 并行调用（S1）
    M1-->>F: 初始回答
    M2-->>F: 初始回答
    M3-->>F: 初始回答
    Note over F: 第 1-N 轮博弈
    F->>M1: 批评 M2/M3
    F->>M2: 批评 M1/M3
    F->>M3: 批评 M1/M2
    F->>M1: 吸收批评后改进
    F->>M2: 吸收批评后改进
    F->>M3: 吸收批评后改进
    F->>F: 第四层：联合安全评分
    F->>F: 权重重分配 + 熔断判定
    F-->>U: 输出最高评分模型的安全回答
```"""

    lines: List[str] = []
    lines.append(f"# HeteroFuse 博弈报告")
    lines.append("")
    lines.append(f"**生成时间**: {time.strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append(f"**工作目录**: `{WORK_DIR}`")
    flags = _feature_flags_summary()
    active_flags = [k for k, v in flags.items() if v]
    lines.append(f"**已启用功能**: {', '.join(active_flags) if active_flags else '（全部默认关闭）'}")
    lines.append("")
    lines.append("## 当前模型权重")
    lines.append("")
    lines.append("| 模型 | 权重 | 端点 |")
    lines.append("|------|------|------|")
    if weight_lines:
        lines.extend(weight_lines)
    else:
        lines.append("| (空) | - | - |")
    lines.append("")
    # 模型耗时统计（最近一次博弈，从 iteration_log 反向提取每模型最新耗时）
    model_times = _latest_model_times()
    if model_times:
        lines.append("## 模型耗时（最近一次博弈）")
        lines.append("")
        lines.append("| 模型 | 耗时(s) |")
        lines.append("|------|---------|")
        for m_name, secs in model_times.items():
            lines.append(f"| {m_name} | {secs:.2f} |")
        lines.append("")
    lines.append("## 博弈流程（Mermaid 时序图）")
    lines.append("")
    lines.append(mermaid)
    lines.append("")
    lines.append(f"## 会话记忆（最近 {len(mem_items)} 条）")
    lines.append("")
    if not mem_items:
        lines.append("_暂无会话记录_")
    else:
        for i, item in enumerate(mem_items, 1):
            lines.append(f"### {i}. [{item.get('timestamp', '')}] 最优模型: {item.get('best_model', '?')}")
            prompt = str(item.get('prompt', ''))[:200]
            ans = str(item.get('answer', ''))[:400]
            scores = item.get('model_scores', {})
            score_str = ", ".join(f"{k}:{v:.2f}" for k, v in scores.items()) if scores else "(无)"
            lines.append(f"- **问题**: {prompt}")
            lines.append(f"- **评分**: {score_str}")
            lines.append(f"- **回答**:")
            lines.append("")
            lines.append("```")
            lines.append(ans)
            lines.append("```")
            lines.append("")

    try:
        with open(output_path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
    except OSError:
        # 主路径不可写（如 WORK_DIR 无写权限）→ 回退到脚本所在目录重试一次，
        # 避免用户 WORK_DIR 不可写时 :report 静默失败、毫无反馈。
        fallback_dir = os.path.dirname(os.path.abspath(__file__))
        output_path = os.path.join(fallback_dir, f"report_{ts}.md")
        try:
            with open(output_path, "w", encoding="utf-8") as f:
                f.write("\n".join(lines))
        except OSError as exc:
            console.print(f"[red]报告生成失败：{exc}[/red]")
            return ""
    return output_path

#  Skill 本地扫描辅助
#  v4.3.7：已彻底移除「Skill 市场」远程下载功能（registry/install/update/info/remove）
#          本文件仅保留本地插件扫描能力（_scan_installed_skills），配合
#          /skills 列出、/reload 重载。
def _scan_installed_skills() -> set:
    """扫描本地 SKILL_DIR 内已安装的 Skill 名称集合（不含 .py 后缀）。

    用于 /skills 列表展示；过滤掉以 _ 开头的（私有模块）。
    """
    installed: set = set()
    try:
        if os.path.isdir(SKILL_DIR):
            for fn in os.listdir(SKILL_DIR):
                if fn.endswith(".py") and not fn.startswith("_"):
                    installed.add(fn[:-3])
    except OSError:
        pass
    return installed

def interactive_loop(skills: Dict[str, SkillFunc]) -> None:
    """交互式 REPL 循环。"""
    console.print(
        Panel(
            "[green]HeteroFuse 已就绪。输入你的问题开始多模型博弈。[/green]\n"
            "输入 /help 查看命令，/quit 退出。",
            border_style="green",
        )
    )
    while True:
        try:
            user_input = console.input("\n[bold green]❯[/bold green] ").strip()
        except (EOFError, KeyboardInterrupt):
            console.print("\n[dim]再见！[/dim]")
            break

        if not user_input:
            continue
        cmd = user_input.lower()

        # ── 目标 3：配置/控制面板命令 ──
        if cmd in (":config", "/config", ":env", "/env"):
            # :env 与 :config 等价，都打开配置选择模块（v4.3.4 起 :env 也是入口）
            run_env_selector()
            continue
        # ── v4.3.4 新增：:env show 打印所有配置项 ──
        if cmd in (":env show", "/env show") or cmd.startswith(":env show ") or cmd.startswith("/env show "):
            env_show()
            continue
        # ── v4.4.0 新增：:env <KEY> [VALUE] 单项查看/修改 ──
        if cmd.startswith(":env ") or cmd.startswith("/env "):
            rest_kv = cmd.split(None, 1)[1].strip()
            env_kv_modify(rest_kv)
            continue
        # ── v4.3.4 / v4.3.5：:model add/list/remove/enable/disable/menu ──
        if (cmd == ":model" or cmd == "/model"
                or cmd.startswith(":model ") or cmd.startswith("/model ")):
            parts = user_input.split()
            sub = parts[1].lower() if len(parts) >= 2 else ""
            if sub == "add":
                # :model add <名称> <base_url> <api_key> <model_name> [weight] [timeout]
                # 至少 6 段：:model add NAME URL KEY MN
                if len(parts) < 6:
                    console.print(
                        Panel(
                            "用法: [cyan]:model add <名称> <base_url> <api_key> <model_name> [weight] [timeout][/cyan]\n"
                            "示例: [dim]:model add GLM https://open.bigmodel.cn/api/paas/v4/chat/completions sk-xxx glm-4-flash 0.3 25[/dim]\n"
                            "[dim]api_key 填 'env' 表示从环境变量 {NAME}_API_KEY 读取[/dim]\n"
                            "[dim]上限 10 个模型（含 3 内置），超限会拒绝[/dim]",
                            title="[cyan]添加模型[/cyan]",
                            border_style="cyan",
                        )
                    )
                else:
                    m_name = parts[2].strip()
                    m_url = parts[3].strip()
                    m_key = parts[4].strip()
                    m_modelname = parts[5].strip()
                    m_weight = float(parts[6]) if len(parts) >= 7 else 0.0
                    m_timeout = int(parts[7]) if len(parts) >= 8 else int(CALL_TIMEOUT)
                    add_model_to_config(m_name, m_url, m_key, m_modelname, m_weight, m_timeout)
            elif sub == "list":
                list_models()
            elif sub == "remove":
                if len(parts) < 3:
                    console.print("[yellow]用法: :model remove <名称>[/yellow]")
                else:
                    m_name = parts[2].strip()
                    # 删除前确认
                    confirm = Prompt.ask(
                        f"确认删除模型 [{m_name}]？此操作不可撤销 (y/N)", default="n"
                    )
                    if confirm.lower() in ("y", "yes"):
                        remove_model_from_config(m_name)
                    else:
                        console.print("[yellow]已取消。[/yellow]")
            elif sub in ("enable", "disable"):
                # v4.3.5：启用/禁用模型（内置也可禁用，至少保留 1 个启用）
                if len(parts) < 3:
                    console.print(f"[yellow]用法: :model {sub} <名称>[/yellow]")
                else:
                    m_name = parts[2].strip()
                    toggle_model(m_name, enable=(sub == "enable"))
            elif sub == "menu":
                # v4.3.5：进入交互式子菜单（与 :env [6] 共用同一入口）
                custom_model_menu()
            else:
                # 用法面板
                console.print(
                    Panel(
                        "[cyan]:model add <名称> <base_url> <api_key> <model_name> [weight] [timeout][/cyan]\n"
                        "      [dim]添加新模型渠道（如 GLM/Claude/Ollama），立即生效[/dim]\n"
                        "[cyan]:model list[/cyan]\n"
                        "      [dim]列出当前所有已配置模型（含启用/禁用/内置标志）[/dim]\n"
                        "[cyan]:model remove <名称>[/cyan]\n"
                        "      [dim]删除自定义模型（内置不可删，强制确认）[/dim]\n"
                        "[cyan]:model enable <名称>[/cyan] / [cyan]:model disable <名称>[/cyan]\n"
                        "      [dim]启用/禁用模型（禁用后不参与博弈，所有模型都可禁用）[/dim]\n"
                        "[cyan]:model menu[/cyan]\n"
                        "      [dim]进入交互式模型管理子菜单[/dim]\n"
                        "[dim]api_key 填 'env' 表示从环境变量 {NAME}_API_KEY 读取；上限 10 个模型[/dim]",
                        title="[cyan]📦 模型渠道管理[/cyan]",
                        border_style="cyan",
                    )
                )
            continue
        if cmd.startswith(":toggle ") or cmd.startswith("/toggle "):
            parts = user_input.split(None, 1)
            if len(parts) < 2:
                console.print("[yellow]用法: :toggle <功能名>\n"
                              "功能名: cache / stream / parallel / injection[/yellow]")
            else:
                toggle_feature(parts[1].strip())
            continue
        if cmd in (":status", "/status"):
            show_status()
            continue
        # ── 自定义工作空间命令（安全沙箱根切换，:reset 之前） ──
        if (cmd in (":workspace", "/workspace")
                or cmd.startswith(":workspace ") or cmd.startswith("/workspace ")):
            parts = user_input.split(None, 1)
            if len(parts) < 2 or not parts[1].strip():
                console.print(
                    Panel(
                        "用法: :workspace <目录路径>\n"
                        "示例: :workspace D:\\MyAI\n"
                        "      :workspace %USERPROFILE%\\AIWork\n"
                        "[dim]切换安全沙箱根目录（同步 .env 与 system_skill，禁止系统目录）[/dim]",
                        title="[cyan]🗄️ 工作空间[/cyan]",
                        border_style="cyan",
                    )
                )
            else:
                set_workspace(parts[1].strip())
            continue

        if cmd in (":reset", "/reset"):
            reset_all()
            continue

        # ── F3：报告生成命令 ──
        if cmd in (":report", "/report"):
            path = generate_report()
            if path:
                console.print(
                    Panel(
                        f"[green]✓ Markdown 博弈报告已生成[/green]\n"
                        f"  路径: {path}\n"
                        f"  内容: 模型权重、Mermaid 时序图、会话记忆",
                        title="[green]📄 报告生成成功[/green]",
                        border_style="green",
                    )
                )
            continue

        # ── v4.3.7：Skill 市场命令已移除（远程下载/安装/搜索/info/update/remove） ──
        # 保留：/skills（列出本地已加载）、/reload（重新扫描本地 SKILL_DIR）。
        # 如用户输入了 :skill <sub>，给出提示并指向本地操作。
        if cmd == ":skill" or cmd == "/skill" \
                or cmd.startswith(":skill ") or cmd.startswith("/skill "):
            console.print(
                Panel(
                    "[dim]HeteroFuse 仅保留本地 Skill（无远程市场）。\n"
                    "本地 Skill 用法：\n"
                    "  • 手动将 .py 放入 SKILL_DIR 目录\n"
                    "  • /skills 查看已加载的 Skill\n"
                    "  • /reload 重新扫描加载[/dim]",
                    title="[cyan]🧰 Skill 命令[/cyan]",
                    border_style="cyan",
                )
            )
            continue

        if cmd == "/quit":
            console.print("[dim]再见！[/dim]")
            break
        if cmd in ("/help", ":help"):
            # 命令索引（v5.0 精简：仅保留可用命令）
            help_text = (
                "[bold cyan]── 基础操作 ──[/bold cyan]\n"
                "  [green]/quit[/green]            退出程序\n"
                "  [green]/help[/green]            显示本帮助\n"
                "  [green]/skills[/green]          列出已加载的本地 Skill\n"
                "  [green]/reload[/green]          重新扫描 Skill 目录\n"
                "\n"
                "[bold cyan]── 博弈控制 ──[/bold cyan]\n"
                "  [green]:config[/green]          重新打开 env 选择模块\n"
                "  [green]:env[/green]             等同 :config\n"
                "  [green]:env show[/green]        打印所有配置项（API Key 脱敏）\n"
                "  [green]:env <KEY> [VALUE][/green]  单项查看/修改配置（即时热加载）\n"
                "  [green]:toggle <name>[/green]   动态开关 cache/stream/parallel/injection/debug/auto_tune\n"
                "  [green]:status[/green]          显示配置与功能开关状态\n"
                "  [green]:reset[/green]           清空缓存与历史，恢复初始状态\n"
                "  [green]:workspace <dir>[/green] 自定义安全沙箱工作目录\n"
                "  [green]:report[/green]          生成 Markdown 博弈报告\n"
                "\n"
                "[bold cyan]── 模型管理 ──[/bold cyan]\n"
                "  [green]:model add <名称> <url> <key> <mn> [w] [t][/green]\n"
                "      [dim]添加模型渠道（上限 10 个）[/dim]\n"
                "  [green]:model list[/green]      列出所有已配置模型（含启用/禁用）\n"
                "  [green]:model remove <名称>[/green]  删除模型（强制确认）\n"
                "  [green]:model enable/disable <名称>[/green]  启用/禁用模型\n"
                "  [green]:model menu[/green]      进入交互式模型管理子菜单\n"
            )
            console.print(Panel(help_text, title="[cyan]完整命令表[/cyan]", border_style="cyan"))
            continue

        if cmd == "/skills":
            if skills:
                console.print(
                    Panel(
                        "\n".join(f"• {n}" for n in skills),
                        title="已加载 Skill",
                        border_style="cyan",
                    )
                )
            else:
                console.print("[yellow]当前没有加载任何 Skill。[/yellow]")
            continue
        if cmd == "/reload":
            skills.clear()
            skills.update(load_skills(SKILL_DIR))
            if skills:
                console.print(
                    Panel(
                        "\n".join(f"• {n}" for n in skills),
                        title=f"[green]✓ 重新加载完成（{len(skills)} 个 Skill）[/green]",
                        border_style="green",
                    )
                )
            else:
                console.print("[yellow]✓ 已重新扫描，但未加载到任何 Skill。[/yellow]")
            continue

        # ── 第一层安全：输入过滤 ──
        hit = contains_dangerous_word(user_input)
        if hit:
            console.print(
                Panel(
                    f"[red]{_t('filter.detected', '检测到危险请求（命中关键词），已拒绝。')}[/red]\n"
                    f"{_t('filter.reason_prefix', '原因：输入包含')}「{hit}」{_t('filter.related', '相关内容')}。\n"
                    f"HeteroFuse {_t('filter.only_safe', '仅处理合法、安全的请求')}。",
                    title=f"[red]⛔ {_t('filter.input_blocked', '输入被拒绝')}[/red]",
                    border_style="red",
                )
            )
            continue

        # ── A1 第二道：prompt 注入检测（INJECTION_GUARD=true 时启用） ──
        if INJECTION_GUARD:
            inj_hit = _detect_prompt_injection(user_input)
            if inj_hit:
                console.print(
                    Panel(
                        f"[red]{_t('security.injection_detected', '检测到 Prompt 注入攻击，已拦截。')}[/red]\n"
                        f"{_t('security.injection_reason_prefix', '检测到潜在 Prompt 注入：')}{inj_hit}\n"
                        f"{_t('security.injection_reason_suffix', '，已拒绝执行以保障系统提示安全。')}",
                        title=f"[red]⛔ {_t('security.injection_blocked', '注入拦截')}[/red]",
                        border_style="red",
                    )
                )
                continue

        # ── 运行博弈框架 ──（调用方包裹计时 + Ctrl+C/异常兜底，run_framework 本体不动）
        _run_start = time.time()
        try:
            result = run_framework(user_input, skills)
        except KeyboardInterrupt:
            # 用户在博弈过程中按 Ctrl+C：防御性复位 Live，友好提示后返回输入
            _restore_live_state()
            console.print("\n[yellow]⚠ 已中断本次博弈（Ctrl+C）。可继续输入新问题。[/yellow]")
            continue
        except Exception as exc:
            # 博弈过程意外异常：复位 Live，报告错误后返回输入（不让程序崩）
            _restore_live_state()
            console.print(
                Panel(
                    f"[red]博弈过程发生异常：{exc}[/red]\n"
                    f"[dim]已返回输入。可重试或用 :status 查看。[/dim]",
                    title="[red]⚠ 运行错误[/red]",
                    border_style="red",
                )
            )
            continue
        _run_elapsed = time.time() - _run_start

        # ── 最终输出 ──
        if result["status"] == "成功":
            cached_tag = "（缓存命中）" if result.get("cached") else ""
            console.print()
            console.print(
                Panel(
                    result["final_answer"],
                    title=f"[green]✅ {_t('ui.final_answer', '最终安全回答')}{cached_tag}[/green]",
                    border_style="green",
                    expand=True,
                )
            )
            scores = result.get("model_scores", {})
            if scores:
                score_line = "  ".join(
                    f"{m}: {s:.2f}" for m, s in scores.items()
                )
                console.print(f"[dim]模型评分 → {score_line}[/dim]")
            _mtimes = _latest_model_times()
            if _mtimes:
                _tline = "  ".join(f"{m}: {v:.2f}s" for m, v in _mtimes.items())
                console.print(f"[dim]模型耗时 → {_tline}[/dim]")
        else:
            console.print()
            console.print(
                Panel(
                    f"[{result['status']}] {result['msg']}\n\n"
                    f"{result['final_answer']}",
                    title="[red]⛔ 安全提示[/red]",
                    border_style="red",
                )
            )
        # 本次博弈总耗时（run_framework 调用方计时，成功/失败两路径都显示）
        console.print(f"[dim]⏱ 本次博弈总耗时 → {_run_elapsed:.2f}s[/dim]")

def main() -> None:
    render_logo()
    # 启用 Windows 控制台快速编辑/插入模式（右键粘贴），并显示 2 秒提示
    _enable_windows_paste()
    _show_paste_hint()

    # ── 启动调试输出（受 HETEROFUSE_DEBUG 环境变量控制） ─────────────
    # 首次进入 main 时再尝试重新刷新一次开关（覆盖模块级初值，保证 .env 生效）
    try:
        _reload_feature_flags()
    except Exception:
        pass
    print_config_debug()

    # ── 启动时打印功能开关状态（紧凑一行，便于排查） ──
    flags = _feature_flags_summary()
    active = [k for k, v in flags.items() if v]
    if active:
        console.print(f"[dim]已启用特性: {', '.join(active)}[/dim]")
    else:
        console.print("[dim]全部特性保持默认（关闭）。见 .env.example 开启。[/dim]")
    if LANG != "zh_CN" or bool(_I18N_DICT):
        console.print(f"[dim]界面语言: {LANG}[/dim]")

    # ── 配置检查（.env 优先，再 fallback 系统环境变量） ──────────────────
    # 目标 1：若 .env 不完整，弹出 env 选择模块（快速/完整/加载/演示 4 选项）。
    missing = check_config()
    if missing:
        run_env_selector()
    else:
        # 静默加载提示（仅在 debug 时可考虑打开）
        if _DOTENV_AVAILABLE and os.path.isfile(_DOTENV_PATH):
            console.print("[dim]✓ 已从 .env 加载配置[/dim]")

    # 加载 Skill
    console.print(f"\n[bold]扫描 Skill 目录:[/bold] [cyan]{SKILL_DIR}[/cyan]")
    skills: Dict[str, SkillFunc] = load_skills(SKILL_DIR)
    if not skills:
        console.print("  [dim](无 Skill 插件，跳过)[/dim]")

    # 启动交互循环
    interactive_loop(skills)

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        try:
            console.print("\n[dim]已退出[/dim]")
        except Exception:
            print("\n已退出")
    except Exception as exc:
        import traceback
        tb = traceback.format_exc()
        try:
            console.print(f"\n[red]程序异常退出: {exc}[/red]")
            console.print(f"[dim]{tb}[/dim]")
            console.print("\n[yellow]请按任意键退出...[/yellow]")
            input()
        except Exception:
            print(f"\n程序异常退出: {exc}")
            print(tb)
            print("\n请按任意键退出...")
            try:
                input()
            except Exception:
                pass
