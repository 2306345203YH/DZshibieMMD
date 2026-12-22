"""Capture MediaPipe Pose landmarks and diagnostic previews into ARDZMotion v1."""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from contextlib import ExitStack
from pathlib import Path

import cv2
import mediapipe as mp

from capture_media import VideoWriter, prepare_video


KEYPOINT_NAMES = [joint.name.lower() for joint in mp.solutions.pose.PoseLandmark]
NO_POSE = "未检测到有效人体，请使用光线充足、躯干可见的单人画面。"


def landmark_list(container):
    if container is None:
        return {}
    # Draw and export the very same joints in the order defined by the installed backend.
    return {
        name: {"x": p.x, "y": p.y, "z": p.z, "visibility": p.visibility, "presence": p.presence}
        for name, p in zip(KEYPOINT_NAMES, container.landmark, strict=True)
    }


def draw_landmarks(frame, result, score: float, frame_index: int, timestamp: float) -> None:
    if result.pose_landmarks:
        mp.solutions.drawing_utils.draw_landmarks(
            frame,
            result.pose_landmarks,
            mp.solutions.pose.POSE_CONNECTIONS,
            landmark_drawing_spec=mp.solutions.drawing_styles.get_default_pose_landmarks_style(),
        )
    status = f"frame {frame_index:04d}  t={timestamp:6.2f}s  pose={score:.2f}"
    color = (40, 190, 40) if score >= 0.5 else (30, 140, 230) if score > 0 else (40, 40, 220)
    scale = min(1, frame.shape[1] / 500)
    cv2.rectangle(frame, (12, 12), (int(480 * scale), int(52 * scale)), (20, 20, 20), -1)
    cv2.putText(frame, status, (int(22 * scale), int(40 * scale)), cv2.FONT_HERSHEY_SIMPLEX,
                0.72 * scale, color, 2 if scale > 0.8 else 1, cv2.LINE_AA)


def capture_frame(pose, image, index: int, timestamp: float):
    rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    rgb.flags.writeable = False
    result = pose.process(rgb)
    landmarks = landmark_list(result.pose_landmarks)
    world = landmark_list(result.pose_world_landmarks)
    visible = [p for p in landmarks.values() if p["visibility"] > 0.15]
    if visible and world:
        xs = [p["x"] for p in visible]
        ys = [p["y"] for p in visible]
        bbox = [min(xs), min(ys), max(xs), max(ys)]
        score = sum(point["visibility"] for point in landmarks.values()) / len(landmarks)
    else:
        score, bbox = 0.0, None
        landmarks, world = {}, {}
    draw_landmarks(image, result, score, index, timestamp)
    return {
        "frame": index, "time": round(timestamp, 6), "detected": bool(world),
        "score": round(score, 6), "bbox": bbox, "landmarks": landmarks, "worldLandmarks": world,
    }


def save_capture(args, source, frames, overlay_path, started):
    if not frames:
        raise ValueError("未读到画面，请检查视频文件或摄像头。")
    scores = [frame["score"] for frame in frames if frame["detected"]]
    if not scores:
        raise ValueError(NO_POSE)
    count = len(frames)
    duration = 0.0 if source["type"] == "image" else count / source["fps"]
    elapsed = time.perf_counter() - started
    boxes = [frame["bbox"] for frame in frames if frame["detected"]]
    summary = {
        "processedFrames": count,
        "detectedFrames": len(scores),
        "detectionRate": round(len(scores) / count, 6),
        "durationSeconds": round(duration, 6),
        "processingSeconds": round(elapsed, 3),
        "realtimeFactor": round(duration / elapsed, 3),
        "meanScore": round(sum(scores) / len(scores), 6),
        "minScore": min(scores),
        "meanBox": [round(sum(values) / len(boxes), 6) for values in zip(*boxes)],
    }
    motion = {
        "format": "ARDZMotion", "version": 1,
        "source": {**source, "frameCount": count},
        "poseBackend": {
            "name": "mediapipe-solutions-pose",
            "version": mp.__version__,
            "modelComplexity": args.model_complexity,
            "minDetectionConfidence": args.min_detection,
            "minTrackingConfidence": args.min_tracking,
            "smoothLandmarks": source["type"] != "image",
            "enableSegmentation": False,
            "mirrored": args.mirror,
        },
        "coordinateSystem": {
            "image": "normalized-top-left-x-right-y-down",
            "world": "mediapipe-hip-centered-meter-y-down",
            "retarget": "canonical-y-up-right-handed",
        },
        "keypoints": KEYPOINT_NAMES, "frames": frames, "summary": summary,
    }
    output = Path(args.output_dir).resolve()
    motion_path = output / "motion.json"
    temp_path = output / "motion.json.tmp"
    with temp_path.open("w", encoding="utf-8") as stream:
        json.dump(motion, stream, ensure_ascii=False, allow_nan=False, indent=2)
    temp_path.replace(motion_path)

    good = summary["detectionRate"] >= 0.8 and summary["meanScore"] >= 0.5
    report = {
        "format": "ARDZCaptureReport", "version": 1,
        "input": source["path"], "motion": str(motion_path),
        ("overlayImage" if source["type"] == "image" else "overlayVideo"): str(overlay_path) if overlay_path else None,
        "summary": summary,
        "quality": {
            "status": "ok" if good else "review",
            "recommendation": "可进入骨骼重定向" if good else "先检查遮挡、背景对比度或人物完整度",
        },
    }
    report_path = output / "report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"motion": str(motion_path), "report": str(report_path), "summary": summary}, ensure_ascii=False))


