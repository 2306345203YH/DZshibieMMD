import {
  Box3, Vector3, WebGLRenderer, OrthographicCamera, Scene, Group,
  HemisphereLight, DirectionalLight, GridHelper, LoadingManager
} from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { MMDLoader } from 'three/addons/loaders/MMDLoader.js';
import { MMDParser } from 'three/addons/libs/mmdparser.module.js';
import { createRig } from './rig.js';

const stage = document.querySelector('#stage');
const renderer = new WebGLRenderer({ antialias: true, alpha: true });
renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
stage.append(renderer.domElement);
const scene = new Scene();
const camera = new OrthographicCamera(-1, 1, 1, -1, 0.01, 1000);
const orbit = new OrbitControls(camera, renderer.domElement);
orbit.minZoom = 0.2;
orbit.maxZoom = 10;
orbit.minPolarAngle = 0.03;
orbit.maxPolarAngle = Math.PI - 0.03;
const sun = new DirectionalLight(0xffffff, 1.65);
sun.position.set(4, 7, 6);
const grid = new GridHelper(8, 64, 0x9bb3d0, 0xb0c5df);
grid.material.transparent = true;
grid.material.opacity = 0.35;
grid.material.depthWrite = false;
const sky = new HemisphereLight(0xffffff, 0xe1edff, 2.1);
scene.add(grid, sun, sky);

let request = 0;
function draw() {
  if (!request) request = requestAnimationFrame(() => {
    request = 0;
    renderer.render(scene, camera);
  });
}
orbit.addEventListener('change', draw);

const center = new Vector3(0, 0.5, 0);
const size = new Vector3(1, 1, 1);
function resize() {
  const { clientWidth: w, clientHeight: h } = stage;
  if (!w || !h) return;
  renderer.setSize(w, h, false);
  const aspect = w / h;
  const half = Math.max(size.y * 0.61, size.x * 0.57 / aspect);
  camera.left = -half * aspect;
  camera.right = half * aspect;
  camera.top = half;
  camera.bottom = -half;
  camera.updateProjectionMatrix();
  draw();
}
new ResizeObserver(resize).observe(stage);

function setView(yawDegrees) {
  const yaw = yawDegrees * Math.PI / 180;
  camera.position.set(Math.sin(yaw), 0.08, Math.cos(yaw)).multiplyScalar(3 * size.y).add(center);
  orbit.target.copy(center);
  orbit.update();
  draw();
}
function setScale(multiplier) {
  camera.zoom = multiplier;
  camera.updateProjectionMatrix();
  draw();
}
function resetView() {
  setScale(1);
  setView(0);
  resize();
}
resetView();

async function read(url) {
  const response = await fetch(url, { cache: 'no-store' });
  if (!response.ok) throw new Error('读取文件失败 HTTP ' + response.status);
  return response.arrayBuffer();
}

function dispose(group) {
  group.removeFromParent();
  const resources = new Set();
  group.traverse(node => {
    if (!node.isMesh) return;
    resources.add(node.geometry);
    if (node.skeleton) resources.add(node.skeleton);
    for (const material of [node.material].flat()) {
      resources.add(material);
      for (const value of Object.values(material)) if (value?.isTexture) resources.add(value);
    }
  });
  for (const item of resources) {
    if (item.image instanceof ImageBitmap) item.image.close();
    item.dispose();
  }
}

let model, clip, generation = 0, motionId = 0;

async function loadModel(url) {
  const token = ++generation;
  const base = new URL('.', url).href;
  const ext = new URL(url).pathname.split('.').pop().toLowerCase();
  const buffer = await read(url);
  const manager = new LoadingManager();
  const missingTextures = [];
  manager.onError = path => missingTextures.push(path);
  manager.setURLModifier(path => {
    if (/^(data|blob):/.test(path)) return path;
    const resolved = new URL(path.replaceAll('\\', '/').replaceAll('#', '%23'), base);
    if (!resolved.href.startsWith(base)) throw new Error('贴图路径在模型目录以外');
    resolved.searchParams.set('v', token);
    return resolved.href;
  });

  let root, gltf;
  if (ext === 'glb' || ext === 'vrm') {
    gltf = await new GLTFLoader(manager).parseAsync(buffer, base);
    root = gltf.scene;
  } else if (ext === 'pmx' || ext === 'pmd') {
    const parser = new MMDParser.Parser();
    const data = ext === 'pmx' ? parser.parsePmx(buffer, true) : parser.parsePmd(buffer, true);
    // This viewer plays skeletal capture only. Do not allocate a full vertex
    // target per facial expression on high-poly MMD models.
    data.morphs = [];
    data.metadata.morphCount = 0;
    const loaded = new Promise(resolve => { manager.onLoad = resolve; });
    manager.itemStart(url);
    const builder = new MMDLoader(manager).meshBuilder;
    // Use a per-fragment alpha test, avoiding a full texture readback for
    // each material and incorrect depth sorting on cutout hair and skirts.
    builder.materialBuilder._checkImageTransparency = () => {};
    root = builder.build(data, base);
    manager.itemEnd(url);
    await loaded;
    for (const material of root.material) {
      material.alphaTest = 0.35;
      material.visible = material.opacity > 0;
      material.transparent = material.opacity < 1;
      if (material.map && !material.map.image) material.map = null;
    }
  } else throw new Error('请选择 PMX、PMD、GLB 或 VRM 模型');
  if (token !== generation) {
    dispose(root);
    throw new Error('已切换模型');
  }

  root.traverse(node => {
    if (!node.isMesh) return;
    node.frustumCulled = false;
    node.geometry.morphAttributes = {};
    delete node.morphTargetInfluences;
    delete node.morphTargetDictionary;
  });
  const rig = createRig(root, gltf);
  const group = new Group();
  group.scale.set(rig.x, 1, -rig.z);
  group.add(root);
  group.updateMatrixWorld(true);
  const bounds = new Box3().setFromObject(group, true);
  if (bounds.isEmpty()) throw new Error('模型没有可显示的网格');
  bounds.getSize(size);
  bounds.getCenter(center);
  grid.scale.setScalar(size.y);
  grid.position.set(center.x, bounds.min.y, center.z);
  if (model) dispose(model.group);
  sun.intensity = gltf ? 1.1 : 1.65;
  sky.intensity = gltf ? 1.68 : 2.1;
  scene.add(group);
  model = { group, rig };
  clip = undefined;
  resetView();
  if (!matchMedia('(prefers-reduced-motion: reduce)').matches)
    renderer.domElement.animate([{ opacity: 0, transform: 'scale(.985)' }, { opacity: 1, transform: 'none' }],
      { duration: 220, easing: 'ease-out' });
  return { ...rig.info, missingTextures };
}

function currentRig() {
  if (!model) throw new Error('请先加载模型');
  return model.rig;
}
async function loadMotion(url) {
  const rig = currentRig();
  const id = ++motionId;
  const buffer = await read(url);
  if (id !== motionId || rig !== currentRig()) throw new Error('已切换动作或模型');
  clip = rig.motion(buffer);
  seek(0);
  return { duration: clip.duration, matched: clip.matched };
}
function seek(seconds) {
  if (!clip) throw new Error('请先加载动作');
  clip.seek(seconds);
  draw();
}
function live(pose) {
  currentRig().live(pose);
  draw();
}
function resetPose() {
  currentRig().reset();
  draw();
}

window.studio = { loadModel, loadMotion, seek, live, resetView, resetPose, setView, setScale };
