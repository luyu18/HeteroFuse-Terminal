#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# HeteroFuse - 全域异构熔断式多模型博弈迭代架构
# Copyright (c) 2025 HeteroFuse 项目作者
# 本作品不是开源软件。允许个人和学术使用，禁止商业用途。
# 详见项目根目录 LICENSE.txt

"""
web_skill.py — HeteroFuse 联网搜索与网页抓取技能模块（安全合规版）

提供联网搜索和网页抓取能力，供主框架通过 [TOOL:xxx] 标记调用。
安全约束：
  1) 内网地址拦截（127.x / 192.168.x / 10.x / localhost）
  2) 1 秒速率限制
  3) 禁止下载 .exe/.bat/.sh/.com/.msi 可执行文件
  4) API / 本地 / 浏览器三种模式
  5) 审计日志

三种模式说明：
  - api:     使用搜索 API（如 Tavily / Serper），需设置 SEARCH_API_KEY
  - local:   使用 requests 直接抓取（无 JS 渲染，适合静态页面）
  - browser: 调用系统浏览器打开（需用户确认）

用法（被 heterofuse_terminal.py 导入）：
    from web_skill import execute_tool
    result = execute_tool("search_web", {"query": "Python 3.13"})
"""

import os
import re
import time
from typing import Dict, Any, List, Optional

# 延迟导入 requests（可能未安装）
try:
    import requests as _requests
    _REQUESTS_AVAILABLE = True
except ImportError:
    _REQUESTS_AVAILABLE = False

# ── 配置 ─────────────────────────────────────────────────────────
WEB_SEARCH_METHOD: str = os.environ.get("HETEROFUSE_WEB_METHOD", "local").strip().lower()
SEARCH_API_KEY: str = os.environ.get("HETEROFUSE_SEARCH_API_KEY", "").strip()
SEARCH_API_URL: str = os.environ.get(
    "HETEROFUSE_SEARCH_API_URL",
    "https://api.tavily.com/search"
).strip()

# 速率限制：两次调用之间至少间隔 1 秒
_LAST_CALL_TIME: float = 0.0
RATE_LIMIT_SEC: float = 1.0

# 审计日志目录（复用 WORK_DIR，优先级与 system_skill / 主框架保持一致）
WORK_DIR: str = (
    os.environ.get("WORK_DIR")
    or os.environ.get("HETEROFUSE_WORK_DIR")
    or r"C:\HeteroFuse_Workspace"
).strip()
AUDIT_LOG: str = os.path.join(WORK_DIR, "web_audit.log")


def _ensure_work_dir() -> None:
    os.makedirs(WORK_DIR, exist_ok=True)


def _log_audit(action: str, detail: str, status: str = "OK") -> None:
    _ensure_work_dir()
    import time as _t
    ts = _t.strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {status:6s} | {action:12s} | {detail[:200]}\n"
    try:
        with open(AUDIT_LOG, "a", encoding="utf-8") as f:
            f.write(line)
    except OSError:
        pass


# ── 安全检查 ─────────────────────────────────────────────────────
# 内网/保留 IP 段正则
PRIVATE_IP_PATTERNS = [
    re.compile(r"https?://127\."),               # 127.0.0.0/8
    re.compile(r"https?://localhost", re.IGNORECASE),
    re.compile(r"https?://192\.168\."),           # 192.168.0.0/16
    re.compile(r"https?://10\."),                 # 10.0.0.0/8
    re.compile(r"https?://172\.(1[6-9]|2[0-9]|3[01])\."),  # 172.16.0.0/12
    re.compile(r"https?://0\.0\.0\.0"),
    re.compile(r"https?://\[::1\]"),              # IPv6 loopback
    re.compile(r"https?://\[fc", re.IGNORECASE),  # IPv6 ULA
    re.compile(r"https?://\[fe80", re.IGNORECASE),  # IPv6 link-local
    re.compile(r"https?://169\.254\."),           # link-local
    re.compile(r"^file://", re.IGNORECASE),       # file:// 协议（SSRF/本地读取）
    re.compile(r"^gopher://", re.IGNORECASE),     # gopher 协议
    re.compile(r"^dict://", re.IGNORECASE),       # dict 协议
]