def capture_args(kind):
    parser = argparse.ArgumentParser(description=f"Capture MediaPipe Pose from {kind} into ARDZMotion v1")
    parser.add_argument("--input", required=kind != "camera", help="Input path (camera: file replay for diagnostics)")
    parser.add_argument("--output-dir", required=True, help="Directory for motion JSON and diagnostics")
    parser.add_argument("--model-complexity", type=int, choices=(0, 1, 2), default=1 if kind == "camera" else 2)
    parser.add_argument("--min-detection", type=float, default=0.35)
    parser.add_argument("--min-tracking", type=float, default=0.35)
    parser.add_argument("--mirror", action="store_true", help="Mirror before inference")
    if kind != "image":
        parser.add_argument("--max-frames", type=int, default=0, help="Process at most N frames; 0 means all")
    if kind == "video":
        parser.add_argument("--sample-every", type=int, default=30, help="Save one PNG every N frames")
        parser.add_argument("--no-overlay-video", action="store_true")
    if kind == "camera":
        parser.add_argument("--device", type=int, default=0)
        parser.add_argument("--live-file", type=Path, help="Publish only the latest local VMD pose to a Unity JSON file")
        parser.add_argument("--model")
        parser.add_argument("--root-scale", type=float, default=17.0)
        parser.add_argument("--yaw", type=float, default=0.0)
        parser.add_argument("--no-foot-lock", action="store_true")
    args = parser.parse_args()
    if args.input:
        args.input = Path(args.input).expanduser().resolve()
        if not args.input.is_file():
            raise FileNotFoundError(f"找不到输入文件 {args.input}")
    args.output_dir = Path(args.output_dir).expanduser().resolve()
    (args.output_dir / "frames").mkdir(parents=True, exist_ok=True)
    return args


def pose_model(args, static=False):
    return mp.solutions.pose.Pose(
        static_image_mode=static,
        model_complexity=args.model_complexity,
        smooth_landmarks=not static,
        enable_segmentation=False,
        min_detection_confidence=args.min_detection,
        min_tracking_confidence=args.min_tracking,
    )


def save_png(path, image):
    ok, data = cv2.imencode(".png", image)
    if not ok:
        raise RuntimeError("无法编码预览图。")
    path.write_bytes(data)


def main():
    args = capture_args("video")
    output = args.output_dir
    started = time.perf_counter()
    overlay = None if args.no_overlay_video else output / "overlay.mp4"
    if overlay == args.input:
        raise ValueError("输入文件与预览输出重名，请选择单独的输出文件夹。")
    video = prepare_video(args.input, output, args.mirror)
    frames = []

    with ExitStack() as stack:
        cap = cv2.VideoCapture(str(video))
        stack.callback(cap.release)
        if not cap.isOpened():
            raise RuntimeError(f"无法打开视频 {video}")
        fps = cap.get(cv2.CAP_PROP_FPS)
        if not math.isfinite(fps) or fps <= 0:
            raise ValueError("无法读取视频帧率。")
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if args.max_frames:
            total = min(total, args.max_frames)
        ok, frame = cap.read()
        if not ok:
            raise ValueError("视频中无可读取的画面。")
        height, width = frame.shape[:2]
        pose = stack.enter_context(pose_model(args))
        writer = stack.enter_context(VideoWriter(overlay, width, height, fps, video)) if overlay else None
        detected = 0
        while ok:
            index = len(frames)
            sample = capture_frame(pose, frame, index, index / fps)
            frames.append(sample)
            detected += sample["detected"]
            if writer is not None:
                writer.write(frame)
            if args.sample_every > 0 and index % args.sample_every == 0:
                save_png(output / "frames" / f"frame-{index:04d}.png", frame)
            count = len(frames)
            if count == 1 or count % 10 == 0 or count == total:
                print(f"processed {count}/{total if total > 0 else '?'} frames; detection={detected / count:.1%}", flush=True)
            if args.max_frames and count >= args.max_frames:
                break
            ok, frame = cap.read()

    save_capture(args, {
        "type": "video", "path": str(args.input), "fps": fps, "width": width, "height": height,
    }, frames, overlay, started)


def run_cli(command):
    try:
        command()
    except (OSError, RuntimeError, ValueError, cv2.error) as exc:
        print(f"ERROR {exc}", file=sys.stderr, flush=True)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    run_cli(main)
