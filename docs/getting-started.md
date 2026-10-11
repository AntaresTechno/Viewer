# 安装与启动

## 环境要求

- uv 位于 PATH；启动入口使用 Python 3.12，缺失时由 uv 下载。
- Node.js >=22（本轮验证 24.18.0）与 **pnpm 11.24.0**。
- 可写的 backend/data、.cache 和 .pnpm-store；SQLite 默认保存在 backend/data/viewer.db。
- Linux x64、Windows、macOS Intel/Apple Silicon。浏览器渲染另需 Chromium 系统运行库。

## 启动

Windows 在仓库根目录执行：

```powershell
.\start.bat
.\start.bat dev
.\build.bat
```

Linux / macOS：

```bash
sh start.sh
sh start.sh dev
sh build.sh
```

共用入口为 viewer.py，支持端口与监听地址：

```bash
uv run --no-project --python 3.12 viewer.py start --host 127.0.0.1 --port 8000
uv run --no-project --python 3.12 viewer.py sync dev
uv run --no-project --python 3.12 viewer.py doctor
```

生产地址 http://127.0.0.1:8000/；开发地址 http://127.0.0.1:5173/。
开发入口同时管理 Vite 与 Uvicorn，退出时清理 Vite 子进程；自定义后端端口也会用于 Vite 代理。

脚本按 requirements.lock.txt / requirements-dev.lock.txt 安装完整哈希锁定依赖；
前端只使用 pnpm-lock.yaml，安装脚本白名单集中在 pnpm-workspace.yaml。
依赖锁指纹改变或环境检查不完整时重新同步，失败不写入新的成功记录。
已有开发环境在生产启动时继续保留开发依赖。生产构建在 dist/.viewer-build.json 记录指纹；
源码、public 或构建配置变化时，启动提示重新构建，可使用 start 的 --rebuild 参数。

## 手动开发

先在仓库根目录运行 viewer.py sync dev。后端使用 backend/.venv/Scripts/python.exe
（Windows）或 backend/.venv/bin/python（Linux/macOS），工作目录为 backend：

```bash
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

另一个终端：

```bash
cd frontend
pnpm install --frozen-lockfile
pnpm run dev
```

## 独立 Chromium

普通 HTTP 书源无需浏览器。生产浏览器渲染使用独立 Chromium；首次使用下载到
backend/data/chromium，之后复用完整缓存。Playwright 已包含于运行锁，不需要另外安装
requirements-webview.txt 或 Playwright 自带 Chromium。

- VIEWER_BROWSER_EXECUTABLE_PATH：显式可执行文件，优先于自动下载。
- VIEWER_BROWSER_DOWNLOAD_BASE_URL：保持官方快照目录结构的镜像。
- VIEWER_BROWSER_REVISION：可选数字构建编号；只复用或下载指定版本，缺失报错，绝不换版本。
- Linux 需系统库；可用 python -m playwright install-deps chromium 安装。
- 无桌面环境的服务器使用 VIEWER_BROWSER_LOGIN_HEADLESS=true。

doctor 只读检查工具、端口、目录访问权限、Chromium 平台/路径/版本，
Linux 有浏览器时还运行 ldd 检查动态库；不会下载浏览器或访问数据库。

## 首次登录

空数据库会创建默认管理员 admin / view123456，首次登录后修改密码。
可在首次启动前通过 backend/.env 设置 VIEWER_FIRST_ADMIN_USERNAME 和
VIEWER_FIRST_ADMIN_PASSWORD；这些变量不会覆盖已有账号。

配置说明见 [配置参考](configuration.md)，验证与诊断见 [运维](operations.md)。
