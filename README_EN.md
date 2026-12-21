![LexForge · Legal Plugin Market](docs/cover-en.png)

Windows beta · Exit the host and back up first. Open Setup.cmd with PowerShell 7 installed or use ./install.ps1 Codex -Check and -Upgrade separately. Settings are local per host. Screenshots may show the previous version. Desktop host verification pending.

**v0.5.0-beta.1**　·　[Install](#install)　·　[26 tools](docs/catalog.md)　·　[Gallery](#gallery)　·　[简体中文](README.md)

> **Read-only MCP tested** · WorkBuddy 5.13.1 (bundled CLI 2.185.0) and DeepSeek Harness 0.3.0-rc.4 (headless)
>
> Both runtimes returned 54 template entries, one complete sample template and 26 catalog entries on Windows using a local model stub. Desktop UI and live models were not tested. [Separate example and setup](https://github.com/gxz2462519051/LexForge-sidebar/tree/main/examples/readonly-mcp) · Not included in the v0.4.0 GUI release.

Open the market in a wide workspace in Codex or Antigravity to compare tools side by side, check access requirements and manage installed plugins.

## Find the right tool for a contract

Choose **合同与风控** and **本地精选**. A review skill helps compare obligations, a template library supplies sample clauses, and a company lookup service checks counterparties. Check the source, permissions and costs before installing.

![Filter the local catalog by legal task](docs/feature.png)

![Tool details](docs/detail.png)

The [catalog](docs/catalog.md) contains 14 skills and 12 MCP entries. Typing filters the built-in catalog. Confirming a combined online search sends the same query to Tencent SkillHub, SkillsMP and Skills.sh. Six website shortcuts open independently. Some databases require a separate subscription.

## Install

Extract this beta and open PowerShell 7 in the project directory. Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and run `uv python install 3.12`. Choose one target below, then restart the host. Codex requires MCP Apps and a CLI with plugin support.

| Host | Command |
|---|---|
| Codex | `./install.ps1 Codex` |
| Antigravity | `./install.ps1 Antigravity` |

Back up before upgrading. Use -Upgrade for managed installations. User data is retained locally. Never share backups.

## Gallery

Screenshots use simulated hosts and public or fictional examples.

<details>
<summary>Codex · Contract review and risk</summary>

![Codex · Contract review and risk](docs/codex.png)

</details>

<details>
<summary>Antigravity · Legislation and case law</summary>

![Antigravity · Legislation and case law](docs/antigravity.png)

</details>

<details>
<summary>Website links and MCP entries</summary>

| Resources | MCP entries |
|:--:|:--:|
| ![Resources](docs/resources.png) | ![MCP entries](docs/sources.png) |

</details>

<details>
<summary>Search by keyword</summary>

![Search](docs/filter.png)

</details>

<details>
<summary>Confirm searches and check sensitive queries</summary>

| Destinations | Privacy check |
|:--:|:--:|
| ![Destinations](docs/confirm.png) | ![Privacy check](docs/privacy.png) |

</details>

<details>
<summary>Desktop view</summary>

![LexForge](docs/preview.png)

</details>

## Privacy and limitations

Third-party tools may download code or send data externally. Dual installs may change both hosts. Use redacted examples. Pattern checks can miss sensitive information and do not cover attachments or later host actions. See [security](SECURITY.md) and [dependencies](README.md#第三方组件).

[MIT](LICENSE) · [Changes](CHANGELOG.md) · [Contributing](CONTRIBUTING.md)

---

Companion project　[LexForge · Legal Workbench](https://github.com/gxz2462519051/LexForge-sidebar)　Draft and review documents with Chinese legal templates.
