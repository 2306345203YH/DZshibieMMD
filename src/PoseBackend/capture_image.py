"""Capture a single, EXIF-oriented image using the same joint contract as video."""
from __future__ import annotations

import time

import cv2
import numpy as np
from PIL import Image, ImageOps

from capture_video import capture_args, capture_frame, pose_model, run_cli, save_capture, save_png


def main():
    args = capture_args("image")
    started = time.perf_counter()
    with Image.open(args.input) as source:
        rgb = ImageOps.exif_transpose(source).convert("RGB")
    image = cv2.cvtColor(np.asarray(rgb), cv2.COLOR_RGB2BGR)
    if args.mirror:
        image = cv2.flip(image, 1)
    height, width = image.shape[:2]
    original = args.output_dir / "source.png"
    overlay = args.output_dir / "overlay.png"
    sample = args.output_dir / "frames" / "frame-0000.png"
    if args.input in (original, overlay, sample):
        raise ValueError("输入文件与预览输出重名，请选择单独的输出文件夹。")
    save_png(original, image)
    with pose_model(args, static=True) as pose:
        frame = capture_frame(pose, image, 0, 0.0)
    save_png(overlay, image)
    save_png(sample, image)
    save_capture(args, {
        "type": "image", "path": str(args.input), "fps": 30.0, "width": width, "height": height,
    }, [frame], overlay, started)


if __name__ == "__main__":
    run_cli(main)
