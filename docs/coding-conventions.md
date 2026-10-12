# 代码约定

## 通用边界

保持改动围绕具体行为，沿用现有模块结构。不要为某个书源名称、域名或测试样本编写返回固定结果的分支，不要改写原始书源来掩盖引擎缺陷。网络、规则与验证失败应提供明确诊断，空结果只表示规则成功执行后没有条目。

导入模块时只声明类型、函数和元数据；网络访问、数据库写入、系统协议注册及任务启动放入显式运行阶段。使用统一配置、数据库会话工厂、认证依赖和服务适配器，禁止在业务模块创建替代的全局配置或绕过权限检查。

## Python 后端

使用 Ruff 0.16.10 格式化和静态检查，88 列、四空格缩进、双引号。`backend/ruff.toml` 是唯一规则源，
根 `ruff.toml` 通过 extend 将同一规则应用到启动器和前端 Python 回归脚本。

按标准库、第三方库、应用模块组织导入。新增公共接口标注参数与返回类型。保留异步请求链，阻塞 I/O 放入既有工作线程或适配器，避免在事件循环中调用阻塞网络接口。

捕获异常时限定范围。需要隔离可选插件或后台任务的异常，应记录组件、任务和阶段，不输出登录 Cookie、令牌或正文。取消任务要保留 `CancelledError` 的传播，并在退出时等待资源清理。

组件声明、依赖、启停、安装和生命周期遵循 [插件开发](plugins.md)。可选功能通过注册表查询状态；API、UI 和后台调用遵循同一依赖契约，不把用户权限等同于组件已经可用。

## Vue / TypeScript 前端

使用固定版本 Prettier 3.6.2，100 列、两空格缩进、双引号和分号，配置见 `frontend/.prettierrc.json`。
模板使用严格空白敏感性，避免格式化给标签内文本增加或移除有意义的空格。
`pnpm run format` 修复项目源码、前端 JS 测试及配置；`format:check` 只读检查，CI 使用相同入口。
原始规则/响应、历史报告、上游参考树和后端兼容运行时 JS 不属于前端格式脚本范围。

使用 `<script setup lang="ts">`、类型化 API 客户端和现有组件。共享运行状态放入 store 或服务，页面不维护第二份插件可用性判断。只有确认成功的服务端响应可以更新状态；请求失败保留最后确认状态，迟到响应不能覆盖较新的操作。

导航和按钮同时考虑用户权限与组件可用性。长请求要允许取消，页面切换和重复请求使用既有 AbortSignal 或请求代次保护。插件 iframe 继续使用现有沙箱与宿主请求通道。

## 验证与实测

行为改动测试其可观察契约，包括成功、失败、权限与生命周期边界。避免仅重复实现逻辑的测试。后端使用隔离入口，避免污染生产书源状态；前端完成单元测试、类型检查和构建。

### 验证命令

先在仓库根目录准备锁定的开发环境：

```bash
uv run --no-project --python 3.12 viewer.py sync dev
```

以下 Windows 命令均在仓库根目录执行；Linux/macOS 将 `backend/.venv/Scripts/python.exe`
替换为 `backend/.venv/bin/python`。格式修改只运行修复命令；提交前必须运行只读检查。

```powershell
# 修复格式
backend/.venv/Scripts/python.exe -m ruff format backend/app backend/scripts backend/tests viewer.py frontend/tests
pnpm --dir frontend run format

# 只读静态与格式检查
backend/.venv/Scripts/python.exe -m ruff check backend/app backend/scripts backend/tests viewer.py frontend/tests
backend/.venv/Scripts/python.exe -m ruff format --check backend/app backend/scripts backend/tests viewer.py frontend/tests
pnpm --dir frontend run format:check

# 隔离回归与生产构建
backend/.venv/Scripts/python.exe backend/scripts/pytest_isolated.py backend/tests -q
pnpm --dir frontend run test
backend/.venv/Scripts/python.exe viewer.py build
```

`.editorconfig` 定义编辑器编码、缩进和行尾；`.gitattributes` 定义 Git 行尾，文本为 UTF-8/LF，
Windows `.bat` 使用 CRLF。自动格式化之外的命名、类型、模块和资源边界仍需审查；
不要用格式标准化同时混入业务重构或依赖升级。

纯格式化提交记录在 `.git-blame-ignore-revs`。追溯行为时可执行
`git blame --ignore-revs-file .git-blame-ignore-revs <path>`，跳过排版噪音；
新增记录必须是已确认只改变格式的提交。

真实书源测试保存来源对象哈希、代码指纹、执行条件与各阶段结果；区分自动检测和浏览器人工操作，不能把昨天的成功计入今天。测试库、书源状态和缓存独立存放，报告不包含认证信息或正文。
