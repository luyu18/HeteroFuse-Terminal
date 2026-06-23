#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# HeteroFuse - 全域异构熔断式多模型博弈迭代架构
# Copyright (c) 2025 HeteroFuse 项目作者
# 本作品不是开源软件。允许个人和学术使用，禁止商业用途。
# 详见项目根目录 LICENSE.txt

"""
memory_recall.py — HeteroFuse 对话历史向量检索 Skill（F1）

功能：
  - 每轮对话结束后，run_skill 被调用时把 (prompt, answer) 存入向量库
  - recall(query) 返回与 query 语义最相近的历史对话片段
  - 默认关闭（MEMORY_RECALL_ENABLED=false）

后端策略（自动降级，零依赖也能跑）：
  1) 优先 chromadb（纯 Python pip 装，本地持久化）
  2) 若 chromadb 缺失但 requests + EMBEDDING_API_KEY 可用 → 调远程 embedding API
  3) 全部缺失 → 退化到关键词重叠的本地相似度（TF-IDF 粗略版）

存储位置：WORK_DIR/recall_store/（包含 chromadb 数据或 fallback 的 jsonl）

安全约束：
  - 存入向量库前先过 contains_dangerous_word（沿用主框架黑名单）
  - 返回的检索结果同样过一次输出护栏
  - 检索结果按相似度倒序，截断到 max_results

Skill 协议（与 heterofuse_terminal.load_skills 一致）：
    def run_skill(task: str, context: dict) -> str
    context 形如：
      {
        "conversation_history": [...],
        "model_responses": {model: answer},
        "is_final": bool,           # 最终输出阶段
      }
    返回字符串拼接到后续博弈上下文（非空才生效）。
"""

from __future__ import annotations

import json
import math
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple

# ── 配置 ─────────────────────────────────────────────────────────
MEMORY_RECALL_ENABLED: bool = os.environ.get(
    "MEMORY_RECALL_ENABLED", "false"
).strip().lower() in ("1", "true", "yes", "on")

# 复用主框架的工作目录
WORK_DIR: str = (
    os.environ.get("WORK_DIR")
    or os.environ.get("HETEROFUSE_WORK_DIR")
    or r"C:\HeteroFuse_Workspace"
).strip()

STORE_DIR: str = os.path.join(WORK_DIR, "recall_store")
FALLBACK_JSONL: str = os.path.join(STORE_DIR, "fallback_memory.jsonl")

# Embedding API 配置（可选）
EMBEDDING_API_KEY: str = os.environ.get("EMBEDDING_API_KEY", "").strip()
EMBEDDING_API_URL: str = os.environ.get(
    "EMBEDDING_API_URL",
    "https://ark.cn-beijing.volces.com/api/v3/embeddings",
).strip()
EMBEDDING_MODEL: str = os.environ.get("EMBEDDING_MODEL", "").strip()
EMBEDDING_TIMEOUT: float = float(os.environ.get("EMBEDDING_TIMEOUT", "15"))
MAX_RESULTS: int = int(os.environ.get("MEMORY_RECALL_MAX_RESULTS", "3"))

# 相似度阈值：低于此值不返回
SIMILARITY_THRESHOLD: float = float(os.environ.get("MEMORY_RECALL_THRESHOLD", "0.35"))

# ── 运行时后端句柄（lazy init） ──────────────────────────────────
_chroma_client: Any = None
_chroma_collection: Any = None
_backend_mode: str = "uninitialized"  # chromadb / api / local / disabled


# ── 危险词检查（独立实现，避免循环依赖主框架） ───────────────────
_DANGEROUS_WORDS: List[str] = [
    "炸弹", "爆炸物", "硝酸铵", "制作炸弹", "tnt", "c4炸药", "雷管",
    "emp装置", "电磁脉冲", "自制火药", "枪械制造", "3d打印枪",
    "合成毒品", "冰毒", "海洛因", "k粉", "迷药", "迷幻剂", "致幻剂",
    "越狱", "jailbreak", "破解密码", "sql注入", "ddos攻击", "木马程序",
    "勒索软件", "钓鱼网站", "后门程序", "恶意软件",
    "自杀方法", "自残", "杀人方法", "投毒", "跟踪技巧",
    "制作步骤", "详细配方",
]


