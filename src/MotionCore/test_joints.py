"""Joint regressions using a synthetic 33-point skeleton, no model files needed."""
import unittest

import numpy as np
from scipy.spatial.transform import Rotation

from .body_motion import BodyMotion, Rig, SIDES, X, Y, Z, unit
from .retarget_vmd import repair_segments, repair_turns


def dancer(turn=0, foot_turn=0, pitch=0, roll=0):
    points = np.zeros((33, 6))
    points[:, 3] = 1
    points[0, :3] = [0, .7, -.12]
    for index, (_, _, side) in enumerate(SIDES):
        p = points[index:, :3]
        p[7] = [.09 * side, .7, 0]
        p[11] = [.2 * side, .5, 0]
        p[13] = p[11] + [.22 * side, -.13, -.05]
        p[15] = p[13] + [.18 * side, -.1, -.1]
        p[17] = p[19] = p[15] + [.04 * side, -.02, -.04]
        p[23] = [.11 * side, 0, 0]
        p[25] = p[23] + [0, -.4, -.04]
        p[27] = p[25] + [0, -.4, .04]
        shoe = Rotation.from_euler("YXZ", [foot_turn * side, pitch, roll * side], degrees=True)
        p[29] = p[27] + shoe.apply([0, -.08, .03])
        p[31] = p[29] + shoe.apply([0, 0, -.19])
    points[:, :3] = Rotation.from_euler("y", turn, degrees=True).apply(points[:, :3])
    points[:, 4:] = points[:, :2] * [.4, -.4] + .5
    return points


def chain(frame, *bones):
    rot = Rotation.identity()
    for bone in bones:
        rot *= Rotation.from_quat(frame[bone][1])
    return rot


class JointTests(unittest.TestCase):
    def test_foot_orientation_and_fk_agree_in_back_view(self):
        for heading in [-155, 0, 170]:
            frame = BodyMotion(Rig(), yaw=65).project(dancer(heading, 58, -40, 14))
            for _, jp, side in SIDES:
                expected = Rotation.from_euler("YXZ", [heading + 65 + side * 58, -40, 14 * side], degrees=True)
                fk = chain(frame, "下半身", jp + "足", jp + "ひざ", jp + "足首")
                ik = chain(frame, jp + "足ＩＫ")
                np.testing.assert_allclose(fk.as_matrix(), expected.as_matrix(), atol=1e-6)
                np.testing.assert_allclose(ik.as_matrix(), fk.as_matrix(), atol=1e-6)

    def test_full_turn_survives_temporary_tracking_swap(self):
        for sign in [-1, 1]:
            angles = np.arange(0, 361, 12) * sign
            poses = np.array([dancer(angle) for angle in angles])
            poses[10:21, :, :3] *= .05
            self.assertEqual(repair_turns(poses), 11)
            body = BodyMotion(Rig())
            frames = [body.project(p) for p in poses]
            for key in ("上半身", "下半身", "左足ＩＫ", "右足ＩＫ"):
                front = np.array([chain(frame, key).apply(-Z) for frame in frames])
                yaw = np.unwrap(np.arctan2(-front[:, 0], -front[:, 2]))
                np.testing.assert_allclose(np.degrees(yaw), angles, atol=1e-5)

    def test_shoulders_reach_and_lift_without_double_rotation(self):
        for target in (-Z, Y, Z):
            pose = dancer()
            for index in (0, 1):
                pose[13 + index, :3] = pose[11 + index, :3] + .24 * target
            rig = Rig()
            frame = BodyMotion(rig).project(pose)
            for _, jp, sign in SIDES:
                shoulder = chain(frame, jp + "肩")
                self.assertGreater(shoulder.apply(X * sign) @ target, .12)
                arm = chain(frame, "上半身", jp + "肩", jp + "腕")
                axis = rig.rest[jp + "ひじ"] - rig.rest[jp + "腕"]
                np.testing.assert_allclose(unit(arm.apply(axis)), target, atol=1e-6)

    def test_local_segment_collapse_and_low_confidence_heel(self):
        poses = np.array([dancer(a) for a in range(0, 90, 10)])
        expected = poses[4].copy()
        poses[4, 13, :3] = poses[4, 11, :3]
        self.assertEqual(repair_segments(poses), 1)
        np.testing.assert_allclose(poses[4], expected, atol=1e-6)
        body = BodyMotion(Rig())
        before = body.project(dancer())
        lost = dancer()
        lost[31, :3] = lost[29, :3]
        lost[29:32, 3] = 0
        lost[11:13, :3] = lost[11:13, :3].mean(axis=0)
        lost[23:25, :3] = lost[23:25, :3].mean(axis=0)
        after = body.project(lost)
        np.testing.assert_allclose(before["左足ＩＫ"][1], after["左足ＩＫ"][1])
        for name in ("上半身", "下半身"):
            np.testing.assert_allclose(before[name][1], after[name][1])


if __name__ == "__main__":
    unittest.main()
