# MaomaoLaw · Chinese Legal Plugin Market

Browse six website shortcuts separately from installable MCP and Skill entries. Combined search sends the same query to SkillHub, SkillsMP and Skills.sh after confirmation. Service fees, authentication and third-party code require independent review.

The interface checks common sensitive text patterns by default. It cannot inspect attachments, enforce host policies or replace professional review. Use redacted examples only.

![Demo with simulated host](docs/preview.png)

Search MCP servers and Agent Skills in Chinese. Review third-party code before installing. Online queries go to the selected provider. Dual installs can modify both hosts.

Windows preview. Install uv and PowerShell 7. For Codex, install a CLI with plugin support. Run `uv python install 3.12`, then `./install.ps1 Codex` or `./install.ps1 Antigravity` from the repository root. Restart the host. 

Run `./uninstall.ps1` with the same target to disable and archive the installation. Local user data is retained. Never share configuration files or backups. See [README](README.md) for dependency credits. MIT applies to original code.
