// Geta TinyASR (Telegram tinyasr, Persian fa model) - voice to text
// POST {audio_base64, mime} -> {ok, text, words, lang:"fa", engine:"tinyasr-fa"}
// Model (fa.tzf.gz ~35.8MB) + Silero VAD are downloaded once per cold start
// from the official dkaraush/tinyasr repo and cached in /tmp.
import fs from "node:fs";
import path from "node:path";
import zlib from "node:zlib";
import crypto from "node:crypto";
import { fileURLToPath } from "node:url";

const COMMIT = "ded454fb883c967cbb970a866170ada4b7f85fc9";
const BASE = `https://raw.githubusercontent.com/dkaraush/tinyasr/${COMMIT}/models/`;
const CACHE = process.env.TINYASR_CACHE_DIR || "/tmp/tinyasr";
const __dirname = path.dirname(fileURLToPath(import.meta.url));

let enginePromise = null;

async function fetchGz(name) {
  fs.mkdirSync(CACHE, { recursive: true });
  const file = path.join(CACHE, name.replace(/\.gz$/, ""));
  try {
    const st = fs.statSync(file);
    if (st.size > 100000) return fs.readFileSync(file);
  } catch {}
  const r = await fetch(BASE + name);
  if (!r.ok) throw new Error(`model download ${name}: ${r.status}`);
  const gz = Buffer.from(await r.arrayBuffer());
  const raw = zlib.gunzipSync(gz);
  try { fs.writeFileSync(file, raw); } catch {}
  return raw;
}

async function loadEngine() {
  if (enginePromise) return enginePromise;
  enginePromise = (async () => {
    const wasmPath = [path.join(__dirname, "tinyasr.wasm"), path.join(process.cwd(), "api/tinyasr.wasm")]
      .find(p => fs.existsSync(p));
    let wasm;
    if (wasmPath) wasm = fs.readFileSync(wasmPath);
    else {
      fs.mkdirSync(CACHE, { recursive: true });
      const cached = path.join(CACHE, "tinyasr.wasm");
      try { if (fs.statSync(cached).size > 100000) wasm = fs.readFileSync(cached); } catch {}
      if (!wasm) {
        const r = await fetch(`https://raw.githubusercontent.com/dkaraush/tinyasr/${COMMIT}/web/tinyasr.wasm`);
        if (!r.ok) throw new Error(`wasm download: ${r.status}`);
        wasm = Buffer.from(await r.arrayBuffer());
        try { fs.writeFileSync(cached, wasm); } catch {}
      }
    }
    const [model, vad] = await Promise.all([fetchGz("fa.tzf.gz"), fetchGz("silero_vad.onnx.gz")]);
    const ex = new WebAssembly.Instance(new WebAssembly.Module(wasm), {
      env: { now: () => performance.now() / 1000 },
    }).exports;
    const mem = () => new Uint8Array(ex.memory.buffer);
    const str = p => {
      if (!p) return null;
      const m = mem(); let e = p; while (m[e]) e++;
      return new TextDecoder().decode(m.slice(p, e));
    };
    const put = b => { const p = ex.tinyasr_alloc(b.length); mem().set(b, p); return [p, b.length]; };
    const a = put(model), v = put(vad), err = ex.tinyasr_alloc(256);
    mem()[err] = 0;
    const models = ex.tinyasr_load(a[0], a[1], v[0], v[1], err, 256);
    const e = str(err);
    ex.tinyasr_dealloc(a[0], a[1]); ex.tinyasr_dealloc(v[0], v[1]); ex.tinyasr_dealloc(err, 256);
    if (!models) throw new Error(e || "tinyasr_load failed");
    return { ex, mem, str, put, models };
  })();
  try { return await enginePromise; }
  catch (err) { enginePromise = null; throw err; }
}

function transcribePcm16k({ ex, mem, str, put, models }, pcm) {
  const lang = put(Buffer.from("fa\0"));
  const err = ex.tinyasr_alloc(512); mem()[err] = 0;
  const f = ex.tinyasr_file_new(models, lang[0], 1, err, 512);
  const e = str(err);
  ex.tinyasr_dealloc(lang[0], lang[1]); ex.tinyasr_dealloc(err, 512);
  if (!f) throw new Error(e || "tinyasr_file_new failed");
  const words = [];
  const drain = () => {
    for (let r; (r = ex.tinyasr_file_next(f));) {
      const ws = JSON.parse(str(r));
      if (Array.isArray(ws)) words.push(...ws);
    }
  };
  try {
    for (let off = 0; off < pcm.length; off += 80000) {
      const ch = pcm.subarray(off, Math.min(off + 80000, pcm.length));
      const p = ex.tinyasr_alloc(ch.length * 4);
      new Float32Array(ex.memory.buffer, p, ch.length).set(ch);
      try { ex.tinyasr_file_push(f, p, ch.length); }
      finally { ex.tinyasr_dealloc(p, ch.length * 4); }
      drain();
    }
    ex.tinyasr_file_finish(f);
    drain();
  } finally { ex.tinyasr_file_free(f); }
  let text = "";
  for (const w of words) {
    if (!w || typeof w.text !== "string") continue;
    if (w.text === "\n" || w.text === "\n\n") { text += w.text; continue; }
    text += (text && !text.endsWith("\n") && !w.join ? " " : "") + w.text;
  }
  return { text: text.trim(), words };
}

