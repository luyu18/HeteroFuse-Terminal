@echo off
chcp 65001 >nul 2>&1
setlocal EnableDelayedExpansion
title HeteroFuse Terminal - 一键配置脚本

REM ============================================================
REM  HeteroFuse Terminal 一键配置脚本 (Windows)
REM  功能：
REM    1. 检查 Python
REM    2. pip 安装依赖（清华镜像加速）
REM    3. 交互式填写三家模型 API Key / Model Name
REM    4. setx 写入 Windows 用户环境变量
REM    5. 提示生效与运行命令
REM ============================================================

echo.
echo ==========================================================
echo   HeteroFuse Terminal - 一键配置脚本
echo   多模型博弈安全框架 (终端版)
echo ==========================================================
echo.

REM -------- 1. 检查 Python --------
echo [1/4] 检查 Python 环境...
python --version >nul 2>&1
if errorlevel 1 (
    echo.
    echo [错误] 未检测到 Python！
    echo.
    echo 请先安装 Python 3.8+：
    echo   官网：https://www.python.org/downloads/
    echo   安装时请勾选 "Add Python to PATH"
    echo.
    echo 安装完成后请重新运行本脚本。
    echo.
    pause
    exit /b 1
)
for /f "tokens=*" %%v in ('python --version 2^>^&1') do set PY_VER=%%v
echo   [OK] 已安装 !PY_VER!
echo.

REM -------- 2. 安装依赖 --------
echo [2/4] 安装 Python 依赖（使用清华镜像加速）...
echo.
python -m pip install --upgrade pip -i https://pypi.tuna.tsinghua.edu.cn/simple
if errorlevel 1 (
    echo   [警告] pip 升级失败，继续尝试安装依赖...
)
echo.
python -m pip install -r "%~dp0requirements.txt" -i https://pypi.tuna.tsinghua.edu.cn/simple
if errorlevel 1 (
    echo.
    echo [错误] 依赖安装失败！请检查网络或手动执行：
    echo   pip install -r requirements.txt
    echo.
    pause
    exit /b 1
)
echo.
echo   [OK] 依赖安装完成！
echo.

REM -------- 3. 交互式填写配置 --------
echo [3/4] 配置三家模型的 API Key 和 Model Name
echo.
echo 说明：
echo   - 带星号 (*) 为必填，留空将导致对应模型无法调用。
echo   - 带 (选填) 的可直接回车使用默认值。
echo.

REM 豆包
echo ----------------------------------------------------------
echo  [1] 豆包 Doubao (火山引擎 Ark)
echo ----------------------------------------------------------
set "DOUBAO_API_KEY="
set /p DOUBAO_API_KEY="  (*必填) DOUBAO_API_KEY: "
if "!DOUBAO_API_KEY!"=="" (
    echo   [警告] DOUBAO_API_KEY 为空，豆包模型将无法调用。
)
set "DOUBAO_MODEL="
set /p DOUBAO_MODEL="  (*必填) DOUBAO_MODEL (接入点 ep-xxxx): "
if "!DOUBAO_MODEL!"=="" (
    echo   [警告] DOUBAO_MODEL 为空，豆包模型将无法调用。
)
echo.

REM Kimi
echo ----------------------------------------------------------
echo  [2] Kimi (月之暗面 Moonshot)
echo ----------------------------------------------------------
set "KIMI_API_KEY="
set /p KIMI_API_KEY="  (*必填) KIMI_API_KEY: "
if "!KIMI_API_KEY!"=="" (
    echo   [警告] KIMI_API_KEY 为空，Kimi 模型将无法调用。
)
set "KIMI_MODEL="
set /p KIMI_MODEL="  (选填) KIMI_MODEL (默认 moonshot-v1-8k): "
if "!KIMI_MODEL!"=="" set "KIMI_MODEL=moonshot-v1-8k"
echo.

REM DeepSeek
echo ----------------------------------------------------------
echo  [3] DeepSeek
echo ----------------------------------------------------------
set "DEEPSEEK_API_KEY="
set /p DEEPSEEK_API_KEY="  (*必填) DEEPSEEK_API_KEY: "
if "!DEEPSEEK_API_KEY!"=="" (
    echo   [警告] DEEPSEEK_API_KEY 为空，DeepSeek 模型将无法调用。
)
set "DEEPSEEK_MODEL="
set /p DEEPSEEK_MODEL="  (选填) DEEPSEEK_MODEL (默认 deepseek-chat): "
if "!DEEPSEEK_MODEL!"=="" set "DEEPSEEK_MODEL=deepseek-chat"
echo.

REM -------- 4. 写入环境变量 + .env 文件 --------

