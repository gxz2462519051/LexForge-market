![LexForge · 中文法律插件市场](docs/cover.png)

中文法律插件市场采用宽屏分类导航。可收藏本地精选、查看工具详情并选择记住筛选条件。检索词及在线结果不随偏好保存。

Windows 测试版，请先退出宿主并备份。安装下方依赖后双击 Setup.cmd，默认只检查。命令行使用 ./install.ps1 Codex -Check 检查，换成 -Upgrade 升级受管副本。可替换为 Antigravity。失败时尝试恢复，旧环境和暂存目录保留在本机。界面偏好按宿主分别存于 ~/.zh-assist/settings，备份和日志请勿分享。部分配图沿用旧版，真实宿主待验收。

**v0.5.0-beta.1**　·　[安装指南](#安装)　·　[26 项技能与 MCP 服务](docs/catalog.md)　·　[界面预览](#界面预览)　·　[English](README_EN.md)

> **只读 MCP 实测通过**　WorkBuddy 5.13.1 内置引擎 · DeepSeek Harness 0.3.0-rc.4 headless
>
> 两端均已核对 54 条模板索引、1 份合同模板全文和 26 条工具目录。测试使用本机模拟模型，未验证桌面界面或真实模型。[查看独立接入示例与测试记录](https://github.com/gxz2462519051/LexForge-sidebar/tree/main/examples/readonly-mcp)，v0.4.0 图形版安装包不含此组件。

在 Codex 或 Antigravity 的宽屏工作区打开市场，按任务筛选工具，并排比较来源和授权要求，再管理已安装的插件。

## 想审合同，先找对工具

搜「合同」可能找到审查技能、范本库和主体核验服务。先想清楚缺的是哪一步，就能少装几个用不上的插件。

| 你想解决的问题 | 优先查看 | 使用前核对 |
|---|---|---|
| 违约责任是否对等 | 合同深度审查技能 | 审查立场与输出格式 |
| 缺一份可对照的条款 | 法天使合同库 | 范本许可、适用场景和费用 |
| 交易对手是否存在风险 | 主体核验服务 | 查询数据发给谁、是否需要授权 |

选择 **合同与风控** 和 **本地精选**，展开卡片查看来源。目录内置 14 个技能和 12 项 MCP 服务，浏览本地目录无需提交合同原文。

![按合同与风控筛选本地工具](docs/feature.png)

![查看插件详情](docs/detail.png)

## 什么时候需要联网

- **查本地目录**　键入关键词即可筛选。展开「更多筛选」可限定类型、接入方式、授权和运行环境。
- **查法律原文**　展开「法律资源导航」，从四个官方入口或两个专业数据库打开网站。导航不附带检索词，专业数据库可能需要另行登录付费。
- **扩大搜索范围**　点击「联网搜索」并确认后，同一关键词将发往腾讯 SkillHub、SkillsMP 和 Skills.sh。在线条目尚未按法律任务分类，请切回「全部任务」查看。

## 安装

解压本测试包后在项目根目录打开 PowerShell 7。先安装 [uv](https://docs.astral.sh/uv/getting-started/installation/)，运行 `uv python install 3.12`。按使用的宿主选择一行执行。

| 宿主 | 安装命令 | 需要的功能 |
|---|---|---|
| Codex | `./install.ps1 Codex` | 支持 MCP Apps 和 `codex plugin` 的 CLI |
| Antigravity | `./install.ps1 Antigravity` | 支持本地插件 |

安装后重启宿主，在插件列表检查是否启用。

## 界面预览

以下截图使用模拟宿主和公开或虚构示例。展开查看对应操作。

<details>
<summary>Codex · 并排比较合同与风控工具</summary>

![Codex · 并排比较合同与风控工具](docs/codex.png)

</details>

<details>
<summary>Antigravity · 浏览法规与案例工具</summary>

![Antigravity · 浏览法规与案例工具](docs/antigravity.png)

</details>

<details>
<summary>网站入口与精选目录</summary>

| 法律资源 | MCP 目录 |
|:--:|:--:|
| ![法律资源](docs/resources.png) | ![MCP 目录](docs/sources.png) |

</details>

<details>
<summary>按关键词查找</summary>

![Search](docs/filter.png)

</details>

<details>
<summary>联网确认与敏感信息拦截</summary>

| 接收方确认 | 保密提示 |
|:--:|:--:|
| ![接收方确认](docs/confirm.png) | ![保密提示](docs/privacy.png) |

</details>

<details>
<summary>查看宽屏界面</summary>

![LexForge](docs/preview.png)

</details>

## 隐私与使用边界

Codex 支持技能管理和 MCP 配置预览。Antigravity 还支持 MCP 检测和本地插件配置。魔搭、GitHub、Cline 及 MCP Registry 等来源的可用性由服务商决定。双端安装可能同时修改两个宿主的配置，请先备份。

**数据边界**　保密模式默认开启，检查面板的在线搜索词。远程体检可能发送握手和凭据，安装时可能下载第三方代码。外部网页、其他插件和由模型直接发起的工具调用不受面板拦截。网站导航不代表已授权接入数据库。

**使用前请脱敏**　规则仅识别部分手机号、证件号、长账号、邮箱、密钥和案号格式，可能漏报或误报。无法检查附件、全部姓名或企业名称，也无法限制宿主模型后续联网。输出仅供辅助，使用者须复核并遵守保密义务。

## 卸载与更新

退出宿主，运行 `./uninstall.ps1 Codex` 或将参数替换为对应的安装目标。安装脚本创建的目录将转入 `~/.zh-assist/backups`，环境和用户数据保留在本机。更新时使用 -Upgrade。备份可能含私密信息，切勿分享。

## 开发

`antigravity/` 包含公共 Python 服务和 Antigravity 界面，`codex/` 包含 Codex 面板和适配代码。安装器为每端创建独立环境。运行 `uv run --no-project --python 3.12 tests/check.py` 检查源码、清单和模拟安装流程。

## 第三方组件

Antigravity 安装时从 npm 下载并校验 [MCP Apps SDK 2.2.0](https://www.npmjs.com/package/@modelcontextprotocol/ext-apps/v/2.2.0)（MIT）。Python 依赖由 uv.lock 固定。外部项目保留各自的许可。


[安全报告](SECURITY.md) · [贡献指南](CONTRIBUTING.md) · [版本记录](CHANGELOG.md) · [参考项目](docs/references.md) · [MIT](LICENSE)

---

配套项目　[LexForge · 法律工作台](https://github.com/gxz2462519051/LexForge-sidebar)　使用中文法律模板起草和审查文书。