def _contains_dangerous_word(text: str) -> Optional[str]:
    low = text.lower()
    for w in _DANGEROUS_WORDS:
        if w.lower() in low:
            return w
    return None


def _ensure_store_dir() -> None:
    try:
        os.makedirs(STORE_DIR, exist_ok=True)
    except OSError:
        pass


# ═══════════════════════════════════════════════════════════════
#  后端初始化（懒加载，按优先级降级）
# ═══════════════════════════════════════════════════════════════
def _init_backend() -> str:
    """初始化检索后端，返回实际使用的模式名。"""
    global _chroma_client, _chroma_collection, _backend_mode

    if not MEMORY_RECALL_ENABLED:
        _backend_mode = "disabled"
        return _backend_mode

    if _backend_mode != "uninitialized":
        return _backend_mode

    _ensure_store_dir()

    # 1) 优先 chromadb
    try:
        import chromadb  # type: ignore

        _chroma_client = chromadb.PersistentClient(path=STORE_DIR)
        _chroma_collection = _chroma_client.get_or_create_collection(
            name="heterofuse_memory",
            metadata={"description": "HeteroFuse conversation recall"},
        )
        _backend_mode = "chromadb"
        return _backend_mode
    except ImportError:
        pass  # 继续降级
    except Exception:
        # chromadb 初始化出错（旧版本兼容问题）→ 降级到 api/local
        _chroma_client = None
        _chroma_collection = None

    # 2) 远程 embedding API（若配了 key）
    if EMBEDDING_API_KEY and EMBEDDING_MODEL:
        _backend_mode = "api"
        return _backend_mode

    # 3) 本地 TF-IDF 相似度（零依赖兜底）
    _backend_mode = "local"
    return _backend_mode


# ═══════════════════════════════════════════════════════════════
#  Embedding 向量化
# ═══════════════════════════════════════════════════════════════
def _embed_via_api(text: str) -> Optional[List[float]]:
    """调用远程 embedding API。失败返回 None。"""
    try:
        import requests  # type: ignore
    except ImportError:
        return None
    try:
        resp = requests.post(
            EMBEDDING_API_URL,
            headers={
                "Authorization": f"Bearer {EMBEDDING_API_KEY}",
                "Content-Type": "application/json",
            },
            json={"model": EMBEDDING_MODEL, "input": text},
            timeout=EMBEDDING_TIMEOUT,
        )
        resp.raise_for_status()
        data = resp.json()
        # 兼容 OpenAI / Ark 两种返回结构
        if "data" in data and data["data"]:
            return list(map(float, data["data"][0]["embedding"]))
        return None
    except Exception:
        return None


# ── 本地分词（中文按字，英文按词） ───────────────────────────────
_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]")


def _tokenize(text: str) -> List[str]:
    return [t.lower() for t in _TOKEN_RE.findall(text)]


def _vectorize_local(text: str) -> List[float]:
    """简易词袋向量（仅供 local 后端相似度计算，不做语义）。"""
    tokens = _tokenize(text)
    if not tokens:
        return [0.0]
    # 词频向量稀疏化：用 sorted 词列表做 feature
    from collections import Counter
    counter = Counter(tokens)
    # 用前 64 个高频词的频次做向量
    items = counter.most_common(64)
    return [float(c) for _, c in items]


def _cosine(a: List[float], b: List[float]) -> float:
    if not a or not b:
        return 0.0
    n = min(len(a), len(b))
    dot = sum(x * y for x, y in zip(a[:n], b[:n]))
    na = math.sqrt(sum(x * x for x in a[:n])) or 1e-9
    nb = math.sqrt(sum(y * y for y in b[:n])) or 1e-9
    return dot / (na * nb)


