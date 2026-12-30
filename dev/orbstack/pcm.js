// 以输入采样率累计每个输出采样的面积，跨渲染块保留余量。
class Microphone extends AudioWorkletProcessor {
  constructor() {
    super()
    this.phase = this.sum = this.index = 0
    this.view = new DataView(new ArrayBuffer(640))
  }
  process(inputs) {
    const channel = inputs[0][0]
    if (!channel) return true
    for (const sample of channel) {
      let weight = 16000
      while (weight > 0) {
        const used = Math.min(weight, sampleRate - this.phase)
        this.sum += sample * used
        this.phase += used
        weight -= used
        if (this.phase < sampleRate) continue
        const value = Math.round(this.sum * 32768 / sampleRate)
        this.view.setInt16(this.index, Math.max(-32768, Math.min(32767, value)), true)
        this.phase = this.sum = 0
        this.index += 2
        if (this.index === 640) {
          this.port.postMessage(this.view.buffer, [this.view.buffer])
          this.view = new DataView(new ArrayBuffer(640))
          this.index = 0
        }
      }
    }
    return true
  }
}
registerProcessor('pcm-input', Microphone)
