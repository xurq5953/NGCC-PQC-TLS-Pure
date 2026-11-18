param(
    [Parameter(Position = 0)]
    [ValidateSet('start', 'restart', 'stop', 'status')]
    [string]$Action
)
$ErrorActionPreference = 'Stop'
if ([string]::IsNullOrEmpty($Action)) {
    Write-Output 'Usage: ./experiment.ps1 {start|restart|stop|status}'
    exit 2
}
$bindingPath = Join-Path $PSScriptRoot '.plan/repo_binding.local.json'
if (-not (Test-Path -LiteralPath $bindingPath -PathType Leaf)) {
    throw 'Missing pure WSL repository binding. See docs/wsl-native.md.'
}
$binding = Get-Content -LiteralPath $bindingPath -Raw | ConvertFrom-Json
if ($binding.instance -ne 'pure-wsl' -or $binding.runtime_kind -ne 'wsl' -or $binding.wsl_distro -ne 'Ubuntu-24.04') {
    throw 'The experiment requires the bound Ubuntu-24.04 WSL runtime.'
}
$expectedHost = [IO.Path]::GetFullPath($binding.host_repo_root).TrimEnd('\', '/')
if ($expectedHost -ne [IO.Path]::GetFullPath($PSScriptRoot).TrimEnd('\', '/')) {
    throw 'Repository binding belongs to a different host directory.'
}
if (-not $binding.runtime_repo_root.StartsWith('/') -or $binding.runtime_repo_root.Contains("`n")) {
    throw 'Invalid bound WSL repository directory.'
}
& wsl.exe -d $binding.wsl_distro --cd $binding.runtime_repo_root -- bash ./experiment.sh $Action
exit $LASTEXITCODE
