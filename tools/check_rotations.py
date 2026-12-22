"""Read a 30 FPS VMD back from disk and measure *world* and local joint changes."""
import argparse
import json
from pathlib import Path
import sys

import numpy as np
from scipy.spatial.transform import Rotation

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/MotionCore"))
from mmd_rig import mmd_module


def read_tracks(path):
    motion = mmd_module("vmd")["File"]()
    motion.load(filepath=str(path))
    result = {}
    count = None
    for name, keys in motion.boneAnimation.items():
        if count is None:
            count = len(keys)
        if len(keys) != count or any(key.frame_number != i for i, key in enumerate(keys)):
            raise ValueError(f"{name} 不是逐帧动作")
        q = np.asarray([key.rotation for key in keys])
        if not np.allclose(np.linalg.norm(q, axis=1), 1, atol=1e-5):
            raise ValueError(f"{name} 旋转不合法")
        result[name] = Rotation.from_quat(q)
    return result


def stats(rotations):
    steps = np.degrees((rotations[1:] * rotations[:-1].inv()).magnitude())
    return {
        "peak": round(float(steps.max()), 2),
        "peakFrame": int(np.argmax(steps)) + 1,
        "p95": round(float(np.percentile(steps, 95)), 2),
        "over45": int(sum(steps > 45)),
    }


def measure(path):
    tracks = read_tracks(path)
    chest = tracks["上半身"]
    if len(chest) < 2:
        raise ValueError("请提供至少两帧的动作文件")
    lateral = chest.apply([1, 0, 0])
    heading = np.unwrap(np.arctan2(lateral[:, 2], lateral[:, 0]))
    report = {"frames": len(chest), "torso": stats(chest), "torsoNetDegrees": round(float(np.degrees(heading[-1] - heading[0])), 1)}
    for side in ("左", "右"):
        clavicle = tracks[side+"肩"]
        shoulder = chest * clavicle
        foot = tracks["下半身"] * tracks[side+"足"] * tracks[side+"ひざ"] * tracks[side+"足首"]
        values = {
            "clavicle": stats(clavicle), "shoulderWorld": stats(shoulder),
            "upperArmWorld": stats(shoulder * tracks[side+"腕"]),
            "ankle": stats(tracks[side+"足首"]), "footWorld": stats(foot)
        }
        ik = next((tracks[side+name] for name in ("足ＩＫ", "足IK") if side+name in tracks), None)
        if ik is not None:
            mismatch = np.degrees((foot.inv() * ik).magnitude())
            values["ikError"] = round(float(mismatch.max()), 6)
            if mismatch.max() > .01:
                raise ValueError(f"{side}脚 FK/IK 方向不一致 {mismatch.max():.4f}°")
        report[side] = values
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("vmd", type=Path, nargs="+")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = {str(path): measure(path) for path in args.vmd}
    content = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(content, encoding="utf-8")
    else:
        print(content)
