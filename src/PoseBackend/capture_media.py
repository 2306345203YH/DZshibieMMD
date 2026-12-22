"""Local H.264 previews, including a browser-friendly copy of unsupported sources."""
from __future__ import annotations

import json
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path
from uuid import uuid4


def _tool(name):
    program = shutil.which(name)
    if not program:
        raise FileNotFoundError(f"找不到 {name}，请安装 FFmpeg 并将 bin 目录加入系统路径。")
    return program


def _run(program, arguments):
    result = subprocess.run(
        [_tool(program), "-v", "error", *arguments], capture_output=True, text=True,
        encoding="utf-8", errors="replace", creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if result.returncode:
        raise RuntimeError(f"无法处理视频，请检查视频和编码格式。{result.stderr.strip()}")
    return result.stdout


def _encoding(filters):
    return [
        "-vf", ",".join(filters + ["pad=ceil(iw/2)*2:ceil(ih/2)*2"]),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
        "-movflags", "+faststart", "-c:a", "aac", "-b:a", "160k",
    ]


def prepare_video(source: Path, output: Path, mirror: bool) -> Path:
    """Normalize rotation, variable frame rates and unsupported codecs before inference."""
    metadata = json.loads(_run("ffprobe", [
        "-show_entries", "stream=codec_type,codec_name,pix_fmt,r_frame_rate,avg_frame_rate:stream_side_data=rotation",
        "-of", "json", str(source),
    ]))
    streams = metadata["streams"]
    video = next((stream for stream in streams if stream["codec_type"] == "video"), None)
    if video is None:
        raise ValueError("文件没有可用的视频画面。")
    audio = next((stream for stream in streams if stream["codec_type"] == "audio"), None)
    rotated = any(item.get("rotation") for item in video.get("side_data_list", []))
    if (source.suffix.lower() == ".mp4" and video["codec_name"] == "h264"
            and video["pix_fmt"] == "yuv420p" and not rotated and not mirror
            and video["avg_frame_rate"] == video["r_frame_rate"]
            and (audio is None or audio["codec_name"] == "aac")):
        return source

    compatible = output / "source.mp4"
    if source == compatible:
        raise ValueError("输入文件与预览输出重名，请选择单独的输出文件夹。")
    rate = next((value for value in (video["avg_frame_rate"], video["r_frame_rate"])
                 if value != "0/0" and Fraction(value) > 0), None)
    if rate is None:
        raise ValueError("无法取得视频帧率。")
    filters = ["fps=" + rate]
    if mirror:
        filters.append("hflip")
    print("正在转换兼容视频…", flush=True)
    _run("ffmpeg", [
        "-y", "-nostdin", "-i", str(source), "-map", "0:v:0", "-map", "0:a:0?",
        *_encoding(filters), str(compatible),
    ])
    return compatible


class VideoWriter:
    """Pipe BGR frames to FFmpeg. A shorter audio track must not cut off the last pose."""
    def __init__(self, path: Path, width: int, height: int, fps: float, audio: Path | None = None):
        if path == audio:
            raise ValueError("输入文件与预览输出重名，请选择单独的输出文件夹。")
        self.path, self.audio = path, audio
        self.file = path.with_name(f".{uuid4().hex}.mp4") if audio else path
        self.rate = Fraction(fps).limit_denominator(100000)
        self.count = 0
        self.process = subprocess.Popen([
            _tool("ffmpeg"), "-y", "-v", "error", "-nostdin", "-f", "rawvideo",
            "-pixel_format", "bgr24", "-video_size", f"{width}x{height}", "-framerate", str(self.rate), "-i", "pipe:0",
            *_encoding([]), str(self.file),
        ], stdin=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW)

    def write(self, frame):
        self.process.stdin.write(memoryview(frame))
        self.count += 1

    def __enter__(self):
        return self

    def __exit__(self, kind, value, traceback):
        try:
            try:
                self.process.stdin.close()
            finally:
                code = self.process.wait()
            if code and kind is None:
                raise RuntimeError(f"FFmpeg 未能完成预览视频编码（{code}）。")
            if kind is None and self.audio:
                # Trim only audio so a short soundtrack cannot retime the poses.
                mux_audio(self.file, self.audio, self.path, float(self.count / self.rate))
        finally:
            if self.audio:
                self.file.unlink(missing_ok=True)


def mux_audio(video, audio, output, duration):
    _run("ffmpeg", [
        "-y", "-nostdin", "-i", str(video), "-i", str(audio), "-map", "0:v", "-map", "1:a:0?",
        "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-t", f"{duration:.9f}",
        "-movflags", "+faststart", str(output),
    ])
