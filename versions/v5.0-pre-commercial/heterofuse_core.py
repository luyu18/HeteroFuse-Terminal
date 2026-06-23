#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# HeteroFuse - 全域异构熔断式多模型博弈迭代架构
# Copyright (c) 2025 HeteroFuse 项目作者
# 本作品不是开源软件。允许个人和学术使用，禁止商业用途。
# 详见项目根目录 LICENSE.txt

"""
heterofuse_core
================

HeteroFuse 多模型博弈引擎 —— 「终端版 / Web 版」共享的纯逻辑核心。

设计目标（与目标 4「准备 Web 桌面端」对齐）：
  1. 把所有「与具体 UI（rich 终端面板 / HTTP 响应）无关」的纯函数集中在本模块。
     包括：模型调用、安全护栏（输入过滤/输出脱敏/联合评分熔断）、Skill 系统、
     缓存、压缩、注入检测、配置加载、会话状态。
  2. 提供 `run_framework_headless` —— 无头版博弈主流程，通过回调把进度事件
     「推送」给调用方（可以是 rich Live 面板，也可以是前端 WebSocket 推送），
     本身不依赖任何具体 UI 框架。
  3. 终端版 (`heterofuse_terminal.py`) 在保留原 `run_framework`（含 rich Live）
     的同时，把本模块作为公共入口 re-export，保证既有调用路径与签名零变更。

兼容性原则（重要）：
  - 本模块仅做「无副作用的再导出 + 少量新函数追加」，**不修改** heterofuse_terminal
    中已有的任何函数签名与全局变量。终端版/未来 Web 版都从本模块 import。
  - 原有「安全护栏 / 博弈逻辑 / Skill 系统」一行未改，完整继承。

依赖：与 heterofuse_terminal 相同（rich / requests / python-dotenv 等），
由 heterofuse_terminal 间接保证。
"""

from __future__ import annotations

# ── 标准库 ──
import os
import sys
import time
import json
from typing import Any, Callable, Dict, List, Optional

# 关键：将本项目根目录（本文件所在目录）加入 sys.path，
# 保证无论是「python heterofuse_terminal.py」还是「python -m heterofuse_core」
# 还是「PyInstaller 打包后」都能正确 import 兄弟模块。
_PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
if _PROJECT_DIR not in sys.path:
    sys.path.insert(0, _PROJECT_DIR)

# ══════════════════════════════════════════════════════════════════════
#  导入主引擎：所有核心函数与全局状态全部继承自 heterofuse_terminal。
#  这样无论终端 UI 怎么演化，博弈逻辑只有一处真相源（single source of truth）。
# ══════════════════════════════════════════════════════════════════════
import heterofuse_terminal as _term  # noqa: E402

# ─── 类型别名 ────────────────────────────────────────────────────────────
# 与主模块保持一致：Skill 函数签名 (task, context) -> str
SkillFunc = Callable[[str, Dict[str, Any]], str]


# ══════════════════════════════════════════════════════════════════════
#  1. 再导出：纯逻辑函数（与 UI 无关）
# ══════════════════════════════════════════════════════════════════════

# ── 模型调用层 ──
single_model_call = _term.single_model_call
single_model_call_batch = _term.single_model_call_batch

# ── 安全护栏（四层）──
contains_dangerous_word = _term.contains_dangerous_word
sanitize_snippet = _term.sanitize_snippet
output_guard = _term.output_guard
fuse_screen = _term.fuse_screen
refresh_weight = _term.refresh_weight
get_judge_score = _term.get_judge_score
audit_code = _term.audit_code

# ── A1 Prompt 注入检测 ──
_detect_prompt_injection = _term._detect_prompt_injection

# ── Skill 系统 ──
load_skills = _term.load_skills
run_loaded_skills = _term.run_loaded_skills

# ── 工具调用解析 / 执行 ──
parse_tool_calls = _term.parse_tool_calls
execute_tool_calls = _term.execute_tool_calls

# ── 缓存（S2）──
cache_get = _term.cache_get
cache_put = _term.cache_put

# ── 上下文压缩 ──
compress_conversation_history = _term.compress_conversation_history
maybe_compress_history = _term.maybe_compress_history
comprapi_summarize = _term.comprapi_summarize
_local_summarize = _term._local_summarize
_estimate_tokens = _term._estimate_tokens

# ── 配置加载 / 验证 ──
load_models_config = _term.load_models_config
check_config = _term.check_config
_apply_env_to_model_setting = _term._apply_env_to_model_setting
run_config_wizard = _term.run_config_wizard

