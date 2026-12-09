# -*- coding: utf-8 -*-
"""Resilient 3-stage Geta Assistant Cloud Relay (Whisper STT -> Multi-LLM Brain -> Gemini Neural TTS)."""

import base64
import datetime
import io
import json
import os
import re
import sys
import threading
import time
import wave
import zlib

import requests
from requests.adapters import HTTPAdapter

APP_DIR = os.path.dirname(os.path.abspath(__file__))
RESOURCE_DIR = getattr(sys, "_MEIPASS", APP_DIR)
_XOR_KEY = b"GetaDesktopRelay2026UltraFast!"
_COOL: dict[str, float] = {}
_KEYS_CACHE: dict | None = None
_HTTP = requests.Session()
_HTTP.mount("https://", HTTPAdapter(pool_connections=16, pool_maxsize=16))
_HTTP.mount("http://", HTTPAdapter(pool_connections=8, pool_maxsize=8))
_HTTP.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) GetaDesktop/2.0"})


def get_http_session() -> requests.Session:
    return _HTTP


def prewarm_cloud_connections() -> None:
    """Pre-warm TLS/DNS sockets for Groq and Gemini in background so first Hey Geta has 0 handshake lag."""
    def _warm(u: str):
        try:
            _HTTP.head(u, timeout=2.0)
        except Exception:
            pass
    for u in (
        "https://api.groq.com/openai/v1/models",
        "https://generativelanguage.googleapis.com/",
    ):
        threading.Thread(target=_warm, args=(u,), daemon=True).start()


def encode_relay_blob(data: dict) -> bytes:
    raw = zlib.compress(json.dumps(data, ensure_ascii=False).encode("utf-8"), level=9)
    kl = len(_XOR_KEY)
    return bytes(b ^ _XOR_KEY[i % kl] for i, b in enumerate(raw))


def decode_relay_blob(blob: bytes) -> dict:
    kl = len(_XOR_KEY)
    raw = bytes(b ^ _XOR_KEY[i % kl] for i, b in enumerate(blob))
    return json.loads(zlib.decompress(raw).decode("utf-8"))


