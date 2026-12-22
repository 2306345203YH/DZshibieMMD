"""Convert ARDZMotion captures to native MMD motion, pose and ARXJ packages."""
from __future__ import annotations

import argparse
import json
import struct
import zipfile
from datetime import datetime
from pathlib import Path

import numpy as np
from scipy.ndimage import binary_closing, gaussian_filter1d, median_filter
from scipy.spatial.transform import Rotation

if __package__:
    from .body_motion import BodyMotion, LANDMARKS, coordinates, live_bones, swing, unit
    from .mmd_rig import Rig, mmd_module
else:
    from body_motion import BodyMotion, LANDMARKS, coordinates, live_bones, swing, unit
    from mmd_rig import Rig, mmd_module


FPS = 30.0
# ARDZ v1 omitted left_ear and appended two toe names. MediaPipe still
# returned the normal 33 points, so the old labels have to be read by index.
OLD_KEYS = [key for key in LANDMARKS if key != "left_ear"] + ["left_pinky_toe", "right_pinky_toe"]


def canonical(frame, keys):
    if not frame["detected"]:
        return frame
    if keys == OLD_KEYS:
        frame = frame.copy()
        for field in ("worldLandmarks", "landmarks"):
            frame[field] = {name: frame[field][keys[i]] for i, name in enumerate(LANDMARKS)}
    return frame


def repair_turns(samples):
    """Interpolate short left/right collapses in a rotating body frame."""
    xyz = samples[:, :, :3]
    spans = xyz[:, [11, 23]] - xyz[:, [12, 24]]
    width = np.linalg.norm(spans, axis=2)
    typical = np.median(width, axis=0)
    if np.any(typical < 1e-6):
        raise ValueError("无法分辨左右肩或髋，请检查人物是否完整入镜")
    relative = width / typical
    heading = np.arctan2(-spans[:, :, 2], spans[:, :, 0])
    mean = np.angle(np.exp(1j * heading).sum(axis=1))
    # A tracking swap can give both shoulders a visibility of 1.0 even
    # while they occupy exactly the same point in the inferred skeleton.
    bad = ((relative[:, 0] < 0.4) | (relative[:, 1] < 0.52) |
           ((relative.mean(axis=1) < 0.58) & (relative[:, 0] < 0.54)) |
           (np.cos(heading[:, 0] - heading[:, 1]) < 0))
    bad |= np.abs(np.diff(np.unwrap(mean), prepend=mean[0])) > np.pi / 4
    bad |= binary_closing(bad, np.ones(4, dtype=bool))
    repaired = 0
    for start, end in np.flatnonzero(np.diff(np.r_[False, bad, False])).reshape(-1, 2):
        if not start or end == len(samples) or end - start > 0.7 * FPS:
            continue
        first = start - 1
        change = np.angle(np.exp(1j * (mean[end] - mean[first])))
        if abs(change) > np.radians(150):
            # Near a half turn, use incoming angular velocity to disambiguate
            # the sign. Interpolating raw XYZ here would collapse the limbs.
            prev = max(first - 5, 0)
            incoming = np.angle(np.exp(1j * (mean[first] - mean[prev])))
            if abs(incoming) > np.radians(15) and incoming * change < 0:
                change -= np.copysign(2 * np.pi, change)
        target = Rotation.from_rotvec([0, -change, 0]).apply(xyz[end])
        for i in range(start, end):
            t = (i - first) / (end - first)
            xyz[i] = Rotation.from_rotvec([0, change * t, 0]).apply(xyz[first] * (1 - t) + target * t)
        repaired += end - start
    return int(repaired)


def repair_segments(samples):
    """Recover foreshortened limbs between intact samples, relative to the torso."""
    xyz = samples[:, :, :3]
    count = 0
    for origin, end in ((11, 23), (23, 33)):
        span = xyz[:, origin] - xyz[:, origin + 1]
        basis = Rotation.from_euler("y", np.arctan2(-span[:, 2], span[:, 0])[:, None])
        for side in (0, 1):
            a = origin + side
            lengths = np.linalg.norm(xyz[:, [a, a + 2]] - xyz[:, [a + 2, a + 4]], axis=2)
            bad = (lengths < 0.48 * np.median(lengths, axis=0)).any(axis=1)
            bad |= binary_closing(bad, np.ones(4, dtype=bool))
            for start, stop in np.flatnonzero(np.diff(np.r_[False, bad, False])).reshape(-1, 2):
                if start == 0 or stop == len(samples) or stop - start > FPS / 2:
                    continue
                first = start - 1
                # Include fingers or toe markers so the wrist / foot remains linked.
                chain = slice(a + 2, end, 2)
                src = basis[first].inv().apply(xyz[first, chain] - xyz[first, a])
                dst = basis[stop].inv().apply(xyz[stop, chain] - xyz[stop, a])
                for i in range(start, stop):
                    t = (i - first) / (stop - first)
                    xyz[i, chain] = xyz[i, a] + basis[i].apply((1 - t) * src + t * dst)
                count += stop - start
    return int(count)