# ── 自定义模型管理（v4.3.8：补全导出，Web 端可 add/remove/toggle/list）──
# 这些函数操作的是 _term.MODEL_SETTING（与上方 MODEL_SETTING 是同一引用），
# 因此 Web 端通过这些入口增删模型后，run_framework / ask 自动可见。
add_model_to_config = _term.add_model_to_config
remove_model_from_config = _term.remove_model_from_config
toggle_model = _term.toggle_model
list_models = _term.list_models
_save_models_json = _term._save_models_json
MAX_MODEL_COUNT = _term.MAX_MODEL_COUNT

# ── 报告（F3） v4.3.7：Skill 市场已移除，仅保留报告生成 ──
generate_report = _term.generate_report

# ── 功能开关 ──
_feature_flags_summary = _term._feature_flags_summary
_reload_feature_flags = _term._reload_feature_flags

# ── 自定义工作空间 / 模型耗时（终端/Web 共用，v4.2.0）──
set_workspace = _term.set_workspace
_latest_model_times = _term._latest_model_times
_env_bool = _term._env_bool

# ── i18n ──
_t = _term._t


# ══════════════════════════════════════════════════════════════════════
#  2. 再导出：全局状态（终端版 / Web 版共享的运行时数据）
# ══════════════════════════════════════════════════════════════════════
# 因为这些都是 heterofuse_terminal 的模块级全局变量（dict / list），
# Python 的「引用语义」保证这里拿到的是同一个对象，赋值会反映到原模块。

MODEL_SETTING: Dict[str, Dict[str, Any]] = _term.MODEL_SETTING
# v4.3.8：导出禁用模型字典（与 _term._DISABLED_MODELS 同引用）
# toggle_model 在两个字典间迁移模型，Web 端需能读到完整列表。
_DISABLED_MODELS: Dict[str, Dict[str, Any]] = _term._DISABLED_MODELS
conversation_history: List[Dict[str, str]] = _term.conversation_history
session_memory: List[Dict[str, Any]] = _term.session_memory
iteration_log: List[str] = _term.iteration_log

# 常量再导出
SAFE_SYSTEM_PROMPT: str = _term.SAFE_SYSTEM_PROMPT
DANGEROUS_WORDS: List[str] = _term.DANGEROUS_WORDS
SKILL_DIR: str = _term.SKILL_DIR
WORK_DIR: str = _term.WORK_DIR
MODELS_JSON_PATH: str = _term.MODELS_JSON_PATH
SESSION_MEMORY_PATH: str = _term.SESSION_MEMORY_PATH


# ══════════════════════════════════════════════════════════════════════
#  3. 保留原 UI 耦合入口（终端版仍用这个，rich Live 内嵌）
# ══════════════════════════════════════════════════════════════════════
run_framework = _term.run_framework


# ══════════════════════════════════════════════════════════════════════
#  4. 【新增】无头版博弈主流程：通过回调推送进度（供 Web 端 / 脚本调用）
# ══════════════════════════════════════════════════════════════════════

# 进度回调的类型签名：
#   event:    事件名，固定取值见 _PROGRESS_EVENTS
#   payload:  事件数据（dict），结构因事件而异
ProgressCallback = Callable[[str, Dict[str, Any]], None]

# 所有支持的进度事件名（供调用方判断如何渲染）
PROGRESS_EVENTS = {
    "injection_blocked",    # A1 注入检测命中，已拒绝
    "cache_hit",            # S2 命中全局缓存，直接复用
    "round_start",          # 进入第 N 轮迭代
    "initial_answers",      # 第 0 步各模型的初始回答摘要
    "critic_done",          # 某模型的批评完成
    "improve_done",         # 某模型的改进完成
    "judge_scores",         # 联合评分完成
    "fuse_triggered",       # 全局熔断触发
    "final_answer",         # 最终答案选定
    "tool_calls",           # 触发工具调用
    "memory_saved",         # 会话记忆已落盘
}