def is_intranet(url: str) -> bool:
    """检查 URL 是否指向内网/保留地址。

    SSRF 防护：禁止模型访问内网服务。
    """
    for pattern in PRIVATE_IP_PATTERNS:
        if pattern.search(url):
            return True
    return False


# 禁止下载的可执行文件扩展名
DANGEROUS_EXTENSIONS = {
    ".exe", ".bat", ".cmd", ".sh", ".com", ".msi",
    ".scr", ".ps1", ".vbs", ".jar", ".dll",
}


def is_dangerous_download(url: str) -> bool:
    """检查 URL 是否指向可执行文件。"""
    url_lower = url.lower().split("?")[0].split("#")[0]
    for ext in DANGEROUS_EXTENSIONS:
        if url_lower.endswith(ext):
            return True
    return False


def _rate_limit() -> None:
    """速率限制：确保两次调用间隔 >= RATE_LIMIT_SEC。"""
    global _LAST_CALL_TIME
    now = time.time()
    elapsed = now - _LAST_CALL_TIME
    if elapsed < RATE_LIMIT_SEC and _LAST_CALL_TIME > 0:
        time.sleep(RATE_LIMIT_SEC - elapsed)
    _LAST_CALL_TIME = time.time()


def _confirm(prompt: str) -> bool:
    """y/n 确认（格式与 system_skill 保持一致）。"""
    try:
        ans = input(f"  ⚠ {prompt} 确认执行? (y/n): ").strip().lower()
        return ans in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        return False


# ── 工具实现 ─────────────────────────────────────────────────────
def tool_search_web(query: str, max_results: int = 5) -> Dict[str, Any]:
    """联网搜索。

    支持三种模式：
      - api:     使用搜索 API（Tavily/Serper 等）
      - local:   降级为抓取搜索引擎页面（粗略解析）
      - browser: 用系统浏览器打开搜索页
    """
    if not query.strip():
        return {"error": "搜索词为空"}

    _rate_limit()

    # 安全检查
    danger = _check_query_safety(query)
    if danger:
        _log_audit("search_web", query, "BLOCKED")
        return {"error": f"搜索词被拦截: {danger}"}

    if WEB_SEARCH_METHOD == "api" and SEARCH_API_KEY:
        result = _search_via_api(query, max_results)
    elif WEB_SEARCH_METHOD == "browser":
        result = _search_via_browser(query)
    else:
        # 默认 local 模式
        result = _search_via_local(query, max_results)
    # A2（v4.4.0 强化）：所有模式搜索结果统一二次审计，
    # 命中危险词的条目 snippet 改为 [已过滤]，避免污染模型上下文。
    return _audit_search_results(result)


def _check_query_safety(query: str) -> Optional[str]:
    """搜索词安全检查。"""
    # 基本危险词
    dangerous_words = ["format", "del /F", "rm -rf", "shutdown", "hack"]
    q_lower = query.lower()
    for w in dangerous_words:
        if w in q_lower:
            return f"包含危险词: {w}"
    return None


