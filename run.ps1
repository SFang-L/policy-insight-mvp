param(
    [ValidateRange(1, 65535)]
    [int]$Port = 8765
)

$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$BundledPython = Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe'

$Python = Get-Command python -ErrorAction SilentlyContinue
if ($Python) {
    $PythonPath = $Python.Source
} elseif (Test-Path -LiteralPath $BundledPython) {
    $PythonPath = $BundledPython
} else {
    throw '未找到 Python 3.10+。请安装 Python，或从 Codex 工作区运行本项目。'
}

Set-Location -LiteralPath $ProjectRoot
Write-Host "策读工作台启动中：http://127.0.0.1:$Port"
& $PythonPath 'server.py' '--port' $Port