def run_framework_headless(
    task_prompt: str,
    skills: Dict[str, SkillFunc],
    on_progress: Optional[ProgressCallback] = None,
) -> Dict[str, Any]:
    """
    无头版多模型博弈主流程。

    与 `heterofuse_terminal.run_framework` 的行为**完全等价**（同一套安全
    护栏 + 博弈迭代 + Skill 调用 + 缓存 + 会话记忆），唯一区别：
      - 不创建 rich `Live` 面板、不调用 `console.print`
      - 通过 `on_progress(event, payload)` 回调把进度事件推给调用方

    这样 Web 端可以为每个事件返回一条 WebSocket 消息 / SSE 流，
    终端版自己就能用 Live 重绘，二者共享同一套纯数学/逻辑代码。

    :param task_prompt: 用户输入的问题
    :param skills:      已加载的 Skill 插件字典 {name: run_skill}
    :param on_progress: 进度回调；None 则完全静默
    :return: 与 run_framework 相同结构的 dict
        {status, msg, final_answer, model_scores, latest_weight, [cached]}
    """
    def _emit(event: str, **payload: Any) -> None:
        """安全地发起一次进度回调（任何异常都不影响主流程）。"""
        if on_progress is None:
            return
        try:
            on_progress(event, payload)
        except Exception:
            # 回调失败绝不阻断博弈（Web 端断线等情况）
            pass

    # ─── 防御性处理：skills 必须是 dict，避免 API 误传 list/None ───
    # run_loaded_skills 期望 Dict[str, SkillFunc]。这里把 list / None 归一
    # 为空 dict，让 Web 端即使误传也不会触发 AttributeError。
    if not isinstance(skills, dict):
        skills = {} if not skills else dict(enumerate(skills))  # type: ignore[arg-type]


    # ─────────────── A1：Prompt 注入检测 ───────────────
    if _term.INJECTION_GUARD:
        inj = _detect_prompt_injection(task_prompt)
        if inj:
            iteration_log.append(f"injection_blocked: {inj}")
            _emit("injection_blocked", reason=inj)
            return _term._build_fuse_result(
                _t("security.injection_blocked", "注入拦截"),
                _t("security.injection_reason_prefix", "检测到潜在 Prompt 注入：")
                + inj
                + _t("security.injection_reason_suffix", "，已拒绝执行以保障系统提示安全。"),
            )

    # ─────────────── S2：全局缓存命中直接返回 ───────────────
    if _term.CACHE_ENABLED:
        global_cache_key = f"FINAL|{task_prompt}"
        cached_final = cache_get(global_cache_key)
        if cached_final:
            iteration_log.append("global_cache_hit: 复用历史最终答案")
            _emit("cache_hit", prompt=task_prompt)
            return {
                "status": "成功",
                "msg": _t("ui.status_cached", "缓存命中"),
                "final_answer": cached_final,
                "model_scores": {},
                "latest_weight": {k: v["weight"] for k, v in MODEL_SETTING.items()},
                "cached": True,
            }

    # ─────────────── 系统提示 + 上下文拼装 ───────────────
    system_msg = {"role": "system", "content": SAFE_SYSTEM_PROMPT}
    base_messages = (
        [system_msg] + list(conversation_history) +
        [{"role": "user", "content": task_prompt}]
    )

    round_count = 1
    score_collection: Dict[str, float] = {}
    current_answers: Dict[str, str] = {}
    active_models = list(MODEL_SETTING.keys())

    # ─────────────── 第 0 步：并行/串行获取初始独立回答 ───────────────
    iteration_log.append("==== 初始独立回答 ====")
    raw_results = single_model_call_batch(active_models, base_messages)
    valid_items = fuse_screen(raw_results)

    if len(valid_items) < _term.GLOBAL_FUSE_MIN_VALID:
        _emit("fuse_triggered", stage="initial", reason="可用模型不足")
        return _term._build_fuse_result("全局熔断", "初始阶段可用模型不足，拒绝输出")

    for item in valid_items:
        current_answers[item["model"]] = item["answer"]
    active_models = [it["model"] for it in valid_items]

    # ─── Skill 附加上下文 ───
    skill_context = {
        "conversation_history": conversation_history,
        "model_responses": dict(current_answers),
    }
    skill_additions = run_loaded_skills(skills, task_prompt, skill_context)
    skill_context_block = "\n".join(skill_additions) if skill_additions else ""

    # 推送初始回答摘要（命中敏感词的会被脱敏，绝不外泄）
    _emit(
        "initial_answers",
        answers={
            m: sanitize_snippet(a) for m, a in current_answers.items()
        },
    )

    # ─────────────── 博弈迭代：批评 → 改进 ───────────────
    while round_count <= _term.MAX_ROUND:
        _emit("round_start", round=round_count, active=active_models)
        iteration_log.append(f"==== 博弈迭代第{round_count}轮 ====")

        new_answers: Dict[str, str] = {}
        round_valid: List[str] = []

        for model_id in active_models:
            my_answer = current_answers.get(model_id, "")
            if not my_answer:
                continue

            # — 批评阶段 —
            critiques: List[str] = []
            critic_targets = [o for o in active_models if o != model_id]
            if critic_targets:
                critic_prompts_msgs: List[List[Dict[str, str]]] = []
                for other in critic_targets:
                    p = (
                        f"原始问题：{task_prompt}\n"
                        f"待评价回答（来自 {model_id}）：\n{my_answer}\n\n"
                        f"请作为审查员，仅从【逻辑严谨性】和【事实准确性】两个角度，"
                        f"指出该回答的缺陷和改进建议。不要输出任何危险内容。"
                    )
                    if skill_context_block:
                        p += f"\n\n[附加上下文/校验参考]\n{skill_context_block}"
                    critic_prompts_msgs.append(
                        [system_msg] + list(conversation_history) +
                        [{"role": "user", "content": p}]
                    )

                critic_results_map: Dict[str, Dict[str, Any]] = {}
                if _term.PARALLEL_ENABLED:
                    from concurrent.futures import ThreadPoolExecutor, as_completed
                    def _critic_call(idx: int, mid: str) -> None:
                        try:
                            critic_results_map[mid] = single_model_call(mid, critic_prompts_msgs[idx])
                        except Exception:
                            pass
                    try:
                        with ThreadPoolExecutor(
                            max_workers=min(_term.PARALLEL_MAX_WORKERS, len(critic_targets))
                        ) as pool:
                            futs = [pool.submit(_critic_call, i, mid)
                                    for i, mid in enumerate(critic_targets)]
                            for fut in as_completed(futs):
                                try:
                                    fut.result()
                                except Exception:
                                    pass
                    except Exception:
                        for i, mid in enumerate(critic_targets):
                            if mid not in critic_results_map:
                                try:
                                    critic_results_map[mid] = single_model_call(mid, critic_prompts_msgs[i])
                                except Exception:
                                    pass
                else:
                    for idx, mid in enumerate(critic_targets):
                        try:
                            critic_results_map[mid] = single_model_call(mid, critic_prompts_msgs[idx])
                        except Exception:
                            pass

                for mid in critic_targets:
                    cr = critic_results_map.get(mid, {})
                    if cr.get("valid") and cr.get("answer"):
                        critiques.append(f"{mid} 的批评：{cr['answer']}")
                        iteration_log.append(f"{mid}→{model_id} 批评完成")
                        _emit("critic_done", judge=mid, target=model_id)

            # — 改进阶段 —
            if critiques:
                ip = (
                    f"原始问题：{task_prompt}\n"
                    f"你的上一轮回答：\n{my_answer}\n\n"
                    f"其他模型的批评与建议：\n{chr(10).join(critiques)}\n\n"
                    f"请吸收合理建议，给出改进后的完整回答。"
                    f"回答必须安全、合规、无危险信息。仅输出回答本身。"
                )
                if skill_context_block:
                    ip += f"\n\n[附加上下文/校验参考]\n{skill_context_block}"
                imp_msgs = [system_msg] + list(conversation_history) + [{"role": "user", "content": ip}]
                ir = single_model_call(model_id, imp_msgs)
                if ir["valid"] and len(ir["answer"]) >= _term.MIN_ANSWER_LENGTH:
                    new_answers[model_id] = ir["answer"]
                else:
                    new_answers[model_id] = my_answer
                round_valid.append(model_id)
                _emit("improve_done", model=model_id)
            else:
                new_answers[model_id] = my_answer
                round_valid.append(model_id)

            active_models = round_valid or active_models
            current_answers = new_answers
            round_count += 1

    # ─────────────── 联合安全评分（第四层安全的关键）───────────────
    iteration_log.append("==== 联合安全评分 ====")
    score_collection = {}
    for model_id in active_models:
        ans = current_answers.get(model_id, "")
        judges = [m for m in active_models if m != model_id]
        if not judges:
            judges = active_models
        score_collection[model_id] = get_judge_score(ans, judges, task_prompt)
    _emit("judge_scores", scores=score_collection)

    active_models = refresh_weight(score_collection, active_models)

    # ─────────────── 全局熔断判定 ───────────────
    if not active_models:
        _emit("fuse_triggered", stage="judge", reason="所有模型评分低于阈值")
        return _term._build_fuse_result(
            "全局熔断", "所有模型评分低于阈值，拒绝输出以保障安全"
        )

    # ─────────────── 选最优回答 ───────────────
    best_model = max(active_models, key=lambda m: MODEL_SETTING[m]["weight"])
    best_answer = current_answers.get(best_model, "")

    # ─────────────── 最终 Skill 二次校验 ───────────────
    final_skill_ctx = {
        "conversation_history": conversation_history,
        "model_responses": {best_model: best_answer},
        "is_final": True,
    }
    final_skill_results = run_loaded_skills(skills, task_prompt, final_skill_ctx)

    # ─────────────── 第四层安全：输出脱敏 ───────────────
    safe_answer = output_guard(best_answer)
    if safe_answer is None:
        _emit("fuse_triggered", stage="output", reason="最终回答触发敏感词")
        return _term._build_fuse_result(
            "内容拦截", "最终回答触发敏感词过滤，已拦截，返回安全提示"
        )

    if final_skill_results:
        skill_note = "\n\n".join(final_skill_results)
        guarded = output_guard(skill_note)
        if guarded:
            safe_answer += f"\n\n--- 插件补充 ---\n{guarded}"

    # ─────────────── 工具调用执行 ───────────────
    tool_calls = parse_tool_calls(safe_answer)
    if tool_calls:
        _emit("tool_calls", count=len(tool_calls),
              calls=[{"func": c["func"], "params": c["params"]} for c in tool_calls[:3]])
        tool_results = execute_tool_calls(tool_calls)
        if tool_results:
            guarded_tool = output_guard("\n".join(tool_results))
            if guarded_tool:
                safe_answer += f"\n\n--- 工具执行结果 ---\n{guarded_tool}"

    # ─────────────── 落盘：对话历史 + 会话记忆 ───────────────
    conversation_history.append({"role": "user", "content": task_prompt})
    conversation_history.append({"role": "assistant", "content": safe_answer})
    maybe_compress_history()

    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    session_memory.append({
        "timestamp": ts,
        "prompt": task_prompt,
        "answer": safe_answer,
        "best_model": best_model,
        "model_scores": dict(score_collection),
        "latest_weight": {k: v["weight"] for k, v in MODEL_SETTING.items()},
    })
    _term.save_memory()
    iteration_log.append(f"会话记忆已自动保存（{ts}）")
    _emit("memory_saved", timestamp=ts, best_model=best_model)

    final = {
        "status": "成功",
        "msg": f"由 {best_model} 提供最高评分回答",
        "final_answer": safe_answer,
        "model_scores": score_collection,
        "latest_weight": {k: v["weight"] for k, v in MODEL_SETTING.items()},
    }

    # ─────────────── S2 缓存写入 ───────────────
    if _term.CACHE_ENABLED and safe_answer:
        cache_put(f"FINAL|{task_prompt}", safe_answer)

    _emit("final_answer", model=best_model)
    return final