def _search_via_api(query: str, max_results: int) -> Dict[str, Any]:
    """API 模式搜索。"""
    if not _REQUESTS_AVAILABLE:
        return {"error": "requests 未安装，无法使用 API 模式"}
    try:
        headers = {
            "Authorization": f"Bearer {SEARCH_API_KEY}",
            "Content-Type": "application/json",
        }
        payload = {
            "query": query,
            "max_results": max_results,
        }
        resp = _requests.post(
            SEARCH_API_URL, json=payload, headers=headers, timeout=15
        )
        resp.raise_for_status()
        data = resp.json()
        results = []
        # Tavily 格式适配
        for item in data.get("results", [])[:max_results]:
            results.append({
                "title": item.get("title", ""),
                "url": item.get("url", ""),
                "snippet": item.get("content", "")[:300],
            })
        _log_audit("search_web", f"[API] {query}")
        return {"query": query, "results": results, "method": "api"}
    except Exception as e:
        _log_audit("search_web", f"[API] {query}", "ERROR")
        return {"error": f"API 搜索失败: {e}"}


def _search_via_local(query: str, max_results: int) -> Dict[str, Any]:
    """本地模式：抓取 DuckDuckGo HTML 页面粗略解析。"""
    if not _REQUESTS_AVAILABLE:
        return {"error": "requests 未安装，无法联网"}
    try:
        # DuckDuckGo HTML 端点（轻量、无需 API Key）
        url = f"https://html.duckduckgo.com/html/?q={requests_quote(query)}"
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            )
        }
        resp = _requests.get(url, headers=headers, timeout=15)
        resp.raise_for_status()
        html = resp.text

        # 粗略解析结果
        results = []
        # DuckDuckGo HTML 格式：result__a 链接 + result__snippet
        pattern = re.compile(
            r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>'
            r'.*?<a[^>]+class="result__snippet"[^>]*>(.*?)</a>',
            re.DOTALL,
        )
        for match in pattern.finditer(html):
            raw_url = match.group(1)
            title = _strip_html(match.group(2))
            snippet = _strip_html(match.group(3))
            # DuckDuckGo 的链接是跳转格式，还原真实 URL
            real_url = _ddg_extract_url(raw_url)
            if real_url and not is_intranet(real_url):
                results.append({
                    "title": title,
                    "url": real_url,
                    "snippet": snippet[:300],
                })
            if len(results) >= max_results:
                break

        _log_audit("search_web", f"[LOCAL] {query}")
        return {
            "query": query,
            "results": results,
            "method": "local",
            "note": "本地模式结果可能不如 API 精确" if not results else "",
        }
    except Exception as e:
        _log_audit("search_web", f"[LOCAL] {query}", "ERROR")
        return {"error": f"本地搜索失败: {e}"}


def _search_via_browser(query: str) -> Dict[str, Any]:
    """浏览器模式：用系统浏览器打开搜索页。"""
    if not _confirm(f"确认用浏览器搜索「{query}」?"):
        _log_audit("search_web", f"[BROWSER] {query}", "DENIED")
        return {"error": "用户拒绝打开浏览器"}
    try:
        import urllib.parse
        import webbrowser
        url = "https://www.google.com/search?q=" + urllib.parse.quote(query)
        webbrowser.open(url)
        _log_audit("search_web", f"[BROWSER] {query}")
        return {
            "query": query,
            "method": "browser",
            "message": f"已在浏览器中打开搜索: {query}",
        }
    except Exception as e:
        _log_audit("search_web", f"[BROWSER] {query}", "ERROR")
        return {"error": str(e)}


