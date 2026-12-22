"""Rest joint positions in native MMD units (+X anatomical left, -Z forward)."""
from pathlib import Path
import runpy

import numpy as np

PROJECT = Path(__file__).resolve().parents[2]
ARXJ_TOOLS = PROJECT.parent / "ARXJ" / "Tools" / "MMDTools"
SIDES = (("left", "左", 1), ("right", "右", -1))


def mmd_module(name):
    # ARXJ's MMD Tools binary readers are pure Python. No Blender startup needed.
    folders = [PROJECT / "cache/mmd_tools_blender51/mmd_tools/core",
               ARXJ_TOOLS / "extract-4.5.13/core"]
    for folder in folders:
        path = folder / name / "__init__.py"
        if path.is_file():
            return runpy.run_path(str(path))
    raise FileNotFoundError("缺少 ARXJ MMD Tools 4.5.13 的 core 目录")


def pmx_joints(path):
    fmt = path.suffix.lower()[1:]
    codec = mmd_module(fmt)
    model = codec["Model"]()
    with codec["FileReadStream"](str(path)) as stream:
        if fmt == "pmx":
            header = codec["Header"]()
            header.load(stream)
            stream.setHeader(header)
        model.load(stream)
    joints = {b.name: np.asarray(b.location if fmt == "pmx" else b.position) for b in model.bones}
    cloth = []
    if fmt == "pmx":
        # Probe the garment itself. Long hair and accessories can extend much
        # farther from the body and would distort a whole-mesh silhouette.
        start = 0
        for material in model.materials:
            end = start + material.vertex_count // 3
            if any(word in material.name.lower() for word in ("裙", "skirt", "スカート")):
                cloth.extend(model.faces[start:end])
            start = end
    skirt = np.array([model.vertices[i].co for i in np.unique(cloth)]) if cloth else None
    return joints, model.name, skirt


def glb_joints(path):
    validator = ARXJ_TOOLS / "validate_vmd_retarget.py"
    if validator.is_file():
        reader = runpy.run_path(str(validator))
        doc, _ = reader["read_glb"](str(path))
        world = reader["world_matrices"](doc)
    else:
        if __package__:
            from .glb_pose import read_skeleton
        else:
            from glb_pose import read_skeleton
        doc, world = read_skeleton(path)
    nodes = {n["name"]: i for i, n in enumerate(doc["nodes"]) if "name" in n}
    native = "ARCameraModel" in nodes
    extensions = doc.get("extensions", {})
    human = {}
    if "VRMC_vrm" in extensions:
        humanoid = extensions["VRMC_vrm"]["humanoid"]["humanBones"]
        human = {k: v["node"] for k, v in humanoid.items()}
    elif "VRM" in extensions:
        humanoid = extensions["VRM"]["humanoid"]["humanBones"]
        human = {b["bone"]: b["node"] for b in humanoid}

    mapping = {"センター": "hips", "上半身": "spine", "首": "neck", "頭": "head"}
    joints = {}
    for side, jp, _ in SIDES:
        for name, suffix in (("肩", "Shoulder"), ("腕", "UpperArm"), ("ひじ", "LowerArm"),
                             ("手首", "Hand"), ("中指１", "MiddleProximal"), ("足", "UpperLeg"),
                             ("ひざ", "LowerLeg"), ("足首", "Foot"), ("つま先", "Toes")):
            mapping[jp + name] = side + suffix
        for suffix in ("足ＩＫ", "つま先ＩＫ", "足先EX"):
            mapping[jp + suffix] = None
    for name in ("全ての親", "腰", "下半身"):
        mapping[name] = None
    if human:
        mapping["下半身"] = "hips"

    for name, hum in mapping.items():
        index = human.get(hum)
        if index is None:
            aliases = [name, name.replace("ＩＫ", "IK")]
            if name[0] in "左右":
                letter = "L" if name[0] == "左" else "R"
                aliases.extend([name[1:] + "." + letter, letter + "_" + name[1:]])
            if hum:
                aliases.extend([hum, hum[0].upper() + hum[1:]])
            index = next((nodes[k] for k in aliases if k in nodes), None)
        if index is not None:
            joints[name] = world[index][:3, 3]
    if "左足" not in joints or "右足" not in joints:
        raise ValueError("模型没有可识别的左右腿骨骼。请选择 MMD 或 VRM 人体骨架。")
    x_sign = 1 if joints["左足"][0] > joints["右足"][0] else -1
    z_sign = -1 if native else -x_sign
    if "左つま先" in joints and "左足首" in joints:
        z_sign = -1 if joints["左つま先"][2] > joints["左足首"][2] else 1
    scale = 1.0 if native else 0.08
    basis = np.array([x_sign, 1.0, z_sign]) / scale
    return {k: p * basis for k, p in joints.items()}, scale


