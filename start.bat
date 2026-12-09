@echo off
chcp 65001 >nul
set PYTHONUTF8=1
cd /d %~dp0

if not exist .env (
    copy .env.example .env >nul
    echo [!] .env not found; copied .env.example to .env
    echo     Fill in CHANNEL and the related settings, then run again.
    pause
    exit /b 1
)

if not exist .venv\Scripts\python.exe (
    echo [1/4] Creating virtual environment...
    python -m venv .venv
    if errorlevel 1 (
        echo [FAIL] Could not create .venv. Install Python 3.12+ first.
        pause
        exit /b 1
    )
) else (
    echo [1/4] Using existing .venv
)

rem Skip pip when the base deps are already importable (works offline).
.venv\Scripts\python -c "import fastapi, sqlalchemy, openai, pydantic_settings" >nul 2>&1
if errorlevel 1 (
    echo [2/4] Installing base dependencies...
    .venv\Scripts\python -m pip install -r requirements.txt --disable-pip-version-check
    if errorlevel 1 (
        echo [WARN] Default index failed; retrying with Tsinghua mirror...
        .venv\Scripts\python -m pip install -r requirements.txt --disable-pip-version-check -i https://pypi.tuna.tsinghua.edu.cn/simple
        if errorlevel 1 (
            echo [FAIL] Base dependency installation failed. Check network/proxy.
            pause
            exit /b 1
        )
    )
) else (
    echo [2/4] Base dependencies ready
)

rem Check wechat4 before wechat: "CHANNEL=wechat" also matches "CHANNEL=wechat4".
findstr /r /b /c:"CHANNEL=wechat4" .env >nul 2>&1
if not errorlevel 1 (
    .venv\Scripts\python -c "import rapidocr_onnxruntime, pyautogui, windows_capture" >nul 2>&1
    if errorlevel 1 (
        echo [3/4] Installing WeChat 4.x screenshot dependencies...
        .venv\Scripts\python -m pip install -r requirements-wechat4.txt --disable-pip-version-check
        if errorlevel 1 (
            .venv\Scripts\python -m pip install -r requirements-wechat4.txt --disable-pip-version-check -i https://pypi.tuna.tsinghua.edu.cn/simple
        )
    ) else (
        echo [3/4] WeChat 4.x dependencies ready
    )
) else (
    findstr /r /b /c:"CHANNEL=wechat$" .env >nul 2>&1
    if not errorlevel 1 (
        .venv\Scripts\python -c "import wcferry" >nul 2>&1
        if errorlevel 1 (
            echo [3/4] Installing WeChatFerry dependencies...
            .venv\Scripts\python -m pip install -r requirements-wechat.txt --disable-pip-version-check
        ) else (
            echo [3/4] WeChatFerry dependencies ready
        )
    ) else (
        echo [3/4] WeCom mode; no extra dependencies
    )
)

echo [4/4] Starting bot...
set PYTHONPATH=src
.venv\Scripts\python -m run_bot.main
pause
