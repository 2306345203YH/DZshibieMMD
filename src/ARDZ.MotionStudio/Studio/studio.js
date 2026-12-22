'use strict'
const $ = id => document.getElementById(id)
const all = selector => document.querySelectorAll(selector)
const video = $('video')
const bridge = window.chrome.webview
const pending = new Map()
let sequence = 0
let model, rig, source, result, motion, applied, capturedMirror, view = 'both'
let busy = false, operation, recording = false, overlay = false, rest = false, resume = false
let noticeTimer, tick, mediaReady = false
const icon = name => '<svg class="ico" aria-hidden="true"><use href="icons.svg#' + name + '"/></svg>'
const label = (id, name, title = '') => $(id).innerHTML = icon(name) + title
for (const element of all('[data-i]')) element.insertAdjacentHTML('afterbegin', icon(element.dataset.i))
$('viewport').append($('stage'))

function request(cmd, args = {}) {
  const id = ++sequence
  return new Promise((resolve, reject) => {
    pending.set(id, {resolve, reject})
    bridge.postMessage({cmd, id, ...args})
  })
}
function progress(text, percent) {
  $('status').textContent = text
  $('progress').hidden = percent === undefined
  if (percent !== undefined) $('progress').firstChild.style.transform = 'scaleX(' + percent / 100 + ')'
}
function notice(message, error = false) {
  clearTimeout(noticeTimer)
  $('notice').hidden = false
  $('notice').classList.toggle('error', error)
  $('notice').firstChild.textContent = message
  if (!error) noticeTimer = setTimeout(() => $('notice').hidden = true, 4200)
}
$('notice').lastChild.onclick = () => $('notice').hidden = true
bridge.addEventListener('message', ({data}) => {
  if (data.type === 'live') {
    const frame = data.data
    if (!recording) return
    $('video').hidden = $('empty').hidden = true
    $('still').hidden = false
    $('still').src = 'data:image/jpeg;base64,' + frame.jpeg
    if (frame.pose) studio.live(frame.pose)
    progress('录制中  ' + clock(frame.time) + '  ·  第 ' + frame.frame + ' 帧')
  } else if (data.type === 'progress') {
    progress(data.text, data.value)
    if (data.value === 91) { recording = false; operation = 'run'; refresh() }
  } else {
    const promise = pending.get(data.id)
    pending.delete(data.id)
    if (data.error) promise.reject(new Error(data.error))
    else promise.resolve(data.value)
  }
})

const settings = () => ({
  scale: $('scale').valueAsNumber, smooth: $('smooth').valueAsNumber, yaw: $('yaw').valueAsNumber,
  lock: $('lock').checked, mirror: $('mirror').checked, unity: $('unity').checked
})
function range(el) {
  el.style.setProperty('--position', (el.valueAsNumber - Number(el.min)) * 100 / (Number(el.max) - Number(el.min)) + '%')
}
function controls() {
  for (const id of ['smooth', 'scale', 'yaw']) {
    const el = $(id)
    range(el)
    el.previousElementSibling.querySelector('output').value =
      id === 'scale' ? Math.round(el.valueAsNumber * 100) + '%' : id === 'yaw' ? el.value + '°' : ['关','轻微','标准','较强','强'][el.valueAsNumber]
  }
}
for (const field of all('aside input')) field.oninput = () => { controls(); refresh() }

