$ErrorActionPreference='Stop'
$pythonRuntime = Join-Path $env:USERPROFILE '.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe'
if (-not (Test-Path -LiteralPath $pythonRuntime)) { $pythonRuntime=(Get-Command python -CommandType Application).Source }
& $pythonRuntime -B -X utf8 (Join-Path $PSScriptRoot 'project-control/scripts/flow.py') @args
exit $LASTEXITCODE
