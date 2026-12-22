"""Shared live and offline retargeter. All output rotations are MMD local deltas."""
import numpy as np
from scipy.spatial.transform import Rotation

if __package__:
    from .mmd_rig import Rig, SIDES
else:
    from mmd_rig import Rig, SIDES


# MediaPipe PoseLandmark in ABI order, also used to recover the first ARDZ captures.
LANDMARKS = """nose left_eye_inner left_eye left_eye_outer right_eye_inner right_eye right_eye_outer
left_ear right_ear mouth_left mouth_right left_shoulder right_shoulder left_elbow right_elbow
left_wrist right_wrist left_pinky right_pinky left_index right_index left_thumb right_thumb
left_hip right_hip left_knee right_knee left_ankle right_ankle left_heel right_heel
left_foot_index right_foot_index""".split()
X, Y, Z = np.eye(3)
ZERO = np.zeros(3)
IDENTITY = Rotation.identity()


def unit(v):
    length = np.linalg.norm(v)
    if not np.isfinite(length) or length < 1e-8:
        raise ValueError("姿态或模型存在长度为零的骨骼，请检查输入")
    return v / length


def across_up(across, up):
    y = unit(up)
    z = unit(np.cross(across, y))
    return Rotation.from_matrix(np.column_stack((np.cross(y, z), y, z)))


def swing(source, desired, limit=np.pi):
    a, b = unit(source), unit(desired)
    axis = np.cross(a, b)
    mag = np.linalg.norm(axis)
    dot = a @ b
    if mag < 1e-7:
        if dot > 0:
            return IDENTITY
        axis = unit(np.cross(a, X if abs(a[0]) < 0.9 else Y))
    else:
        axis /= mag
    return Rotation.from_rotvec(axis * min(np.arctan2(mag, dot), limit))


def coordinates(frame):
    world, image = frame["worldLandmarks"], frame["landmarks"]
    # MediaPipe Y is downward, Z increases away from the lens. A front-facing
    # MMD model has its anatomical left in +X and points toward -Z.
    points = np.array([[world[name][k] for k in ("x", "y", "z", "visibility")] +
                       [image[name][k] for k in ("x", "y")] for name in LANDMARKS], dtype=float)
    points[:, 1] *= -1
    return points


def solve_leg(hip, knee, ankle, target):
    """Two-link IK, preserving the captured knee bend plane and model lengths."""
    upper = np.linalg.norm(knee - hip)
    lower = np.linalg.norm(ankle - knee)
    axis = unit(target - hip)
    length = np.clip(np.linalg.norm(target - hip), abs(upper - lower) + 1e-5, upper + lower)
    projected = (upper**2 - lower**2 + length**2) / (2 * length)
    bend = knee - hip
    bend = bend - axis * (axis @ bend)
    if np.linalg.norm(bend) < 1e-6:
        bend = np.cross(axis, X if abs(axis[0]) < 0.9 else Y)
    knee = hip + axis * projected + unit(bend) * np.sqrt(max(0, upper**2 - projected**2))
    return knee, hip + axis * length


