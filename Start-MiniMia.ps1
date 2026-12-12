param([switch]$NoBrowser, [int]$Port = 8000)
$ErrorActionPreference = 'Stop'
$python = Join-Path $PSScriptRoot 'runtime/python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    $python = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
}
if (-not (Test-Path -LiteralPath $python)) {
    throw 'Extract the complete portable ZIP or follow README.md to set up Python.'
}
$arguments = @('-B', '-X', 'utf8', (Join-Path $PSScriptRoot 'server.py'), '--desktop', '--port', $Port)
if ($NoBrowser) { $arguments += '--no-browser' }
& $python @arguments
if ($LASTEXITCODE) { throw "Mini_Mia exited with code $LASTEXITCODE" }
