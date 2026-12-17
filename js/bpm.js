// Tempo (BPM) estimation from raw audio, entirely in the browser.
//
// Replaces AcousticBrainz, which stopped collecting data in 2022. Given a
// mono signal (e.g. a 30-second preview), it builds an onset-strength
// envelope from spectral flux, autocorrelates it, and scores every tempo
// from 50 to 240 BPM. A gentle prior centred on 120 BPM (the map's origin)
// breaks ties between a tempo and its half or double. The answer is a
// guess with a confidence and the competing readings, never a fact.
//
// detectBPM(samples: Float32Array, sampleRate: number) ->
//   { bpm, confidence: 0..1, candidates: [{ bpm, score }] }

function fftMag(re, im) {
  // In-place iterative radix-2 FFT; returns magnitudes of the first half.
  const n = re.length;
  for (let i = 1, j = 0; i < n; i++) {
    let bit = n >> 1;
    for (; j & bit; bit >>= 1) j ^= bit;
    j ^= bit;
    if (i < j) { [re[i], re[j]] = [re[j], re[i]]; [im[i], im[j]] = [im[j], im[i]]; }
  }
  for (let len = 2; len <= n; len <<= 1) {
    const ang = -2 * Math.PI / len, wr = Math.cos(ang), wi = Math.sin(ang);
    for (let i = 0; i < n; i += len) {
      let cr = 1, ci = 0;
      for (let k = 0; k < len / 2; k++) {
        const a = i + k, b = a + len / 2;
        const tr = re[b] * cr - im[b] * ci, ti = re[b] * ci + im[b] * cr;
        re[b] = re[a] - tr; im[b] = im[a] - ti;
        re[a] += tr; im[a] += ti;
        const t = cr * wr - ci * wi; ci = cr * wi + ci * wr; cr = t;
      }
    }
  }
  const out = new Float32Array(n / 2);
  for (let i = 0; i < n / 2; i++) out[i] = Math.hypot(re[i], im[i]);
  return out;
}

function onsetEnvelope(x, sr) {
  const N = sr > 32000 ? 2048 : 1024;
  const hop = N / 4;
  const maxBin = Math.min(N / 2, Math.round(8000 / sr * N));
  const win = new Float32Array(N);
  for (let i = 0; i < N; i++) win[i] = 0.5 - 0.5 * Math.cos(2 * Math.PI * i / N);
  const frames = Math.max(0, Math.floor((x.length - N) / hop));
  const env = new Float32Array(frames);
  let prev = null;
  const re = new Float32Array(N), im = new Float32Array(N);
  for (let f = 0; f < frames; f++) {
    const off = f * hop;
    for (let i = 0; i < N; i++) { re[i] = x[off + i] * win[i]; im[i] = 0; }
    const mag = fftMag(re, im);
    for (let i = 0; i < maxBin; i++) mag[i] = Math.log1p(100 * mag[i]);
    if (prev) {
      let s = 0;
      for (let i = 1; i < maxBin; i++) { const d = mag[i] - prev[i]; if (d > 0) s += d; }
      env[f] = s;
    }
    prev = mag;
  }
  return { env, fps: sr / hop };
}

function detrend(env, fps) {
  // Subtract a moving average (~0.4 s) and keep the positive part.
  const w = Math.max(1, Math.round(0.4 * fps));
  const out = new Float32Array(env.length);
  let acc = 0;
  for (let i = 0; i < env.length; i++) {
    acc += env[i];
    if (i >= w) acc -= env[i - w];
    const mean = acc / Math.min(i + 1, w);
    out[i] = Math.max(0, env[i] - mean);
  }
  return out;
}

function autocorr(x, maxLag) {
  const ac = new Float32Array(maxLag + 1);
  for (let lag = 0; lag <= maxLag; lag++) {
    let s = 0;
    for (let i = lag; i < x.length; i++) s += x[i] * x[i - lag];
    ac[lag] = s / (x.length - lag);
  }
  return ac;
}

function at(ac, lag) {
  const i = Math.floor(lag), f = lag - i;
  if (i + 1 >= ac.length) return 0;
  return ac[i] * (1 - f) + ac[i + 1] * f;
}

export function detectBPM(samples, sampleRate, opts = {}) {
  const minBPM = opts.minBPM || 50, maxBPM = opts.maxBPM || 240;
  const { env, fps } = onsetEnvelope(samples, sampleRate);
  const o = detrend(env, fps);
  if (o.length < fps * 4) return { bpm: null, confidence: 0, candidates: [] };
  const maxLag = Math.ceil(fps * 60 / minBPM * 2) + 2;
  const ac = autocorr(o, Math.min(maxLag, o.length - 1));
  const score = bpm => {
    const lag = fps * 60 / bpm;
    // The beat period plus its multiples (bars repeat too).
    const s = at(ac, lag) + 0.5 * at(ac, 2 * lag) + 0.25 * at(ac, 4 * lag);
    return Math.max(0, s);
  };
  const prior = bpm => Math.exp(-0.5 * Math.pow(Math.log2(bpm / 120) / 0.9, 2));
  const grid = [];
  for (let b = minBPM; b <= maxBPM; b += 0.25) grid.push([b, score(b) * prior(b)]);
  grid.sort((a, b) => b[1] - a[1]);
  const best = grid[0][0];
  const total = grid.reduce((s, g) => s + g[1], 0) / grid.length || 1;
  // Competing readings: the related tempos a listener could also hear.
  const rel = [1, 0.5, 2, 2 / 3, 1.5, 0.75, 4 / 3]
    .map(r => best * r).filter(b => b >= minBPM * 0.8 && b <= maxBPM * 1.2);
  const raw = rel.map(b => ({ bpm: Math.round(b), score: score(b) * prior(b) }));
  const top = raw[0].score || 1;
  const candidates = raw.map(c => ({ bpm: c.bpm, score: +(c.score / top).toFixed(2) }))
    .filter((c, i, a) => a.findIndex(d => Math.abs(d.bpm - c.bpm) <= 1) === i)
    .sort((a, b) => b.score - a.score);
  const second = candidates[1] ? candidates[1].score : 0;
  // Confidence: how far the winner stands out from the average tempo and
  // from its strongest rival.
  const peakiness = Math.min(1, (grid[0][1] / total - 1) / 4);
  const confidence = +(Math.max(0, Math.min(1, 0.6 * peakiness + 0.4 * (1 - second)))).toFixed(2);
  return { bpm: Math.round(best), confidence, candidates };
}
