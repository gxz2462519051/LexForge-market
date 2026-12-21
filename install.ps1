param([Parameter(Mandatory)][ValidateSet('Codex','Antigravity')][string]$Target,
      [switch]$Check,[switch]$Upgrade,[switch]$Remove)
$ErrorActionPreference='Stop'
if (!(Get-Command uv -ErrorAction SilentlyContinue)) {throw '请先安装 uv'}
$paths = @(uv python find 3.12)
if ($LASTEXITCODE -or $paths.Count -ne 1 -or !(Test-Path -LiteralPath $paths[0] -PathType Leaf)) {
    throw '请先运行 uv python install 3.12'
}
$options=@()
if ($Check) {$options+='--check'}
if ($Upgrade) {$options+='--upgrade'}
if ($Remove) {$options+='--remove'}
& $paths[0] -I -B -X utf8 "$PSScriptRoot/install.py" $Target @options
exit $LASTEXITCODE
