# 构建、测试与运维

## 构建

Windows：

```powershell
.\build.bat
```

手动构建前端：

```bash
cd frontend
pnpm install --frozen-lockfile
pnpm run build
```

构建产物位于 `frontend/dist`。生产后端检测到该目录后会同时托管静态资源与 Vue 路由回退。

## 测试

格式化、静态检查和完整开发验证入口见[代码约定](coding-conventions.md#验证命令)。
CI 对 Python 执行 Ruff lint/format 检查，对前端执行 `pnpm run format:check`，随后运行回归和构建。

后端：

```bash
cd backend
python -m ruff check app tests
python scripts/pytest_isolated.py -q
```

定向测试：

```bash
python scripts/pytest_isolated.py tests/test_engine_plugins.py -q
python scripts/pytest_isolated.py tests/test_protocol_plugins.py -q
```

前端：

```bash
cd frontend
pnpm run test
pnpm run build
pnpm run test:media
```

生产构建先运行 `vue-tsc` 类型检查，再验证打包和 Vue 模板编译。可用 `pnpm run typecheck` 单独检查类型；`pnpm run test:media` 验证切集并发、进度恢复与保存顺序。

后端隔离入口将书源状态和 pytest 临时数据放入本轮独立目录，避免测试读写生产来源会话。真实 Chromium 回归需设置 `VIEWER_TEST_BROWSER_PATH`；WebView 集成测试还需设置 `VIEWER_TEST_WEBVIEW=1`。代码及插件契约见[代码约定](coding-conventions.md)和[插件开发](plugins.md)。

## 健康检查

```bash
curl http://127.0.0.1:8000/api/health
```

健康响应中的组件布尔值来自启动时的有效启用集合。若数据库状态已改变但路由尚未重启装配，应以重启后的结果为准。

## 数据备份

默认持久数据位于：

```text
backend/data/viewer.db
```

停止写入后复制数据库文件是最直接的整站备份。若使用自定义 `VIEWER_DATABASE_URL`，应采用对应数据库的原生备份工具。

此外，每个用户可在 WebDAV 页面配置远程备份；该备份面向书架、阅读进度和统计，不替代完整数据库备份。

建议在以下操作前备份：

- 更新代码或依赖。
- 覆盖安装插件。
- 大批量导入或删除来源。
- 更换数据库地址。

## 更新流程

1. 停止当前后端。
2. 备份数据库和外部插件目录。
3. 更新代码。
4. 重新安装后端依赖。
5. 重新构建前端。
6. 启动并检查 `/api/health` 与 `/docs`。
7. 登录后抽查书架、来源、插件状态和阅读进度。

应用启动会创建缺失数据表，并执行代码中提供的附加列迁移。不要在未备份的生产数据库上跳过多个版本后直接验证写入操作。

## 部署建议

- 固定 `VIEWER_SECRET_KEY`。
- 修改默认管理员密码，并停用不需要的账号。
- 使用反向代理提供 HTTPS。
- 不直接向公网暴露调试服务或数据库文件。
- 只安装可信 ZIP 插件；插件 Python 代码与后端进程拥有相同权限。
- 为反向代理设置与导入、WebDAV 和媒体传输相匹配的请求体与超时限制。
- 将数据库、`.env`、协议桥用户配置和备份目录纳入权限控制。

## 常见问题

### 接口返回 404，但插件显示已安装

API 路由在应用创建时挂载。安装、启用或停用带 API 的插件后重启后端。

### 返回 401 或 403

401 表示令牌缺失、过期或用户已停用；重新登录。403 表示账号缺少具体权限或接口要求超级管理员；在权限组中核对命名空间。

### 生产页面没有更新

重新执行 `build.bat` 或 `sh build.sh`，确认 `frontend/dist/index.html` 的时间已更新，再重启后端并刷新浏览器缓存。

### 来源显示空结果

先查看后端日志。网络超时、远端改版、登录失效和规则异常必须与“合法的空结果”区分。可分别测试搜索、发现分类、详情和目录，定位失败阶段。

### 自定义协议没有唤起 Viewer

在“协议桥设置”检查系统注册状态。注册发生在运行后端的当前系统用户；远程浏览器电脑不会因为服务器完成注册而自动获得 URL Scheme。

### 测试无法创建临时目录

确认测试用户对仓库缓存目录和系统临时目录有写权限。目录权限错误属于运行环境问题，应更换可写路径或修复 ACL，不要以管理员权限长期运行应用规避。


## 锁定依赖与诊断

前端只使用 pnpm 11.24.0、`pnpm-lock.yaml` 和 `pnpm-workspace.yaml` 中的安装脚本白名单。后端输入保留 `requirements.txt` 与 `requirements-dev.txt`，运行/开发锁分别为 `requirements.lock.txt`、`requirements-dev.lock.txt`，通过 uv 校验哈希安装。执行 `uv run --no-project --python 3.12 viewer.py lock` 可在已验证版本约束下重新生成锁；升级版本应另行验证。

跨平台入口 `viewer.py` 提供 `sync`、`build`、`start` 和 `doctor`。依赖同步检查锁文件指纹和环境完整性，安装失败不写成功标记。生产构建写入 `dist/.viewer-build.json`；启动发现源码变化会提示重新构建，也可 `start --rebuild`。

```bash
uv run --no-project --python 3.12 viewer.py doctor
uv run --no-project --python 3.12 viewer.py sync dev
```

`doctor` 只读检查工具版本、端口、目录权限、后端依赖、Chromium 平台、路径和版本；Linux 额外列出 `ldd` 系统库信息。不会安装依赖、创建数据库或下载浏览器。Chromium 继续独立下载和缓存；`VIEWER_BROWSER_REVISION` 指定构建时，不会回退到其他构建。

## 离线和浏览器回归

```bash
# 将 python 替换为 backend/.venv/bin/python 或 Windows 的 backend/.venv/Scripts/python.exe
python backend/scripts/pytest_isolated.py backend/tests -q
python backend/scripts/replay_compatibility.py --output backend/.tmp/compatibility-replay.json
python backend/scripts/benchmark_efficiency.py --output backend/.tmp/efficiency-benchmark.json
python -m playwright install chromium firefox webkit
python frontend/tests/run_browser_regressions.py --browser firefox
python frontend/tests/run_browser_regressions.py --browser webkit --device "iPhone 13"
```

浏览器回归启动独立 Vite 和本地 SSE 服务，覆盖真实分块传输、断流、重复搜索、窄屏阅读、验证弹窗和媒体播放。Chrome/Edge 可用 `--browser chrome` / `--browser msedge`；设备参数只模拟视口和浏览器上下文，不能视为真实 Android/iOS 验收。

`.github/workflows/validation.yml` 配置 Windows、Linux x64、macOS Intel/Apple Silicon 及浏览器矩阵。CI 未运行或跳过的检查不计为通过。本轮本机结果见[交付记录](efficiency-compatibility-2026-10-11.md)。
