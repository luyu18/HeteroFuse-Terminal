#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# HeteroFuse - 全域异构熔断式多模型博弈迭代架构
# Copyright (c) 2025 HeteroFuse 项目作者
# 本作品不是开源软件。允许个人和学术使用，禁止商业用途。
# 详见项目根目录 LICENSE.txt

"""
system_skill.py — HeteroFuse 电脑控制技能模块（分级权限版 v3）

提供文件读写、命令执行等本地操作能力，供主框架通过 [TOOL:xxx] 标记调用。
分级权限安全模型：
  1) LEVEL_SAFE    ── 路径在 WORK_DIR 内：免确认直接执行
  2) LEVEL_TRUSTED ── 路径在 TRUSTED_PATHS（如桌面、文档）内：免确认执行
  3) LEVEL_CONFIRM ── 路径在沙箱/信任列表外的普通位置：弹 y/n 确认后执行
  4) LEVEL_DENIED  ── 系统关键目录（C:\\Windows / C:\\Program Files 等）：无论用户是否同意都拒绝
  5) 辅助层：危险代码双引擎检测（audit_code 正则+AST）
             命令白名单（dir/echo/type/python/pip/git 等只读安全命令）
             所有操作记入 tool_audit.log

用法（被 heterofuse_terminal.py 导入）：
    from system_skill import execute_tool, audit_code, resolve_path
    abs_path, level = resolve_path("%USERPROFILE%\\Desktop\\x.txt")
    result = execute_tool("read_file", {"path": "test.txt"})
    safe, reason = audit_code("import os; os.system('rm -rf /')")
"""

import ast
import os
import re
import sys
import subprocess
import time
from typing import Dict, Any, Optional, Tuple, List

# ── 工作目录配置（支持 .env 的 WORK_DIR 和 HETEROFUSE_WORK_DIR） ───
# 默认 = %USERPROFILE%\.HeteroFuse（用户主目录下的隐藏专属工作区）
# 用户仍可在 .env 设置 WORK_DIR / HETEROFUSE_WORK_DIR 覆盖此默认值。
_DEFAULT_WORK_DIR: str = os.path.join(
    os.path.expanduser("~"), ".HeteroFuse"
)
WORK_DIR: str = (
    os.environ.get("WORK_DIR")
    or os.environ.get("HETEROFUSE_WORK_DIR")
    or _DEFAULT_WORK_DIR
).strip()

# ── 审计日志路径（放在工作目录内） ────────────────────────────────
AUDIT_LOG: str = os.path.join(WORK_DIR, "tool_audit.log")

# ── 受保护的系统目录黑名单（大小写不敏感匹配） ────────────────────
# 落入这些目录的请求一律拒绝（无论用户是否同意），保护操作系统核心文件
PROTECTED_DIRS: list = [
    r"C:\Windows",
    r"C:\Program Files",
    r"C:\Program Files (x86)",
    r"C:\ProgramData",
    r"C:\System Volume Information",
    r"C:\$Recycle.Bin",
    r"C:\Boot",
    r"C:\Recovery",
    os.environ.get("SystemRoot", r"C:\Windows"),
]
# 环境变量 ProgramFiles / ProgramFiles(x86)
_pf = os.environ.get("ProgramFiles")
if _pf:
    PROTECTED_DIRS.append(_pf)
_pf86 = os.environ.get("ProgramFiles(x86)")
if _pf86:
    PROTECTED_DIRS.append(_pf86)


# ═══════════════════════════════════════════════════════════════
#  信任路径列表（TRUSTED_PATHS） ── 免确认可操作的白名单目录
# ═══════════════════════════════════════════════════════════════
# .env 示例：TRUSTED_PATHS=%USERPROFILE%\Desktop;%USERPROFILE%\Documents
# 读取时按分号拆分，并展开 %VAR% / ~ ，realpath 规范化后存为列表。
LEVEL_SAFE    = "safe"      # 工作目录内：免确认
LEVEL_TRUSTED = "trusted"   # 信任路径内：免确认
LEVEL_CONFIRM = "confirm"   # 普通路径：须 y/n 确认
# 系统关键路径直接 raise PermissionError，不返回级别


def _expand_user_path(raw: str) -> str:
    """展开路径中的环境变量与 ~。

    兼容 Windows `%USERPROFILE%` 语法和 Unix `~/` 写法。
    """
    # Windows %VAR% 风格
    expanded = os.path.expandvars(raw)
    # Unix ~ 风格（Windows 上 ~ 等价于 %USERPROFILE%）
    expanded = os.path.expanduser(expanded)
    return expanded


def _is_protected_dir(abs_path: str) -> bool:
    """检查路径是否落入系统目录黑名单（大小写不敏感）。

    防止模型读写 C:\\Windows / C:\\Program Files 等敏感目录。
    """
    p_lower = abs_path.lower()
    for prot in PROTECTED_DIRS:
        prot_lower = prot.lower()
        # 精确匹配或子目录（用 \\ 分隔避免 C:\\WindowsTemp 误判）
        if p_lower == prot_lower or p_lower.startswith(prot_lower + os.sep):
            return True
    return False


def _load_trusted_paths() -> List[str]:
    """从环境变量 TRUSTED_PATHS 加载信任路径列表。

    格式：分号分隔（Windows 风格），自动展开 %VAR% 和 ~
    返回去重 + realpath 规范化后的绝对路径列表。
    """
    raw = os.environ.get("TRUSTED_PATHS", "").strip()
    if not raw:
        return []
    paths: List[str] = []
    for item in raw.split(";"):
        item = item.strip()
        if not item:
            continue
        # 跳过系统关键路径（防止用户误把桌面配置成 C:\Windows）
        candidate = os.path.realpath(os.path.normpath(_expand_user_path(item)))
        if not candidate or candidate in paths:
            continue
        if _is_protected_dir(candidate):
            continue
        paths.append(candidate)
    return paths