function resampleMono(channels, sampleRate) {
  const n = channels[0].length;
  let mono;
  if (channels.length === 1) mono = channels[0];
  else {
    mono = new Float32Array(n);
    for (const ch of channels) for (let i = 0; i < n; i++) mono[i] += ch[i] / channels.length;
  }
  if (sampleRate === 16000) return mono;
  const ratio = sampleRate / 16000;
  const out = new Float32Array(Math.floor(n / ratio));
  for (let i = 0; i < out.length; i++) {
    const pos = i * ratio, j = Math.floor(pos), frac = pos - j;
    out[i] = mono[j] * (1 - frac) + (mono[Math.min(j + 1, n - 1)] || 0) * frac;
  }
  return out;
}

async function decodeAudio(buf, mime) {
  const m = (mime || "").toLowerCase();
  if (m.includes("ogg") || m.includes("opus") || (buf[0] === 0x4f && buf[1] === 0x67 && buf[2] === 0x67)) {
    const { OggOpusDecoder } = await import("ogg-opus-decoder");
    const dec = new OggOpusDecoder();
    await dec.ready;
    try {
      const { channelData, sampleRate } = await dec.decodeFile(new Uint8Array(buf));
      return resampleMono(channelData, sampleRate);
    } finally { dec.free(); }
  }
  if (m.includes("mpeg") || m.includes("mp3") || buf[0] === 0xff || buf.toString("ascii", 0, 3) === "ID3") {
    const { MPEGDecoder } = await import("mpg123-decoder");
    const dec = new MPEGDecoder();
    await dec.ready;
    try {
      const { channelData, sampleRate } = dec.decode(new Uint8Array(buf));
      return resampleMono(channelData, sampleRate);
    } finally { dec.free(); }
  }
  if (m.includes("wav") || buf.toString("ascii", 0, 4) === "RIFF") {
    // minimal PCM16 / float32 WAV parser
    let off = 12, fmt = null, data = null;
    while (off + 8 <= buf.length) {
      const id = buf.toString("ascii", off, off + 4);
      const size = buf.readUInt32LE(off + 4);
      if (id === "fmt ") fmt = { audio: buf.readUInt16LE(off + 8), ch: buf.readUInt16LE(off + 10), rate: buf.readUInt32LE(off + 12), bits: buf.readUInt16LE(off + 22) };
      if (id === "data") data = buf.subarray(off + 8, off + 8 + size);
      off += 8 + size + (size % 2);
    }
    if (!fmt || !data) throw new Error("bad wav");
    const frames = Math.floor(data.length / (fmt.ch * (fmt.bits / 8)));
    const chans = Array.from({ length: fmt.ch }, () => new Float32Array(frames));
    for (let i = 0; i < frames; i++) for (let c = 0; c < fmt.ch; c++) {
      const o = (i * fmt.ch + c) * (fmt.bits / 8);
      chans[c][i] = fmt.audio === 3 ? data.readFloatLE(o) : data.readInt16LE(o) / 32768;
    }
    return resampleMono(chans, fmt.rate);
  }
  throw new Error("unsupported audio mime: " + mime);
}

function authorized(req) {
  const secret = process.env.TINYASR_SECRET || process.env.GETA_TELEGRAM_TOKEN || process.env.TELEGRAM_BOT_TOKEN || "";
  if (!secret) return true; // no shared secret configured in this environment
  const want = crypto.createHash("sha256").update(secret).digest("hex");
  const got = String(req.headers["x-geta-tinyasr"] || "");
  return got.length === want.length && crypto.timingSafeEqual(Buffer.from(got), Buffer.from(want));
}

export default async function handler(req, res) {
  try {
    if (req.method === "GET") {
      const warm = /[?&]warm=1/.test(req.url || "");
      let loaded = false;
      if (warm) { await loadEngine(); loaded = true; }
      return res.status(200).json({ ok: true, engine: "tinyasr", lang: "fa", model: "fa.tzf", loaded });
    }
    if (req.method !== "POST") return res.status(405).json({ ok: false, error: "method" });
    if (!authorized(req)) return res.status(401).json({ ok: false, error: "unauthorized" });
    let body = req.body;
    if (typeof body === "string") body = JSON.parse(body || "{}");
    if (!body || !body.audio_base64) return res.status(400).json({ ok: false, error: "audio_base64 required" });
    const buf = Buffer.from(body.audio_base64, "base64");
    if (buf.length > 8_000_000) return res.status(413).json({ ok: false, error: "too large" });
    const t0 = Date.now();
    const [engine, pcm] = await Promise.all([loadEngine(), decodeAudio(buf, body.mime || "")]);
    const { text, words } = transcribePcm16k(engine, pcm);
    return res.status(200).json({
      ok: true, engine: "tinyasr", lang: "fa", model: "fa.tzf",
      text, words, duration_sec: +(pcm.length / 16000).toFixed(2), ms: Date.now() - t0,
    });
  } catch (err) {
    return res.status(500).json({ ok: false, error: String(err && err.message || err) });
  }
}

export const config = { maxDuration: 60 };