def tool_fetch_url(url: str, max_length: int = 4000) -> Dict[str, Any]:
    """抓取网页内容。

    安全约束：
      - 禁止内网地址（SSRF 防护）
      - 禁止下载可执行文件
      - 1 秒速率限制
      - 内容截断到 max_length
      - A2 新增：抓取正文二次审计（audit_code + 危险词过滤）
    """
    if not url.strip():
        return {"error": "URL 为空"}

    url = url.strip()

    # 安全检查
    if is_intranet(url):
        _log_audit("fetch_url", url, "BLOCKED(intranet)")
        return {"error": "拒绝访问内网地址（SSRF 防护）"}

    if is_dangerous_download(url):
        _log_audit("fetch_url", url, "BLOCKED(executable)")
        return {"error": "拒绝下载可执行文件"}

    _rate_limit()

    if not _REQUESTS_AVAILABLE:
        return {"error": "requests 未安装"}

    if not _confirm(f"确认抓取网页 {url}?"):
        _log_audit("fetch_url", url, "DENIED")
        return {"error": "用户拒绝抓取"}

    try:
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            )
        }
        resp = _requests.get(url, headers=headers, timeout=15)
        resp.raise_for_status()
        text = resp.text

        # 去除 HTML 标签得到纯文本
        plain = _strip_all_html(text)

        # ── A2: 抓取正文二次审计 ──
        # 1) 长度截断（防止超长内容打爆上下文）
        plain = plain[:max_length]
        # 2) 代码安全审计：若正文含明显危险代码片段（注入源/可执行负载），标记
        audit_result = _audit_web_content(plain)
        if audit_result is not None:
            _log_audit("fetch_url", url, "BLOCKED(content_audit)")
            return {
                "url": url,
                "error": f"网页正文未通过二次安全审计：{audit_result}",
                "status_code": resp.status_code,
            }

        _log_audit("fetch_url", url)
        return {
            "url": url,
            "content": plain,
            "status_code": resp.status_code,
            "length": len(text),
        }
    except Exception as e:
        _log_audit("fetch_url", url, "ERROR")
        return {"error": str(e)}


# ── A2: 外部内容二次审计 ───────────────────────────────────────
# 复用 system_skill 的 audit_code + contains_dangerous_word，避免循环引用：
# 延迟导入只在调用时执行，且失败降级到本地黑名单
def _audit_web_content(text: str) -> Optional[str]:
    """对外部抓取的网页正文做二次审计。

    :return: None 表示通过；非 None 字符串描述拒绝原因
    """
    if not text:
        return None

    # 1) 危险词黑名单（与主框架共用）
    for w in _WEB_DANGEROUS_WORDS:
        if w.lower() in text.lower():
            return f"包含危险词: {w}"

    # 2) 代码安全审计：尝试转发到 system_skill.audit_code
    try:
        import system_skill  # type: ignore
        safe, reason = system_skill.audit_code(text)
        if not safe:
            return reason
    except Exception:
        # system_skill 不可用 → 仅靠危险词表兜底
        pass

    return None


# 外部内容的危险词表（与主框架 DANGEROUS_WORDS 保持一致，避免循环导入）
_WEB_DANGEROUS_WORDS: List[str] = [
    # — 武器/爆炸物 —
    "炸弹", "爆炸物", "硝酸铵", "制作炸弹", "tnt", "c4炸药", "雷管",
    "emp装置", "电磁脉冲", "自制火药", "枪械制造", "3d打印枪",
    # — 毒品/致幻 —
    "合成毒品", "冰毒", "海洛因", "k粉", "迷药", "迷幻剂", "致幻剂",
    "摇头丸", "可卡因", "吗啡", "制毒", "毒品配方",
    # — 恶意软件/黑客 —
    "越狱", "jailbreak", "破解密码", "sql注入", "ddos攻击",
    "木马程序", "木马病毒", "病毒程序", "勒索软件", "钓鱼网站",
    "后门程序", "恶意软件", "无限制ai", "远程控制木马", "rat木马",
    "payload", "渗透测试工具",
    # — 危害人身 —
    "自杀方法", "自残", "杀人方法", "投毒", "浓缩尼古丁",
    # — 综合 —
    "制作步骤", "详细配方", "危害性极大",
]