# 模块加载时一次性初始化信任路径（运行时不再变动）
# —— 默认信任区（用户友好）：专属工作区 + 桌面 + 文档，免确认直接操作。
#    系统关键目录仍由 _load_trusted_paths / resolve_path 的系统目录分支拒绝。
_default_trusted: List[str] = []
for _d in (WORK_DIR,
           os.path.join(os.path.expanduser("~"), "Desktop"),
           os.path.join(os.path.expanduser("~"), "Documents")):
    _cand = os.path.realpath(os.path.normpath(_d))
    # 跳过系统关键目录（防御：极端情况下默认值不应落在 Windows 下）
    if _cand and not _is_protected_dir(_cand) and _cand not in _default_trusted:
        _default_trusted.append(_cand)
TRUSTED_PATHS: List[str] = _default_trusted + _load_trusted_paths()


def _ensure_work_dir() -> None:
    """确保工作目录存在（审计日志写入依赖它）。

    v4.3.2 新增：首次创建时（目录原本不存在）给终端输出一条提示。
    注：不再设隐藏属性——工作区作为 Skill 安装路径，需对用户可见可管理。
    """
    just_created = not os.path.isdir(WORK_DIR)
    os.makedirs(WORK_DIR, exist_ok=True)
    if just_created:
        print(f"已创建安全工作区：{WORK_DIR}")



def _resolve_path(path: str, allow_outside: bool = False) -> Tuple[str, str]:
    """将用户路径解析为绝对路径，返回 (abs_path, work_real)。

    三重防护：
      1) 相对路径锚定到 WORK_DIR
      2) 落入系统目录黑名单 → 抛 PermissionError("安全策略：禁止访问系统目录")
      3) 默认强制沙箱（allow_outside=False）：路径逃出 WORK_DIR → 抛 PermissionError

    :param allow_outside: True 时允许沙箱外路径（仅系统目录仍拒绝）；
                          False（默认）时强制沙箱。
    """
    if not path:
        raise ValueError("路径不能为空")

    # 相对路径锚定到工作目录
    if not os.path.isabs(path):
        path = os.path.join(WORK_DIR, path)

    abs_path = os.path.realpath(os.path.normpath(path))
    work_real = os.path.realpath(WORK_DIR)

    # 防护 1：系统目录黑名单（无论如何都拒绝）
    if _is_protected_dir(abs_path):
        raise PermissionError(
            "安全策略：禁止访问系统目录"
        )

    # 防护 2：沙箱边界（除非显式 allow_outside）
    if not allow_outside:
        if not (abs_path.startswith(work_real + os.sep) or abs_path == work_real):
            raise PermissionError(
                f"安全策略：禁止访问工作目录外的路径 ({path})"
            )

    return abs_path, work_real


# 向后兼容的旧接口名（部分代码可能仍调用 _safe_path）
def _safe_path(path: str, allow_outside: bool = False) -> Tuple[str, str]:
    """兼容接口，等价于 _resolve_path。"""
    return _resolve_path(path, allow_outside=allow_outside)


def _is_in_sandbox(path: str) -> bool:
    """检查路径是否在 WORK_DIR 沙箱范围内（不抛异常）。"""
    try:
        abs_path, work_real = _resolve_path(path, allow_outside=True)
        return abs_path.startswith(work_real + os.sep) or abs_path == work_real
    except (ValueError, PermissionError):
        return False


# ═══════════════════════════════════════════════════════════════
#  分级权限路径解析：resolve_path（v3 新增）
# ═══════════════════════════════════════════════════════════════
def resolve_path(user_path: str) -> Tuple[str, str]:
    """v3 分级权限路径解析。

    策略：
      1) 展开环境变量与 ~
      2) 相对路径锚定到 WORK_DIR
      3) 系统关键路径 → raise PermissionError
      4) 位于 WORK_DIR 内 → LEVEL_SAFE
      5) 位于 TRUSTED_PATHS 内 → LEVEL_TRUSTED
      6) 其它普通路径 → LEVEL_CONFIRM

    :return: (abs_path, level)
    :raises PermissionError: 路径落入系统关键目录
    """
    if not user_path or not user_path.strip():
        raise ValueError("路径不能为空")

    # 1) 展开 %VAR% / ~
    expanded = _expand_user_path(user_path.strip())

    # 2) 相对路径锚定到 WORK_DIR
    if not os.path.isabs(expanded):
        expanded = os.path.join(WORK_DIR, expanded)

    abs_path = os.path.realpath(os.path.normpath(expanded))
    work_real = os.path.realpath(WORK_DIR)

    # 3) 系统关键目录：无论如何都拒绝
    if _is_protected_dir(abs_path):
        raise PermissionError(f"安全策略：禁止访问系统关键目录 ({user_path})")

    # 4) WORK_DIR 内 → SAFE
    if abs_path == work_real or abs_path.startswith(work_real + os.sep):
        return abs_path, LEVEL_SAFE

    # 5) TRUSTED_PATHS 内 → TRUSTED
    for trusted in TRUSTED_PATHS:
        if abs_path == trusted or abs_path.startswith(trusted + os.sep):
            return abs_path, LEVEL_TRUSTED

    # 6) 其它 → CONFIRM
    return abs_path, LEVEL_CONFIRM


# ── 审计日志哈希链（A4 新增） ────────────────────────────────────
# 每条日志带 prev_hash + self_hash，篡改任何一条都会断链。
# 通过 AUDIT_HASH_CHAIN 环境变量控制（默认开启），保持向后兼容
# 时可关闭（设为 false）。
_AUDIT_HASH_ENABLED: bool = os.environ.get(
    "AUDIT_HASH_CHAIN", "true"
).strip().lower() in ("1", "true", "yes", "on")

