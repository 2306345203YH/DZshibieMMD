"""Regression checks against the supplied white-model capture and ARXJ reader."""
import json
from pathlib import Path
import runpy
import unittest

import numpy as np
from scipy.spatial.transform import Rotation

if __package__:
    from . import retarget_vmd as motion
    from .mmd_rig import ARXJ_TOOLS
else:
    import retarget_vmd as motion
    from mmd_rig import ARXJ_TOOLS


OUTPUTS = Path(__file__).resolve().parents[2] / "data/outputs"


@unittest.skipUnless((OUTPUTS / "capture-v2/motion.json").exists(), "需本地白模录像及 ARXJ 回归样本")
class MotionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.capture = json.loads((OUTPUTS / "capture-v2/motion.json").read_text(encoding="utf-8"))
        cls.first = cls.capture["frames"][0]

    def test_legacy_landmarks(self):
        old = json.loads((OUTPUTS / "white-model-capture/motion.json").read_text(encoding="utf-8"))
        samples, metadata = motion.resample(old, 0)
        self.assertTrue(metadata["legacyLandmarksRemapped"])
        np.testing.assert_allclose(samples, motion.resample(self.capture, 0)[0])

    def test_real_timestamps_and_dropouts(self):
        for rate in [12, 24, 25, 30, 50, 60]:
            frames = [dict(self.first, time=i / rate) for i in range(rate + 1)]
            samples, _ = motion.resample(dict(self.capture, frames=frames), 0)
            self.assertEqual(len(samples), 31)
        frames = [self.first, dict(self.first, time=0.05, detected=False), dict(self.first, time=1.5)]
        samples, meta = motion.resample(dict(self.capture, frames=frames), 1)
        self.assertEqual(len(samples), 46)
        self.assertEqual(meta["missingFrames"], 1)
        with self.assertRaisesRegex(ValueError, "有效"):
            motion.resample(dict(self.capture, frames=[frames[1]]), 1)

    def test_raised_right_arm(self):
        frame = self.capture["frames"][255]
        bones, reference = motion.live_bones(frame, None)
        json.dumps(bones, allow_nan=False)
        rest = reference.rig.rest
        for side, index in [("左", 11), ("右", 12)]:
            world = Rotation.identity()
            for name in ("上半身", side + "肩", side + "腕"):
                world *= Rotation.from_quat(bones[name][3:])
            actual = world.apply(rest[side + "ひじ"] - rest[side + "腕"])
            source = motion.coordinates(frame)[:, :3]
            expected = source[index + 2] - source[index]
            np.testing.assert_allclose(motion.unit(actual), motion.unit(expected), atol=1e-6)

    def test_arxj_and_pose_readback(self):
        reader = runpy.run_path(str(ARXJ_TOOLS / "validate_vmd_retarget.py"))
        tracks = reader["read_vmd"](str(OUTPUTS / "motion-v2/stardust.vmd"))
        self.assertEqual(len(tracks), 25)
        for track in tracks.values():
            self.assertEqual(len(track), 511)
            self.assertEqual(track[-1][0], 17)
        pose = motion.mmd_module("vpd")["File"]()
        pose.load(filepath=str(OUTPUTS / "motion-v2/image/stardust.vpd"))
        self.assertEqual({b.bone_name for b in pose.bones}, set(tracks))


if __name__ == "__main__":
    unittest.main()