def _read_env_dict(env_path: str) -> dict:
    out: dict[str, str] = {}
    if not os.path.exists(env_path):
        return out
    try:
        with open(env_path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                s = line.strip()
                if s and not s.startswith("#") and "=" in s:
                    k, v = s.split("=", 1)
                    out[k.strip()] = v.strip()
    except Exception:
        pass
    return out


def load_relay_keys() -> dict:
    """Load bundled/dev relay credentials without storing raw keys in .py source."""
    global _KEYS_CACHE
    if _KEYS_CACHE is not None:
        return _KEYS_CACHE

    data = {}
    for cand in (
        os.path.join(RESOURCE_DIR, "assets", "relay.bin"),
        os.path.join(APP_DIR, "assets", "relay.bin"),
    ):
        if os.path.exists(cand):
            try:
                with open(cand, "rb") as f:
                    decoded = decode_relay_blob(f.read())
                if isinstance(decoded, dict):
                    data.update(decoded)
                    break
            except Exception:
                pass

    # Merge dev .env if present (overrides/fills in source dev mode)
    for env_cand in (
        os.path.abspath(os.path.join(APP_DIR, "..", ".env")),
        os.path.join(APP_DIR, ".env"),
    ):
        env_d = _read_env_dict(env_cand)
        if env_d:
            gk = [k for k in (env_d.get("GEMINI_KEY", ""), env_d.get("GEMINI_KEY_2", "")) if k]
            if gk:
                data["gemini_keys"] = gk
            if env_d.get("GROQ_KEY"):
                gr = env_d["GROQ_KEY"]
                if gr.startswith("Gsk_"):
                    gr = "gsk_" + gr[4:]
                data["groq_key"] = gr
            or_k = [k for k in (env_d.get("OR_KEY_1", ""), env_d.get("OR_KEY_2", "")) if k]
            if or_k:
                data["or_keys"] = or_k
            break

    _KEYS_CACHE = {
        "gemini_keys": list(data.get("gemini_keys") or []),
        "groq_key": str(data.get("groq_key") or ""),
        "or_keys": list(data.get("or_keys") or []),
    }
    return _KEYS_CACHE


def build_assistant_system_prompt(
    user_name: str,
    apps_list: list[str],
    sys_stats: dict,
    lang_hint: str = "auto",
) -> str:
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M (%A)")
    apps_str = ", ".join(str(x) for x in (apps_list or [])[:150])
    return (
        f"You are Geta (گتا — دستیار هوشمند دسکتاپ), a sharp, fast Windows Desktop voice & action assistant for {user_name}.\n"
        "IDENTITY: Your name is ONLY 'Geta' / 'گتا'. NEVER say 'Jarvis' or 'من گتا جارویسم'.\n"
        "USER NAME: The user's name is «محمدصدرا» (or «صدرا»). NEVER call him محمدرضا، رضا یا صادق!\n"
        f"Local Time: {now_str}\n"
        f"PC State: CPU={sys_stats.get('cpu_pct', '?')}% | RAM={sys_stats.get('ram_used_gb', '?')}/{sys_stats.get('ram_total_gb', '?')}GB | Net↓{sys_stats.get('down_kbps', '?')}KB/s\n"
        f"Installed Windows Apps: {apps_str or 'chrome, edge, telegram, notepad, calc, explorer, terminal, vscode, settings, taskmgr'}\n"
        "Rules:\n"
        "1. If audio is attached, accurately transcribe what the user said (Persian or English) into 'transcript'. If silent/unclear noise, set transcript='' and ask briefly to repeat.\n"
        "2. Answer intelligently in 1-3 crisp, natural, voice-friendly sentences (no markdown asterisks). If Persian, use smooth modern conversational Tehran Persian (فارسی محاوره‌ای شیک و روان تهرانی — هرگز دری/افغانی یا کتابی خشک ننویس). If English, reply in crisp natural English.\n"
        "3. ONLY emit items in 'actions' when the user EXPLICITLY requested a computer/desktop action! If the user asks to open or close ANY installed app (even spoken in Persian phonetics like فتوشاپ->Adobe Photoshop, بلندر->Blender, تلگرام->Telegram, ویتوری->v2rayN, ورد->Word, نوت‌پد->Notepad), match it against Installed Windows Apps and emit open_app/close_app — NEVER refuse or guess 'not installed'. If the user wants to connect to Word/Notepad for voice typing or write text into Word/Notepad, emit dictate_connect or dictate_text. Available actions:\n"
        '   - {"cmd": "open_app", "app": "<exact app name>"}\n'
        '   - {"cmd": "close_app", "app": "<exact app name>"}\n'
        '   - {"cmd": "dictate_connect", "target": "word|notepad"}\n'
        '   - {"cmd": "dictate_text", "target": "word|notepad|active", "text": "<text to type>"}\n'
        '   - {"cmd": "dictate_disconnect"}\n'
        '   - {"cmd": "open_url", "url": "https://..."}\n'
        '   - {"cmd": "quick_action", "action": "lock|sleep|shutdown_now|restart_now|screen_off|toggle_theme|flush_dns|clean_temp|empty_recycle_bin|task_manager"}\n'
        '   - {"cmd": "volume", "action": "up|down|mute"}\n'
        '   - {"cmd": "media", "action": "play_pause|next|prev"}\n'
        '   - {"cmd": "wallpaper", "action": "apply_now|shuffle"}\n'
        '   - {"cmd": "shutdown_timer", "minutes": 30} or {"cmd": "cancel_shutdown"}\n'
        '   - {"cmd": "open_studio", "tab": "widgets|wallpaper|power|tools|jarvis|var|settings"}\n'
        '   - {"cmd": "open_geta"}\n'
        '   - {"cmd": "note", "text": "..."} or {"cmd": "clipboard", "text": "..."}\n'
        '4. Return ONLY valid JSON: {"transcript": "...", "reply": "...", "actions": [...]}.\n'
        f"5. Preferred language hint: {lang_hint} (match user speech/text if clear)."
    )


def parse_assistant_json(raw_text: str, fallback_transcript: str = "") -> dict | None:
    cleaned = re.sub(r"^```(?:json)?|```$", "", (raw_text or "").strip(), flags=re.MULTILINE).strip()
    if not cleaned:
        return None
    parsed = None
    try:
        s_i, e_i = cleaned.find("{"), cleaned.rfind("}")
        if s_i != -1 and e_i != -1 and e_i > s_i:
            parsed = json.loads(cleaned[s_i:e_i + 1])
    except Exception:
        parsed = None
    if isinstance(parsed, dict) and (parsed.get("reply") is not None or parsed.get("transcript") is not None):
        return {
            "ok": True,
            "offline": False,
            "transcript": str(parsed.get("transcript") or fallback_transcript or "").strip(),
            "reply": str(parsed.get("reply") or "").strip(),
            "actions": parsed.get("actions") if isinstance(parsed.get("actions"), list) else [],
        }
    return None


_WHISPER_HALLUCINATIONS = {
    "thank you", "thank you.", "thanks for watching", "thanks for watching.",
    "subtitles by", "bye.", "you", "...", "زیرنویس", "سپاسگزارم", "خداحافظ", "ممنون",
}


def transcribe_wav_groq(wav_bytes: bytes, groq_key: str) -> str | None:
    """Fast ~1.1s Persian & English STT via Groq whisper-large-v3-turbo with anti-hallucination filter."""
    if not wav_bytes or not groq_key or time.time() < _COOL.get("groq_stt", 0.0):
        return None
    for attempt in range(2):
        try:
            r = _HTTP.post(
                "https://api.groq.com/openai/v1/audio/transcriptions",
                headers={"Authorization": f"Bearer {groq_key}"},
                files={"file": ("voice.wav", wav_bytes, "audio/wav")},
                data={
                    "model": "whisper-large-v3-turbo",
                    "prompt": "گتا، محمدصدرا.",
                    "response_format": "verbose_json",
                    "temperature": "0.0",
                },
                timeout=(2.0, 6.5),
            )
            if r.status_code == 200:
                d = r.json()
                txt = (d.get("text") or "").strip()
                segs = d.get("segments") or []
                # Filter silent/noisy Whisper hallucinations using segment confidence metrics
                if segs:
                    all_nospeech = all(float(s.get("no_speech_prob", 0.0)) > 0.62 for s in segs)
                    avg_lp = sum(float(s.get("avg_logprob", 0.0)) for s in segs) / max(1, len(segs))
                    if all_nospeech or avg_lp < -1.15:
                        return ""
                low = re.sub(r"[.!?،؟\s]+$", "", txt.lower()).strip()
                if len(low) < 2 or low in _WHISPER_HALLUCINATIONS:
                    return ""
                return txt
            if r.status_code in (401, 403, 429):
                _COOL["groq_stt"] = time.time() + 45.0
                return None
        except Exception:
            if attempt == 0:
                continue
    return None


def query_gemini_assistant(
    sys_prompt: str,
    user_text: str,
    wav_bytes: bytes,
    history: list[dict],
    gem_keys: list[str],
) -> dict | None:
    """Fast direct Gemini Flash Lite / 3 Flash Preview call (supports audio+text+Google Search)."""
    if not gem_keys:
        return None
    contents = []
    for h in (history or [])[-6:]:
        role = "model" if h.get("role") == "model" else "user"
        ht = (h.get("text") or "").strip()
        if ht:
            contents.append({"role": role, "parts": [{"text": ht[:500]}]})
    parts = []
    if user_text:
        parts.append({"text": user_text})
    if wav_bytes:
        parts.append({
            "inlineData": {
                "mimeType": "audio/wav",
                "data": base64.b64encode(wav_bytes).decode("ascii"),
            }
        })
        if not user_text:
            parts.append({"text": "Listen carefully to the audio (Persian or English) and output ONLY the JSON object."})
    contents.append({"role": "user", "parts": parts})

    models = ["gemini-flash-lite-latest", "gemini-3-flash-preview"]
    for gm in models:
        if time.time() < _COOL.get("gem_mdl:" + gm, 0.0):
            continue
        for idx, gk in enumerate(gem_keys):
            if time.time() < _COOL.get(f"gem_key:{idx}", 0.0):
                continue
            try:
                gen_cfg = {
                    "temperature": 0.45,
                    "maxOutputTokens": 240,
                    "responseMimeType": "application/json",
                }
                if ("gemini-3" in gm or "gemini-2.5" in gm) and "lite" not in gm:
                    gen_cfg["thinkingConfig"] = {"thinkingBudget": 0}
                payload = {
                    "systemInstruction": {"parts": [{"text": sys_prompt}]},
                    "contents": contents,
                    "generationConfig": gen_cfg,
                    "safetySettings": [
                        {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_NONE"},
                        {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_NONE"},
                        {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_NONE"},
                        {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_NONE"},
                    ],
                }
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{gm}:generateContent?key={gk}"
                r = _HTTP.post(url, json=payload, timeout=(2.0, 7.5))
                if r.status_code != 200:
                    err_low = r.text[:160].lower()
                    if r.status_code == 404:
                        _COOL["gem_mdl:" + gm] = time.time() + 180.0
                        break
                    if r.status_code == 429 or "quota" in err_low:
                        _COOL[f"gem_key:{idx}"] = time.time() + 45.0
                    continue
                cands = r.json().get("candidates") or [{}]
                raw = "".join(p.get("text", "") for p in (cands[0].get("content", {}).get("parts") or []) if not p.get("thought")).strip()
                res = parse_assistant_json(raw, fallback_transcript=user_text)
                if res and res.get("reply"):
                    res["model"] = gm
                    return res
            except requests.Timeout:
                continue
            except Exception:
                continue
    return None


def query_groq_assistant(
    sys_prompt: str,
    user_text: str,
    history: list[dict],
    groq_key: str,
) -> dict | None:
    if not user_text or not groq_key:
        return None
    msgs = [{"role": "system", "content": sys_prompt}]
    for h in (history or [])[-6:]:
        role = "assistant" if h.get("role") == "model" else "user"
        ht = (h.get("text") or "").strip()
        if ht:
            msgs.append({"role": role, "content": ht[:500]})
    msgs.append({"role": "user", "content": user_text})

    for mid in ("openai/gpt-oss-20b", "qwen/qwen3.8-27b", "openai/gpt-oss-120b"):
        if time.time() < _COOL.get("groq_llm:" + mid, 0.0):
            continue
        try:
            r = _HTTP.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization": f"Bearer {groq_key}", "Content-Type": "application/json"},
                json={"model": mid, "messages": msgs, "temperature": 0.45, "max_tokens": 500},
                timeout=(3.0, 8.0),
            )
            if r.status_code != 200:
                if r.status_code in (404, 429):
                    _COOL["groq_llm:" + mid] = time.time() + 60.0
                continue
            raw = (r.json().get("choices", [{}])[0].get("message", {}).get("content") or "").strip()
            res = parse_assistant_json(raw, fallback_transcript=user_text)
            if res and res.get("reply"):
                res["model"] = mid
                return res
            if raw:
                return {"ok": True, "offline": False, "model": mid, "transcript": user_text, "reply": raw[:500], "actions": []}
        except Exception:
            continue
    return None


def query_keyless_pollinations(sys_prompt: str, user_text: str, history: list[dict]) -> dict | None:
    """Zero-API-key HTTPS backup so text/transcribed voice never fails if all keys throttle."""
    if not user_text:
        return None
    msgs = [{"role": "system", "content": sys_prompt}]
    for h in (history or [])[-4:]:
        role = "assistant" if h.get("role") == "model" else "user"
        ht = (h.get("text") or "").strip()
        if ht:
            msgs.append({"role": role, "content": ht[:400]})
    msgs.append({"role": "user", "content": user_text})
    try:
        r = _HTTP.post(
            "https://text.pollinations.ai/",
            json={"messages": msgs, "model": "openai", "jsonMode": False},
            timeout=(3.5, 9.0),
        )
        if r.status_code == 200 and r.text.strip():
            raw = r.text.strip()
            res = parse_assistant_json(raw, fallback_transcript=user_text)
            if res and res.get("reply"):
                res["model"] = "pollinations"
                return res
            return {"ok": True, "offline": False, "model": "pollinations", "transcript": user_text, "reply": raw[:500], "actions": []}
    except Exception:
        pass
    return None


def synthesize_gemini_tts(text: str, voice_name: str, gem_keys: list[str]) -> tuple[bytes | None, str]:
    """Natural Tehran Persian & English Gemini Neural TTS (Aoede, Charon, Kore, Puck, Fenrir)."""
    clean = (text or "").strip()[:320]
    if not clean or not gem_keys:
        return None, ""
    is_fa = bool(re.search(r"[\u0600-\u06FF]", clean))
    allowed = {"Aoede", "Puck", "Charon", "Kore", "Fenrir", "Zephyr", "Leda", "Orus"}
    req_voice = voice_name if voice_name in allowed else "Aoede"
    prompt = f"با لحن فارسی تهرانی طبیعی و گرم بخوان: {clean}" if is_fa else f"Speak naturally: {clean}"

    for idx, gk in enumerate(gem_keys):
        if time.time() < _COOL.get(f"gemtts:{idx}", 0.0):
            continue
        try:
            payload = {
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {
                    "responseModalities": ["AUDIO"],
                    "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": req_voice}}},
                },
            }
            url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash-preview-tts:generateContent?key={gk}"
            r = _HTTP.post(url, json=payload, timeout=(3.5, 16.0))
            if r.status_code != 200:
                if r.status_code == 429 or "quota" in r.text.lower():
                    _COOL[f"gemtts:{idx}"] = time.time() + 45.0
                continue
            parts = (r.json().get("candidates") or [{}])[0].get("content", {}).get("parts", [])
            for pt in parts:
                in_d = pt.get("inlineData") or {}
                b64 = in_d.get("data")
                if not b64:
                    continue
                raw_audio = base64.b64decode(b64)
                mime_raw = (in_d.get("mimeType") or "").lower()
                if "l16" in mime_raw or "pcm" in mime_raw or not mime_raw:
                    m_sr = re.search(r"rate=(\d+)", mime_raw)
                    sr = int(m_sr.group(1)) if m_sr else 24000
                    wbuf = io.BytesIO()
                    with wave.open(wbuf, "wb") as wf:
                        wf.setnchannels(1)
                        wf.setsampwidth(2)
                        wf.setframerate(sr)
                        wf.writeframes(raw_audio)
                    return wbuf.getvalue(), "audio/wav"
                return raw_audio, (mime_raw or "audio/mpeg")
        except Exception:
            continue
    return None, ""