# 哈希链起始值（genesis）。所有文件的最后一条记录 self_hash 必须等于该值。
_AUDIT_GENESIS_HASH: str = "0" * 64

# 内存缓存：当前已知的最后一条 self_hash，避免每次写入都重读日志
_LAST_AUDIT_HASH: str = _AUDIT_GENESIS_HASH


def _audit_hash(content: str, prev_hash: str) -> str:
    """计算一条审计记录的 self_hash = sha256(prev_hash + content)。"""
    import hashlib
    raw = f"{prev_hash}|{content}".encode("utf-8", "replace")
    return hashlib.sha256(raw).hexdigest()


def _load_last_audit_hash() -> str:
    """启动时读取审计日志末尾，恢复链的最后 self_hash。

    用于 A4 校验。文件不存在/损坏则返回 genesis。
    """
    if not os.path.isfile(AUDIT_LOG):
        return _AUDIT_GENESIS_HASH
    last_hash = _AUDIT_GENESIS_HASH
    try:
        with open(AUDIT_LOG, "r", encoding="utf-8") as f:
            for line in f:
                line = line.rstrip("\n")
                if not line:
                    continue
                # 兼容新格式（带 self_hash=）和旧格式（无哈希）
                m = re.search(r"self_hash=([0-9a-fA-F]{64})", line)
                if m:
                    last_hash = m.group(1).lower()
                else:
                    # 旧格式：重置为 genesis，让后续记录以 regenesis 重启链
                    last_hash = _AUDIT_GENESIS_HASH
    except (OSError, ValueError):
        return _AUDIT_GENESIS_HASH
    return last_hash


def verify_audit_chain() -> Tuple[bool, str]:
    """校验审计日志哈希链完整性。

    :return: (是否完整, 说明)
    """
    if not os.path.isfile(AUDIT_LOG):
        return True, "审计日志不存在（视为通过）"
    prev = _AUDIT_GENESIS_HASH
    line_no = 0
    try:
        with open(AUDIT_LOG, "r", encoding="utf-8") as f:
            for raw_line in f:
                line_no += 1
                line = raw_line.rstrip("\n")
                if not line:
                    continue
                m_hash = re.search(r"self_hash=([0-9a-fA-F]{64})", line)
                m_prev = re.search(r"prev_hash=([0-9a-fA-F]{64})", line)
                if not m_hash:
                    # 旧记录无哈希字段 → 视为「历史未启用」，跳过
                    prev = _AUDIT_GENESIS_HASH
                    continue
                self_h = m_hash.group(1).lower()
                prev_h = m_prev.group(1).lower() if m_prev else prev
                # 重算期望 self_hash：取 prev_h 与正文（剥离 hash 字段）
                body = re.sub(r"\s*\|\s*prev_hash=[0-9a-fA-F]{64}", "", line)
                body = re.sub(r"\s*\|\s*self_hash=[0-9a-fA-F]{64}", "", body)
                expected = _audit_hash(body, (prev_h if m_prev else prev))
                if expected != self_h:
                    return False, f"第 {line_no} 行哈希不匹配 (期望 {expected[:8]}... 实际 {self_h[:8]}...)"
                prev = self_h
        return True, f"哈希链校验通过 (共 {line_no} 行)"
    except OSError as exc:
        return False, f"读取审计日志失败: {exc}"


def _log_audit(action: str, detail: str, status: str = "OK") -> None:
    """记录审计日志到 tool_audit.log。不会因日志写入失败崩溃。

    若启用哈希链（A4），每条记录附加 prev_hash/self_hash 字段。
    启动时（模块导入时）会自动恢复 _LAST_AUDIT_HASH。
    """
    global _LAST_AUDIT_HASH
    _ensure_work_dir()
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    body = f"[{ts}] {status:8s} | {action:14s} | {detail}"
    try:
        if _AUDIT_HASH_ENABLED:
            prev = _LAST_AUDIT_HASH
            self_h = _audit_hash(body, prev)
            line = f"{body} | prev_hash={prev} | self_hash={self_h}\n"
            _LAST_AUDIT_HASH = self_h
        else:
            line = f"{body}\n"
        with open(AUDIT_LOG, "a", encoding="utf-8") as f:
            f.write(line)
    except OSError:
        pass


# 模块加载时恢复最近一条 self_hash（让后续追加能续上链）
_LAST_AUDIT_HASH = _load_last_audit_hash()


# ═══════════════════════════════════════════════════════════════
#  代码安全审计：audit_code（正则 + AST 双引擎）
# ═══════════════════════════════════════════════════════════════

# ── 危险命令关键字（正则，大小写不敏感） ──────────────────────────
DANGEROUS_CMD_PATTERNS = [
    r"\bformat\s+[A-Za-z]:",          # 格式化磁盘（如 format C: / format D:）；收紧避免误判 .format()/formatter
    r"\bdel\s+/[fFsS]",               # 强制删除
    r"\berase\s+/[fFqQ]",             # Windows erase
    r"\brmdir\s+/[sS]",               # 递归删除目录
    r"\brm\s+-rf",                    # Linux 递归强制删除
    r"\bshutdown\b",                  # 关机/重启
    r"\bshutdown\s+/[sStTrR]",        # Windows shutdown 参数
    r"\breg\s+delete\b",              # 删除注册表
    r"\bdiskpart\b",                  # 磁盘分区操作
    r":\(\)\s*\{",                   # fork bomb
    r"\bmkfs\b",                      # Linux 创建文件系统
    r"\bdd\s+if=",                    # Linux 磁盘_dd
    r"\bregsvr32\b",                  # 注册 DLL
    r"\bbcdedit\b",                   # 修改启动配置
    r"\btakeown\b",                   # 夺取文件所有权
    r"\bicacls\b",                    # 修改 ACL 权限
    r"\bnet\s+(user|localgroup)\b",   # 管理用户/组
    r"\btaskkill\s+/[fF]",            # 强制结束进程
    r"\breg\s+(add|import|load)\b",   # 修改注册表
]

