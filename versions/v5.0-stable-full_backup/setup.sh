#!/usr/bin/env bash
# ============================================================
#  HeteroFuse Terminal 一键配置脚本 (Linux / macOS)
#  功能：
#    1. 检查 Python3
#    2. pip3 安装依赖（清华镜像加速）
#    3. 交互式填写三家模型 API Key / Model Name
#    4. 将 export 写入 ~/.bashrc 或 ~/.zshrc
#    5. 提示 source 生效与运行命令
# ============================================================

set -e

echo ""
echo "=========================================================="
echo "  HeteroFuse Terminal - 一键配置脚本"
echo "  多模型博弈安全框架 (终端版)"
echo "=========================================================="
echo ""

# 当前脚本所在目录（用于定位 requirements.txt）
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REQ_FILE="${SCRIPT_DIR}/requirements.txt"

# -------- 1. 检查 Python3 --------
echo "[1/4] 检查 Python3 环境..."
if ! command -v python3 >/dev/null 2>&1; then
    echo ""
    echo "[错误] 未检测到 python3！"
    echo ""
    echo "请先安装 Python 3.8+："
    echo "  Ubuntu/Debian : sudo apt-get install python3 python3-pip"
    echo "  CentOS/RHEL   : sudo yum install python3 python3-pip"
    echo "  macOS (brew)  : brew install python"
    echo ""
    echo "安装完成后请重新运行本脚本。"
    exit 1
fi
PY_VER="$(python3 --version 2>&1)"
echo "  [OK] 已安装 ${PY_VER}"
echo ""

# -------- 2. 安装依赖 --------
echo "[2/4] 安装 Python 依赖（使用清华镜像加速）..."
echo ""
python3 -m pip install --upgrade pip -i https://pypi.tuna.tsinghua.edu.cn/simple || \
    echo "  [警告] pip 升级失败，继续尝试安装依赖..."
echo ""

if [ ! -f "${REQ_FILE}" ]; then
    echo "  [警告] 未找到 ${REQ_FILE}，改用直接安装方式..."
    python3 -m pip install rich pyfiglet requests -i https://pypi.tuna.tsinghua.edu.cn/simple
else
    python3 -m pip install -r "${REQ_FILE}" -i https://pypi.tuna.tsinghua.edu.cn/simple
fi
echo ""
echo "  [OK] 依赖安装完成！"
echo ""

# -------- 3. 交互式填写配置 --------
read_input() {
    # $1 = 提示文字, $2 = 默认值(可为空)
    local prompt="$1"
    local default="$2"
    local value
    if [ -n "${default}" ]; then
        read -r -p "${prompt} [默认: ${default}]: " value
        if [ -z "${value}" ]; then
            value="${default}"
        fi
    else
        read -r -p "${prompt}: " value
    fi
    echo "${value}"
}

echo "[3/4] 配置三家模型的 API Key 和 Model Name"
echo ""
echo "说明："
echo "  - 带星号 (*) 为必填，留空将导致对应模型无法调用。"
echo "  - 带 (选填) 的可直接回车使用默认值。"
echo ""

echo "----------------------------------------------------------"
echo " [1] 豆包 Doubao (火山引擎 Ark)"
echo "----------------------------------------------------------"
DOUBAO_API_KEY="$(read_input '  (*必填) DOUBAO_API_KEY' '')"
if [ -z "${DOUBAO_API_KEY}" ]; then
    echo "  [警告] DOUBAO_API_KEY 为空，豆包模型将无法调用。"
fi
DOUBAO_MODEL="$(read_input '  (*必填) DOUBAO_MODEL (接入点 ep-xxxx)' '')"
if [ -z "${DOUBAO_MODEL}" ]; then
    echo "  [警告] DOUBAO_MODEL 为空，豆包模型将无法调用。"
fi
echo ""

echo "----------------------------------------------------------"
echo " [2] Kimi (月之暗面 Moonshot)"
echo "----------------------------------------------------------"
KIMI_API_KEY="$(read_input '  (*必填) KIMI_API_KEY' '')"
if [ -z "${KIMI_API_KEY}" ]; then
    echo "  [警告] KIMI_API_KEY 为空，Kimi 模型将无法调用。"
fi
KIMI_MODEL="$(read_input '  (选填) KIMI_MODEL' 'moonshot-v1-8k')"
echo ""

echo "----------------------------------------------------------"
echo " [3] DeepSeek"
echo "----------------------------------------------------------"
DEEPSEEK_API_KEY="$(read_input '  (*必填) DEEPSEEK_API_KEY' '')"
if [ -z "${DEEPSEEK_API_KEY}" ]; then
    echo "  [警告] DEEPSEEK_API_KEY 为空，DeepSeek 模型将无法调用。"
fi
DEEPSEEK_MODEL="$(read_input '  (选填) DEEPSEEK_MODEL' 'deepseek-chat')"
echo ""

# -------- 4. 写入本地 .env 文件（python-dotenv 自动加载） --------
ENV_FILE="${SCRIPT_DIR}/.env"
echo "[4/5] 生成本地 .env 文件..."
{
    echo "# HeteroFuse Terminal 配置（由 setup.sh 自动生成）"
    echo "# 更新时间：$(date '+%Y-%m-%d %H:%M:%S')"
    echo "# ⚠ 此文件包含敏感信息，请勿提交到公共仓库"
    echo ""
    echo "DOUBAO_BASE_URL=https://ark.cn-beijing.volces.com/api/v3/chat/completions"
    echo "DOUBAO_API_KEY=\"${DOUBAO_API_KEY}\""
    echo "DOUBAO_MODEL=\"${DOUBAO_MODEL}\""
    echo ""
    echo "KIMI_BASE_URL=https://api.moonshot.cn/v1/chat/completions"
    echo "KIMI_API_KEY=\"${KIMI_API_KEY}\""
    echo "KIMI_MODEL=\"${KIMI_MODEL}\""
    echo ""
    echo "DEEPSEEK_BASE_URL=https://api.deepseek.com/v1/chat/completions"
    echo "DEEPSEEK_API_KEY=\"${DEEPSEEK_API_KEY}\""
    echo "DEEPSEEK_MODEL=\"${DEEPSEEK_MODEL}\""
    echo ""
    echo "COMPRESSION_METHOD=local"
} > "${ENV_FILE}"
echo "  [OK] .env 已生成: ${ENV_FILE}"
echo ""