def resample(motion, smooth):
    frames, keys = motion["frames"], motion["keypoints"]
    if not 0 <= smooth <= 4:
        raise ValueError("平滑值须在 0 到 4 之间")
    if not frames:
        raise ValueError("没有可用于导出的动作帧")
    times = np.array([frame["time"] for frame in frames], dtype=float)
    if not np.isfinite(times).all() or np.any(np.diff(times) <= 0):
        raise ValueError("动作时间戳必须按时间递增")
    times -= times[0]
    values = np.full((len(frames), len(LANDMARKS), 6), np.nan)
    for i, frame in enumerate(frames):
        if frame["detected"]:
            values[i] = coordinates(canonical(frame, keys))
    detected = np.isfinite(values).all(axis=(1, 2)) & (values[:, 23:25, 3].mean(axis=1) > 0)
    if not detected.any():
        raise ValueError("未识别到有效的人体姿态，无法生成动作。请检查画面是否包含完整人体。")

    sample_times = np.arange(round(times[-1] * FPS) + 1) / FPS
    samples = np.empty((len(sample_times), len(LANDMARKS), 6))
    repaired = {}
    for i, name in enumerate(LANDMARKS):
        curve = values[:, i]
        # Drop isolated tracking jumps. Do not remove an entire moving arm
        # just because the hand is partially occluded for several seconds.
        xyz = curve[:, :3]
        median = median_filter(xyz, size=(5, 1), mode="nearest")
        bad = (np.linalg.norm(xyz - median, axis=1) > 0.25) & (curve[:, 3] < 0.8)
        good = detected & ~bad
        if not good.any():
            raise ValueError(f"缺少有效的 {name} 关键点数据")
        if np.any(~good):
            repaired[name] = int(sum(~good))
        for axis in range(6):
            samples[:, i, axis] = np.interp(sample_times, times[good], curve[good, axis])
    if smooth > 0 and len(samples) > 1:
        samples = gaussian_filter1d(samples, smooth, axis=0, mode="nearest")
    turns = repair_turns(samples) if len(samples) >= 5 else 0
    limbs = repair_segments(samples) if len(samples) >= 5 else 0
    return samples, {
        "limbFramesRepaired": limbs,
        "turnFramesRepaired": turns,
        "landmarkOutlierRepair": repaired,
        "legacyLandmarksRemapped": keys == OLD_KEYS,
        "missingFrames": int(sum(~detected)),
        "smooth": smooth,
        "rawCapturePreserved": True,
    }


# Compatibility helpers for tools/debug_retarget_frame and experiment_direct_rest_vmd.
IDENTITY = np.array([0., 0., 0., 1.])
normalize = unit


def quat_from_to(source, target):
    return swing(source, target).as_quat()


def sanitize_frames(frames):
    legacy = any("left_pinky_toe" in f["worldLandmarks"] for f in frames)
    return [canonical(f, OLD_KEYS if legacy else LANDMARKS) for f in frames], {"remapped": int(legacy)}


def point(frame, name):
    p = frame["worldLandmarks"][name]
    return np.array([p["x"], -p["y"], p["z"]])


def average(points):
    return np.mean(points, axis=0)


def frame_rotations(frame):
    points = coordinates(frame)
    bones = BodyMotion(Rig()).project(points)
    return ({k: r for k, (_, r, _) in bones.items()}, {k: c for k, (_, _, c) in bones.items()},
            points[23:25, :3].mean(axis=0))


def source_global_vectors(frame):
    p = coordinates(frame)[:, :3]
    shoulders = p[11:13].mean(axis=0)
    vectors = {"torso": shoulders - p[23:25].mean(axis=0), "head": p[0] - shoulders}
    for i, side in enumerate(("left", "right")):
        vectors[side + "_shoulder"] = p[11 + i] - shoulders
        for name, a, b in (("arm", 11, 13), ("elbow", 13, 15), ("wrist", 15, 19),
                           ("thigh", 23, 25), ("knee", 25, 27), ("ankle", 27, 31), ("toe", 29, 31)):
            vectors[side + "_" + name] = p[b + i] - p[a + i]
    return vectors


