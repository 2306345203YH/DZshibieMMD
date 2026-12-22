import { Vector3, Quaternion } from 'three';
import { MMDLoader } from 'three/addons/loaders/MMDLoader.js';
import { MMDParser } from 'three/addons/libs/mmdparser.module.js';
import { MMDAnimationHelper } from 'three/addons/animation/MMDAnimationHelper.js';
import { CCDIKSolver } from 'three/addons/animation/CCDIKSolver.js';

const human = { 'センター': 'hips', '上半身': 'spine', '首': 'neck', '頭': 'head' };
const append = [];
for (const [jp, en] of [['左', 'left'], ['右', 'right']]) {
  for (const [part, suffix] of Object.entries({
    '肩': 'Shoulder', '腕': 'UpperArm', 'ひじ': 'LowerArm', '手首': 'Hand',
    '足': 'UpperLeg', 'ひざ': 'LowerLeg', '足首': 'Foot', 'つま先': 'Toes'
  })) human[jp + part] = en + suffix;
  for (const part of ['足', 'ひざ', '足首']) append.push([jp + part, jp + part + 'd']);
  append.push([jp + '肩p', jp + '肩c']);
}

function canonical(name) {
  return name.normalize('NFKC').toLowerCase().replace(/\s/g, '')
    .replace(/^(.+)[._-]([lr])$/, (_, part, side) => (side === 'l' ? '左' : '右') + part)
    .replace(/^([lr])[_-](.+)$/, (_, side, part) => (side === 'l' ? '左' : '右') + part);
}

function mapBones(root, gltf) {
  const map = new Map();
  const nodes = new Map();
  root.traverse(node => {
    if (node.isBone) map.set(canonical(node.userData.name || node.name), node);
    if (gltf) nodes.set(gltf.parser.associations.get(node)?.nodes, node);
  });
  if (!gltf) return map;
  const ext = gltf.parser.json.extensions;
  const vrm = ext?.VRMC_vrm?.humanoid.humanBones;
  const legacy = ext?.VRM?.humanoid.humanBones;
  for (const [key, alias] of Object.entries(human)) {
    if (map.has(key)) continue;
    const index = vrm?.[alias]?.node ?? legacy?.find(entry => entry.bone === alias)?.node;
    const joint = index === undefined ? map.get(canonical(alias)) : nodes.get(index);
    if (joint) map.set(key, joint);
  }
  if (!map.has('下半身') && map.has('センター') && (vrm || legacy || map.has('hips')))
    map.set('下半身', map.get('センター'));
  return map;
}

function bind(node) {
  const world = node.getWorldQuaternion(new Quaternion());
  return {
    node, pos: node.position.clone(), rot: node.quaternion.clone(),
    world, inverse: world.clone().invert(),
    toLocal: node.parent.matrixWorld.clone().invert().setPosition(0, 0, 0)
  };
}

// A seekable approximation for long hair, independent of previous frames.
// Preserve head yaw, counter only part of the tilt on hanging hair roots.
function hangingHair(root, head, restore) {
  if (!head) return;
  const length = head.node.getWorldPosition(new Vector3()).y * 0.23;
  if (length <= 0) return;
  const roots = [];
  for (const node of head.node.children) {
    if (!node.isBone || !/髪|髮|发|辫|馬尾|马尾|ポニー|hair|ツイン/i.test(node.name)) continue;
    const top = node.getWorldPosition(new Vector3()).y;
    let bottom = top;
    node.traverse(child => {
      if (child.isBone) bottom = Math.min(bottom, child.getWorldPosition(new Vector3()).y);
    });
    if (top - bottom < length) continue;
    const target = bind(node);
    roots.push(target);
    restore.add(target);
  }
  if (!roots.length) return;
  const down = new Vector3(0, -1, 0).applyQuaternion(head.inverse);
  const current = new Vector3();
  const tilt = new Quaternion(), amount = new Quaternion();
  return pose => {
    tilt.identity();
    for (let node = head.node; node !== root.parent; node = node.parent)
      tilt.premultiply(node.quaternion);
    current.set(0, -1, 0).applyQuaternion(tilt.invert());
    amount.identity().slerp(tilt.setFromUnitVectors(down, current), 0.82);
    for (const { node } of roots)
      if (!pose.has(canonical(node.name))) node.quaternion.premultiply(amount);
  };
}

