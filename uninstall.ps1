param([Parameter(Mandatory)][ValidateSet("Codex","Antigravity")][string]$Target)
& "$PSScriptRoot/install.ps1" $Target -Remove
exit $LASTEXITCODE
