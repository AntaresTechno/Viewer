# 插件开发

## 组件类型

每个组件位于 `backend/app/plugins/<package>/`，入口固定为 `plugin.py`。

| `kind` | 用途 | 可停用 | 必需能力 |
| --- | --- | --- | --- |
| `core` | 应用基础模块 | 否 | 通常提供 `create_router` |
| `plugin` | 可选业务功能 | 是 | API、插件 UI 至少一种 |
| `engine` | 来源规则引擎 | 是 | `ENGINE` 与 `create_engine` |

外部 ZIP 不能声明 `core`。

## 最小 API 插件

```text
backend/app/plugins/example/
├── __init__.py
└── plugin.py
```

```python
from typing import TYPE_CHECKING
from fastapi import APIRouter, Depends

if TYPE_CHECKING:
    from ...plugins.registry import PluginContext

PLUGIN = {
    "kind": "plugin",
    "name": "example",
    "mount": "example",
    "title": "示例插件",
    "version": "1.0.0",
    "description": "提供一个示例接口",
    "order": 100,
    "permissions": [("example.read", "查看示例")],
}

def create_router(ctx: "PluginContext") -> APIRouter:
    from ...core.deps import require_perm

    router = APIRouter(tags=["example"])

    @router.get("/status")
    async def status(current=Depends(require_perm("example.read"))):
        return {"ok": True}

    return router
```

最终接口路径是 `/api/example/status`。

## `PLUGIN` 字段

| 字段 | 说明 |
| --- | --- |
| `kind` | `core`、`plugin` 或 `engine` |
| `name` | 全局稳定标识，也是启停状态的数据库键 |
| `mount` | API 在 `/api` 下的单段挂载名；无 API 时可以省略 |
| `title` | 管理界面显示名称 |
| `version` | 组件版本 |
| `description` | 简短能力说明 |
| `order` | 基础装配顺序，数值越小越靠前 |
| `permissions` | `(权限键, 中文标题)` 列表 |
| `requires` | 硬前置组件名称列表 |
| `ui` | 插件自带管理界面声明 |
| `mount_root` | 根路径挂载名，只用于确实不能位于 `/api` 下的协议服务 |

注册器会在 `order` 排序之上执行稳定的依赖排序。缺失或停用任一前置时，依赖插件也会视为不可用。存在已启用依赖方时，管理接口会拒绝停用前置插件。

名称和挂载点必须是以英文字母开头、只包含字母、数字、下划线或短横线的单段标识，不能与其他组件重复。根路径服务必须同时声明 `mount_root` 与 `create_root_router`；路由工厂必须返回 `APIRouter`。无效声明会被跳过，可选组件初始化失败会记录日志并停用该组件及其依赖功能；核心组件初始化失败会阻止启动。

## 运行状态与生命周期

- `enabled` 表示组件的启用状态；`active` 表示组件和全部前置在当前进程中已加载且可用。`/api/health` 发布相同的插件及权限快照。
- 停用立即阻止新的 HTTP、根路径和 WebSocket 请求；前端同步隐藏相关入口，并退出已打开的插件页面。OpenAPI 不展示已停用的接口。
- 当前进程已挂载的组件可以重新启用；启动时未挂载的 API 组件、刚安装或更新的 API 组件需要重启后端，管理页显示尚未加载。其依赖组件也不可用。
- 可在 `plugin.py` 中提供同步或异步 `shutdown()`，释放组件持有的浏览器、任务、连接等资源。缓存引擎实例也可提供同名钩子。停用及应用退出时调用，应用按依赖顺序的逆序关闭组件。
- 清理钩子应可重复调用；重新使用时按需创建资源。清理失败记入日志，已持久化的停用状态仍然有效。
- 停用阻止新请求，不保证取消所有已进入执行中的请求。后台任务应在开始处理及处理下一个成员前检查所属组件是否可用。
- 插件管理页和 UI 获取接口都检查实际可用状态；拥有管理员权限也不能打开未加载的插件 UI。

## 插件上下文

`create_router(ctx)` 与 `create_engine(ctx)` 接收同一个 `PluginContext`：

- `ctx.settings`：应用配置。
- `ctx.engine`：异步 SQLAlchemy 引擎。
- `ctx.session_factory()`：异步会话工厂。

模块导入阶段不要发起网络请求、写数据库、注册系统协议或启动线程。运行期初始化应放入路由调用、显式用户操作或应用服务中。

## 插件自带 UI

插件可以把界面放在自己的包内：

```text
example/
├── __init__.py
├── plugin.py
└── ui/
    └── index.html
```

声明：

```python
PLUGIN = {
    # 其他字段省略
    "ui": {
        "entry": "ui/index.html",
        "title": "示例插件设置",
    },
}
```

约束：

- `entry` 必须是插件包内的相对 `.html` 路径，不能包含 `..` 或反斜杠。
- 当前只发布单文件 HTML；CSS 和 JavaScript 应内联。
- 文件最大 2 MiB。
- 只有超级管理员能获取插件 UI，停用插件不能打开。
- 页面运行在不具备同源权限的沙箱 iframe 中，无法直接读取主应用令牌。

宿主页会在插件脚本运行前注入：

```javascript
window.viewerPlugin.context
// { name, title, baseUrl }

const data = await window.viewerPlugin.request("GET", "/status")
await window.viewerPlugin.request("POST", "/settings", { enabled: true })
window.viewerPlugin.close()
```

`request` 仅转发到当前插件的 `/api/<mount>`，支持 `GET`、`POST`、`PUT`、`PATCH` 和 `DELETE`。宿主页负责附加登录态，但插件 API 仍必须使用 `require_perm` 或 `require_superuser` 做服务端授权。

## 规则引擎插件

引擎还需声明：

```python
ENGINE = {
    "key": "example",
    "title": "Example 规则",
    "version": "1.0.0",
    "description": "解析 Example 来源",
}

def create_engine(ctx):
    return ExampleEngine(ctx)
```

引擎实例应可复用，并实现搜索、发现、详情、目录和正文接口。完整方法集合见[书源、订阅源与规则引擎](sources-and-engines.md)。

## ZIP 安装

ZIP 可以直接把 `plugin.py` 放在根目录，也可以只包含一个顶层插件目录。安装器会自动补缺失的 `__init__.py`，导入并校验声明，失败时恢复旧版本。

安全限制：

- ZIP 文件最大 50 MiB。
- 解压总量最大 128 MiB。
- 最多 2000 个文件。
- 拒绝绝对路径与 `..` 路径。
- 不自动安装 Python 第三方依赖。

安装与启停操作串行执行。解压或声明校验失败时保留或恢复旧包；安装器拒绝 Windows 盘符、反斜杠和越界路径。引擎注册表会在安装后刷新；新 API 路由需要重启后端才会装配，更新后的旧路由在重启前停止提供。更新插件前应备份数据库与原插件包。

## 开发检查

```bash
cd backend
python -m pytest tests/test_engine_plugins.py
python -m compileall -q app
```

至少验证插件发现、依赖启停、权限拒绝、输入错误和成功路径。插件 UI 还应验证元数据、入口文件和宿主请求通道。