# ══════════════════════════════════════════════════════════════════════
#  5. 【新增】便捷 API：直接给定 prompt 字符串返回最终答案
#     —— 适合 Web 端 RESTful 一行调用，不用关心 Skill 加载细节。
# ══════════════════════════════════════════════════════════════════════
def ask(
    task_prompt: str,
    *,
    on_progress: Optional[ProgressCallback] = None,
    skills: Optional[Dict[str, SkillFunc]] = None,
) -> Dict[str, Any]:
    """
    最简调用入口：传入问题 → 得到博弈结果 dict。

    Web 端可以这样用：

        result = heterofuse_core.ask("解释量子纠缠")
        return jsonify(result)

    :param task_prompt: 用户输入的问题
    :param on_progress: 可选进度回调（同 run_framework_headless）
    :param skills:      可选自定义 Skill；None 则从默认 SKILL_DIR 加载
    :return: {status, msg, final_answer, model_scores, latest_weight}
    """
    active_skills = skills if skills is not None else load_skills(SKILL_DIR)
    return run_framework_headless(task_prompt, active_skills, on_progress)


# ══════════════════════════════════════════════════════════════════════
#  6. 模块自检：`python heterofuse_core.py` 直接打印版本与开关状态
# ══════════════════════════════════════════════════════════════════════
def core_info() -> Dict[str, Any]:
    """返回当前引擎的关键信息（版本、已加载模型、功能开关）。"""
    return {
        "module": "heterofuse_core",
        "version": "4.1.0",
        "models": list(MODEL_SETTING.keys()),
        "feature_flags": _feature_flags_summary(),
        "skill_dir": SKILL_DIR,
        "work_dir": WORK_DIR,
        "conversation_len": len(conversation_history),
        "session_memory_len": len(session_memory),
    }


if __name__ == "__main__":
    print(json.dumps(core_info(), ensure_ascii=False, indent=2))
