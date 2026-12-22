using System;
using System.Collections.Generic;
using System.IO;
using ARCameraApp;
using GLTFast;
using UnityEngine;

namespace ARDZ
{
    [DisallowMultipleComponent]
    [RequireComponent(typeof(VmdMotionPlayer), typeof(MmdRigController))]
    public sealed class LiveMotionDriver : MonoBehaviour
    {
        [Tooltip("本地 GLB 文件。已将模型放在此物体下时留空。")]
        public string modelPath;
        [Tooltip("启动后播放的本地 VMD 文件，可留空。")]
        public string vmdPath;
        [Tooltip("可选。填入与摄像头 --live-file 相同的路径，只跟随新写入的姿态。")]
        public string livePath;

        [Serializable] private sealed class Manifest { public int runtimeYawCorrection; public string frontAxis; }
        [Serializable] private sealed class Packet { public Bone[] bones; }
        [Serializable] private sealed class Bone { public string name; public float[] value; }

        public bool Ready { get; private set; }
        private VmdMotionPlayer player;
        private GltfImport model;
        private VmdMotionData live;
        private DateTime lastWrite;
        private readonly HashSet<string> names = new(StringComparer.Ordinal);

        private async void Start()
        {
            player = GetComponent<VmdMotionPlayer>();
            var rig = GetComponent<MmdRigController>();
            if (!string.IsNullOrWhiteSpace(livePath))
                lastWrite = File.GetLastWriteTimeUtc(livePath);

            bool native = false, baked = false, hasRig = false;
            if (!string.IsNullOrWhiteSpace(modelPath))
            {
                string path = Path.GetFullPath(modelPath);
                model = new GltfImport();
                if (!await model.Load(new Uri(path).AbsoluteUri) || !this ||
                    !await model.InstantiateMainSceneAsync(transform))
                {
                    if (this) Debug.LogError($"无法读取 GLB 模型 {path}", this);
                    return;
                }
                if (!this) return;

                string manifest = Path.Combine(Path.GetDirectoryName(path), "manifest.json");
                if (File.Exists(manifest))
                {
                    string json = File.ReadAllText(manifest);
                    native = json.IndexOf("ARCameraConverter.Native", StringComparison.OrdinalIgnoreCase) >= 0;
                    var basis = JsonUtility.FromJson<Manifest>(json);
                    baked = !native && (basis.runtimeYawCorrection == 180 || basis.frontAxis == "-Z");
                }
                hasRig = rig.LoadFromFile(Path.ChangeExtension(path, ".physics.json"));
            }
            player.SetNativeMotionBasis(native);
            player.SetBakedForwardBasis(baked);
            player.CaptureRestPose();
            if (!hasRig && !native && !rig.HasIk) rig.ConfigureLegacyMmdToolsLegRig();
            Ready = true;
            if (isActiveAndEnabled && !string.IsNullOrWhiteSpace(vmdPath)) PlayVmd(vmdPath);
        }

        public void PlayVmd(string path)
        {
            if (!Ready) throw new InvalidOperationException("模型尚未就绪。");
            var motion = VmdMotionReader.Read(File.ReadAllBytes(path));
            live = null;
            if (!player.Play(motion, Path.GetFileName(path)))
                throw new InvalidDataException("VMD 未匹配模型骨骼。");
        }

        public void ApplyPoseJson(string json)
        {
            if (!Ready) throw new InvalidOperationException("模型尚未就绪。");
            var bones = JsonUtility.FromJson<Packet>(json)?.bones;
            if (bones == null || bones.Length == 0) throw new InvalidDataException("缺少实时骨骼。");
            names.Clear();
            bool bind = live == null || bones.Length != live.BoneTracks.Count;
            foreach (var bone in bones)
            {
                if (string.IsNullOrWhiteSpace(bone?.name) || !names.Add(bone.name) ||
                    bone.value == null || bone.value.Length != 7 ||
                    Array.Exists(bone.value, v => float.IsNaN(v) || float.IsInfinity(v)))
                    throw new InvalidDataException("实时骨骼名称或位置、旋转数据无效。");
                bind = bind || !live.BoneTracks.ContainsKey(bone.name);
            }

            // Player bindings keep the lists by reference. Update before LateUpdate
            // so each new sample uses the same bind pose, IK and coordinate conversion.
            var motion = bind ? new VmdMotionData { FrameCount = bones.Length } : live;
            foreach (var bone in bones)
            {
                var v = bone.value;
                var key = new VmdBoneKeyframe {
                    Position = new Vector3(v[0], v[1], v[2]),
                    Rotation = new Quaternion(v[3], v[4], v[5], v[6])
                };
                if (bind) motion.BoneTracks.Add(bone.name, new List<VmdBoneKeyframe> { key });
                else motion.BoneTracks[bone.name][0] = key;
            }
            if (bind && !player.Play(motion, "ARDZ Live"))
                throw new InvalidDataException("实时姿态未匹配模型骨骼。");
            live = motion;
        }

        private void Update()
        {
            if (!Ready || string.IsNullOrWhiteSpace(livePath)) return;
            var stamp = File.GetLastWriteTimeUtc(livePath);
            if (stamp == lastWrite || !File.Exists(livePath)) return;
            lastWrite = stamp;
            using var file = File.Open(livePath, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete);
            using var reader = new StreamReader(file);
            ApplyPoseJson(reader.ReadToEnd());
        }

        private void OnDisable()
        {
            if (player != null) player.Pause();
            live = null;
        }

        private void OnDestroy() => model?.Dispose();
    }
}