def profile_rest_matrices(profile):
    basis = np.eye(4)[[0, 2, 1, 3]]
    return {k: basis @ v["restMatrixBlender"] @ basis for k, v in profile["bones"].items()}


def stabilize_tracks(track_frames, smooth=0):
    # A 3D elbow can reverse in depth over a single frame as it passes
    # behind the body. Distribute only these fast turns to adjacent frames.
    if smooth and len(track_frames) > 2:
        for name in track_frames[0]:
            if not name.endswith(("腕", "ひじ", "手首")):
                continue
            rotations = Rotation.from_quat([frame[name][1] for frame in track_frames])
            for _ in range(4):
                step = (rotations[1:] * rotations[:-1].inv()).as_rotvec()
                speed = np.linalg.norm(step, axis=1, keepdims=True)
                excess = np.clip((speed - np.radians(15)) / np.radians(25), 0, 1)
                adjust = step * excess * min(0.4, 0.32 * smooth)
                correction = np.diff(adjust, axis=0, prepend=np.zeros((1, 3)), append=np.zeros((1, 3)))
                rotations = Rotation.from_rotvec(correction) * rotations
            for frame, quat in zip(track_frames, rotations.as_quat()):
                p, _, c = frame[name]
                frame[name] = (p, quat, c)
    previous = {}
    for frame in track_frames:
        for name, (position, rotation, confidence) in frame.items():
            if name in previous and np.dot(previous[name], rotation) < 0:
                rotation = -rotation
            previous[name] = rotation
            frame[name] = (position, rotation, confidence)


def fixed_bytes(value, size):
    data = value.encode("cp932", errors="replace")[:size]
    return data.decode("cp932", errors="ignore").encode("cp932").ljust(size, b"\0")


def write_vmd(path, track_frames, fps, model_name=""):
    order = list(track_frames[0])
    count = len(order) * len(track_frames)
    curve = bytes([20] * 8 + [107] * 8)
    interpolation = b"".join(curve[i:] + bytes(i) for i in range(4))
    with path.open("wb") as stream:
        stream.write(b"Vocaloid Motion Data 0002" + bytes(5))
        stream.write(fixed_bytes(model_name, 20))
        stream.write(struct.pack("<I", count))
        for bone in order:
            name = fixed_bytes(bone, 15)
            for index, frame in enumerate(track_frames):
                position, rotation, _ = frame[bone]
                stream.write(struct.pack("<15sI7f", name, index, *position, *rotation))
                stream.write(interpolation)
        # Morph, camera, light, shadow and model display/IK sections.
        stream.write(bytes(5 * 4))
    max_frame = len(track_frames) - 1
    return {
        "boneFrames": count, "uniqueBones": len(order), "maxFrame": max_frame,
        "durationSeconds": max_frame / fps, "fps": fps, "modelName": model_name,
    }


def write_vpd(path, frame, model_name):
    codec = mmd_module("vpd")
    pose = codec["File"]()
    pose.osm_name = model_name + ".osm"
    pose.bones = [codec["VpdBone"](name, p.tolist(), q.tolist()) for name, (p, q, _) in frame.items()]
    pose.save(filepath=str(path))


