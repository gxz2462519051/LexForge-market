param([Parameter(Mandatory)][ValidateSet("Codex","Antigravity","Titles")][string]$Target)
$ErrorActionPreference = "Stop"
$python = uv python find 3.12
if ($LASTEXITCODE) { throw "Run uv python install 3.12 first" }
& $python -I -B -X utf8 "$PSScriptRoot/install.py" $Target --remove
exit $LASTEXITCODE
