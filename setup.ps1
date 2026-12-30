$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$python = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
$venv = "$root\.venv\Scripts\python.exe"

if (-not (Test-Path $python)) {
    winget install --id Python.Python.3.12 -e --scope user --silent --accept-package-agreements --accept-source-agreements
}
if (-not (Test-Path $python)) { throw "Khong cai duoc Python 3.12" }

& $python -m venv "$root\.venv"
if ($LASTEXITCODE) { throw "Khong tao duoc .venv" }
& $venv -m pip install -r "$root\requirements.txt"
if ($LASTEXITCODE) { throw "Khong cai duoc thu vien" }

$dirs = @(Get-ChildItem "$env:LOCALAPPDATA\Claude-Data\claude_*" -Directory -ErrorAction SilentlyContinue | ForEach-Object FullName)
if (-not $dirs -and (Test-Path "$env:APPDATA\Claude")) { $dirs = @("$env:APPDATA\Claude") }
if (-not $dirs) { throw "Hay cai va mo Claude Desktop mot lan, roi chay lai" }

$servers = [ordered]@{
    thientran_is_reading_dwg = "Server_0_plan.py"
    thientran_is_creating_pencil = "Server_1_pencil.py"
    thientran_is_selecting_lanh_to = "Server_2b_select.py"
    thientran_is_detailing_lanh_to = "Server_3_detailing.py"
}
foreach ($dir in $dirs) {
    $file = "$dir\claude_desktop_config.json"
    $config = [pscustomobject]@{}
    if (Test-Path $file) {
        Copy-Item $file "$file.bak" -Force
        $config = Get-Content $file -Raw -Encoding UTF8 | ConvertFrom-Json
    }
    if (-not $config.mcpServers) { $config | Add-Member mcpServers ([pscustomobject]@{}) -Force }
    foreach ($name in $servers.Keys) {
        $entry = [pscustomobject]@{ command = $venv; args = @("$root\$($servers[$name])") }
        $config.mcpServers | Add-Member $name $entry -Force
    }
    [IO.File]::WriteAllText($file, ($config | ConvertTo-Json -Depth 100))
}
Write-Host "Xong. Mo lai Claude Desktop."
