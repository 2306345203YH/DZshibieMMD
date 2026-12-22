param([string]$ARXJ = "D:\ARXJ\ARCameraApp")
$ErrorActionPreference = 'Stop'
$root = Join-Path $PSScriptRoot '..\unity\PoseMmdViewer'
foreach ($folder in @('Assets\ARCameraApp','Assets\Editor','Packages','ProjectSettings')) {
    New-Item -ItemType Directory -Path (Join-Path $root $folder) -Force | Out-Null
}
Copy-Item -LiteralPath "$ARXJ\ProjectSettings\ProjectVersion.txt" -Destination "$root\ProjectSettings"
foreach ($file in @("manifest.json", "packages-lock.json", "com.vrmc.gltf", "com.vrmc.univrm")) {
    Copy-Item -LiteralPath "$ARXJ\Packages\$file" -Destination "$root\Packages" -Recurse -Force
}
foreach ($name in @("VmdMotionPlayer", "MmdRigController", "VmdActionLibrary", "MmdPhysicsController", "UniVrmSpringBoneController")) {
    Copy-Item -LiteralPath "$ARXJ\Assets\Scripts\Character\$name.cs" -Destination "$root\Assets\ARCameraApp" -Force
}
Copy-Item -LiteralPath "$ARXJ\Assets\Scripts\Import\LocalActionImportService.cs" -Destination "$root\Assets\ARCameraApp" -Force
