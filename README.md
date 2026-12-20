# 中文助手 · 中文插件市场

[English](README_EN.md) · Windows · MIT · 双平台预览版

在中文界面查找 MCP 服务与 Agent Skills。先查看来源、权限和风险提示，再决定是否安装。

| 场景 | 操作 |
| --- | --- |
| 想找文档工具 | 先在本地精选中查找 PDF，再选择在线源搜索 |
| 评估第三方技能 | 阅读 SKILL.md 和风险提示，核对来源与下载内容 |
| 两端都要用 | 在双平台管理中预览变更，确认目标目录后再安装 |

Codex 端提供目录浏览、技能管理和 MCP 配置预览。Antigravity 端还提供 MCP 连通性检测和本地插件配置。在线来源包括 SkillHub、SkillsMP、Skills.sh、GitHub、Cline、魔搭和 MCP Registry。服务可用性、鉴权和额度由各站决定。

**隐私与权限**　在线搜索会把关键词发送给所选服务。远程体检会连接目标服务器。安装、更新和移除功能可以写入宿主配置及技能目录，双平台操作可能同时修改两端。请先备份，避免并发编辑。风险打分不能保证第三方代码安全。

## 安装

下载并解压仓库，在项目根目录使用 PowerShell 7。先安装 [uv](https://docs.astral.sh/uv/getting-started/installation/)，Codex 端还需要支持 `codex plugin` 的 CLI。选择下方需要的目标，可以独立安装。

```powershell
uv python install 3.12
# Codex
./install.ps1 Codex
# Antigravity
./install.ps1 Antigravity
```

重启宿主，在插件列表检查是否启用。Codex 需支持 MCP Apps，Antigravity 需支持本地插件。界面入口可能随宿主版本变化。若目录已存在，脚本将停止。不要强行覆盖旧版本。

## 卸载与更新

退出宿主，运行 `./uninstall.ps1 Codex` 或将参数替换为对应的安装目标。安装脚本创建的目录将转入 `~/.zh-assist/backups`，环境和用户数据保留在本机。更新时卸载旧版再安装新版。备份可能含私密信息，切勿分享。

## 开发

`antigravity/` 包含公共 Python 服务和 Antigravity 界面，`codex/` 包含 Codex 面板和适配代码。安装器为每端创建独立环境。运行 `uv run --no-project --python 3.12 tests/check.py` 检查源码、清单和模拟安装流程。

## 第三方组件

Antigravity 安装时从 npm 下载并校验 [MCP Apps SDK 2.2.0](https://www.npmjs.com/package/@modelcontextprotocol/ext-apps/v/2.2.0)（MIT）。Python 依赖由 uv.lock 固定。外部项目保留各自的许可。


[安全报告](SECURITY.md) · [贡献指南](CONTRIBUTING.md) · [版本记录](CHANGELOG.md)
