"""Download attributed Commons test clips and build local Motion Studio tasks."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
CAPTURE = ROOT / "data/diagnostics/rotation/dances"
OUTPUT = ROOT / "data/outputs/samples"

# id, task, Wikimedia Commons file, start, duration, FFmpeg video filters, original checksum.
CLIPS = [
    ("turn", "02 单脚旋转", "a/a3/Pirouette_en_dedans.webm", 2.5, 10, "fps=18,scale=960:540",
     "0a970a60eb8414826d07f3f0eb893648724aaab534cb55bde0f235d41e01336f"),
    ("sissonne", "03 分腿跳与举臂", "2/2c/Sissonne.ogv", 0, 8, "fps=20,scale=960:540",
     "117413ab7698c7a0f73728a1e2349105f96859995ff3a8c4907e9836fdfb82eb"),
    ("jete", "04 转身跳", "8/8d/Tour_jet%C3%A9.ogv", 0, 8.25, "fps=20,scale=960:540",
     "74925d8c410c3eb541a834ff6b5640ba934e99f40358f32246b58257644ad062"),
    ("battement", "05 高踢腿与旋转", "a/ac/Grands_battements_et_pirouettes.ogv", 5, 12,
     "fps=20,crop=1320:940:160:28,scale=924:658",
     "bf21f4a2c55d0183981477571da5d1aca67a60de2cf51d101e3bfa3af9fb2387"),
    ("street", "06 街舞交叉步", "3/3a/Cwalk_Vietnam.webm", 6, 6,
     "fps=24,crop=1080:1000:406:64,scale=810:750",
     "be1f037b371145766e8b3cbd624128eda377e37770a0b50de487adef27e20cc3"),
]


def capture(clip):
    name, _, file, start, duration, filters, digest = clip
    folder = CAPTURE / name
    folder.mkdir(parents=True, exist_ok=True)
    original = folder / ("original" + Path(file).suffix)
    if not original.exists():
        url = "https://upload.wikimedia.org/wikipedia/commons/" + file
        req = Request(url, headers={"User-Agent": "ARDZMotionStudio/2.1 (https://github.com/2306345203YH/DZshibieMMD)"})
        with urlopen(req, timeout=90) as response:
            data = response.read()
        if sha256(data).hexdigest() != digest:
            raise ValueError(f"下载文件与登记版本不符 {file}")
        original.write_bytes(data)
    if sha256(original.read_bytes()).hexdigest() != digest:
        raise ValueError(f"本地原片与登记版本不符 {original}")
    video = folder / "clip.mp4"
    if not video.exists():
        temporary = folder / "clip.partial.mp4"
        subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-ss", str(start), "-i", original,
                        "-t", str(duration), "-vf", filters, "-an", "-pix_fmt", "yuv420p", "-c:v", "libx264",
                        "-crf", "18", "-movflags", "+faststart", temporary], check=True)
        temporary.replace(video)
    if not all((folder / file).is_file() for file in ("motion.json", "overlay.mp4", "report.json")):
        subprocess.run([sys.executable, "-X", "utf8", ROOT / "src/PoseBackend/capture_video.py",
                        "--input", video, "--output-dir", folder], check=True)
    return folder


def save_job(folder, model, source):
    job = {"format": "ARDZStudio", "version": 2, "model": str(model),
           "capture": os.path.relpath(source, folder),
           "settings": {"scale": 1, "smooth": 1, "yaw": 0, "lock": True, "mirror": False, "unity": False}}
    (folder / "studio.json").write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--clip", choices=[clip[0] for clip in CLIPS], action="append")
    args = parser.parse_args()
    model = args.model.resolve(strict=True)
    for clip in CLIPS:
        key, name = clip[:2]
        if args.clip and key not in args.clip:
            continue
        source = capture(clip)
        folder = OUTPUT / name
        subprocess.run([sys.executable, "-X", "utf8", ROOT / "src/MotionCore/retarget_vmd.py",
                        "--motion", source / "motion.json", "--model", model, "--output-dir", folder,
                        "--output-name", "motion", "--display-name", name], check=True)
        save_job(folder, model, source)


if __name__ == "__main__":
    main()