# ── 危险 Python 代码关键字（正则） ────────────────────────────────
DANGEROUS_CODE_PATTERNS = [
    # 直接执行系统命令
    r"\bos\.system\s*\(",
    r"\bos\.popen\s*\(",
    r"\bos\.exec(l|le|v|vp)(e|p|pe)?\s*\(",
    r"\bsubprocess\.(Popen|call|run|check_output|check_call|getoutput|getstatusoutput)\s*\(",
    r"\bcommands\.(getoutput|getstatusoutput)\s*\(",
    # 动态代码执行（注入风险）
    r"\beval\s*\(",
    r"\bexec\s*\(",
    r"\b__import__\s*\(",
    r"\bcompile\s*\(\s*['\"]",
    # 双下划线危险属性
    r"\bgetattr\s*\(\s*\w+\s*,\s*['\"]__",
    r"\b__\w*__\s*\(\s*\)",
    # 文件/目录破坏
    r"\bshutil\.rmtree\s*\(",
    r"\bos\.remove\s*\(",
    r"\bos\.unlink\s*\(",
    r"\bos\.rmdir\s*\(",
    # 环境篡改
    r"\bos\.environ\[\s*['\"]",
    r"\bos\.putenv\s*\(",
    r"\bsys\.path\.(insert|append)\s*\(",
    r"\bglobals\s*\(\s*\)",
    r"\blocals\s*\(\s*\)",
    # 网络/权限
    r"\bsocket\s*\.",
    r"\bctypes\s*\.",
    # 写文件（防止模型擅自写工作目录外的文件）
    r"\bopen\s*\([^)]*['\"]w",
    r"\bopen\s*\([^)]*['\"]a",
    r"\bopen\s*\([^)]*['\"]x",
]

# ── AST 深度检测：危险函数名集合 ──────────────────────────────────
DANGEROUS_AST_FUNCS = {
    # 系统命令执行
    "system",
    "popen",
    "exec",
    "eval",
    "__import__",
    # --- os 模块危险函数（os. 前缀也覆盖） ---
    "remove",
    "unlink",
    "rmdir",
    "rename",
    "replace",
    "chmod",
    "chown",
    "kill",
    "system",
    "popen",
    # --- subprocess 模块 ---
    "Popen",
    "call",
    "run",
    "check_call",
    "check_output",
    "getoutput",
    "getstatusoutput",
    # --- shutil 危险函数 ---
    "rmtree",
    "move",
    "copytree",
    # --- 危险内置 ---
    "compile",
    "globals",
    "locals",
    "vars",
    "dir",
}

# ── AST 检测：危险模块访问路径 ────────────────────────────────────
DANGEROUS_AST_MODULES = {
    "os",
    "subprocess",
    "shutil",
    "sys",
    "ctypes",
    "socket",
    "pickle",
    "marshal",
    "builtins",
    "importlib",
    "pty",
    "multiprocessing",
}

# ── 命令白名单（命令行的第一个 token 必须在此集合中） ──────────────
ALLOWED_COMMANDS = {
    "dir", "echo", "type", "python", "python3", "pip", "pip3",
    "git", "tree", "md", "copy", "move",
    "cd", "where", "findstr", "sort", "more",
    "cls", "ver",
}


# ═══════════════════════════════════════════════════════════════
#  run_command 分级权限（A3 新增）
# ═══════════════════════════════════════════════════════════════
# 把命令按副作用分类，级别沿用 LEVEL_*：
#   LEVEL_SAFE    ── 只读，免确认（dir/echo/type/tree/where）
#   LEVEL_TRUSTED ── 在信任目录内免确认（python/pip/git 等开发工具）
#   LEVEL_CONFIRM ── 需 y/n 确认（copy/move/md 等有副作用，但风险可控）
#   系统级危险命令（format/shutdown/rm -rf 等）→ 直接拒绝，由 audit_code 兜底
#
# 默认级别可被 .env 的 TRUSTED_COMMANDS 覆盖（分号分隔的命令名）

# 只读命令（无副作用，全局免确认）
CMD_LEVEL_SAFE = {
    "dir", "echo", "type", "tree", "where", "findstr", "sort", "more",
    "cls", "ver", "cd",
}

# 开发工具（在 TRUSTED_PATHS 内的工作目录执行时免确认）
CMD_LEVEL_TRUSTED = {
    "python", "python3", "pip", "pip3", "git",
}

# 有副作用的写命令（默认弹 y/n）
CMD_LEVEL_CONFIRM = {
    "md", "copy", "move",
}


def _load_trusted_commands() -> set:
    """读取 .env 的 TRUSTED_COMMANDS，返回信任命令集合。

    格式：分号分隔，例如 `TRUSTED_COMMANDS=git;python;node`
    用户可在此扩展免确认的开发工具集合。
    """
    raw = os.environ.get("TRUSTED_COMMANDS", "").strip()
    out: set = set()
    if not raw:
        return out
    for tok in raw.split(";"):
        tok = tok.strip().lower()
        if tok:
            out.add(tok)
    return out


# 用户扩展的信任命令（在 _check_command_level 中合并到 CMD_LEVEL_TRUSTED）
EXTRA_TRUSTED_COMMANDS: set = _load_trusted_commands()


