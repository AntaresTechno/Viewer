<p align="center">
  <img src="1080.png" alt="Viewer" width="360"/>
</p>

<div align="center">

# Antares · Viewer

**一个自托管、可自扩展的网络阅读与媒体源应用**

[![Vue 3](https://img.shields.io/badge/Vue%203-4FC08D?style=flat-square&logo=vue.js&logoColor=white)](https://vuejs.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Python](https://img.shields.io/badge/Python-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![SQLite](https://img.shields.io/badge/SQLite-003B57?style=flat-square&logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![License GPL-3.0](https://img.shields.io/badge/License-GPL%203.0-blue?style=flat-square)](#许可证)

</div>

Viewer 是一个面向网络阅读与媒体源的自托管 Web 应用。前端使用 Vue 3，后端使用 FastAPI；书源、订阅、媒体、WebDAV、协议处理和规则引擎通过组件注册表装配。

## 主要能力

- 导入与管理 Legado 兼容来源；混合来源文件会自动分流到书源、订阅源、漫画源、音频源或视频源。
- 维护个人书架、阅读进度、本地章节缓存与阅读统计。
- 导入 RSS、Atom 和 Legado 订阅源，浏览文章并管理已读与收藏。
- 管理漫画、音频和视频媒体源与媒体库。
- 使用规则包净化正文，并缓存净化结果。
- 将书架和进度备份到 WebDAV，或向 Legado 提供 `/dav` 同步端点。
- 通过独立的协议桥和协议适配插件处理 `legado://`、`yuedu://` 等系统链接，并在确认后分类导入。
- 安装、启停 ZIP 插件；插件可自带隔离运行的管理界面。
- 使用 Chromium WebView 完成书源网页登录、人机验证，并无头渲染 `webView` 书源（首次使用自动获取独立 Chromium）。
- 使用用户、权限组和插件权限控制功能访问。

## 快速开始

也可以用 [Viewer-Launcher](https://github.com/AntaresTechno/Viewer-Launcher) 一键启动本项目。

Windows 推荐安装 [uv](https://docs.astral.sh/uv/) 和 Node.js 后直接运行：

```powershell
.\start.bat
```

首次启动会创建 SQLite 数据库和管理员账号：

```text
用户名：admin
密码：view123456
```

登录后请立即修改密码。生产环境还必须固定 `VIEWER_SECRET_KEY`，否则进程重启后已有登录令牌会失效。

开发模式：

```powershell
.\start.bat dev
```

- 生产入口：`http://127.0.0.1:8000`
- 开发前端：`http://127.0.0.1:5173`
- 后端接口文档：`http://127.0.0.1:8000/docs`

macOS、Linux、手动部署和环境变量配置见[安装与启动](docs/getting-started.md)。

## 项目结构

```text
viewer/
├── backend/                 FastAPI、数据库、插件和测试
│   └── app/plugins/         内置组件与外部 ZIP 插件安装位置
├── frontend/                Vue 3 单页应用
├── docs/                    项目文档
├── build.bat                Windows 构建脚本
└── start.bat                Windows 启动脚本
```

## 文档

完整目录见 [docs/README.md](docs/README.md)。

- [安装与启动](docs/getting-started.md)
- [系统架构](docs/architecture.md)
- [配置参考](docs/configuration.md)
- [插件开发](docs/plugins.md)
- [代码约定](docs/coding-conventions.md)
- [AI 开发导航](docs/ai-development.md) / [AGENTS.md](AGENTS.md)
- [协议桥与 Legado 协议](docs/protocols.md)
- [书源、订阅源与规则引擎](docs/sources-and-engines.md)
- [API、认证与权限](docs/api-and-permissions.md)
- [构建、测试与运维](docs/operations.md)
- [效率与兼容性迭代交付记录](docs/efficiency-compatibility-2026-10-11.md)

## 开发验证

格式修复、只读检查、隔离测试和构建统一使用[代码约定中的验证命令](docs/coding-conventions.md#验证命令)。
AI 修改代码前先读 [AGENTS.md](AGENTS.md)，再通过 [AI 开发导航](docs/ai-development.md) 定位领域入口。

## 参考项目与设计资料

- [Legado with MD3](https://github.com/HapeLee/legado-with-MD3)（主要参考，GPL-3.0）：规则解析、来源登录、发现页布局、正文净化与 WebDAV 兼容行为的实现参考。
- [Legado / 阅读](https://github.com/gedoor/legado)（GPL-3.0）：书源、订阅源、替换规则、同步数据与 `legado://` 协议的兼容基准。
- [Material Design 3](https://m3.material.io/)：MD3 Expressive 主题的色彩角色、形状、排版、动效与无障碍设计参考；本项目的 Web 主题为独立实现，并未引入 Google 的 Android UI 组件。

Viewer 与上述项目不存在隶属或官方合作关系。引用或适配的代码继续遵循对应上游许可证，详见各项目仓库。

## 第三方依赖

以下仅列出项目清单中的直接依赖；传递依赖及实际解析版本以 `frontend/pnpm-lock.yaml`、`backend/requirements.lock.txt` 和 `backend/requirements-dev.lock.txt` 为准。

### 前端运行时

| 包 | 用途 | 许可证 |
| --- | --- | --- |
| [Vue](https://github.com/vuejs/core) | 前端框架 | MIT |
| [Vue Router](https://github.com/vuejs/router) | 客户端路由 | MIT |
| [Pinia](https://github.com/vuejs/pinia) | 状态管理 | MIT |
| [Axios](https://github.com/axios/axios) | HTTP 客户端 | MIT |
| [miuix-vue](https://github.com/YuKongA/miuix-vue) | Vue UI 组件 | Apache-2.0 |
| [Motion for Vue](https://github.com/motiondivision/motion-vue) | 动画与交互 | MIT |

### 前端开发与构建

| 包 | 用途 | 许可证 |
| --- | --- | --- |
| [Vite](https://github.com/vitejs/vite) | 开发服务器与构建工具 | MIT |
| [@vitejs/plugin-vue](https://github.com/vitejs/vite-plugin-vue) | Vite 的 Vue 单文件组件支持 | MIT |
| [TypeScript](https://github.com/microsoft/TypeScript) | 类型系统与编译工具 | Apache-2.0 |
| [vue-tsc](https://github.com/vuejs/language-tools) | Vue TypeScript 类型检查 | MIT |
| [@types/node](https://github.com/DefinitelyTyped/DefinitelyTyped/tree/master/types/node) | Node.js 类型声明 | MIT |

### 后端运行时

| 包 | 用途 | 许可证 |
| --- | --- | --- |
| [FastAPI](https://github.com/fastapi/fastapi) | Web API 框架 | MIT |
| [Uvicorn](https://github.com/Kludex/uvicorn) | ASGI 服务器 | BSD-3-Clause |
| [Pydantic](https://github.com/pydantic/pydantic) | 数据校验与模型 | MIT |
| [pydantic-settings](https://github.com/pydantic/pydantic-settings) | 环境配置 | MIT |
| [python-multipart](https://github.com/Kludex/python-multipart) | 表单与文件上传解析 | Apache-2.0 |
| [SQLAlchemy](https://github.com/sqlalchemy/sqlalchemy) | ORM 与异步数据库访问 | MIT |
| [aiosqlite](https://github.com/omnilib/aiosqlite) | SQLite 异步接口 | MIT |
| [PyJWT](https://github.com/jpadilla/pyjwt) | JWT 编解码 | MIT |
| [HTTPX](https://github.com/encode/httpx) | 异步 HTTP 客户端 | BSD-3-Clause |
| [Beautiful Soup](https://www.crummy.com/software/BeautifulSoup/bs4/) | HTML/XML 解析 | MIT |
| [Soup Sieve](https://github.com/facelessuser/soupsieve) | CSS 选择器 | MIT |
| [lxml](https://github.com/lxml/lxml) | XML/HTML 与 XPath 解析 | BSD-3-Clause |
| [cssselect](https://github.com/scrapy/cssselect) | CSS 选择器转 XPath | BSD-3-Clause |
| [jsonpath-ng](https://github.com/h2non/jsonpath-ng) | JSONPath 解析 | Apache-2.0 |
| [Pillow](https://github.com/python-pillow/Pillow) | 图片处理 | MIT-CMU |
| [pillow-heif](https://github.com/bigcat88/pillow_heif) | HEIF/HEIC 解码 | BSD-3-Clause |
| [quickjs](https://github.com/PetterS/quickjs) | Legado 规则的 JavaScript 运行时 | MIT |

浏览器控制依赖 [Playwright](https://github.com/microsoft/playwright-python)（Apache-2.0），主依赖中已包含；精简环境也可单独安装 `backend/requirements-webview.txt`。运行环境说明见[WebView 可选运行环境](docs/getting-started.md#webview-可选运行环境)。

## 许可证

本项目按根目录 [LICENSE](LICENSE) 中的 GPL-3.0-or-later 条款发布。第三方依赖与参考项目仍分别受其自身许可证约束。