function refresh() {
  for (const field of all('aside input,header button,#model,#source,#camera,#views button,#bones,#rest')) field.disabled = busy
  const still = !source || source.image
  const playable = !busy && !still && mediaReady
  for (const el of all('.controls button,#speed,#seek')) el.disabled = !playable
  $('export').disabled = $('folder').disabled = busy || !result
  document.querySelector('[data-format="vpd"]').hidden = !result?.hasPose
  document.querySelector('[data-view="overlay"]').disabled = $('bones').disabled = busy || !result
  $('rest').disabled = busy || !motion
  $('rest').classList.toggle('selected', rest)
  $('home').disabled = !rig
  $('fit').disabled = !source || recording
  $('camera').disabled = busy || !rig
  $('modelEmpty').hidden = !!rig
  $('stage').hidden = !rig
  for (const [id, file] of [['model',model],['source',source]]) {
    $(id).querySelector('span').textContent = file ? (id === 'source' && result ? result.name : file.name) :
      id === 'source' ? '选择图片或视频' : '选择模型文件'
    if (file) $(id).title = file.path
    else $(id).removeAttribute('title')
  }
  $('summary').hidden = !result
  if (result) {
    const {summary, report} = result
    $('count').textContent = summary.detectedFrames + ' / ' + summary.processedFrames
    $('score').textContent = Math.round(100 * summary.meanScore) + '%'
    $('tracks').textContent = (motion ? motion.matched : '—') + ' / ' + report.vmd.uniqueBones
    const warnings = []
    if (report.mapping.missing.length) warnings.push('缺失骨骼  ' + report.mapping.missing.join('、'))
    if (rig?.missingTextures.length) warnings.push('缺少 ' + rig.missingTextures.length + ' 张贴图，请检查模型目录')
    if (report.quality.status !== 'ok') warnings.push(...report.quality.notes)
    $('diagnosis').textContent = warnings.join('  ')
  }
  const canStop = operation === 'run' || operation === 'camera'
  $('run').disabled = busy ? !canStop : !rig || !source
  $('run').classList.toggle('stop', canStop)
  if (canStop) label('run','square', recording ? '结束录制并生成动作' : '取消处理')
  else {
    const cached = capturedMirror === $('mirror').checked
    label('run',cached ? 'refresh-cw' : 'scan-line',cached ? '重新映射动作' : '识别动作')
    if (!busy) {
      const changed = result && Object.entries(settings()).some(([key,value]) => key !== 'unity' && value !== applied[key])
      $('export').disabled = !!changed || !result
      progress(!rig ? '请选择目标模型' : !source ? '请选择图片或视频' : changed ? '设置已变更，请重新生成后导出' :
        result ? (result.hasPose ? '姿势已就绪，可导出 VPD 或 VMD' : '动作已就绪  ·  ' + result.report.vmd.fps + ' FPS') :
        cached ? '已读取关键点，可直接映射' : '素材已就绪，可开始识别')
    }
  }
}

function clock(time) {
  const pad = value => String(value).padStart(2, '0')
  const value = Math.round(time * 100)
  return pad(Math.floor(value / 6000)) + ':' + pad(Math.floor(value / 100) % 60) + '.' + pad(value % 100)
}
function sync() {
  const t = mediaReady && !source.image ? video.currentTime : 0
  if (motion && !rest && !recording) studio.seek(t)
  $('seek').value = t
  range($('seek'))
  $('time').textContent = clock(t)
  if (result && !source.image) {
    const vmd = result.report.vmd
    $('frame').textContent = Math.min(vmd.maxFrame, Math.round(t * vmd.fps)) + ' / ' + vmd.maxFrame + ' 帧'
  } else $('frame').textContent = ''
}
function timeline() {
  const duration = mediaReady && !source.image ? video.duration : 0
  $('seek').max = duration > 0 ? duration : 1
  $('total').textContent = duration > 0 ? '/  ' + clock(duration) : source?.image ? '单帧姿势' : ''
  const spacing = [1,2,5,10,30,60,120,600].find(n => n * 10 >= duration)
  $('marks').replaceChildren()
  if (duration && spacing) {
    for (let t = 0; t < duration - spacing * .48; t += spacing) {
      const mark = document.createElement('span')
      mark.textContent = clock(t).slice(0,5)
      mark.style.left = t * 100 / duration + '%'
      $('marks').append(mark)
    }
  }
  sync()
}
function animate() {
  sync()
  if (!video.paused) tick = requestAnimationFrame(animate)
}
video.onplay = () => {
  label('play','pause')
  cancelAnimationFrame(tick)
  animate()
}
video.onpause = () => {
  label('play','play')
  cancelAnimationFrame(tick)
  sync()
}
video.onseeked = sync
function seek(t) {
  if (rest) { rest = false; refresh(); layout() }
  video.currentTime = Math.max(0, Math.min(video.duration,t))
  sync()
}
async function start() {
  if (rest || video.ended) seek(video.ended ? 0 : video.currentTime)
  try { await video.play() }
  catch (error) { if (error.name !== 'AbortError') notice(error.message,true) }
}
$('play').onclick = () => video.paused ? start() : video.pause()
$('seek').onpointerdown = () => { resume = !video.paused; video.pause() }
$('seek').oninput = event => seek(event.target.valueAsNumber)
$('seek').onpointerup = $('seek').onpointercancel = () => { if (resume) start(); resume = false }
function step(direction) {
  video.pause()
  const fps = result ? result.report.vmd.fps : 30
  const last = result ? result.report.vmd.maxFrame : Math.ceil(video.duration * fps) - 1
  const frame = Math.min(last, Math.round(video.currentTime * fps))
  seek(Math.min(last, frame + direction) / fps)
}
$('back').onclick = () => step(-1)
$('next').onclick = () => step(1)
$('speed').onchange = () => video.playbackRate = parseFloat($('speed').value)
$('volume').onclick = () => {
  video.muted = !video.muted
  label('volume',video.muted ? 'volume-x' : 'volume-2')
}
$('loop').onclick = () => {
  video.loop = !video.loop
  $('loop').classList.toggle('selected', video.loop)
}
document.addEventListener('keydown', event => {
  if ((event.target.matches('select,input') && event.target !== $('seek')) || event.ctrlKey || event.altKey) return
  const target = {Space:'play', ArrowLeft:'back', ArrowRight:'next'}[event.code]
  if (target) { event.preventDefault(); $(target).click() }
})