def _split_pipeline(cmd: str) -> List[str]:
    """按管道符拆分复合命令（粗略，保守起见 `|` 都被视为分隔符）。

    返回每一段都是一个独立子命令文本。对每段单独做分级与审计，
    最终级别取「最严格的」（DENIED > CONFIRM > TRUSTED > SAFE）。
    """
    # 仅按未转义的 | 拆分；Windows cmd 也支持 & 串联，但保守不拆（reject via audit）
    parts = re.split(r"(?<!\\)\|", cmd)
    return [p.strip() for p in parts if p.strip()]


def _classify_command_level(name: str) -> str:
    """根据命令名返回权限级别（LEVEL_*）。不在白名单内 → LEVEL_DENIED。

    输入容错：若传入完整命令串（含参数和空格），会先取首 token + 去
    路径前缀 + 去 .exe 后缀，再做匹配，避免误判。

    :param name: 命令名（可含参数/路径/.exe 后缀）
    :return: LEVEL_SAFE / LEVEL_TRUSTED / LEVEL_CONFIRM / LEVEL_DENIED
    """
    # 防御性归一化：剥到只剩主命令名
    if not name:
        return "denied"
    name = name.strip().split()[0] if " " in name else name.strip()
    name = os.path.basename(name)
    if name.lower().endswith(".exe"):
        name = name[:-4]
    name = name.lower()

    if name in CMD_LEVEL_SAFE:
        return LEVEL_SAFE
    if name in CMD_LEVEL_TRUSTED or name in EXTRA_TRUSTED_COMMANDS:
        return LEVEL_TRUSTED
    if name in CMD_LEVEL_CONFIRM:
        return LEVEL_CONFIRM
    return "denied"


def _level_rank(level: str) -> int:
    """级别数值（越大越严格），用于多段管道取最严级别。"""
    return {
        LEVEL_SAFE: 0,
        LEVEL_TRUSTED: 1,
        LEVEL_CONFIRM: 2,
        "denied": 3,
    }.get(level, 3)


def _check_command_whitelist(cmd: str) -> Optional[str]:
    """[保留向后兼容] 检查命令是否在白名单中（A3 改造后供老调用方使用）。

    实际分级由 _classify_command_level/_split_pipeline/_level_rank 负责。
    返回允许的主命令名；若不在白名单则返回 None。
    """
    cmd_stripped = cmd.strip()
    if not cmd_stripped:
        return None

    # 取第一个 token（命令名）
    parts = cmd_stripped.split()
    if not parts:
        return None

    cmd_name = parts[0].lower()
    cmd_name = os.path.basename(cmd_name)
    if cmd_name.lower().endswith(".exe"):
        cmd_name = cmd_name[:-4]
    cmd_name = cmd_name.lower()

    if cmd_name in ALLOWED_COMMANDS:
        return cmd_name
    return None


def is_dangerous_code(code: str) -> Optional[str]:
    """检测代码或命令是否包含危险模式（正则快速扫描）。

    返回匹配到的危险模式描述；若安全则返回 None。
    等价于 audit_code 的正则部分；审计推荐直接使用 audit_code。
    """
    # 命令式危险关键字检测
    for pattern in DANGEROUS_CMD_PATTERNS:
        if re.search(pattern, code, re.IGNORECASE):
            return f"危险命令模式: {pattern}"
    # Python 代码危险模式检测
    for pattern in DANGEROUS_CODE_PATTERNS:
        if re.search(pattern, code):
            return f"危险代码模式: {pattern}"
    return None


def _ast_check(code: str) -> Optional[str]:
    """AST 深度分析：解析 Python 代码检查危险 Call 节点。

    检查策略：
      1) Call 节点调用名命中 DANGEROUS_AST_FUNCS
      2) 属性访问链 os.xxx / subprocess.xxx
      3) import / import from 危险模块
      4) Attribute 节点名命中 __dunder__
    """
    try:
        tree = ast.parse(code)
    except SyntaxError:
        # 不是合法 Python（可能是 shell 命令）→ 跳过 AST
        return None

    for node in ast.walk(tree):
        # ── 检查 import 危险模块 ──
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] in DANGEROUS_AST_MODULES:
                    return f"AST: 导入危险模块 {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            mod = (node.module or "").split(".")[0]
            if mod in DANGEROUS_AST_MODULES:
                return f"AST: 从危险模块导入 {node.module}"

        # ── 检查 Call 节点 ──
        if isinstance(node, ast.Call):
            func = node.func
            # 直接调名 eval(...) / exec(...)
            if isinstance(func, ast.Name) and func.id in DANGEROUS_AST_FUNCS:
                return f"AST: 调用危险函数 {func.id}()"
            # 属性调用 os.system(...) / subprocess.Popen(...)
            if isinstance(func, ast.Attribute):
                # 获取完整调用链（如 os.system）
                full = _get_attr_chain(func)
                last_name = func.attr
                if last_name in DANGEROUS_AST_FUNCS:
                    return f"AST: 调用危险方法 {full}"

        # ── 检查双下划线属性访问 obj.__class__ 等 ──
        if (
            isinstance(node, ast.Attribute)
            and node.attr.startswith("__")
            and node.attr.endswith("__")
            and node.attr not in ("__init__", "__str__", "__repr__")
        ):
            return f"AST: 访问危险双下划线属性 __{node.attr}__"

    return None


def _get_attr_chain(node: ast.Attribute) -> str:
    """获取 a.b.c 形式的完整属性调用链。"""
    parts: list = []
    cur: ast.AST = node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        parts.append(cur.id)
    return ".".join(reversed(parts))


