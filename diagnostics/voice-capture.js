// AudioWorklet loaded into its own worklet scope. The microphone source and
// playback graph are created by browserVoice.ts in one shared AudioContext.
class GrupoFrancaVoiceCapture extends AudioWorkletProcessor {
  constructor(options) {
    super();
    this.targetRate = options.processorOptions?.targetSampleRate || 24000;
    this.step = this.targetRate / sampleRate;
    this.phase = 0;
    this.samples = [];
    this.chunkSize = 2048;
  }

  process(inputs, outputs) {
    const input = inputs[0]?.[0];
    const output = outputs[0]?.[0];
    if (output) output.fill(0);
    if (!input?.length) return true;

    for (let index = 0; index < input.length; index++) {
      this.phase += this.step;
      if (this.phase >= 1) {
        const value = Math.max(-1, Math.min(1, input[index]));
        this.samples.push(value < 0 ? value * 32768 : value * 32767);
        this.phase -= 1;
        if (this.samples.length >= this.chunkSize) this.flush();
      }
    }
    return true;
  }

  flush() {
    const pcm = new Int16Array(this.samples);
    this.port.postMessage(pcm.buffer, [pcm.buffer]);
    this.samples = [];
  }
}

registerProcessor('gf-voice-capture', GrupoFrancaVoiceCapture);