function layout() {
  $('reference').hidden = view === 'model'
  $('viewport').hidden = view === 'raw' || view === 'overlay'
  $('bones').hidden = view !== 'both'
  $('bones').classList.toggle('selected', overlay)
  $('sourceBadge').textContent = recording ? '实时录制' : overlay ? '识别叠加' : source?.image ? '原始图片' : '原始视频'
  $('modelBadge').textContent = rest ? '初始姿势' : model ? model.name.split('.').pop().toUpperCase() + ' 模型' : '模型预览'
  for (const button of all('[data-view]')) button.classList.toggle('selected',button.dataset.view === view)
}
async function media(time = 0) {
  mediaReady = false
  video.pause()
  $('still').hidden = video.hidden = true
  $('empty').hidden = !!source
  if (!source) $('empty').textContent = '选择图片或视频'
  if (source) {
    const url = overlay ? result.overlay : source.url
    if (source.image) {
      $('still').src = url
      try { await $('still').decode() }
      catch (error) {
        $('empty').hidden = false
        $('empty').textContent = '无法读取图片，请检查文件'
        timeline()
        return
      }
      $('still').hidden = false
    } else {
      video.hidden = false
      await new Promise(resolve => {
        video.onloadedmetadata = video.onerror = () => {
          video.onloadedmetadata = video.onerror = null
          resolve()
        }
        video.src = url
      })
      if (video.error || !Number.isFinite(video.duration)) {
        $('empty').hidden = false
        $('empty').textContent = result ? '视频无法解码，请检查文件' : '当前格式无法直接播放，识别时将自动转换'
        timeline()
        return
      }
      video.currentTime = Math.min(time,video.duration)
      video.playbackRate = parseFloat($('speed').value)
    }
    mediaReady = true
  }
  timeline()
}
async function switchView(next, showOverlay) {
  if (busy) return
  view = next
  layout()
  if (overlay !== showOverlay) {
    const playing = !video.paused
    overlay = showOverlay
    layout()
    await perform('view', async () => {
      await media(video.currentTime)
      if (playing && mediaReady && !source.image) await start()
    })
  }
}
for (const button of all('[data-view]')) button.onclick = () => {
  const next = button.dataset.view
  switchView(next, next === 'overlay' || (next !== 'raw' && overlay))
}
$('bones').onclick = () => switchView('both', !overlay)
$('fit').onclick = () => $('reference').classList.toggle('fill')
$('home').onclick = () => studio.resetView()
$('rest').onclick = () => {
  video.pause()
  rest = !rest
  if (rest) studio.resetPose()
  else sync()
  refresh()
  layout()
}