def reference_joints():
    """Canonical A pose for model-independent export and unbound live video."""
    positions = {"センター": [0, 8, 0], "下半身": [0, 10, 0], "上半身": [0, 10, 0],
                 "首": [0, 14, 0], "頭": [0, 15, 0]}
    for _, jp, sign in SIDES:
        for key, position in (("肩", [0.4, 13.8, 0]), ("腕", [1.25, 13.6, 0]),
                              ("ひじ", [3.35, 12.0, 0]), ("手首", [5.2, 10.6, -0.2]),
                              ("中指１", [5.9, 10.1, -0.25]), ("足", [0.9, 9, 0]),
                              ("ひざ", [0.9, 5.1, -0.15]), ("足首", [0.95, 1.1, 0.1]),
                              ("足ＩＫ", [0.95, 1.1, 0.1]), ("つま先", [0.95, 0.1, -1.5])):
            positions[jp + key] = np.array(position) * [sign, 1, 1]
    return {k: np.asarray(v, dtype=float) for k, v in positions.items()}


class Rig:
    def __init__(self, model=None, rest_profile=None):
        self.scale = 1.0
        self.name = ""
        self.ik_names = {}
        skirt = None
        if model:
            path = Path(model).resolve(strict=True)
            self.name = path.stem
            if path.suffix.lower() in (".pmx", ".pmd"):
                raw, self.name, skirt = pmx_joints(path)
            elif path.suffix.lower() in (".glb", ".vrm"):
                raw, self.scale = glb_joints(path)
            else:
                raise ValueError("只支持 PMX、PMD、GLB 和 VRM 人体模型")
        elif rest_profile:
            # Blender MMD Tools swaps depth and up, and imports at scale 0.08.
            raw = {k: np.asarray(v["restMatrixBlender"])[[0, 2, 1], 3] / 0.08
                   for k, v in rest_profile["bones"].items()}
        else:
            raw = reference_joints()

        for _, jp, _ in SIDES:
            for key in ("足", "つま先"):
                name = jp + key + "ＩＫ"
                alias = jp + key + "IK"
                if name not in raw and alias in raw:
                    raw[name] = raw[alias]
                    self.ik_names[name] = alias
        required = ["上半身", "頭"]
        required += [jp + bone for _, jp, _ in SIDES for bone in ("腕", "ひじ", "手首", "足", "ひざ", "足首")]
        missing = [name for name in required if name not in raw]
        if missing:
            raise ValueError("缺少必要的标准人体骨骼：" + "、".join(missing))
        self.rest = raw
        self.mid_hip = (raw["左足"] + raw["右足"]) / 2
        self.leg = np.mean([np.linalg.norm(raw[jp + "足"] - raw[jp + "ひざ"]) +
                            np.linalg.norm(raw[jp + "ひざ"] - raw[jp + "足首"])
                            for _, jp, _ in SIDES])
        if self.leg < 1e-6:
            raise ValueError("模型的腿部骨骼长度无效")
        self.shoulders = (raw["左腕"] + raw["右腕"]) / 2
        self.half_span = np.linalg.norm(raw["左腕"] - self.shoulders)
        self.skirt = []
        if skirt is not None:
            skirt -= self.shoulders
            for y in np.linspace(-self.leg * 0.65, 0, 18):
                band = skirt[np.abs(skirt[:, 1] - y) < self.leg * 0.025]
                if len(band) > 10:
                    size = np.quantile(np.linalg.norm(band[:, [0, 2]], axis=1), 0.8)
                    self.skirt.append((y, min(size, 3 * self.half_span)))
        if self.skirt:
            self.skirt = tuple(zip(*self.skirt))
