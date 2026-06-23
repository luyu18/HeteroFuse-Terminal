@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion

REM ============================================================
REM  HeteroFuse Terminal - PyInstaller 打包脚本
REM  ============================================================
REM  功能：把整个终端版 + 所有依赖打包成一个独立的 heterofuse.exe
REM        双击 exe 即可运行，无需预先配置 Python 环境。
REM  前提：本机已安装 Python 3.8+，并且 pip 可用。
REM  用法：在本项目根目录下双击运行 build.bat
REM ============================================================

cd /d "%~dp0"

echo.
echo ==========================================================
echo   HeteroFuse Terminal - 打包脚本 (PyInstaller)
echo ==========================================================
echo.

REM ── 1. 检查 Python ──
REM    多策略探测可用解释器（应对 python 别名是 WindowsApps stub / py 未注册的情况）
echo [1/5] 检查 Python 环境...
set "PYEXE="
REM 1a) py 启动器
for /f "tokens=*" %%v in ('py -3 --version 2^>nul') do (
    set "PYEXE=py -3"
    set PYVER=%%v
)
REM 1b) 普通 python
if not defined PYEXE (
    for /f "tokens=*" %%v in ('python --version 2^>nul') do (
        set "PYEXE=python"
        set PYVER=%%v
    )
)
REM 1c) 常见安装路径兜底
if not defined PYEXE (
    for %%P in (
        "%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
        "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
        "%LOCALAPPDATA%\Programs\Python\Python310\python.exe"
        "C:\Python311\python.exe"
        "C:\Python312\python.exe"
    ) do (
        if exist "%%~P" (
            set "PYEXE=%%~P"
            for /f "tokens=*" %%v in ('"%%~P" --version 2^>nul') do set PYVER=%%v
        )
    )
)
if not defined PYEXE (
    echo   [错误] 未检测到 Python 3，请安装 Python 3.8+ 并加入 PATH。
    pause
    exit /b 1
)
echo   [OK] !PYVER!  ^(!PYEXE!^)

REM 后续所有 python 调用统一改用 %PYEXE%（注意 py -3 形式需用引号包裹）

REM ── 2. 安装 PyInstaller（若未装）──
echo.
echo [2/5] 检查 PyInstaller...
"%PYEXE%" -m pip show pyinstaller >nul 2>&1
if errorlevel 1 (
    echo   PyInstaller 未安装，正在安装...
    "%PYEXE%" -m pip install pyinstaller -i https://pypi.tuna.tsinghua.edu.cn/simple
    if errorlevel 1 (
        echo   [错误] PyInstaller 安装失败。
        pause
        exit /b 1
    )
) else (
    echo   [OK] PyInstaller 已安装
)

REM ── 3. 安装本项目运行依赖（确保打包时能找到所有库）──
echo.
echo [3/5] 安装/更新运行依赖（从 requirements.txt）...
if exist requirements.txt (
    "%PYEXE%" -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
) else (
    echo   [警告] 未找到 requirements.txt，仅安装核心依赖
    "%PYEXE%" -m pip install rich pyfiglet requests python-dotenv -i https://pypi.tuna.tsinghua.edu.cn/simple
)
echo   [OK] 依赖就绪

REM ── 4. 清理上一次的构建产物（避免缓存干扰）──
echo.
echo [4/5] 清理旧的构建产物...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
if exist heterofuse.spec del /q heterofuse.spec
echo   [OK] 已清理

REM ── 5. 调用 PyInstaller 打包 ──
echo.
echo [5/5] 开始打包（单文件模式 + 控制台窗口）...
echo       这可能需要 1-3 分钟，请耐心等待...

REM --onefile        所有依赖打到一个 exe
REM --console        保留终端窗口（terminal 程序必需）
REM --name           exe 名字
REM --collect-all    把 rich/pyfiglet 的数据文件（字体、样式）一起打包
REM --add-data       把 locales/ 一起打进 exe（PyInstaller 不自动识别）
REM --hidden-import  显式声明易被漏掉的模块（动态导入）
REM --icon           可选：exe 图标（如提供 heterofuse.ico）

set HIDDEN_IMPORTS=^
 --hidden-import=rich ^
 --hidden-import=pyfiglet ^
 --hidden-import=requests ^
 --hidden-import=dotenv ^
 --hidden-import=dotenv.main ^
 --hidden-import=chromadb ^
 --hidden-import=duckduckgo_search ^
 --hidden-import=memory_recall ^
 --hidden-import=system_skill ^
 --hidden-import=web_skill ^
 --hidden-import=heterofuse_core

REM Windows PyInstaller --add-data 用分号分隔（Linux/macOS 用冒号）
set ADD_LOCALES=--add-data "locales;locales"
set ADD_MODELS=--add-data "models.json;."
set ADD_ENV_EXAMPLE=--add-data ".env.example;."

"%PYEXE%" -m PyInstaller ^
    --onefile ^
    --console ^
    --name heterofuse-v5.3.4 ^
    --collect-all pyfiglet ^
    --collect-all rich ^
    %HIDDEN_IMPORTS% ^
    %ADD_LOCALES% ^
    %ADD_MODELS% ^
    %ADD_ENV_EXAMPLE% ^
    heterofuse_terminal.py

if errorlevel 1 (
    echo.
    echo   [错误] 打包失败！请检查上方错误信息。
    pause
    exit /b 1
)

echo.
echo ==========================================================
echo   打包成功！
echo ==========================================================
echo.
echo   生成的 exe 位置:  %cd%\dist\heterofuse-v5.3.4.exe
echo.
echo   使用方法:
echo     1. 把 dist\heterofuse-v5.3.4.exe 复制到任意文件夹
echo     2. 双击运行，首次会自动弹出 env 配置菜单
echo     3. 配置完成后程序自动保存在同目录的 .env
echo     4. 后续运行直接启动
echo.
echo   提示: locales\ 和 models.json 已内置在 exe 中。
echo.
pause
endlocal
