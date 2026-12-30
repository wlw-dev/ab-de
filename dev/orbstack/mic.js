const note = document.querySelector('#mic-note')
const buttons = document.querySelectorAll('[data-mic]')
let current
const tracksOff = stream => stream?.getTracks().forEach(t => t.stop())
function stop(s) {
  if (!s.recording) return
  clearTimeout(s.limit)
  s.recording = false
  s.button.classList.remove('recording')
  tracksOff(s.stream)
  if (s.context?.state !== 'closed') s.context?.close().catch(() => {})
}
function finish(s, message) {
  if (!s || current !== s) return
  current = null
  stop(s)
  s.ws?.close()
  note.textContent = message
}
function transmit(s, frame) {
  if (s !== current) return
  if (s.ws.readyState === WebSocket.OPEN && s.ws.bufferedAmount < 64000) {
    s.ws.send(frame)
  } else if (s.ws.readyState === WebSocket.CONNECTING && s.queue.length < 100) {
    s.queue.push(frame)
  } else finish(s, '音频连接拥塞，已取消')
}
async function start(button) {
  if (current || !document.body.classList.contains('live')) return
  if (!navigator.mediaDevices?.getUserMedia || !window.AudioWorkletNode) {
    note.textContent = '请用 Chrome 或 Safari 打开本机地址'
    return
  }
  const s = current = {button, queue: [], recording: true}
  note.textContent = '正在请求 Mac 麦克风…'
  try {
    const ctx = s.context = new AudioContext()
    const permission = navigator.mediaDevices.getUserMedia({
      audio: {channelCount: 1, echoCancellation: true, noiseSuppression: true}, video: false
    }).then(stream => {
      if (s !== current || !s.recording) tracksOff(stream)
      else s.stream = stream
    })
    await Promise.all([permission, ctx.resume(), ctx.audioWorklet.addModule('./pcm.js')])
    if (s !== current || !s.recording) return
    s.stream.getAudioTracks()[0].onended = () => finish(s, '麦克风已断开')
    const ws = s.ws = new WebSocket('ws://' + location.host + '/mic')
    ws.onopen = () => {
      if (current !== s) return
      ws.send(button.dataset.mic)
      for (const frame of s.queue) transmit(s, frame)
      s.queue.length = 0
    }
    ws.onclose = () => finish(s, '语音通道已断开，请重试')
    ws.onmessage = ({data}) => {
      if (data === 'ready' || current !== s) return
      if (data === 'error') {
        stop(s)
        note.textContent = '请查看桌面提示'
        return
      }
      finish(s, {done:'Mac 麦克风', busy:'请先关闭桌面语音条',
        unavailable:'请检查虚拟桌面会话'}[data] || '语音通道不可用')
    }
    const node = s.node = new AudioWorkletNode(ctx, 'pcm-input', {channelCount:1,channelCountMode:'explicit'})
    node.port.onmessage = e => { if (s.recording) transmit(s, e.data) }
    ctx.createMediaStreamSource(s.stream).connect(node)
    // 输出始终是静音，避免监听回放或啸叫。
    node.connect(ctx.destination)
    button.classList.add('recording')
    note.textContent = '松开预览 · Esc 取消'
    s.limit = setTimeout(() => finish(s, '超过 30 秒，已取消'), 30000)
  } catch (e) {
    finish(s, e.name === 'NotAllowedError' ? '请允许浏览器使用麦克风' : '无法启动麦克风，请检查输入设备')
  }
}
function release(button) {
  const s = current
  if (!s?.recording || s.button !== button) return
  if (!s.ws) return finish(s, '授权后请重新按住说话')
  stop(s)
  note.textContent = '请在桌面确认或取消'
  transmit(s, 'release')
}
export function cancelMic() { finish(current, 'Mac 麦克风') }
for (const button of buttons) {
  button.oncontextmenu = e => e.preventDefault()
  button.onpointerdown = e => {
    if (e.button || !e.isPrimary) return
    e.preventDefault()
    button.setPointerCapture(e.pointerId)
    start(button)
  }
  button.onpointerup = () => release(button)
  button.onpointercancel = () => { if (current?.button === button) cancelMic() }
  button.onlostpointercapture = () => { if (current?.recording && current.button === button) cancelMic() }
  button.onkeydown = e => { if (e.code === 'Space' && !e.repeat) { e.preventDefault(); start(button) } }
  button.onkeyup = e => { if (e.code === 'Space') release(button) }
}
window.addEventListener('keydown', e => {
  if (current && e.key === 'Escape') { e.preventDefault(); e.stopImmediatePropagation(); cancelMic() }
}, true)
window.addEventListener('blur', cancelMic)
window.addEventListener('pagehide', cancelMic)
document.addEventListener('visibilitychange', () => { if (document.hidden) cancelMic() })