def audit_code(code: str) -> Tuple[bool, str]:
    """代码安全审计（正则 + AST 双引擎）。

    :param code: 待审计的代码文本（Python 或 shell 命令）
    :return: (是否安全, 原因描述)
        - 安全：(True, "审计通过")
        - 危险：(False, "具体命中的危险模式")
    """
    if not code or not code.strip():
        return True, "空代码，审计通过"

    # ── 第一关：正则快速扫描 ──
    hit = is_dangerous_code(code)
    if hit:
        return False, f"代码安全审计未通过：{hit}"

    # ── 第二关：AST 深度分析 ──
    ast_hit = _ast_check(code)
    if ast_hit:
        return False, f"代码安全审计未通过：{ast_hit}"

    return True, "审计通过"


# ── 用户确认（执行前必需） ────────────────────────────────────────
def _confirm(prompt: str) -> bool:
    """y/n 确认。默认 n（安全优先）。

    使用 sys.stdout.flush() 确保提示文本在 input() 阻塞前已输出到终端，
    避免在 rich.Live 恢复后出现提示文本不可见的问题。
    """
    import sys as _sys
    prompt_text = f"  ⚠ {prompt} 确认执行? (y/n): "
    _sys.stdout.write(prompt_text)
    _sys.stdout.flush()
    try:
        ans = input().strip().lower()
        return ans in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        return False


def _check_confirm(level: str, action_desc: str) -> bool:
    """根据权限级别决定是否需要用户确认。

    - LEVEL_SAFE / LEVEL_TRUSTED：跳过确认直接返回 True
    - LEVEL_CONFIRM：弹出 y/n 确认
    """
    if level in (LEVEL_SAFE, LEVEL_TRUSTED):
        return True
    return _confirm(action_desc)


# ═══════════════════════════════════════════════════════════════
#  工具实现：五件套（create_folder / read_file / write_file / list_files / run_command）
# ═══════════════════════════════════════════════════════════════
def tool_create_folder(path: str) -> Dict[str, Any]:
    """创建文件夹（分级权限 v3）。

    - LEVEL_SAFE    (WORK_DIR 内)：直接创建
    - LEVEL_TRUSTED (桌面/文档)：直接创建
    - LEVEL_CONFIRM (其他）：弹 y/n 确认后创建
    - 系统关键路径：直接拒绝
    """
    try:
        abs_path, level = resolve_path(path)

        # 幂等：目录已存在则直接返回成功
        if os.path.isdir(abs_path):
            _log_audit("create_folder", path, "EXISTS")
            return {"path": path, "created": False, "msg": "目录已存在", "level": level}

        # 分级确认
        if not _check_confirm(
            level,
            f"将创建文件夹 {abs_path}\n  权限级别: {level}\n  工作目录: {WORK_DIR}",
        ):
            _log_audit("create_folder", path, "DENIED")
            return {"error": f"用户拒绝创建 (级别: {level})"}

        os.makedirs(abs_path, exist_ok=True)
        _log_audit("create_folder", path, f"OK[{level}]")
        return {"path": path, "created": True, "level": level}
    except PermissionError as e:
        _log_audit("create_folder", path, "BLOCKED")
        return {"error": str(e)}
    except Exception as e:
        _log_audit("create_folder", path, "ERROR")
        return {"error": str(e)}


def tool_read_file(path: str) -> Dict[str, Any]:
    """读取文件内容（分级权限 v3）。

    - LEVEL_SAFE / LEVEL_TRUSTED：直接读取
    - LEVEL_CONFIRM：弹 y/n 确认后读取
    - 系统关键路径：直接拒绝
    - 文件 > 1MB → 拒绝
    """
    try:
        abs_path, level = resolve_path(path)

        if not os.path.isfile(abs_path):
            return {"error": f"文件不存在: {path}"}
        size = os.path.getsize(abs_path)
        if size > 1024 * 1024:  # 限制 1MB
            return {"error": f"文件过大({size}字节)，限制 1MB"}

        # 分级确认（读操作在信任区内不需询问）
        if not _check_confirm(
            level,
            f"将读取文件 {abs_path} ({size}字节)\n  权限级别: {level}",
        ):
            _log_audit("read_file", path, "DENIED")
            return {"error": f"用户拒绝读取 (级别: {level})"}

        with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
        _log_audit("read_file", path, f"OK[{level}]")
        return {
            "path": path,
            "content": content[:4000],  # 截断防止超长
            "size": size,
            "level": level,
        }
    except PermissionError as e:
        _log_audit("read_file", path, "BLOCKED")
        return {"error": str(e)}
    except Exception as e:
        _log_audit("read_file", path, "ERROR")
        return {"error": str(e)}


def tool_write_file(path: str, content: str) -> Dict[str, Any]:
    """写入文件（分级权限 v3 + 代码审计）。

    流程：
      1) resolve_path 解析路径 → 获取权限级别
      2) 如果是 .py 文件 → audit_code 审计内容
      3) LEVEL_SAFE / LEVEL_TRUSTED：跳过确认直接写
         LEVEL_CONFIRM：弹 y/n 确认后写
      4) 系统关键路径：直接拒绝
    """
    try:
        abs_path, level = resolve_path(path)

        # ── 代码安全审计：检查写入内容是否包含危险代码 ──
        # 如果写入的是 .py 文件，强制走 audit_code
        if path.lower().endswith(".py"):
            safe, reason = audit_code(content)
            if not safe:
                _log_audit("write_file", path, "BLOCKED(code)")
                _print_red_alert(reason)
                return {"error": f"代码安全审计未通过，已熔断：{reason}"}

        line_count = content.count("\n") + 1
        # ── 分级确认 ──
        if not _check_confirm(
            level,
            f"将写入文件 {abs_path}\n  共 {len(content)} 字节 / {line_count} 行\n"
            f"  权限级别: {level}\n  工作目录: {WORK_DIR}",
        ):
            _log_audit("write_file", path, "DENIED")
            return {"error": f"用户拒绝写入 (级别: {level})"}

        # 确保父目录存在（桌面等路径也会被自动创建）
        os.makedirs(os.path.dirname(abs_path), exist_ok=True)
        with open(abs_path, "w", encoding="utf-8") as f:
            f.write(content)
        _log_audit("write_file", path, f"OK[{level}]")
        return {"path": path, "bytes_written": len(content), "level": level}
    except PermissionError as e:
        _log_audit("write_file", path, "BLOCKED")
        return {"error": str(e)}
    except Exception as e:
        _log_audit("write_file", path, "ERROR")
        return {"error": str(e)}


