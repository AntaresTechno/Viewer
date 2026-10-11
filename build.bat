@echo off
setlocal
cd /d "%~dp0"
set "UV_CACHE_DIR=%~dp0.cache\uv"
set "UV_PYTHON_INSTALL_DIR=%UV_CACHE_DIR%\python"
uv run --no-project --python 3.12 viewer.py build %*
exit /b %errorlevel%
