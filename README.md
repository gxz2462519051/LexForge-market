# LexForge · 中文法律插件市场

[English](README_EN.md) · Windows · Codex / Antigravity · MIT · v0.4.0 预览版

在同一面板查找法律网站、MCP 服务和 Agent Skills，安装前核对来源、权限与费用。

法律资源导航与第三方仓库入口默认收起，保密开关始终可见。先按任务和来源查找，展开「更多筛选」可限定类型、接入方式、授权和环境。收起后仍显示已启用的筛选数。

| Codex | Antigravity |
|:--:|:--:|
| ![Codex](docs/codex.png) | ![Antigravity](docs/antigravity.png) |

![Legal resources](docs/resources.png)

![LexForge 法律资源导航与本地目录](docs/preview.png)

*双端面板在模拟宿主中运行，使用公开目录或虚构示例。点击图片可查看大图。*

| **按需求筛选工具** | **浏览 MCP 精选目录** |
|:--|:--|
| ![按需求筛选工具](docs/filter.png) | ![浏览 MCP 精选目录](docs/sources.png) |

| **联网前查看接收方** | **敏感检索词拦截** |
|:--|:--|
| ![联网前查看接收方](docs/confirm.png) | ![敏感检索词拦截](docs/privacy.png) |

### 本版新增 · 按任务筛选

选择“合同与风控”等任务可筛选内置目录，再按来源、类型和授权要求缩小范围。在线结果暂未人工分类，切换到“全部任务”后可查看。展开首页的 GitHub 项目入口，可了解离线建库、官方检索和专业技能目录。

![功能示例](docs/feature.png)

[参考项目与实现范围](docs/references.md)

### 先确定要去哪里

| 需求 | 从哪里开始 | 注意事项 |
| --- | --- | --- |
| 找法规、案例和企业公示 | 首页 4 个官方入口 | 用浏览器打开，不携带搜索词 |
| 查专业数据库 | 北大法宝、法信 | 独立登录，授权与计费以服务商为准 |
| 安装工具 | 14 个技能和 12 项 MCP 精选 | 目录条目由第三方维护，安装前检查代码与授权 |
| 扩大范围 | 综合检索或分来源浏览 | 综合检索会把同一关键词发往腾讯 SkillHub、SkillsMP 和 Skills.sh |

**试一试**　输入“合同审查”先查本地目录，展开卡片核对来源和运行方式。点击联网搜索后，复核接收方和关键词。免密钥不代表免费，本机启动也可能连接外部服务。

Codex 支持技能管理和 MCP 配置预览。Antigravity 还支持 MCP 检测和本地插件配置。魔搭、GitHub、Cline 及 MCP Registry 等来源的可用性由服务商决定。双端安装可能同时修改两个宿主的配置，请先备份。

**数据边界**　保密模式默认开启，检查面板的在线搜索词。远程体检可能发送握手和凭据，安装时可能下载第三方代码。外部网页、其他插件和由模型直接发起的工具调用不受面板拦截。网站导航不代表已授权接入数据库。

**使用前请脱敏**　规则仅识别部分手机号、证件号、长账号、邮箱、密钥和案号格式，可能漏报或误报。无法检查附件、全部姓名或企业名称，也无法限制宿主模型后续联网。输出仅供辅助，使用者须复核并遵守保密义务。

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


从旧版升级前请先备份。沿用旧版的内部标识和数据目录以兼容已有配置。使用原安装包的卸载脚本停用旧版后，再运行本版安装脚本。
