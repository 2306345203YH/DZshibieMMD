param(
  [string]$ProjectRoot = (Split-Path $PSScriptRoot -Parent),
  [string]$Python311 = "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe",
  [string]$Blender,
  [string]$ARXJRoot = (Join-Path $PSScriptRoot "..\..\ARXJ")
)
$ErrorActionPreference = "Stop"

function Install-ArdzPackage([string]$Id) {
  if (!(Get-Command winget.exe -ErrorAction SilentlyContinue)) { throw "WinGet is required to install $Id." }
  & winget.exe install --id $Id --exact --source winget --silent --disable-interactivity --accept-source-agreements --accept-package-agreements
  if ($LASTEXITCODE -ne 0) { throw "Cannot install $Id (WinGet code $LASTEXITCODE)." }
  $env:Path += ";" + [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
}

function Get-ArdzWebView {
  $client = 'Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}'
  foreach ($key in @("HKLM:\SOFTWARE\WOW6432Node\$client", "HKLM:\SOFTWARE\$client", "HKCU:\SOFTWARE\$client")) {
    $version = (Get-ItemProperty -LiteralPath $key -Name pv -ErrorAction SilentlyContinue).pv
    if (!$version -or $version -eq '0.0.0.0') { continue }
    foreach ($folder in @($env:LOCALAPPDATA, [Environment]::GetFolderPath("ProgramFilesX86"), $env:ProgramFiles)) {
      if (Test-Path -LiteralPath "$folder\Microsoft\EdgeWebView\Application\$version\msedgewebview2.exe") { return $version }
    }
  }
}

$venv = Join-Path $ProjectRoot ".venv311"
$python = Join-Path $venv "Scripts\python.exe"
$requirements = Join-Path $ProjectRoot "src\PoseBackend\requirements-pose-py311.txt"
if (!(Test-Path -LiteralPath $python)) {
  if (!(Test-Path -LiteralPath $Python311) -and (Get-Command py.exe -ErrorAction SilentlyContinue)) {
    $found = & py.exe -3.11 -c "import sys; print(sys.executable)"
    if ($LASTEXITCODE -eq 0) { $Python311 = $found }
  }
  if (!(Test-Path -LiteralPath $Python311)) { Install-ArdzPackage "Python.Python.3.11" }
  & $Python311 -m venv $venv
  if ($LASTEXITCODE -ne 0) { throw "Cannot create $venv." }
}
& $python -c "import sys; assert sys.version_info[:2] == (3, 11); print(sys.version)"
if ($LASTEXITCODE -ne 0) { throw "Expected a Python 3.11 virtual environment at $venv." }
& $python -m pip install --disable-pip-version-check --no-input --quiet --index-url https://pypi.org/simple -r $requirements
if ($LASTEXITCODE -ne 0) { throw "Cannot install Python dependencies." }
& $python -m pip check
if ($LASTEXITCODE -ne 0) { throw "Python package dependency conflict." }

# Keep MMD Tools under the project cache. No Blender or private ARXJ checkout is needed.
$mmd = Join-Path $ProjectRoot 'cache\mmd_tools_blender51\mmd_tools'
if (!(Test-Path -LiteralPath "$mmd\core\pmx\__init__.py")) {
  New-Item -ItemType Directory -Path $mmd -Force | Out-Null
  $release = "mmd_tools-v4.5.13-bl4.2.zip"
  $asset = Join-Path $ARXJRoot "Tools\MMDTools\$release"
  if (!(Test-Path -LiteralPath $asset)) {
    $asset = Join-Path $ProjectRoot "cache\$release"
    if (!(Test-Path -LiteralPath $asset)) {
      Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/MMD-Blender/blender_mmd_tools/releases/download/v4.5.13/$release" -OutFile $asset
    }
  }
  if ((Get-FileHash -LiteralPath $asset -Algorithm SHA256).Hash -ne '261CEC171596C79FD204F39CC1227FFADA3CED73626F27B5F915FD9DDA619A69') {
    throw "Unexpected MMD Tools archive checksum for $asset"
  }
  Expand-Archive -LiteralPath $asset -DestinationPath $mmd -Force
}

# Preload the heavy model so MediaPipe can run offline in both desktop modes.
$probe = @"
import sys, cv2, mediapipe as mp, numpy, scipy, jax, sentencepiece, PIL
sys.path.insert(0, sys.argv[1])
from retarget_vmd import live_bones
from mmd_rig import mmd_module
for fmt in ('pmx', 'pmd', 'vmd', 'vpd'):
    mmd_module(fmt)
for complexity in (1, 2):
    with mp.solutions.pose.Pose(model_complexity=complexity):
        pass
print('MediaPipe', mp.__version__, 'OpenCV', cv2.__version__, 'Pillow', PIL.__version__, 'MMD readers ready')
"@
& $python -X utf8 -c $probe (Join-Path $ProjectRoot "src\MotionCore")
if ($LASTEXITCODE -ne 0) { throw "Python import, MediaPipe models or MMD readers unavailable." }

if (!(Get-Command ffmpeg.exe -ErrorAction SilentlyContinue) -or !(Get-Command ffprobe.exe -ErrorAction SilentlyContinue)) {
  Install-ArdzPackage "Gyan.FFmpeg"
}
$encoders = & ffmpeg.exe -hide_banner -encoders
if ($LASTEXITCODE -ne 0 -or !($encoders -match '\blibx264\b') -or !($encoders -match '\baac\b')) { throw "FFmpeg requires libx264 and AAC." }
$probeVersion = & ffprobe.exe -version
if ($LASTEXITCODE -ne 0) { throw "Cannot run ffprobe." }
Write-Output "FFmpeg libx264 + AAC ready. $($probeVersion[0])"

$webview = Get-ArdzWebView
if (!$webview) {
  Install-ArdzPackage "Microsoft.EdgeWebView2Runtime"
  $webview = Get-ArdzWebView
}
if (!$webview) { throw "WebView2 Runtime is unavailable." }
Write-Output "WebView2 Runtime $webview"

# The EXE is self-contained. The SDK and Node are needed only for source builds.
if (!(Get-Command dotnet.exe -ErrorAction SilentlyContinue) -or !(& dotnet.exe --list-sdks | Select-String '^([89]|[1-9][0-9]+)\.')) {
  Install-ArdzPackage "Microsoft.DotNet.SDK.8"
}
$sdk = & dotnet.exe --version
if ($LASTEXITCODE -ne 0 -or [int]($sdk.Split('.')[0]) -lt 8) { throw ".NET SDK 8 or later is required to build." }
if (!(Get-Command node.exe -ErrorAction SilentlyContinue) -or !(Get-Command npm.cmd -ErrorAction SilentlyContinue)) {
  Install-ArdzPackage "OpenJS.NodeJS.LTS"
}
$viewer = Join-Path $ProjectRoot 'src\Viewer'
& npm.cmd --prefix $viewer ls three esbuild --depth=0 | Out-Null
if ($LASTEXITCODE -ne 0) {
  & npm.cmd --prefix $viewer install --no-save --no-audit --no-fund
  if ($LASTEXITCODE -ne 0) { throw "Cannot install viewer dependencies." }
}
Write-Output ".NET SDK $sdk, Node $(& node.exe --version), Three.js and esbuild ready"

# Optional diagnostic rendering only. Never save Blender factory preferences over the user's settings.
if ($Blender -and (Test-Path -LiteralPath $Blender)) {
  $check = "import addon_utils; assert addon_utils.enable('mmd_tools', default_set=False) is not None"
  & $Blender --background --factory-startup --python-exit-code 7 --python-expr $check
  if ($LASTEXITCODE -ne 0) {
    $archive = Join-Path $ARXJRoot "Tools\MMDTools\mmd_tools-v4.5.13-blender5.1-install.zip"
    if (!(Test-Path -LiteralPath $archive)) { throw "Missing MMD Tools add-on: $archive" }
    $install = "import bpy, sys; bpy.ops.preferences.addon_install(filepath=sys.argv[-1], overwrite=False); $check"
    & $Blender --background --factory-startup --python-exit-code 7 --python-expr $install -- $archive
    if ($LASTEXITCODE -ne 0) { throw "Blender MMD Tools verification failed." }
  }
}
Write-Output "ARDZ environment ready: $python"