export function createRig(root, gltf) {
  root.updateMatrixWorld(true);
  const bones = mapBones(root, gltf);
  const native = gltf?.parser.json.nodes.some(n => n.name === 'ARCameraModel');
  const unit = !gltf || native ? 1 : 0.08;
  const essential = [...Object.keys(human).filter(name => !/肩|つま先|首/.test(name)), '下半身'];
  const missing = essential.filter(name => !bones.has(name));
  const matched = essential.length - missing.length;
  if (!matched) throw new Error('模型中未找到可驱动的人体骨骼');
  const world = name => bones.get(name).getWorldPosition(new Vector3());
  const x = gltf && bones.has('左足') && bones.has('右足') && world('左足').x < world('右足').x ? -1 : 1;
  const z = gltf && bones.has('左つま先') && bones.has('左足首')
    ? (world('左つま先').z > world('左足首').z ? -1 : 1)
    : (native ? -1 : -x);
  const hips = bones.has('下半身') && bones.get('下半身') === bones.get('センター');
  const bindings = new Map([...bones].map(([key, node]) => [key, bind(node)]));
  const grants = !gltf && new MMDAnimationHelper().createGrantSolver(root);
  // MMD Tools exports these paired bones in GLB without the PMX grant rules.
  const pairs = gltf ? append.filter(([key, target]) => {
    if (!bindings.has(key) || !bindings.has(target)) return false;
    if (target.endsWith('肩c'))
      return bones.get(target).parent === bones.get(key[0] + '肩') &&
        bones.get(target).parent.parent === bones.get(key);
    return true;
  }) : [];
  const restore = new Set();
  const hair = hangingHair(root, bindings.get('頭'), restore);
  if (grants) {
    for (const grant of root.geometry.userData.MMD.grants)
      restore.add(bind(root.skeleton.bones[grant.index]));
  }

  function reset() {
    for (const target of restore) {
      target.node.position.copy(target.pos);
      target.node.quaternion.copy(target.rot);
    }
  }

  const shift = new Vector3();
  const delta = new Quaternion();
  const pelvis = new Quaternion();
  function apply(pose, ik) {
    reset();
    if (hips) {
      const lower = pose.get('下半身');
      if (lower) pelvis.fromArray(lower, 3).invert();
      else pelvis.identity();
    }
    for (const [name, value] of pose) {
      const target = bindings.get(name);
      if (!target) continue;
      restore.add(target);
      // A VRM hips joint combines the MMD centre translation and lower-body
      // rotation. MMD upper and lower bodies are siblings, VRM spine is a child.
      if (!hips || name !== '下半身') {
        shift.set(x * value[0], value[1], z * value[2]).multiplyScalar(unit).applyMatrix4(target.toLocal);
        target.node.position.copy(target.pos).add(shift);
      }
      if (hips && name === 'センター') continue;
      delta.fromArray(value, 3);
      if (hips && name === '上半身') delta.premultiply(pelvis);
      rotate(target);
    }
    // Append after authored rotations, even if the target had a frame-zero key.
    for (const [key, name] of pairs) {
      const source = pose.get(key);
      if (!source) continue;
      const target = bindings.get(name);
      restore.add(target);
      delta.fromArray(source, 3);
      if (name.endsWith('肩c')) delta.invert();
      rotate(target);
    }
    if (ik) {
      root.updateMatrixWorld(true);
      ik.update();
    }
    if (grants) grants.update();
    if (hair) hair(pose);
  }

  function rotate(target) {
    delta.set(z * delta.x, x * z * delta.y, x * delta.z, delta.w).normalize();
    target.node.quaternion.multiply(target.inverse).multiply(delta).multiply(target.world);
  }

  function motion(buffer) {
    const data = new MMDParser.Parser().parseVmd(buffer, false);
    const counts = new Map();
    for (const frame of data.motions) {
      frame.boneName = canonical(frame.boneName);
      const key = frame.boneName;
      if (bindings.has(key)) counts.set(key, counts.has(key) ? counts.get(key) + 1 : 1);
    }
    if (!counts.size) throw new Error('动作与模型之间没有匹配的骨骼');
    // Build zero-origin tracks to preserve MMD Bezier interpolation and use
    // the same rest-pose and coordinate conversion as live capture.
    const zero = new Vector3();
    const skeleton = {
      bones: Array.from(counts.keys(), name => ({ name })),
      getBoneByName: () => ({ position: zero })
    };
    const clip = new MMDLoader().animationBuilder.buildSkeletalAnimation(data, { skeleton });
    const tracks = [];
    const pose = new Map();
    for (let i = 0; i < clip.tracks.length; i += 2) {
      const pos = clip.tracks[i], rot = clip.tracks[i + 1];
      const values = new Float32Array(7);
      pose.set(pos.name.slice(7, -10), values);
      tracks.push({ pos: sampler(pos), rot: sampler(rot), values });
    }

    // Captures contain FK leg rotations and companion IK tracks. Solve IK
    // only for older PMX dances in which the knees have no animated FK keys.
    let ik;
    if (!gltf) {
      const chains = root.geometry.userData.MMD.iks.filter(chain => {
        const key = canonical(root.skeleton.bones[chain.target].name);
        // A static toe controller still inherits the rotation of the foot IK.
        if (!/^[左右](足|つま先)ik$/.test(key) || counts.get(key[0] + 'ひざ') > 1) return false;
        return counts.get(key[0] + '足ik') > 1 || counts.get(key) > 1;
      });
      for (const chain of chains)
        for (const link of chain.links) restore.add(bindings.get(canonical(root.skeleton.bones[link.index].name)));
      if (chains.length) ik = new CCDIKSolver(root, chains);
    }
    return {
      duration: clip.duration, matched: counts.size,
      seek(seconds) {
        const time = Math.fround(seconds);
        for (const track of tracks) {
          track.values.set(track.pos(time));
          track.values.set(track.rot(time), 3);
        }
        apply(pose, ik);
      }
    };
  }

  return {
    x, z, reset, motion, info: { bones: new Set(bones.values()).size, matched, missing },
    live(pose) {
      apply(new Map(Object.entries(pose).map(([name, value]) => [canonical(name), value])));
    }
  };
}

// At an exact VMD frame, use the original key rather than an approximate
// Bezier result (including at time zero and when seeking backwards).
function sampler(track) {
  const interpolant = track.createInterpolant();
  const frames = new Map();
  const stride = track.getValueSize();
  for (let i = 0; i < track.times.length; i++)
    frames.set(track.times[i], track.values.subarray(i * stride, (i + 1) * stride));
  return time => frames.get(time) ?? interpolant.evaluate(time);
}