# -------- 4b. 写入 shell 配置文件 --------
echo "[5/5] 写入 Shell 配置文件..."

# 判断使用 bash 还是 zsh
if [ -n "${ZSH_VERSION:-}" ] || [ "$(basename "${SHELL:-}")" = "zsh" ]; then
    RC_FILE="${HOME}/.zshrc"
else
    RC_FILE="${HOME}/.bashrc"
fi

echo "  将写入配置文件: ${RC_FILE}"
echo ""

# 追加前先删除旧的 HeteroFuse 段（幂等）
if [ -f "${RC_FILE}" ]; then
    # 用 sed 删除 # >>> HeteroFuse >>> 到 # <<< HeteroFuse <<< 之间的行
    sed -i.bak '/# >>> HeteroFuse >>>/,/# <<< HeteroFuse <<</d' "${RC_FILE}" 2>/dev/null || true
fi

{
    echo ""
    echo "# >>> HeteroFuse >>>"
    echo "# HeteroFuse Terminal 环境变量 (由 setup.sh 自动生成)"
    echo "export DOUBAO_API_KEY=\"${DOUBAO_API_KEY}\""
    echo "export DOUBAO_MODEL=\"${DOUBAO_MODEL}\""
    echo "export KIMI_API_KEY=\"${KIMI_API_KEY}\""
    echo "export KIMI_MODEL=\"${KIMI_MODEL}\""
    echo "export DEEPSEEK_API_KEY=\"${DEEPSEEK_API_KEY}\""
    echo "export DEEPSEEK_MODEL=\"${DEEPSEEK_MODEL}\""
    echo "# <<< HeteroFuse <<<"
    echo ""
} >> "${RC_FILE}"

echo "  [OK] 环境变量已写入 ${RC_FILE}："
echo "        DOUBAO_API_KEY / DOUBAO_MODEL"
echo "        KIMI_API_KEY   / KIMI_MODEL"
echo "        DEEPSEEK_API_KEY / DEEPSEEK_MODEL"
echo ""

# -------- 5. 可选：高级功能开关（默认全部关闭） --------
echo "=========================================================="
echo "  高级功能（v4）—— 全部默认关闭，回车跳过"
echo "=========================================================="
echo ""

OPT_PARALLEL="n"; read -r -p "  启用 S1 多模型并行调度（提速 50-70%）? [y/N]: " OPT_PARALLEL
if [ "${OPT_PARALLEL}" = "y" ] || [ "${OPT_PARALLEL}" = "Y" ]; then
    echo "PARALLEL_ENABLED=1" >> "${ENV_FILE}"; echo "  [OK] S1 已开启"
else echo "  [--] S1 保持关闭（默认）"; fi
echo ""

OPT_CACHE="n"; read -r -p "  启用 S2 语义缓存? [y/N]: " OPT_CACHE
if [ "${OPT_CACHE}" = "y" ] || [ "${OPT_CACHE}" = "Y" ]; then
    echo "CACHE_ENABLED=1" >> "${ENV_FILE}"; echo "  [OK] S2 已开启"
else echo "  [--] S2 保持关闭（默认）"; fi
echo ""

OPT_STREAM="n"; read -r -p "  启用 S3 流式输出? [y/N]: " OPT_STREAM
if [ "${OPT_STREAM}" = "y" ] || [ "${OPT_STREAM}" = "Y" ]; then
    echo "STREAM_OUTPUT=1" >> "${ENV_FILE}"; echo "  [OK] S3 已开启"
else echo "  [--] S3 保持关闭（默认）"; fi
echo ""

OPT_INJ="n"; read -r -p "  启用 A1 Prompt 注入检测? [y/N]: " OPT_INJ
if [ "${OPT_INJ}" = "y" ] || [ "${OPT_INJ}" = "Y" ]; then
    echo "INJECTION_GUARD=1" >> "${ENV_FILE}"; echo "  [OK] A1 已开启"
else echo "  [--] A1 保持关闭（默认）"; fi
echo ""

OPT_MARKET="n"; read -r -p "  启用 F4 Skill 市场（允许 :skill install 下载，仍需审计）? [y/N]: " OPT_MARKET
if [ "${OPT_MARKET}" = "y" ] || [ "${OPT_MARKET}" = "Y" ]; then
    echo "SKILL_MARKET_ENABLED=1" >> "${ENV_FILE}"; echo "  [OK] F4 已开启"
else echo "  [--] F4 保持关闭（默认）"; fi
echo ""

# -------- 5. 完成 --------
echo "=========================================================="
echo "  配置完成！"
echo "=========================================================="
echo ""
echo "环境变量已写入配置文件，但【当前终端】尚未生效。"
echo "请执行以下命令使配置立即生效："
echo ""
if basename "${SHELL:-}" = "zsh" || [ -n "${ZSH_VERSION:-}" ]; then
    echo "    source ~/.zshrc"
else
    echo "    source ~/.bashrc"
fi
echo ""
echo "然后运行程序："
echo ""
echo "    python3 ${SCRIPT_DIR}/heterofuse_terminal.py"
echo ""
echo "=========================================================="
