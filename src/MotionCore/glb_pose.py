"""Read just the GLB node transforms on machines without ARXJ."""
import json
import struct

import numpy as np
from scipy.spatial.transform import Rotation


def read_skeleton(path):
    with path.open("rb") as stream:
        magic, version, size, length, kind = struct.unpack("<4sIII4s", stream.read(20))
        if magic != b"glTF" or version != 2 or kind != b"JSON" or length > size - 20 or size != path.stat().st_size:
            raise ValueError("需要带骨骼的 GLB 2.0 或 VRM 文件")
        doc = json.loads(stream.read(length))
    nodes = doc["nodes"]
    parents = {child: i for i, node in enumerate(nodes) for child in node.get("children", [])}
    worlds = {}

    def world(index):
        if index in worlds:
            return worlds[index]
        node = nodes[index]
        if "matrix" in node:
            transform = np.array(node["matrix"], dtype=float).reshape(4, 4).T
        else:
            # glTF defines omitted translation, rotation and scale as identities.
            transform = np.eye(4)
            if "translation" in node:
                transform[:3, 3] = node["translation"]
            if "rotation" in node:
                transform[:3, :3] = Rotation.from_quat(node["rotation"]).as_matrix()
            if "scale" in node:
                transform[:3, :3] *= node["scale"]
        if index in parents:
            transform = world(parents[index]) @ transform
        worlds[index] = transform
        return transform

    return doc, [world(i) for i in range(len(nodes))]
