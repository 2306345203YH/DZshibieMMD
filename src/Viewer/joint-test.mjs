// Compare dense ARDZ VMD keys to the final world directions on a real skeleton.
// node joint-test.mjs <PMX or MMD GLB> <VMD>   (without arguments, run ARXJ fixtures)
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { Quaternion, Vector3 } from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { MMDLoader } from 'three/addons/loaders/MMDLoader.js';
import { MMDParser } from 'three/addons/libs/mmdparser.module.js';
import { createRig } from './rig.js';

const parser = new MMDParser.Parser();
const fixtures = process.argv.length === 2;
const samples = '../../../ARXJ/ARCameraApp/Assets/StreamingAssets/';
async function bytes(file) {
  const data = await readFile(file);
  return data.buffer.slice(data.byteOffset, data.byteOffset + data.byteLength);
}

async function test(model, file) {
  let root, gltf;
  if (/\.pmx$/i.test(model)) {
    const pmx = parser.parsePmx(await bytes(model), true);
    pmx.materials = []; pmx.metadata.materialCount = 0;
    pmx.morphs = []; pmx.metadata.morphCount = 0;
    root = new MMDLoader().meshBuilder.build(pmx, '');
  } else {
    const data = await readFile(model);
    const json = JSON.parse(data.subarray(20, 20 + data.readUInt32LE(12)).toString());
    // Only the bone hierarchy is needed. Avoid browser texture and buffer loading.
    for (const node of json.nodes) delete node.mesh;
    for (const skin of json.skins) delete skin.inverseBindMatrices;
    delete json.animations;
    gltf = await new GLTFLoader().parseAsync(json, '');
    root = gltf.scene;
  }
  const rig = createRig(root, gltf);
  const bones = new Map();
  root.traverse(node => {
    if (node.isBone) bones.set((node.userData.name || node.name).replace(/^(.+)\.([LR])$/,
      (_, part, side) => (side === 'L' ? '左' : '右') + part), node);
  });
  const basis = new Vector3(rig.x, 1, rig.z);
  const position = name => bones.get(name).getWorldPosition(new Vector3()).multiply(basis);
  const direction = (a, b) => position(b).sub(position(a)).normalize();
  const links = [];
  for (const side of ['左', '右']) {
    const hip = ['下半身', side + '足', side + 'ひざ', side + '足首'];
    for (const [start, end, chain] of [
      ['肩', '腕', ['上半身', side + '肩']],
      ['腕', 'ひじ', ['上半身', side + '肩', side + '腕']],
      ['足首', 'つま先', hip],
      ['足首D', '足先EX', hip]
    ]) {
      if (!fixtures && (!bones.has(side + start) || !bones.has(side + end))) continue;
      links.push({ start: side + start, end: side + end, chain, rest: direction(side + start, side + end) });
    }
  }
  assert(links.length >= 4, 'Incomplete MMD arm or ankle chains');
  const raw = await bytes(file);
  const frames = [];
  for (const { frameNum, boneName, position, rotation } of parser.parseVmd(raw, false).motions) {
    frames[frameNum] ??= {};
    frames[frameNum][boneName] = [...position, ...rotation];
  }
  const clip = rig.motion(raw);
  let largest = 0;
  function verify(frame) {
    for (const link of links) {
      const expected = new Quaternion();
      for (const name of link.chain) expected.multiply(new Quaternion().fromArray(frame[name], 3).normalize());
      const angle = direction(link.start, link.end).angleTo(link.rest.clone().applyQuaternion(expected));
      largest = Math.max(angle * 180 / Math.PI, largest);
    }
  }
  for (let i = 0; i < frames.length; i++) {
    clip.seek(i / 30);
    verify(frames[i]);
  }
  for (let i = frames.length - 1; i >= 0; i -= 11) {
    clip.seek(i / 30);
    verify(frames[i]);
    rig.live(frames[i]);
    verify(frames[i]);
  }
  console.log(model, file, frames.length, 'frames, worst chain angle in degrees', largest);
  assert(largest < 0.01, 'Wrong shoulder or ankle direction');
  if (!fixtures) return;

  // A neutral key on an append bone must not suppress the source transform.
  const rotation = new Quaternion().setFromAxisAngle(new Vector3(0.2, 0.9, -0.1).normalize(), 1.1);
  const value = [0, 0, 0, ...rotation.toArray()];
  const rest = [0, 0, 0, 0, 0, 0, 1];
  for (const side of ['左', '右']) {
    rig.reset();
    const arm = direction(side + '腕', side + 'ひじ');
    const toe = direction(side + '足首D', side + '足先EX');
    rig.live({ [side + '肩P']: value, [side + '肩C']: rest, [side + '足首']: value, [side + '足首D']: rest });
    assert(arm.angleTo(direction(side + '腕', side + 'ひじ')) < 1e-5);
    assert(toe.applyQuaternion(rotation).angleTo(direction(side + '足首D', side + '足先EX')) < 1e-5);
  }
  if (gltf) return;
  for (const action of ['catcity', '极乐浄土']) {
    const old = rig.motion(await bytes(samples + 'Actions/' + action + '.vmd'));
    const errors = [];
    for (let i = 0; i < Math.floor(old.duration * 30); i += 5) {
      old.seek(i / 30);
      for (const side of ['左', '右']) {
        const ankle = side + '足首';
        const toe = direction(ankle, side + 'つま先');
        errors.push(toe.angleTo(direction(ankle, side + 'つま先ＩＫ')) * 180 / Math.PI);
      }
    }
    errors.sort((a, b) => a - b);
    const p90 = errors[Math.floor(0.9 * (errors.length - 1))];
    console.log(action, 'toe IK p90/max in degrees', p90, errors.at(-1));
    assert(p90 < 0.01 && errors.at(-1) < 19, 'Toe IK is not following the foot controller');
  }
}

if (fixtures) {
  await test('../../../ARXJ/椛暗式-星尘·公式服 ver.1.05/椛暗式-星尘 ver1.05.pmx', '../../data/outputs/motion-v2/stardust.vmd');
  await test(samples + 'Models/爱弥斯-动作选择测试-unity-mobile.glb', '../../data/outputs/motion-v2/glb/emis.vmd');
} else await test(...process.argv.slice(2));