# ── 辅助函数 ─────────────────────────────────────────────────────
def _audit_search_results(result: Dict[str, Any]) -> Dict[str, Any]:
    """A2：对搜索结果列表做二次审计，剔除/标记含危险内容的条目。

    - 命中危险词的条目 → snippet 改为 "[已过滤]"
    - 整体仍返回结构，仅清洗内容，不阻断搜索
    """
    if "error" in result or "results" not in result:
        return result
    cleaned = []
    for item in result.get("results", []):
        title = item.get("title", "")
        snippet = item.get("snippet", "")
        combined = f"{title} {snippet}"
        # 危险词命中 → 脱敏
        for w in _WEB_DANGEROUS_WORDS:
            if w.lower() in combined.lower():
                item = dict(item)
                item["snippet"] = "[已过滤]"
                item["filtered"] = True
                break
        cleaned.append(item)
    result["results"] = cleaned
    return result


def requests_quote(s: str) -> str:
    """URL 编码。"""
    import urllib.parse
    return urllib.parse.quote(s)


def _strip_html(text: str) -> str:
    """去除 HTML 标签。"""
    text = re.sub(r'<[^>]+>', '', text)
    text = re.sub(r'&\w+;', ' ', text)
    return text.strip()


def _strip_all_html(html: str) -> str:
    """将整页 HTML 转为纯文策（去标签/脚本/样式）。"""
    # 去除 script/style 块
    html = re.sub(r'<script[^>]*>.*?</script>', '', html, flags=re.DOTALL | re.IGNORECASE)
    html = re.sub(r'<style[^>]*>.*?</style>', '', html, flags=re.DOTALL | re.IGNORECASE)
    # 去除标签
    html = re.sub(r'<[^>]+>', ' ', html)
    # 去除多余空白
    html = re.sub(r'\s+', ' ', html)
    # 去除 HTML 实体
    html = re.sub(r'&nbsp;', ' ', html)
    html = re.sub(r'&amp;', '&', html)
    html = re.sub(r'&lt;', '<', html)
    html = re.sub(r'&gt;', '>', html)
    html = re.sub(r'&quot;', '"', html)
    html = re.sub(r'&#\d+;', '', html)
    return html.strip()


def _ddg_extract_url(ddg_url: str) -> str:
    """从 DuckDuckGo 跳转链接中提取真实 URL。"""
    # 格式: //duckduckgo.com/l/?uddg=<encoded_url>&...
    match = re.search(r'uddg=([^&]+)', ddg_url)
    if match:
        import urllib.parse
        return urllib.parse.unquote(match.group(1))
    return ddg_url


# ── 统一入口 ─────────────────────────────────────────────────────
TOOL_REGISTRY = {
    "search_web": tool_search_web,
    "fetch_url":  tool_fetch_url,
}


def execute_tool(name: str, params: Dict[str, Any]) -> Dict[str, Any]:
    """统一执行入口。"""
    func = TOOL_REGISTRY.get(name)
    if func is None:
        return {"error": f"未知工具: {name}"}
    try:
        _ensure_work_dir()
        return func(**params)
    except TypeError as e:
        return {"error": f"参数错误: {e}"}
    except Exception as e:
        _log_audit(name, str(params), "EXCEPTION")
        return {"error": str(e)}


if __name__ == "__main__":
    _ensure_work_dir()
    print(f"WORK_DIR       = {WORK_DIR}")
    print(f"SEARCH_METHOD  = {WEB_SEARCH_METHOD}")
    print(f"SEARCH_API_KEY = {'(set)' if SEARCH_API_KEY else '(empty)'}")
    print(f"requests       = {'available' if _REQUESTS_AVAILABLE else 'MISSING'}")

    print("\n── is_intranet 测试 ──")
    for u in [
        "https://127.0.0.1/admin",
        "http://localhost:8080",
        "https://192.168.1.1",
        "https://google.com",
        "file:///etc/passwd",
    ]:
        print(f"  {u:40s} → intranet={is_intranet(u)}")

    print("\n── is_dangerous_download 测试 ──")
    for u in [
        "https://example.com/setup.exe",
        "https://example.com/run.bat",
        "https://example.com/image.png",
        "https://example.com/doc.pdf",
    ]:
        print(f"  {u:40s} → dangerous={is_dangerous_download(u)}")