class BodyMotion:
    def __init__(self, rig, scale=17.0, yaw=0, foot_lock=True, aspect=16/9):
        self.rig = rig
        self.scale = rig.leg * scale / 17.0
        self.yaw = Rotation.from_euler("y", yaw, degrees=True)
        self.foot_lock = foot_lock
        self.aspect = aspect
        self.initial_center = None
        self.last_foot = {}
        self.contacts = {}
        self.locked_frames = {"左": 0, "右": 0}
        self.last_dir = {}
        self.last_arm = {}
        self.last_sole = {}
        self.last_axes = {}

    def body_axis(self, points, left):
        """A live frame has no future samples to bridge a transient tracking swap."""
        measured = points[left, :3] - points[left + 1, :3]
        previous = self.last_axes.get(left)
        if previous is not None:
            if np.linalg.norm(measured) < 0.04:
                return previous
            turn = swing(previous, measured)
            if turn.magnitude() > np.pi / 3:
                measured = (turn ** ((np.pi / 3) / turn.magnitude())).apply(previous)
        self.last_axes[left] = measured
        return measured

    def direction(self, points, start, end, expected):
        """Do not normalize a collapsed segment into a full-size reversed limb."""
        delta = points[end, :3] - points[start, :3]
        length = np.linalg.norm(delta)
        previous = self.last_dir.get((start, end))
        if previous is None:
            direction = unit(delta)
        elif length < 1e-6:
            direction = previous
        else:
            visible = min(points[start, 3], points[end, 3])
            quality = min(length / expected, (visible + 0.1) / 0.38, 1)
            turn = swing(previous, delta)
            # Preserve normal movement, even for the farther, less visible arm.
            limit = np.radians(10 + 28 * quality)
            if turn.magnitude() > limit:
                turn = turn ** (limit / turn.magnitude())
            direction = turn.apply(previous)
        self.last_dir[start, end] = direction
        return direction

    def shoulder(self, jp, sign, upper, target, measured):
        """Distribute reach between the clavicle and humerus in chest space."""
        if jp + "肩" not in self.rig.rest:
            return IDENTITY
        direction = unit(target)
        neutral = unit(upper)
        # The chest basis already contains the horizontal shoulder line.
        # Elevation about Z and protraction about Y are opposite on each side.
        raise_arm = np.arcsin(np.clip(direction[1], -1, 1)) - np.arcsin(neutral[1])
        shrug = np.arcsin(np.clip(unit(measured)[1], -1, 1))
        lift = np.clip(0.21 * raise_arm + 0.6 * shrug, -0.22, 0.55)
        reach = (neutral[2] - direction[2]) * 0.33 + 0.14 * max(0, -sign * direction[0])
        return Rotation.from_rotvec(sign * (Z * lift + Y * reach))

    def foot(self, jp, points, k, pelvis):
        """Heel-to-toe defines the sole. The heel-to-ankle vector resolves roll."""
        rest = self.rig.rest
        heel = points[k + 2, :3]
        forward = points[k + 4, :3] - heel
        rise = points[k, :3] - heel
        previous = self.last_sole.get(jp)
        length = np.linalg.norm(forward)
        if length < 1e-6:
            if previous is not None:
                return previous
            raise ValueError("首帧无法分辨脚跟与脚尖，请检查脚部遮挡")
        horizontal = np.hypot(forward[0], forward[2])
        pitch = np.arctan2(forward[1], horizontal)
        # At full pointe, the projected toes coincide with the heel.
        # Use the ankle above the sole to disambiguate the heading.
        axis = forward if horizontal > 0.18 * length else -np.sign(pitch) * rise
        right = pelvis.apply(X)
        yaw = np.arctan2(-right[2], right[0])
        heading = np.arctan2(-axis[0], -axis[2]) - yaw
        heading = np.arctan2(np.sin(heading), np.cos(heading))
        # Reject an apparent backwards shoe when heel and toes merge
        # in projection. Do this in the turning body frame, not world axes.
        quality = min(points[k + 2, 3], points[k + 4, 3], points[k, 3])
        reliable = min(1, length / 0.065, quality / 0.5)
        heading *= reliable * np.clip((np.pi - abs(heading)) / 1.45, 0, 1)
        heading += yaw
        pitch = np.clip(pitch * reliable, -1.43, 0.65)
        sole = Rotation.from_euler("YX", [heading, pitch])
        normal = sole.inv().apply(rise)
        roll = np.arctan2(-normal[0], max(0, normal[1]))
        # Three nearly collinear points cannot give a reliable bank angle.
        roll = np.clip(roll, -0.37, 0.37) * np.clip(normal[1] / 0.05, 0, 1) * quality
        sole = sole * Rotation.from_rotvec(Z * roll)
        # Keep the shoe's rest pitch (including high heels) and compensate
        # the actual toe-out of this model rather than assuming a straight foot.
        for name in ("つま先", "足先EX", "つま先ＩＫ"):
            if jp + name in rest:
                toe = rest[jp + name] - rest[jp + "足首"]
                if np.hypot(toe[0], toe[2]) > 1e-6:
                    sole *= Rotation.from_rotvec(Y * -np.arctan2(-toe[0], -toe[2]))
                    break
        if previous is not None:
            delta = previous.inv() * sole
            limit = np.radians(17 + reliable * 11)
            if delta.magnitude() > limit:
                sole = previous * (delta ** (limit / delta.magnitude()))
        self.last_sole[jp] = sole
        return sole

    def clear_arm(self, start, delta, chest, weight, wrist=False):
        """Allow for a wide PMX skirt when the hands meet in front of the waist."""
        size = self.rig.half_span
        length = np.linalg.norm(delta)
        initial = delta
        center = self.rig.rest["上半身"] - self.rig.shoulders
        for _ in range(3):
            end = start + delta
            point = chest.apply(end - center) + center
            shell = np.interp(point[1], *self.rig.skirt, right=0)
            if shell == 0:
                break
            offset = np.linalg.norm(end[[0, 2]]) - np.linalg.norm(point[[0, 2]])
            radius = shell + size * (0.58 if wrist else 0.32) + offset
            if np.linalg.norm(end[[0, 2]]) >= radius:
                break
            end[2] = -np.sqrt(max(0, radius**2 - end[0]**2))
            delta = unit(end - start) * length
        turn = swing(initial, delta, limit=np.radians(36))
        return (turn ** weight).apply(initial)

    def project(self, points, ground=None):
        rest = self.rig.rest
        positions = points[:, :3]
        shoulders = (positions[11] + positions[12]) / 2
        hip = (positions[23] + positions[24]) / 2
        shoulder_axis = self.body_axis(points, 11)
        chest = across_up(shoulder_axis, shoulders - hip)
        pelvis_x = unit(self.body_axis(points, 23))
        pelvis = across_up(pelvis_x, Y - pelvis_x * pelvis_x[1]) if "下半身" in rest else IDENTITY
        ears = (positions[7] + positions[8]) / 2
        across = positions[7] - positions[8]
        # The neck-to-ear direction overestimates pitch when the subject
        # leans or looks down. Orient from the actual nose/ear face plane.
        face = across_up(across, np.cross(ears - positions[0], across))
        face_delta = (chest.inv() * face).as_rotvec()
        head = chest * Rotation.from_rotvec(face_delta * [0.85, 0.9, 0.58])
        neck = (chest.inv() * head) ** 0.45 if "首" in rest else IDENTITY

        result = {}

        def put(name, rotation, indices, translation=ZERO):
            output = self.rig.ik_names.get(name, name)
            result[output] = (translation, rotation.as_quat(), float(np.mean(points[indices, 3])))

        put("全ての親", IDENTITY, [23, 24])
        put("腰", IDENTITY, [23, 24])
        put("下半身", self.yaw * pelvis, [23, 24])
        put("上半身", self.yaw * chest, [11, 12, 23, 24])
        put("首", neck, [7, 8, 11, 12])
        put("頭", (chest * neck).inv() * head, [7, 8, 0])

        # Image-space hip travel supplies horizontal root motion. The 3D hip
        # midpoint is the origin of every MediaPipe world frame, not a track.
        center = points[23:25, 4:].mean(axis=0)
        if self.initial_center is None:
            self.initial_center = center
            self.screen_leg = np.mean([np.linalg.norm((points[i, 4:] - points[i+2, 4:]) *
                                                     [self.aspect, 1]) for i in range(23, 27)]) * 2
            if self.screen_leg < 1e-5:
                raise ValueError("图片中腿部投影过短，无法估计位移比例")
        horizontal = (center[0] - self.initial_center[0]) * self.aspect * self.scale / self.screen_leg
        separation = np.linalg.norm((points[15, 4:] - points[16, 4:]) * [self.aspect, 1])
        together = np.clip(1.3 - 6 * separation / self.screen_leg, 0, 1)
        legs = []
        for index, (_, jp, sign) in enumerate(SIDES):
            a, b, c = 11 + index, 13 + index, 15 + index
            upper, lower = rest[jp + "ひじ"] - rest[jp + "腕"], rest[jp + "手首"] - rest[jp + "ひじ"]
            arm_target = chest.inv().apply(self.direction(points, a, b, 0.17)) * np.linalg.norm(upper)
            forearm = chest.inv().apply(self.direction(points, b, c, 0.15)) * np.linalg.norm(lower)
            shoulder = self.shoulder(jp, sign, upper, arm_target, chest.inv().apply(sign * shoulder_axis))
            put(jp + "肩", shoulder, [a, b])
            # Align from the lateral axis, then remove the actual A-pose angle.
            # This keeps the swing singularity outside normal overhead poses.
            if self.rig.skirt and together:
                start = rest[jp + "腕"] - self.rig.shoulders
                if jp + "肩" in rest:
                    clavicle = rest[jp + "腕"] - rest[jp + "肩"]
                    start += shoulder.apply(clavicle) - clavicle
                wrist = start + arm_target + forearm
                weight = together * np.clip(-wrist[1] / self.rig.half_span - 1.5, 0, 1)
                arm_target = self.clear_arm(start, arm_target, chest, weight)
                forearm = self.clear_arm(start + arm_target, forearm, chest, weight, wrist=True)
            target = shoulder.inv().apply(arm_target)
            arm = swing(sign * X, target) * swing(upper, sign * X)
            if jp in self.last_arm:
                # Transport the last orientation when the arm crosses the
                # opposite shoulder and shortest-arc twist is ill-conditioned.
                previous = self.last_arm[jp]
                aligned = swing(previous.apply(upper), target) * previous
                twist = aligned.inv() * arm
                if twist.magnitude() > 0.35:
                    arm = aligned * (twist ** (0.35 / twist.magnitude()))
            self.last_arm[jp] = arm
            put(jp + "腕", arm, [a, b])
            parent = shoulder * arm
            elbow = swing(lower, parent.inv().apply(forearm))
            put(jp + "ひじ", elbow, [b, c])
            hand = (positions[17 + index] + positions[19 + index]) / 2 - positions[c]
            palm = rest[jp + "中指１"] - rest[jp + "手首"] if jp + "中指１" in rest else lower
            wrist = swing(palm, (chest * parent * elbow).inv().apply(hand), 1.15)
            put(jp + "手首", wrist, [c, 17 + index, 19 + index])

            i, j, k = 23 + index, 25 + index, 27 + index
            femur = rest[jp + "ひざ"] - rest[jp + "足"]
            tibia = rest[jp + "足首"] - rest[jp + "ひざ"]
            root = self.rig.mid_hip + horizontal * X + pelvis.apply(rest[jp + "足"] - self.rig.mid_hip)
            knee = root + self.direction(points, i, j, 0.25) * np.linalg.norm(femur)
            ankle = knee + self.direction(points, j, k, 0.25) * np.linalg.norm(tibia)
            legs.append((jp, i, j, k, root, knee, ankle, femur, tibia))

        floor = min(ankle[1] - rest[jp + "足首"][1] for jp, _, _, _, _, _, ankle, _, _ in legs)
        rise = 0
        if ground is not None:
            # Only add airborne travel when both image-space feet leave the floor.
            rise = max(0, (ground - max(points[27:29, 5])) / self.screen_leg - 0.07) * self.scale
        vertical = Y * (rise - floor)
        pivot = rest["下半身"] if "下半身" in rest else self.rig.mid_hip
        delta = horizontal * X + vertical + (self.rig.mid_hip - pivot) - pelvis.apply(self.rig.mid_hip - pivot)
        put("センター", IDENTITY, [23, 24], self.yaw.apply(delta))

        for jp, i, j, k, root, knee, ankle, femur, tibia in legs:
            root, knee, ankle = root + vertical, knee + vertical, ankle + vertical
            if self.foot_lock:
                foot = points[k, 4:]
                still = jp in self.last_foot and np.linalg.norm((foot - self.last_foot[jp]) * [self.aspect, 1]) < self.screen_leg * 0.022
                contact = ankle[1] - rest[jp + "足首"][1] < self.rig.leg * 0.045
                self.last_foot[jp] = foot
                if still and contact:
                    anchor = self.contacts.setdefault(jp, ankle.copy())
                    if np.linalg.norm(anchor - ankle) < self.rig.leg * 0.11:
                        knee, ankle = solve_leg(root, knee, ankle, anchor)
                        self.locked_frames[jp] += 1
                    else:
                        self.contacts.pop(jp)
                else:
                    self.contacts.pop(jp, None)
            thigh = swing(femur, pelvis.inv().apply(knee - root))
            lower_parent = pelvis * thigh
            shin = swing(tibia, lower_parent.inv().apply(ankle - knee))
            put(jp + "足", thigh, [i, j])
            put(jp + "ひざ", shin, [j, k])
            foot_global = self.foot(jp, points, k, pelvis)
            put(jp + "足首", (lower_parent * shin).inv() * foot_global, [k, k + 2, k + 4])
            put(jp + "足先EX", IDENTITY, [k, k + 4])
            world_ankle = self.rig.mid_hip + self.yaw.apply(ankle - self.rig.mid_hip)
            ik = jp + "足ＩＫ"
            if ik in rest:
                put(ik, self.yaw * foot_global, [j, k], world_ankle - rest[ik])
        return result


def live_bones(frame, reference):
    if not isinstance(reference, BodyMotion):
        options = {} if reference is None else reference
        reference = BodyMotion(Rig(options.get("model")), options.get("scale", 17.0),
                               options.get("yaw", 0), options.get("footLock", True),
                               options.get("aspect", 16/9))
    pose = reference.project(coordinates(frame))
    return {name: np.r_[p, q].tolist() for name, (p, q, _) in pose.items()}, reference