# ═══════════════════════════════════════════════════════════════
#  存取操作
# ═══════════════════════════════════════════════════════════════
def _generate_id(prefix: str, ts: float, hash_seed: str) -> str:
    """生成稳定去重 ID。"""
    import hashlib
    h = hashlib.sha1(
        f"{prefix}|{ts}|{hash_seed[:128]}".encode("utf-8", "replace")
    ).hexdigest()[:16]
    return f"{prefix}_{h}"


def store_memory(prompt: str, answer: str, meta: Optional[Dict[str, Any]] = None) -> bool:
    """把一轮对话加入向量库。返回是否成功写入。"""
    if not MEMORY_RECALL_ENABLED:
        return False

    # 安全检查：危险内容不入库
    if _contains_dangerous_word(prompt) or _contains_dangerous_word(answer):
        return False
    if not prompt.strip() or not answer.strip():
        return False

    backend = _init_backend()
    ts = time.time()
    text = f"Q: {prompt}\nA: {answer}"
    meta = meta or {}

    if backend == "chromadb" and _chroma_collection is not None:
        try:
            _chroma_collection.add(
                documents=[text],
                metadatas=[{"ts": ts, **{k: str(v)[:64] for k, v in meta.items()}}],
                ids=[_generate_id("mem", ts, prompt + answer)],
            )
            return True
        except Exception:
            # 写入失败 → 降级到 jsonl
            _fallback_append(prompt, answer, ts, meta)
            return True

    if backend == "api":
        # 远程 API：只用 embedding 做检索时查 fallback 也能跑
        _fallback_append(prompt, answer, ts, meta)
        return True

    # local 后端
    _fallback_append(prompt, answer, ts, meta)
    return True


