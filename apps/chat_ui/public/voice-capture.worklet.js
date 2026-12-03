class MakimaVoiceCaptureProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.step = sampleRate / 16000;
    this.position = 0;
    this.pending = new Int16Array(320);
    this.pendingLength = 0;
  }

  process(inputs, outputs) {
    const input = inputs[0] && inputs[0][0];
    const output = outputs[0] && outputs[0][0];
    if (output) output.fill(0);
    if (!input || input.length === 0) return true;

    let sumSquares = 0;
    for (let i = 0; i < input.length; i += 1) sumSquares += input[i] * input[i];
    const rms = Math.sqrt(sumSquares / input.length);

    while (this.position < input.length) {
      const index = Math.floor(this.position);
      const fraction = this.position - index;
      const first = input[index] || 0;
      const second = input[Math.min(index + 1, input.length - 1)] || 0;
      const value = Math.max(-1, Math.min(1, first + (second - first) * fraction));
      this.pending[this.pendingLength] = Math.round(value * 0x7fff);
      this.pendingLength += 1;
      this.position += this.step;

      if (this.pendingLength === this.pending.length) {
        const pcm = this.pending.buffer.slice(0);
        this.port.postMessage({ pcm, rms }, [pcm]);
        this.pending = new Int16Array(320);
        this.pendingLength = 0;
      }
    }
    this.position -= input.length;
    return true;
  }
}

registerProcessor('makima-voice-capture', MakimaVoiceCaptureProcessor);
