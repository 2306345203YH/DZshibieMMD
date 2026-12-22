param([string]$OutputDir = (Join-Path $PSScriptRoot "..\dist"))
$ErrorActionPreference = "Stop"
$src = Join-Path $PSScriptRoot "..\src"
foreach ($dir in @("Viewer", "ARDZ.MotionStudio\Studio")) {
    Push-Location (Join-Path $src $dir)
    try {
        if (-not (Test-Path node_modules)) {
            npm.cmd ci --no-audit --no-fund
            if ($LASTEXITCODE) { throw "前端依赖安装失败 $dir" }
        }
        if ($dir -eq "Viewer") { npm.cmd run build } else { node icons.mjs }
        if ($LASTEXITCODE) { throw "前端生成失败 $dir" }
    } finally { Pop-Location }
}
dotnet publish (Join-Path $src "ARDZ.MotionStudio\ARDZ.MotionStudio.csproj") -c Release -r win-x64 --self-contained true -p:PublishDocumentationFiles=false -o $OutputDir
if ($LASTEXITCODE) { throw "Motion Studio 发布失败" }
Get-Item (Join-Path $OutputDir "ARDZ Motion Studio.exe") | Select-Object FullName,Length,LastWriteTime