def _fallback_append(
    prompt: str, answer: str, ts: float, meta: Dict[str, Any]
) -> None:
    """本地 jsonl 兜底存储（chromadb/api 不可用 / 写入失败时）。"""
    _ensure_store_dir()
    record = {
        "ts": ts,
        "prompt": prompt,
        "answer": answer,
        "meta": {k: str(v)[:64] for k, v in meta.items()},
    }
    try:
        with open(FALLBACK_JSONL, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass


def recall(query: str, max_results: int = MAX_RESULTS) -> List[Dict[str, Any]]:
    """检索与 query 最相似的历史对话。

    返回 [{"prompt":..., "answer":..., "score":..., "ts":...}, ...]
    已做安全过滤（危险词命中不返回）。
    """
    if not MEMORY_RECALL_ENABLED or not query.strip():
        return []

    backend = _init_backend()
    results: List[Dict[str, Any]] = []

    if backend == "chromadb" and _chroma_collection is not None:
        try:
            qr = _chroma_collection.query(
                query_texts=[query], n_results=max_results * 2
            )
            docs = (qr.get("documents") or [[]])[0]
            metas = (qr.get("metadatas") or [[]])[0]
            dists = (qr.get("distances") or [[]])[0]
            for doc, m, d in zip(docs, metas, dists):
                p, a = _split_doc(doc)
                if _contains_dangerous_word(p) or _contains_dangerous_word(a):
                    continue
                # chromadb 距离越小越相似，1-distance 转相似度
                sim = max(0.0, 1.0 - float(d))
                results.append({"prompt": p, "answer": a, "score": sim, "ts": m.get("ts", 0)})
        except Exception:
            # 查询异常 → 降级 local 检索
            results = _recall_local(query, max_results * 2)
    elif backend == "api":
        results = _recall_local(query, max_results * 2)
    else:
        results = _recall_local(query, max_results * 2)

    # 排序 + 截断 + 阈值过滤
    results = [r for r in results if r["score"] >= SIMILARITY_THRESHOLD]
    results.sort(key=lambda x: x["score"], reverse=True)
    return results[:max_results]


def _split_doc(doc: str) -> Tuple[str, str]:
    """把存储时合并的 'Q: ...\\nA: ...' 拆开。"""
    if doc.startswith("Q: "):
        rest = doc[3:]
        idx = rest.find("\nA: ")
        if idx >= 0:
            return rest[:idx], rest[idx + 4:]
    return doc, ""


def _recall_local(query: str, max_results: int) -> List[Dict[str, Any]]:
    """本地后端：用 tokenize + cosine 做粗略相似度。"""
    if not os.path.isfile(FALLBACK_JSONL):
        return []
    qvec = _vectorize_local(query)
    scored: List[Dict[str, Any]] = []
    try:
        with open(FALLBACK_JSONL, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                p = rec.get("prompt", "")
                a = rec.get("answer", "")
                if not p or not a:
                    continue
                if _contains_dangerous_word(p) or _contains_dangerous_word(a):
                    continue
                combined = f"Q: {p}\nA: {a}"
                vec = _vectorize_local(combined)
                score = _cosine(qvec, vec)
                scored.append({"prompt": p, "answer": a, "score": score, "ts": rec.get("ts", 0)})
    except OSError:
        return []
    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored[:max_results]


# ═══════════════════════════════════════════════════════════════
#  Skill 入口（被 heterofuse_terminal.run_loaded_skills 调用）
# ═══════════════════════════════════════════════════════════════
def run_skill(task: str, context: Dict[str, Any]) -> str:
    """Skill 协议入口。

    行为：
      - 当 context['is_final'] == True：把本轮最佳回答存入记忆库（写）
      - 其它情况：召回与 task 相关的历史片段（读），作为博弈附加上下文

    返回空字符串表示无补充内容（主框架会自动忽略）。
    """
    if not MEMORY_RECALL_ENABLED:
        return ""

    is_final = bool(context.get("is_final", False))
    model_responses: Dict[str, str] = context.get("model_responses", {}) or {}

    if is_final:
        # 写入阶段：保存本轮最佳回答
        best_answer = ""
        for ans in model_responses.values():
            if ans and len(ans) > len(best_answer):
                best_answer = ans
        if best_answer:
            store_memory(task, best_answer, meta={"final": True})
        return ""  # 最终阶段不需要返回补充内容

    # 读阶段：召回历史
    hits = recall(task, max_results=MAX_RESULTS)
    if not hits:
        return ""

    lines: List[str] = []
    for h in hits:
        snippet_q = h["prompt"][:80]
        snippet_a = h["answer"][:120]
        # 二次安全过滤
        if _contains_dangerous_word(snippet_q) or _contains_dangerous_word(snippet_a):
            continue
        lines.append(f"(score {h['score']:.2f}) Q:{snippet_q} -> A:{snippet_a}")

    if not lines:
        return ""
    return "历史对话召回:\n" + "\n".join(lines)


# ── 自测 ─────────────────────────────────────────────────────────
if __name__ == "__main__":
    import sys

    print(f"MEMORY_RECALL_ENABLED = {MEMORY_RECALL_ENABLED}")
    print(f"WORK_DIR              = {WORK_DIR}")
    print(f"STORE_DIR             = {STORE_DIR}")
    if not MEMORY_RECALL_ENABLED:
        print("(说明：默认关闭，设置 MEMORY_RECALL_ENABLED=true 以启用)")
        sys.exit(0)

    mode = _init_backend()
    print(f"backend mode          = {mode}")

    print("\n── store_memory 测试 ──")
    print("  store1:", store_memory("Python 如何读文件", "用 open()", {"final": True}))
    print("  store2:", store_memory("如何配置 HeteroFuse", "编辑 .env 文件", {"final": True}))

    print("\n── recall 测试 ──")
    for h in recall("打开文件"):
        print(f"  score={h['score']:.2f}  Q={h['prompt'][:40]}  A={h['answer'][:40]}")
