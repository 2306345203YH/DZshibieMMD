# ARDZ Motion Studio 2.1

Windows 桌面动作捕获工具。导入单人图片、视频或摄像头画面，用目标模型预览姿态，导出 MMD 动作与 ARXJ 动作包。

- 目标模型支持 PMX、PMD、带人形骨架的 GLB 与 VRM。实际回归使用 PMX 和 GLB，PMD 和 VRM 仅验证过小型预览网格。
- 视频按原始时间戳生成 30 FPS VMD。单图生成 VPD 和单帧 VMD。预览直接使用导出的骨骼关键帧。
- 同步对照、骨架叠加、旋转视角、逐帧、循环与变速播放。换模型和调整平滑、位移、朝向或脚锁定时可复用已有关键点。
- 2.1 改进了肩部前伸、后摆与抬臂，使用脚跟、脚尖与踝部估计脚掌方向。转身短暂丢失左右关节时，利用前后有效帧恢复方向。补充 PMX 脚尖 IK 与 GLB 肩部辅助骨补偿。

## 在 Windows x64 构建

在项目根目录用 PowerShell 7 运行以下命令。首次安装需要网络和 WinGet。安装脚本会检查本机依赖，按需安装 Python 3.11、FFmpeg、WebView2、.NET SDK 和 Node.js，创建项目虚拟环境并下载姿态模型及 [MMD Tools 4.5.13](https://github.com/MMD-Blender/blender_mmd_tools/releases/tag/v4.5.13)。已有 Python 3.11 时也可用 `-Python311` 指定完整路径。

```powershell
.\tools\install_environment.ps1
.\tools\build_desktop_app.ps1
& '.\dist\ARDZ Motion Studio.exe'
```

构建产物在 `dist`。请将 EXE 保留在原目录，识别需要同项目的 `.venv311`、`src` 和 `cache`。桌面版可在没有 ARXJ、Unity 或 Blender 的机器上运行。

## 操作

1. 在右侧选择模型和动作源。PMX 与 PMD 需保留原贴图目录。建议单人、固定机位、全身完整入镜。
2. 点击「识别动作」，用「同步对照」或「骨架」核对手脚方向。空格播放或暂停，左右方向键逐帧，鼠标拖动模型旋转，滚轮缩放。单图只有一帧。
3. 「导出动作」可另存 VMD、图片对应的 VPD，或 ARCameraAction v2 格式的 `.arcaction.zip`。MMD 中先选中对应模型再加载动作。动作包包含姿态数据、报告和本机路径，模型和音频需另行提供。
4. 新任务写入 `data/outputs/ui-*`。用「打开任务」选 `studio.json` 恢复预览，选 `motion.json` 重新映射。旧版任务需要重新映射才能使用新版旋转算法。重新映射引用原识别目录，请保留原片、模型和识别记录。

摄像头只在点击录制后启用。结束录制后生成可回放的动作。若另有 ARXJ 工程，可用 `tools/prepare_unity.ps1 -ARXJ <ARCameraApp目录>` 准备独立的 Unity 工程，在场景中添加 `LiveMotionDriver` 并设置模型 GLB 和 VMD 路径。勾选实时同步时将 Live Path 指向本项目的 `data/cache/live-pose.json`。该组件依赖 ARXJ 的脚本与包，已验证编译与模拟输入，尚未验证 Unity 场景和实体摄像头。

## 复测肩膀和脚踝

仓库不含用户视频、角色模型和第三方视频。下面的命令从 Wikimedia Commons 下载 [5 段测试素材](DANCES.md)，截取片段并在本机生成动作。请使用有权使用的目标模型。可追加 `--clip turn` 只生成单脚转身。完成后重新打开 EXE，点击「舞蹈示例」。

```powershell
$py = '.\.venv311\Scripts\python.exe'
& $py -X utf8 -m unittest src.MotionCore.test_joints -v
$model = 'D:\Models\your-model.pmx'
& $py -X utf8 tools\prepare_dances.py --model $model
$vmd = (Get-ChildItem 'data\outputs\samples\02 *\motion.vmd').FullName
& $py -X utf8 tools\check_rotations.py $vmd
node src\Viewer\joint-test.mjs $model $vmd
```

方向检查脚本针对本工具输出的连续身体动作。最后一项需带标准 MMD 身体骨链的 PMX 或 MMD GLB。完整版的 `src.MotionCore.test_motion` 和 `npm --prefix src/Viewer test` 另依赖本地历史回归资产。

## 范围

单目估计可能无法区分前后、严重遮挡与快速连续转身。快速运动的转角限制有时会让脚掌跟随略慢。仅捕获身体和手腕，暂不捕获面部表情与手指，长发和裙摆为简化处理。单图、视频和摄像头识别在本机进行。

项目代码许可见 [LICENSE](LICENSE)。第三方依赖各自保留原许可，包括 [MediaPipe](https://github.com/google-ai-edge/mediapipe)、[Three.js](https://github.com/mrdoob/three.js)、[MMD Tools](https://github.com/MMD-Blender/blender_mmd_tools)、[Lucide](https://github.com/lucide-icons/lucide) 和 [WebView2](https://github.com/MicrosoftEdge/WebView2Samples)。