async function perform(cmd, action) {
  if (busy) return
  operation = cmd
  busy = true
  $('notice').hidden = true
  refresh()
  try {
    await action()
  } catch (error) {
    notice(error.message, true)
    if (cmd === 'camera' || cmd === 'run') {
      recording = false
      if (rig && !motion) studio.resetPose()
      if (!result) await media(video.currentTime)
    }
  } finally {
    recording = busy = false
    operation = undefined
    layout()
    refresh()
  }
}
function clearMotion() {
  video.pause()
  mediaReady = false
  result = motion = undefined
  rest = overlay = false
  view = 'both'
  if (rig) studio.resetPose()
  layout()
  refresh()
}
async function loadModel(file) {
  model = file
  rig = null
  if (!file) return
  progress('正在载入模型和贴图')
  refresh()
  if (!window.studio) throw new Error('无法启动 3D 视口，请检查显卡驱动和 WebView2')
  rig = await studio.loadModel(file.url)
  layout()
  if (rig.missing.length) notice('缺少关键骨骼  ' + rig.missing.join('、'), true)
  else if (rig.missingTextures.length) notice('部分贴图未找到，请保留模型原有的贴图目录', true)
}
async function apply(data, options, time) {
  source = data.source
  capturedMirror = options.mirror
  applied = options
  result = data
  progress('正在绑定动作')
  await media(time)
  motion = await studio.loadMotion(result.motion)
  if (!motion.matched) throw new Error('动作没有匹配到模型骨骼')
  sync()
}
function open(cmd, args) {
  return perform(cmd, async () => {
    video.pause()
    if (cmd === 'ready') {
      const names = await request('examples')
      $('example').hidden = names.length === 0
      for (const name of names) {
        const entry = document.createElement('button')
        entry.textContent = name
        entry.onclick = () => {
          $('dances').hidePopover()
          open('example', {name})
        }
        $('dances').append(entry)
      }
    }
    const job = await request(cmd, args)
    if (!job) return
    clearMotion()
    source = job.result ? job.result.source : job.source
    $('reference').classList.toggle('fill', !!job.result && (job.result.folder.endsWith('white-model-studio') ||
      job.result.folder.endsWith('白模舞蹈') || job.result.folder.endsWith('单脚旋转')))
    if (job.settings) {
      for (const [key, value] of Object.entries(job.settings)) {
        if (typeof value === 'boolean') $(key).checked = value
        else $(key).value = value
      }
    }
    $('mirror').checked = job.mirrored
    capturedMirror = job.captured ? job.mirrored : undefined
    controls()
    await loadModel(job.model)
    if (job.result) await apply(job.result, job.settings, 0)
    else await media()
  })
}
$('open').onclick = () => open('open')
for (const id of ['source','model']) $(id).onclick = () => perform(id, async () => {
  const t = video.currentTime
  video.pause()
  const file = await request(id)
  if (!file) return
  clearMotion()
  if (id === 'source') {
    source = file
    capturedMirror = undefined
    $('reference').classList.remove('fill')
    await media()
  } else {
    if (source) await media(t)
    await loadModel(file)
  }
})
function run(camera) {
  const cmd = camera ? 'camera' : 'run'
  const options = settings()
  const time = camera || source.image ? 0 : video.currentTime
  recording = camera
  return perform(cmd, async () => {
    clearMotion()
    if (camera) {
      $('reference').classList.remove('fill')
      $('still').hidden = video.hidden = true
      $('empty').hidden = false
      $('empty').textContent = '正在启动摄像头'
    }
    progress(camera ? '等待摄像头画面' : '正在处理动作', camera ? undefined : 2)
    const data = await request(cmd, {settings: options})
    operation = 'load'
    recording = false
    refresh()
    await apply(data, options, time)
  })
}
$('camera').onclick = () => run(true)
$('run').onclick = async () => {
  if (!busy) return run(false)
  $('run').disabled = true
  progress(recording ? '正在保存录制' : '正在取消')
  try { await request('stop') }
  catch (error) { notice(error.message,true) }
}
$('folder').onclick = () => perform('folder', () => request('folder'))
for (const button of all('[data-format]')) button.onclick = () => perform('export', async () => {
  $('formats').hidePopover()
  video.pause()
  const path = await request('export', {format:button.dataset.format})
  if (path) notice('已保存到 ' + path)
})
controls()
timeline()
open('ready')
