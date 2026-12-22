// Offline integration check against local ARXJ assets and ARDZ captures.
// npm test (Chrome on Windows, no server and no external model downloads).
import { chromium } from 'playwright-core';
import { MMDParser } from 'three/addons/libs/mmdparser.module.js';
import { PNG } from 'pngjs';
import assert from 'node:assert/strict';
import path from 'node:path';
import { readFile } from 'node:fs/promises';

const arxj = path.resolve('../../../ARXJ');
const samples = path.join(arxj, 'ARCameraApp/Assets/StreamingAssets');
const outputs = path.resolve('../../data/outputs/motion-v2');
const pmx = path.join(arxj, '椛暗式-星尘·公式服 ver.1.05/椛暗式-星尘 ver1.05.pmx');
const glb = path.join(samples, 'Models/爱弥斯-动作选择测试-unity-mobile.glb');
const folders = { viewer: path.resolve('dist') };
const browser = await chromium.launch({ channel: 'chrome', args: ['--enable-unsafe-swiftshader'] });

function difference(a, b) {
  let changed = 0;
  for (let i = 0; i < a.length; i += 4) {
    if (Math.max(...[0, 1, 2].map(j => Math.abs(a[i+j] - b[i+j]))) > 8) changed++;
  }
  return 4 * changed / a.length;
}

try {
  const page = await browser.newPage({ viewport: { width: 560, height: 740 }, reducedMotion: 'reduce' });
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  page.on('console', m => { if (m.type() === 'error') errors.push(m.text()); });
  await page.route('**/*', route => {
    const url = new URL(route.request().url());
    const folder = folders[url.hostname.split('.')[0]];
    if (!folder || !url.hostname.endsWith('.ardz.local')) return route.abort();
    const file = path.join(folder, decodeURIComponent(url.pathname));
    if (!file.startsWith(folder + path.sep)) return route.abort();
    return route.fulfill({ path: file, headers: { 'Access-Control-Allow-Origin': '*', 'Cache-Control': 'no-store' } });
  });
  await page.goto('https://viewer.ardz.local/index.html');

  async function screenshot(label) {
    await page.evaluate(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => done()))));
    const buffer = await page.screenshot({ path: 'output/playwright/' + label + '.png' });
    return PNG.sync.read(buffer).data;
  }
  async function load(kind, file) {
    folders[kind] = path.dirname(file);
    const url = 'https://' + kind + '.ardz.local/' + encodeURIComponent(path.basename(file));
    const report = await page.evaluate(({ kind, url }) =>
      kind === 'motion' ? studio.loadMotion(url) : studio.loadModel(url), { kind, url });
    console.log(path.basename(file), report);
    return report;
  }

  for (const model of [pmx, glb]) {
    const ext = path.extname(model).slice(1);
    const motion = path.join(outputs, model === pmx ? 'stardust.vmd' : 'glb/emis.vmd');
    const info = await load('model', model);
    assert.deepEqual(info.missing, []);
    assert.deepEqual(info.missingTextures, []);
    const rest = await screenshot(ext + '-rest');
    const clip = await load('motion', motion);
    assert.equal(clip.duration, 17);
    assert.equal(clip.matched, 25);
    const begin = await screenshot(ext + '-start');
    assert(difference(rest, begin) > 0.04);
    for (const sec of [3, 7.5, 13.5]) {
      await page.evaluate(t => studio.seek(t), sec);
      assert(difference(begin, await screenshot(ext + '-' + sec)) > 0.04);
    }
    await page.evaluate(() => studio.seek(0));
    const rewind = difference(begin, await screenshot(ext + '-rewind'));
    console.log('rewind changed pixel fraction', rewind);
    assert(rewind < 0.002);

    const raw = await readFile(motion);
    const frames = new MMDParser.Parser().parseVmd(raw.buffer.slice(raw.byteOffset, raw.byteOffset + raw.byteLength), false);
    const live = Object.fromEntries(frames.motions.filter(f => f.frameNum === 0)
      .map(f => [f.boneName, [...f.position, ...f.rotation]]));
    await page.evaluate(pose => studio.live(pose), live);
    assert(difference(begin, await screenshot(ext + '-live')) < 0.002);
    await page.evaluate(() => studio.resetPose());
    assert(difference(rest, await screenshot(ext + '-reset')) < 0.002);
    await page.evaluate(() => { studio.setView(90); studio.setScale(1.5); document.querySelector('#stage').style.width = '50%'; });
    assert(difference(rest, await screenshot(ext + '-profile')) > 0.04);
    await page.evaluate(() => { studio.resetView(); document.querySelector('#stage').style.width = '100%'; });

    if (model === pmx) {
      const still = await load('motion', path.join(outputs, 'image/stardust.vmd'));
      assert.equal(still.duration, 0);
      assert(difference(rest, await screenshot('still')) > 0.04);
      for (const action of ['catcity', 'kyun', '极乐浄土']) {
        const report = await load('motion', path.join(samples, 'Actions', action + '.vmd'));
        assert(report.duration > 3 && report.matched > 0);
        await page.evaluate(() => studio.seek(3));
        assert(difference(rest, await screenshot(action)) > 0.04);
      }
    }
  }
  assert.deepEqual(errors, []);
} finally {
  await browser.close();
}