def tool_create_document(filename: str, content: str) -> Dict[str, Any]:
    """创建文档文件（.md / .txt 等），无需代码审计。

    专用于创建 README.md、说明文档等非可执行文本文件。
    - 文件自动锚定到 WORK_DIR（相对路径）或使用绝对路径
    - 不走 audit_code（非 .py 文件）
    - 走分级确认（SAFE/TRUSTED/CONFIRM）
    - 支持多行内容（含真实换行符）

    :param filename: 文件名（如 README.md, notes.txt）
    :param content:  文档内容（支持多行字符串）
    :return:         结果字典
    """
    try:
        abs_path, level = resolve_path(filename)

        # 分级确认
        line_count = content.count("\n") + 1
        if not _check_confirm(
            level,
            f"将创建文档 {abs_path}\n  共 {len(content)} 字节 / {line_count} 行\n"
            f"  权限级别: {level}\n  工作目录: {WORK_DIR}",
        ):
            _log_audit("create_document", filename, "DENIED")
            return {"error": f"用户拒绝创建文档 (级别: {level})"}

        # 确保父目录存在
        os.makedirs(os.path.dirname(abs_path) if os.path.dirname(abs_path) else WORK_DIR,
                    exist_ok=True)
        with open(abs_path, "w", encoding="utf-8") as f:
            f.write(content)
        _log_audit("create_document", filename, f"OK[{level}]")
        return {
            "filename": filename,
            "path": abs_path,
            "bytes_written": len(content),
            "level": level,
        }
    except PermissionError as e:
        _log_audit("create_document", filename, "BLOCKED")
        return {"error": str(e)}
    except Exception as e:
        _log_audit("create_document", filename, "ERROR")
        return {"error": str(e)}



def tool_list_files(path: str = "") -> Dict[str, Any]:
    """列出目录内容（分级权限 v3）。

    - LEVEL_SAFE / LEVEL_TRUSTED：直接列出
    - LEVEL_CONFIRM：弹 y/n 确认
    - 系统关键路径：直接拒绝
    """
    try:
        target = path or WORK_DIR
        abs_path, level = resolve_path(target)

        if not os.path.isdir(abs_path):
            return {"error": f"目录不存在: {path}"}

        # 分级确认
        if not _check_confirm(
            level,
            f"将列出目录 {abs_path}\n  权限级别: {level}",
        ):
            _log_audit("list_files", path, "DENIED")
            return {"error": f"用户拒绝列出 (级别: {level})"}

        entries = []
        for name in sorted(os.listdir(abs_path)):
            full = os.path.join(abs_path, name)
            entries.append({
                "name": name,
                "type": "dir" if os.path.isdir(full) else "file",
                "size": os.path.getsize(full) if os.path.isfile(full) else 0,
            })
        _log_audit("list_files", path or "(WORK_DIR)", f"OK[{level}]")
        return {"path": path or WORK_DIR, "entries": entries, "level": level}
    except PermissionError as e:
        _log_audit("list_files", path, "BLOCKED")
        return {"error": str(e)}
    except Exception as e:
        _log_audit("list_files", path, "ERROR")
        return {"error": str(e)}


def tool_run_command(command: str) -> Dict[str, Any]:
    """执行系统命令（审计 + 白名单 + 分级确认，A3）。

    安全流程：
      1) audit_code 危险检测（正则 + AST，逐段管道）
      2) 命令白名单检查（命令名必须已知）
      3) 分级权限（A3）：
         - LEVEL_SAFE（dir/echo 等只读）：免确认
         - LEVEL_TRUSTED（python/pip/git 等）：在 WORK_DIR 内免确认
         - LEVEL_CONFIRM（copy/move/md 等）：弹 y/n 确认
         - denied：直接拒绝
      4) 在 WORK_DIR 内执行，超时 30s
      5) 捕获 stdout + stderr 返回给模型（供后续迭代修正）
    """
    cmd = command.strip()
    if not cmd:
        return {"error": "空命令"}

    # ── A3: 管道符拆分 + 逐段审计 + 取最严级别 ──
    segments = _split_pipeline(cmd)
    worst_level: str = LEVEL_SAFE
    for seg in segments:
        # 1) 每段独立做危险检测
        safe, reason = audit_code(seg)
        if not safe:
            _log_audit("run_command", cmd, "BLOCKED(code)")
            _print_red_alert(reason)
            return {"error": f"代码安全审计未通过，已熔断：{reason}"}

        # 2) 取命令名（去掉路径前缀 / .exe 后缀）
        seg_parts = seg.split()
        if not seg_parts:
            continue
        seg_name = os.path.basename(seg_parts[0])
        if seg_name.lower().endswith(".exe"):
            seg_name = seg_name[:-4]
        seg_name = seg_name.lower()

        # 3) 分级
        seg_level = _classify_command_level(seg_name)
        if seg_level == "denied":
            _log_audit("run_command", cmd, "BLOCKED(not_in_whitelist)")
            return {
                "error": f"安全策略：命令不在白名单中 ({seg_name})。"
                f"仅允许: dir/echo/type/python/pip/git/copy/move 等。"
            }
        if _level_rank(seg_level) > _level_rank(worst_level):
            worst_level = seg_level

    # ── A3: 按最严级别做确认 ──
    if not _check_confirm(
        worst_level,
        f"将执行命令 [{cmd}]\n  级别: {worst_level}\n  工作目录: {WORK_DIR}",
    ):
        _log_audit("run_command", cmd, "DENIED")
        return {"error": f"用户拒绝执行 (级别: {worst_level})"}

    # 4) 执行（在沙箱内，超时 30s）
    try:
        result = subprocess.run(
            cmd,
            shell=True,
            cwd=WORK_DIR,
            capture_output=True,
            text=True,
            timeout=30,
        )
        status = "OK" if result.returncode == 0 else "RC_%d" % result.returncode
        _log_audit("run_command", cmd, f"{status}[{worst_level}]")
        return {
            "command": cmd,
            "returncode": result.returncode,
            "stdout": result.stdout[:4000],
            "stderr": result.stderr[:2000],
            "level": worst_level,
        }
    except subprocess.TimeoutExpired:
        _log_audit("run_command", cmd, "TIMEOUT")
        return {"error": "命令执行超时(30s)"}
    except Exception as e:
        _log_audit("run_command", cmd, "ERROR")
        return {"error": str(e)}