def create_action_package(package_path, vmd_path, report_path, motion_path, manifest_id, display_name):
    info = json.loads(report_path.read_text(encoding="utf-8"))["vmd"]
    manifest = {
        "format": "ARCameraAction", "version": 2, "type": "action",
        "id": manifest_id, "displayName": display_name, "motionFile": "motion.vmd",
        "musicFile": "", "modelBinding": None, "converter": "ARDZ.MotionCore",
        "boneFrames": info["boneFrames"], "morphFrames": 0, "cameraFrames": 0,
        "durationSeconds": info["durationSeconds"], "createdAt": datetime.now().isoformat(timespec="seconds"),
    }
    with zipfile.ZipFile(package_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.write(vmd_path, "motion.vmd")
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        archive.write(report_path, "retarget-report.json")
        archive.write(motion_path, "capture.json")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Retarget ARDZMotion JSON to MMD VMD")
    parser.add_argument("--motion", required=True, help="ARDZMotion JSON")
    parser.add_argument("--output-dir", required=True, help="Output directory")
    parser.add_argument("--model", help="PMX/PMD or humanoid GLB/VRM model")
    parser.add_argument("--model-profile", default="", help="Optional model profile JSON")
    parser.add_argument("--rest-profile", default="", help="Optional PMX rest-orientation profile JSON")
    parser.add_argument("--root-scale", type=float, default=17.0, help="Root movement scale (17 = 100%)")
    parser.add_argument("--smooth", type=float, default=1, help="Smoothing in output frames (0-4)")
    parser.add_argument("--yaw-degrees", type=float, default=0, help="Rotate facing direction around Y")
    parser.add_argument("--no-foot-lock", action="store_true")
    parser.add_argument("--model-name", default="", help="VMD model name field")
    parser.add_argument("--output-name", default="", help="Base filename for VMD and action package")
    parser.add_argument("--display-name", default="", help="Human-readable name stored in the action manifest")
    parser.add_argument("--no-package", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    motion_path = Path(args.motion).expanduser().resolve()
    output_dir = Path(args.output_dir).expanduser().resolve()
    motion = json.loads(motion_path.read_text(encoding="utf-8"))
    samples, preprocess = resample(motion, args.smooth)
    source = motion["source"]
    rest = json.loads(Path(args.rest_profile).expanduser().read_text(encoding="utf-8")) if args.rest_profile else None
    rig = Rig(args.model, rest)
    body = BodyMotion(rig, args.root_scale, args.yaw_degrees, not args.no_foot_lock, source["width"] / source["height"])
    # A moving camera changes the floor's image Y over time.
    ground = median_filter(samples[:, 27:29, 5].max(axis=1), size=45, mode="nearest")
    track_frames = [body.project(points, y) for points, y in zip(samples, ground)]
    stabilize_tracks(track_frames, args.smooth)
    bones = list(track_frames[0])
    confidence = {name: round(float(np.mean([f[name][2] for f in track_frames])), 6) for name in bones}
    output_name = args.output_name.strip() or output_dir.name
    output_name = "".join(c if c.isalnum() or c in "-_" else "_" for c in output_name).strip("._")
    if not output_name:
        raise ValueError("请提供有效的输出文件名")
    display_name = args.display_name.strip() or output_name
    model_name = args.model_name or rig.name
    output_dir.mkdir(parents=True, exist_ok=True)
    vmd_path = output_dir / f"{output_name}.vmd"
    vmd_info = write_vmd(vmd_path, track_frames, FPS, model_name)
    vpd_path = vmd_path.with_suffix(".vpd") if source["type"] == "image" else None
    if vpd_path:
        write_vpd(vpd_path, track_frames[0], model_name)

    report = {
        "format": "ARDZRetargetReport",
        "version": 2,
        "sourceMotion": str(motion_path),
        "modelProfile": str(Path(args.model_profile).resolve()) if args.model_profile else None,
        "restProfile": str(Path(args.rest_profile).resolve()) if args.rest_profile else None,
        "coordinateBasis": "MediaPipe (X, -Y, Z) to MMD local bone deltas",
        "rootScaleMmdPerMeter": args.root_scale,
        "sourceFrames": len(motion["frames"]),
        "sourceFps": source["fps"],
        "fps": FPS,
        "durationSeconds": vmd_info["durationSeconds"],
        "preprocess": preprocess,
        "vmd": vmd_info,
        "vpd": str(vpd_path) if vpd_path else None,
        "boneConfidence": confidence,
        "mapping": {
            "source": "MediaPipe Pose 33 world landmarks",
            "model": str(Path(args.model).resolve()) if args.model else None,
            "glbScale": rig.scale,
            "bones": bones,
            "matched": [k for k in bones if k in rig.rest],
            "missing": [k for k in bones if k not in rig.rest],
            "ik": [name for name in bones if name.endswith(("ＩＫ", "IK"))],
            "footLock": body.foot_lock,
            "lockedFrames": body.locked_frames,
            "yawDegrees": args.yaw_degrees,
            "faceAndFingers": "not tracked",
        },
        "quality": {
            "status": "ok" if min(confidence.values()) >= 0.45 and not preprocess["missingFrames"] else "review",
            "notes": ["动作包含身体和手腕，面部表情和手指需另行制作。", "遮挡和快速转身时可对照源视频检查关节方向。"],
        },
    }
    report_path = output_dir / "retarget-report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    package_path = output_dir / f"{output_name}.arcaction.zip"
    if not args.no_package:
        create_action_package(package_path, vmd_path, report_path, motion_path, output_name, display_name)
    result = {
        "vmd": str(vmd_path), "vpd": report["vpd"], "report": str(report_path),
        "package": str(package_path) if not args.no_package else None, "vmdInfo": vmd_info,
    }
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
