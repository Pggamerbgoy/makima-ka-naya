/* AudioWorkletProcessor: captures mic audio, downmixes to mono, resamples to 16 kHz PCM16, and posts 1024-sample Transferable chunks. */
const TARGET_SAMPLE_RATE = 16000;
const CHUNK_SAMPLES = 1024;

class PcmCaptureProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this._pos = 0;
    this._prev = 0;
    this._out = new Int16Array(CHUNK_SAMPLES);
    this._outLen = 0;
    this._sumSq = 0;
    this._mono = new Float32Array(128);
    this._active = true;

    this.port.onmessage = (event) => {
      const msg = event && event.data;
      if (msg && msg.type === 'stop') {
        this._active = false;
        this._flush();
      }
    };
  }

  _flush() {
    if (this._outLen === 0) return;
    const frame = this._out.slice(0, this._outLen);
    const rms = Math.sqrt(this._sumSq / this._outLen);
    this._outLen = 0;
    this._sumSq = 0;
    this.port.postMessage({ type: 'audio', pcm16: frame.buffer, rms }, [frame.buffer]);
  }

  process(inputs) {
    if (!this._active) return false;
    const channels = inputs[0];
    if (!channels || channels.length === 0) return true;
    const firstChannel = channels[0];
    if (!firstChannel || firstChannel.length === 0) return true;

    const frameCount = firstChannel.length;
    let mono;
    if (channels.length === 1) {
      mono = firstChannel;
    } else {
      if (this._mono.length < frameCount) {
        this._mono = new Float32Array(frameCount);
      }
      const buf = this._mono;
      const chCount = channels.length;
      for (let i = 0; i < frameCount; i++) {
        let sum = 0;
        for (let c = 0; c < chCount; c++) {
          sum += channels[c][i] || 0;
        }
        buf[i] = sum / chCount;
      }
      mono = buf;
    }

    const ratio = sampleRate / TARGET_SAMPLE_RATE;
    while (this._pos < frameCount - 1) {
      const idx = Math.floor(this._pos);
      const frac = this._pos - idx;
      const s0 = idx < 0 ? this._prev : mono[idx];
      const s1 = mono[idx + 1];
      const interpolated = s0 + frac * (s1 - s0);
      const finite = Number.isFinite(interpolated) ? interpolated : 0;
      const clamped = finite < -1 ? -1 : finite > 1 ? 1 : finite;

      this._sumSq += clamped * clamped;
      this._out[this._outLen++] = clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff;

      if (this._outLen >= CHUNK_SAMPLES) {
        this._flush();
      }
      this._pos += ratio;
    }

    const lastSample = mono[frameCount - 1];
    this._prev = Number.isFinite(lastSample) ? lastSample : 0;
    this._pos -= frameCount;
    return true;
  }
}

registerProcessor('pcm-capture-processor', PcmCaptureProcessor);
