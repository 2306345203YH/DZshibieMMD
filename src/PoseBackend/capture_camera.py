"""Start only on an explicit recording request. Read 'stop' from the desktop app."""
from __future__ import annotations

import base64
import json
import os
import sys
import threading
import time
from contextlib import ExitStack
from pathlib import Path
from tempfile import NamedTemporaryFile

import cv2

from capture_media import VideoWriter
from capture_video import capture_args, capture_frame, pose_model, run_cli, save_capture, save_png

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "MotionCore"))
from retarget_vmd import live_bones


def wait_for_stop(stop, replay):
    while True:
        data = os.read(sys.stdin.fileno(), 128)
        if not data or b"stop" in data.lower():
            if data or not replay:
                stop.set()
            return


def send_live(frame, overlay, bones):
    if overlay.shape[1] > 768:
        height = round(768 * overlay.shape[0] / overlay.shape[1])
        overlay = cv2.resize(overlay, (768, height), interpolation=cv2.INTER_AREA)
    ok, jpeg = cv2.imencode(".jpg", overlay, [cv2.IMWRITE_JPEG_QUALITY, 80])
    if not ok:
        raise RuntimeError("无法编码实时预览。")
    message = {**frame, "pose": bones, "jpeg": base64.b64encode(jpeg).decode("ascii")}
    print("LIVE " + json.dumps(message, ensure_ascii=False, allow_nan=False, separators=(",", ":")), flush=True)


def publish_pose(path, frame, bones):
    # Unity's JsonUtility supports arrays but not dictionaries. No image or landmarks leave the recorder.
    packet = {"frame": frame["frame"], "time": frame["time"],
              "bones": [{"name": name, "value": values} for name, values in bones.items()]}
    file = NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False)
    temporary = Path(file.name)
    try:
        with file:
            json.dump(packet, file, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def main():
    args = capture_args("camera")
    source = args.output_dir / "source.mp4"
    overlay = args.output_dir / "overlay.mp4"
    if args.input in (source, overlay):
        raise ValueError("输入文件与录制输出重名，请选择单独的输出文件夹。")
    if args.live_file:
        args.live_file = args.live_file.expanduser().resolve()
        if args.live_file.suffix.lower() != ".json" or args.live_file.name.lower() in ("report.json", "motion.json"):
            raise ValueError("请为 Unity 实时姿态指定独立的 JSON 文件，如 live-pose.json。")
        args.live_file.parent.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    stop = threading.Event()
    threading.Thread(target=wait_for_stop, args=(stop, bool(args.input)), daemon=True).start()
    frames = []
    with ExitStack() as stack:
        pose = stack.enter_context(pose_model(args))
        if stop.is_set():
            raise ValueError("在首帧之前结束了录制。")
        camera = cv2.VideoCapture(str(args.input)) if args.input else cv2.VideoCapture(args.device, cv2.CAP_DSHOW)
        stack.callback(camera.release)
        if not camera.isOpened():
            raise RuntimeError("无法启用摄像头，请检查设备、隐私授权及占用状态。")
        if args.input:
            fps = camera.get(cv2.CAP_PROP_FPS)
            if fps <= 0:
                raise ValueError("模拟视频帧率无效。")
        else:
            camera.set(cv2.CAP_PROP_FPS, 30)
        # Wall-clock timestamps belong to the original samples. Duplicate held images
        # only in the 30 Hz previews to preserve real elapsed time on slower machines.
        encoded = 0
        while not stop.is_set():
            ok, image = camera.read()
            if not ok:
                if not args.input and not stop.is_set():
                    raise RuntimeError("摄像头已断开，请重新连接。")
                break
            now = time.perf_counter()
            if args.mirror:
                image = cv2.flip(image, 1)
            index = len(frames)
            if index == 0:
                origin = now
                height, width = image.shape[:2]
                reference = {
                    "model": args.model, "scale": args.root_scale, "aspect": width / height,
                    "yaw": args.yaw, "footLock": not args.no_foot_lock,
                }
                raw_video = stack.enter_context(VideoWriter(source, width, height, 30))
                pose_video = stack.enter_context(VideoWriter(overlay, width, height, 30))
            timestamp = index / fps if args.input else now - origin
            if index > 0:
                while encoded < round(timestamp * 30):
                    raw_video.write(last_source)
                    pose_video.write(last_overlay)
                    encoded += 1
            last_source = image.copy()
            frame = capture_frame(pose, image, index, timestamp)
            frames.append(frame)
            bones = None
            if frame["detected"]:
                bones, reference = live_bones(frame, reference)
                if args.live_file:
                    publish_pose(args.live_file, frame, bones)
            send_live(frame, image, bones)
            last_overlay = image
            if index == 0:
                save_png(args.output_dir / "frames" / "frame-0000.png", image)
            if args.max_frames and len(frames) >= args.max_frames:
                break

        if not frames:
            raise ValueError("录制未取得画面。")
        camera.release()
        duration = len(frames) / fps if args.input else time.perf_counter() - origin
        total = max(encoded + 1, round(duration * 30))
        while encoded < total:
            raw_video.write(last_source)
            pose_video.write(last_overlay)
            encoded += 1
    save_capture(args, {
        "type": "camera", "path": str(source), "width": width, "height": height,
        "fps": len(frames) * 30 / total, "previewFps": 30,
    }, frames, overlay, started)


if __name__ == "__main__":
    run_cli(main)