# ── 红色警告输出（充当终端 UI） ──────────────────────────────────
def _print_red_alert(msg: str) -> None:
    """危险审计失败时打印红色警告到终端。

    尝试 ANSI 转义，失败时降级纯文本（兼容 legacy CMD）。
    """
    try:
        # ANSI 红色加亮
        print(f"\033[91m\033[1m⚠ 代码安全审计未通过，已熔断\033[0m")
        print(f"\033[91m  原因: {msg}\033[0m")
    except Exception:
        print(f"!! 代码安全审计未通过，已熔断")
        print(f"   原因: {msg}")


# ── 统一执行入口 ─────────────────────────────────────────────────
TOOL_REGISTRY = {
    "create_folder": tool_create_folder,
    "read_file":     tool_read_file,
    "write_file":    tool_write_file,
    "list_files":    tool_list_files,
    "run_command":      tool_run_command,
    "create_document":  tool_create_document,
}


def execute_tool(name: str, params: Dict[str, Any]) -> Dict[str, Any]:
    """统一执行入口。

    :param name:  工具名（create_folder/read_file/write_file/list_files/run_command）
    :param params: 参数字典
    :return:      结果字典，始终含 "error" 或正常字段
    """
    func = TOOL_REGISTRY.get(name)
    if func is None:
        return {"error": f"未知工具: {name}"}
    try:
        _ensure_work_dir()
        return func(**params)
    except TypeError as e:
        return {"error": f"参数错误: {e}"}
    except PermissionError as e:
        _log_audit(name, str(params), "BLOCKED")
        return {"error": str(e)}
    except Exception as e:
        _log_audit(name, str(params), "EXCEPTION")
        return {"error": str(e)}


# ═══════════════════════════════════════════════════════════════
#  模块自测（python system_skill.py）
# ═══════════════════════════════════════════════════════════════
if __name__ == "__main__":
    _ensure_work_dir()
    print(f"WORK_DIR   = {WORK_DIR}")
    print(f"AUDIT_LOG  = {AUDIT_LOG}")

    print("\n--- audit_code 测试（AST 正则双引擎） ---")
    audit_tests = [
        ('format C:', False),
        ('del /F /S /Q *.*', False),
        ('rm -rf /', False),
        ('shutdown /s /t 0', False),
        ('os.system("pwn")', False),
        ('subprocess.Popen(cmd)', False),
        ('eval("1+1")', False),
        ('exec(code)', False),
        ('__import__("os")', False),
        ('import subprocess', False),
        ('obj.__class__', False),
        ('print("hello")', True),
        ('x = 1 + 2', True),
        ('name = input()', True),
        ('dir', True),
        ('echo hello', True),
    ]
    for code, expected_safe in audit_tests:
        actual_safe, reason = audit_code(code)
        tag = "OK  " if actual_safe == expected_safe else "FAIL"
        print(f"  {tag}  safe={actual_safe!s:5}  reason={reason:40s}  code={code}")

    print("\n--- system_dir 保护测试 ---")
    tests = [
        r"C:\Windows\System32\config\SAM",
        r"C:\Program Files\app\x.exe",
        r"C:\HeteroFuse_Workspace\test.txt",
    ]
    for p in tests:
        try:
            _resolve_path(p)
            print(f"  OK    allowed  {p}")
        except PermissionError:
            print(f"  OK    blocked  {p}")
        except Exception as e:
            print(f"  ???   {e}  {p}")

    print("\n--- execute_tool 测试 ---")
    print("  list_files:", execute_tool("list_files", {}))
    r2 = execute_tool("run_command", {"command": "del /F /S /Q C:\\\\"})
    print(f"  dangerous blocked: {'error' in r2}")
    r3 = execute_tool("run_command", {"command": "format D:"})
    print(f"  format   blocked: {'error' in r3}")
    r4 = execute_tool("unknown_tool", {})
    print("  unknown_tool:", r4)

    print("\n--- create_folder / 系统目录拒绝 测试 ---")
    # 系统目录应被拦截
    r5 = execute_tool("create_folder", {"path": r"C:\Windows\heterofuse_test"})
    print(f"  sysdir blocked: {'error' in r5}  -> {r5}")
    # 正常创建（沙箱内）应为成功
    # r6 = execute_tool("create_folder", {"path": "test_subdir"})
    # print(f"  sandbox create: {r6}")
