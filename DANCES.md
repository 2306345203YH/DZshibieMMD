# 肩部与脚踝旋转回归

同一份识别关键点、同一星尘 PMX，使用默认平滑、位移 100%、朝向 0°、开启脚锁定，读取输出的 30 FPS VMD。表中为 2.0 → 2.1 左右两侧的最大相邻帧转角，单位为度。肩部计入上身与锁骨。局部踝关节相对小腿旋转，脚掌世界方向计入从骨盆到踝关节的整条骨链。

| 样本 | VMD 采样帧 | 肩部世界转角 | 局部踝关节转角 | 脚掌世界转角 |
|---|---:|---:|---:|---:|
| 01 白模舞蹈 | 511 | 37.33 → 38.25 | 65.46 → 27.89 | 75.10 → 28.00 |
| 02 单脚旋转 | 299 | 117.95 → 21.00 | 108.24 → 26.36 | 104.97 → 28.00 |
| 03 分腿跳与举臂 | 239 | 17.57 → 20.98 | 104.84 → 54.07 | 70.29 → 28.00 |
| 04 转身跳 | 247 | 96.94 → 25.93 | 129.02 → 36.32 | 146.00 → 28.00 |
| 05 高踢腿与旋转 | 359 | 75.53 → 37.06 | 51.77 → 44.18 | 58.26 → 28.00 |
| 06 街舞交叉步 | 180 | 14.39 → 20.40 | 103.58 → 20.68 | 109.79 → 27.79 |

- 单脚旋转的上身累计有向转角约 355°。所有输入中，肩膀和脚掌世界方向相邻帧超过 45° 的次数分别由 14、31 次降至 0。按左右两侧分别计数，阈值只用于筛查跳转。
- 预览分别使用 PMX、GLB 对 6 个动作做逐帧方向比对，并核对倒序跳转和实时姿态。预览相对各自 VMD 的骨链方向最大差异低于 0.001°，说明加载和骨骼映射与文件一致。该数据不代表人体真实角度精度。
- 脚掌有逐帧速度约束，28° 是高可信度时的步长上限。局部脚踝会补偿小腿运动，例如分腿跳的右踝在第 225 帧转动 54.07°。白模、分腿跳和街舞的肩部峰值略升，保留了锁骨前伸与抬臂。单目遮挡仍可能导致误判。
- 5 段公开素材共 44.25 秒，检出 888 / 889 帧。转身跳的第 59 帧未检出，约在 2.95 秒。旧版白模用本地素材，不随仓库发布。不同视频编码和环境可能产生些许差异。

## 公开测试素材

脚本从以下文件页对应的原片截取片段，移除音频、采样和转为 H.264，在本机另存骨架叠加结果。原视频保留各自的作者署名和许可。脚本仅下载所选片段对应的原文件，首次运行后可复用原片及识别记录。

| 片段 | 原始文件及署名 | 许可 | 原片截取与采样 |
|---|---|---|---|
| turn | [Pirouette en dedans](https://commons.wikimedia.org/wiki/File:Pirouette_en_dedans.webm)，MªAngelesjimenez。原作者还列出 Pstart7、tempakul 和 Denis Kroytor 为使用素材的作者 | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) | 2.5 至 12.5 秒，960 × 540，18 FPS |
| sissonne | [Sissonne](https://commons.wikimedia.org/wiki/File:Sissonne.ogv)，Fanny Schertzer | [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/) | 0 至 8 秒，960 × 540，20 FPS |
| jete | [Tour jeté](https://commons.wikimedia.org/wiki/File:Tour_jet%C3%A9.ogv)，Fanny Schertzer | [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/) | 0 至 8.25 秒，960 × 540，20 FPS |
| battement | [Grands battements et pirouettes](https://commons.wikimedia.org/wiki/File:Grands_battements_et_pirouettes.ogv)，Fanny Schertzer | [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/) | 5 至 17 秒，从左上 (160, 28) 裁 1320 × 940，缩至 924 × 658，20 FPS |
| street | [Cwalk Vietnam](https://commons.wikimedia.org/wiki/File:Cwalk_Vietnam.webm)，Danger Demol，[原作者发布页](https://www.youtube.com/watch?v=-lzvO9hqq1g) | [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/) | 6 至 12 秒，从左上 (406, 64) 裁 1080 × 1000，缩至 810 × 750，24 FPS |