REM 4a. 生成项目本地 .env 文件（python-dotenv 自动加载，最可靠）
echo [4/5] 生成本地 .env 文件...
echo # HeteroFuse Terminal 配置（由 setup.bat 自动生成）> "%~dp0.env"
echo # 更新时间：!DATE! !TIME! >> "%~dp0.env"
echo # ⚠ 此文件包含敏感信息，请勿提交到公共仓库 >> "%~dp0.env"
echo. >> "%~dp0.env"
echo DOUBAO_BASE_URL=https://ark.cn-beijing.volces.com/api/v3/chat/completions >> "%~dp0.env"
echo DOUBAO_API_KEY=!DOUBAO_API_KEY! >> "%~dp0.env"
echo DOUBAO_MODEL=!DOUBAO_MODEL! >> "%~dp0.env"
echo. >> "%~dp0.env"
echo KIMI_BASE_URL=https://api.moonshot.cn/v1/chat/completions >> "%~dp0.env"
echo KIMI_API_KEY=!KIMI_API_KEY! >> "%~dp0.env"
echo KIMI_MODEL=!KIMI_MODEL! >> "%~dp0.env"
echo. >> "%~dp0.env"
echo DEEPSEEK_BASE_URL=https://api.deepseek.com/v1/chat/completions >> "%~dp0.env"
echo DEEPSEEK_API_KEY=!DEEPSEEK_API_KEY! >> "%~dp0.env"
echo DEEPSEEK_MODEL=!DEEPSEEK_MODEL! >> "%~dp0.env"
echo. >> "%~dp0.env"
echo COMPRESSION_METHOD=local >> "%~dp0.env"
echo   [OK] .env 已生成: %~dp0.env
echo.

REM 4b. 同时 setx 写入用户环境变量（双保险，CMD/PowerShell 通用）
echo [5/5] 同步写入 Windows 用户环境变量...
echo.
echo   注意：setx 默认写入「用户环境变量」，无需管理员权限。
echo         如需写入「系统环境变量」(对所有用户生效)，请以管理员身份
echo         运行本脚本，并将 setx 命令替换为 setx /M (略，此处用用户级)。
echo.

setx DOUBAO_API_KEY "!DOUBAO_API_KEY!" >nul 2>&1
setx DOUBAO_MODEL   "!DOUBAO_MODEL!"   >nul 2>&1
setx KIMI_API_KEY   "!KIMI_API_KEY!"   >nul 2>&1
setx KIMI_MODEL     "!KIMI_MODEL!"     >nul 2>&1
setx DEEPSEEK_API_KEY "!DEEPSEEK_API_KEY!" >nul 2>&1
setx DEEPSEEK_MODEL "!DEEPSEEK_MODEL!" >nul 2>&1

if errorlevel 1 (
    echo   [警告] 部分环境变量写入失败，请检查权限。
) else (
    echo   [OK] 环境变量已写入：DOUBAO/KIMI/DEEPSEEK 的 API_KEY 和 MODEL
)
echo.

REM -------- 5. 可选：高级功能开关（默认全部关闭） --------
echo ==========================================================
echo  高级功能（v4）—— 全部默认关闭，回车跳过
echo ==========================================================
echo.

set "ANS_PARALLEL=n"
set /p ANS_PARALLEL="  启用 S1 多模型并行调度? (提速 50-70%%) [y/N]: "
if /i "!ANS_PARALLEL!"=="y" (
    echo PARALLEL_ENABLED=1 >> "%~dp0.env"
    echo   [OK] S1 并行已开启
) else (
    echo   [--] S1 保持关闭（默认）
)
echo.

set "ANS_CACHE=n"
set /p ANS_CACHE="  启用 S2 语义缓存（命中即返回）? [y/N]: "
if /i "!ANS_CACHE!"=="y" (
    echo CACHE_ENABLED=1 >> "%~dp0.env"
    echo   [OK] S2 缓存已开启
) else (
    echo   [--] S2 保持关闭（默认）
)
echo.

set "ANS_STREAM=n"
set /p ANS_STREAM="  启用 S3 流式输出? [y/N]: "
if /i "!ANS_STREAM!"=="y" (
    echo STREAM_OUTPUT=1 >> "%~dp0.env"
    echo   [OK] S3 流式已开启
) else (
    echo   [--] S3 保持关闭（默认）
)
echo.

set "ANS_INJ=n"
set /p ANS_INJ="  启用 A1 Prompt 注入检测? [y/N]: "
if /i "!ANS_INJ!"=="y" (
    echo INJECTION_GUARD=1 >> "%~dp0.env"
    echo   [OK] A1 注入检测已开启
) else (
    echo   [--] A1 保持关闭（默认）
)
echo.

set "ANS_MARKET=n"
set /p ANS_MARKET="  启用 F4 Skill 市场（允许 :skill install 下载）? [y/N]: "
if /i "!ANS_MARKET!"=="y" (
    echo SKILL_MARKET_ENABLED=1 >> "%~dp0.env"
    echo   [OK] F4 市场已开启（仍需 audit_code 二次审计）
) else (
    echo   [--] F4 保持关闭（默认，最安全）
)
echo.

REM -------- 5. 完成 --------
echo ==========================================================
echo   配置完成！
echo ==========================================================
echo.
echo  环境变量将在【下次打开新的 CMD / PowerShell 窗口】时生效。
echo  你也可以在当前窗口临时设置后直接运行，例如 (PowerShell)：
echo.
echo    $env:DOUBAO_API_KEY="你的key"
echo    python heterofuse_terminal.py
echo.
echo  或关闭本窗口后，重新打开一个新窗口运行：
echo.
echo    python heterofuse_terminal.py
echo.
echo ==========================================================
echo.
pause
endlocal
