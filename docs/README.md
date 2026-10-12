# Viewer 文档目录

本文档集仅描述当前仓库代码实现。入口按使用角色组织：

## 使用与部署

1. [安装与启动](getting-started.md) — Windows 与 macOS/Linux 启动入口、锁定依赖、首次登录。
2. [配置参考](configuration.md) — `VIEWER_` 环境变量、数据库、并发、定时任务和安全配置。
3. [构建、测试与运维](operations.md) — 构建发布、健康检查、备份、升级和故障排查。

## 架构与开发

AI 修改代码时先读 [AGENTS.md](../AGENTS.md) 和 [AI 开发导航](ai-development.md)，按任务定位现行代码和验证入口。

1. [系统架构](architecture.md) — 前后端边界、请求流、组件生命周期和数据层。
2. [插件开发](plugins.md) — 插件声明、依赖、API、规则引擎、ZIP 安装和插件 UI。
3. [代码约定](coding-conventions.md) — 模块边界、前后端规范和验证要求。
4. [API、认证与权限](api-and-permissions.md) — 接口分组、Bearer Token、权限模型和调试方式。

## 内容与协议

1. [书源、订阅源与规则引擎](sources-and-engines.md) — 三类来源、Legado 引擎接口和导入行为。
2. [协议桥与 Legado 协议](protocols.md) — 两个独立插件、系统协议注册、链接格式和扩展方式。
3. [Legado 引擎兼容性](legado-engine-compatibility.md) — MD3 行为对齐、浏览器/Java 对象契约与剩余边界。
4. [漫画与小说阅读器](阅读器使用与验证.md) — 阅读主题、排版、快捷键与进度同步。

[效率与兼容性迭代交付记录](efficiency-compatibility-2026-10-11.md)列出本轮实现、受控基准、离线回放和平台验收边界。

历史检测的机器记录与截图保留在本目录的 JSON 和 `assets/` 中，日期仅代表对应检测时的状态。

## 建议阅读路径

- 第一次部署：安装与启动 → 配置参考 → 运维。
- 开发业务功能：系统架构 → API 与权限。
- 开发插件：系统架构 → 插件开发。
- 排查书源或协议：来源与引擎 → 协议文档 → API 文档。
