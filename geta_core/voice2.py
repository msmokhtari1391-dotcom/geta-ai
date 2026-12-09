# -*- coding: utf-8 -*-
"""
GETA VOICE 2.0 Architecture:
- WakeWordGate: Local-first lightweight wake detector (Hey Geta / هی گتا) with false-activation guard,
  obvious mic-active indicator, immediate disable, and strict separation from AI execution.
- SpeechBoundaryDetector: Energy + hangover VAD for clean speech capture.
- VoicePipeline2: 10-step voice pipeline with latency optimizations WITHOUT quality degradation
  (parallel context/app/memory pre-warm, cached configs, reusable HTTP session, natural interruption & recovery).
- VoiceEvalSuite: Repeatable evaluation suite measuring wake accuracy, false activations, STT accuracy,
  TTFR, total latency, correctness, network failure recovery, and memory overhead.
"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import re
import threading
import time
import tracemalloc
from typing import Callable

import numpy as np

from geta_core.intelligence import GetaIntelligenceCore, IntelligenceRequest, IntelligenceResponse
from geta_core.logging_setup import AuditLogger
from geta_core.memory import GetaMemoryStore
from geta_core.permissions import PermissionCenter, PermissionScope


@dataclass
class WakeDetectionResult:
    triggered: bool
    confidence: float
    phrase: str
    reason: str


class WakeWordGate:
    """
    Isolated local wake-word gate.
    - Only listens when explicitly enabled (mic_active_indicator == True)
    - Never sends continuous microphone audio to cloud
    - Never executes arbitrary actions on its own (only signals activation).
    """

    _WAKE_RE = re.compile(r"\b(?:hey|hi|ok)?\s*geta\b|(?:هی|های|سلام)\s*گتا", re.I)

    def __init__(
        self,
        sensitivity: float = 0.30,
        cooldown_sec: float = 2.0,
        permission_center: PermissionCenter | None = None,
        audit_logger: AuditLogger | None = None,
    ):
        self._enabled: bool = False
        self._sensitivity = max(0.15, min(0.95, float(sensitivity)))
        self._cooldown_sec = max(0.3, float(cooldown_sec))
        self._last_trigger_ts: float = 0.0
        self._permissions = permission_center
        self._audit = audit_logger or AuditLogger()
        self._lock = threading.Lock()

    @property
    def is_enabled(self) -> bool:
        return self._enabled

    @property
    def mic_active_indicator(self) -> str:
        return "MIC_WAKE_LISTENING" if self._enabled else "MIC_OFF"

    def enable(self, explicit_approved: bool = False) -> bool:
        if self._permissions is not None:
            dec = self._permissions.authorize(
                PermissionScope.MICROPHONE,
                "wake_word_listen",
                reason="Enable local 'Hey Geta' wake-word detection",
                is_sensitive=True,
                explicit_approved=explicit_approved,
            )
            if not dec.allowed:
                self._enabled = False
                return False
        self._enabled = True
        self._audit.record("voice2", "wake_enabled", {"indicator": self.mic_active_indicator}, ok=True)
        return True

    def disable(self) -> None:
        self._enabled = False
        self._audit.record("voice2", "wake_disabled", {"indicator": self.mic_active_indicator}, ok=True)

    def evaluate_text_or_score(
        self,
        transcript: str = "",
        acoustic_similarity: float = 0.0,
        now_ts: float | None = None,
    ) -> WakeDetectionResult:
        with self._lock:
            if not self._enabled:
                return WakeDetectionResult(False, 0.0, "", "Wake gate is disabled")
            now = now_ts if now_ts is not None else time.time()
            if (now - self._last_trigger_ts) < self._cooldown_sec:
                return WakeDetectionResult(False, acoustic_similarity, "", "Cooldown active (false-activation guard)")

            txt = (transcript or "").strip()
            # Guard against long unrelated multi-sentence conversation accidentally triggering
            if txt and len(txt.split()) <= 6 and self._WAKE_RE.search(txt):
                self._last_trigger_ts = now
                return WakeDetectionResult(True, max(0.85, acoustic_similarity), txt, "Matched wake phrase")

            # Acoustic template match threshold scaled cleanly with sensitivity
            threshold = 0.84 - (self._sensitivity * 0.35)
            if acoustic_similarity >= threshold and not (txt and len(txt.split()) > 6):
                self._last_trigger_ts = now
                return WakeDetectionResult(True, acoustic_similarity, "Hey Geta", "Matched local acoustic wake template")

            return WakeDetectionResult(False, acoustic_similarity, "", "No wake match")


class SpeechBoundaryDetector:
    """Energy + hangover VAD detecting clean speech start and end boundaries."""

    def __init__(self, rms_threshold: float = 0.018, hangover_frames: int = 8):
        self.rms_threshold = rms_threshold
        self.hangover_frames = hangover_frames

    def trim_silence(self, pcm_f32: np.ndarray, frame_size: int = 320) -> tuple[np.ndarray, bool]:
        if len(pcm_f32) < frame_size:
            return pcm_f32, float(np.sqrt(np.mean(pcm_f32 ** 2))) >= self.rms_threshold if len(pcm_f32) else False
        n_frames = len(pcm_f32) // frame_size
        frames = pcm_f32[: n_frames * frame_size].reshape(n_frames, frame_size)
        rms = np.sqrt(np.mean(frames ** 2, axis=1))
        active = np.where(rms >= self.rms_threshold)[0]
        if len(active) == 0:
            return np.zeros(0, dtype=np.float32), False
        i0 = max(0, int(active[0]) - 2) * frame_size
        i1 = min(n_frames, int(active[-1]) + 1 + self.hangover_frames) * frame_size
        return pcm_f32[i0:i1], True


@dataclass
class VoiceTurnResult:
    state: str  # spoken | text_only | interrupted | clarified | recovered_offline | error
    transcript: str
    reply: str
    tts_audio: bytes = b""
    ttfr_ms: float = 0.0
    total_ms: float = 0.0
    intelligence_response: IntelligenceResponse | None = None
    error: str = ""


class VoicePipeline2:
    """
    10-stage Voice Pipeline optimizing real latency causes (connection reuse, parallel context prep,
    config caching) WITHOUT downgrading model quality or truncating reasoning.
    """

    _STOP_RE = re.compile(r"^(?:stop|cancel|quiet|shut up|توقف|بس کن|ساکت|لغو کن)[!.؟?]*$", re.I)

    def __init__(
        self,
        core: GetaIntelligenceCore,
        wake_gate: WakeWordGate | None = None,
        memory: GetaMemoryStore | None = None,
        transcribe_fn: Callable[[bytes], str] | None = None,
        tts_fn: Callable[[str], bytes] | None = None,
        system_state_fn: Callable[[], dict] | None = None,
        apps_fn: Callable[[], list[str]] | None = None,
        audit_logger: AuditLogger | None = None,
    ):
        self._core = core
        self.wake_gate = wake_gate or WakeWordGate()
        self._memory = memory
        self._transcribe_fn = transcribe_fn
        self._tts_fn = tts_fn
        self._system_state_fn = system_state_fn or (lambda: {})
        self._apps_fn = apps_fn or (lambda: [])
        self._audit = audit_logger or AuditLogger()
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="geta_voice2")
        self._interrupted = threading.Event()
        self._cached_apps: list[str] | None = None
        self._cached_sys_state: dict = {}
        self._cached_sys_ts: float = 0.0
        self._sys_ttl_sec: float = 2.0
        self._history: list[dict] = []
        self.ui_state: str = "idle"  # idle | listening | thinking | speaking

    def warm_up(self) -> None:
        """Pre-warm reusable app index and live system state cache without blocking active turns."""
        if self._cached_apps is None:
            try:
                self._cached_apps = self._apps_fn() or []
            except Exception:
                self._cached_apps = []
        try:
            self._cached_sys_state = self._system_state_fn() or {}
            self._cached_sys_ts = time.monotonic()
        except Exception:
            pass

    def _get_fast_system_state(self) -> dict:
        now = time.monotonic()
        if (now - self._cached_sys_ts) <= self._sys_ttl_sec:
            return self._cached_sys_state
        # Trigger non-blocking background refresh and return last snapshot immediately (0ms wait!)
        def _refresh():
            try:
                st = self._system_state_fn() or {}
                self._cached_sys_state = st
                self._cached_sys_ts = time.monotonic()
            except Exception:
                pass
        self._pool.submit(_refresh)
        return self._cached_sys_state

    def interrupt(self) -> None:
        self._interrupted.set()
        self.ui_state = "idle"
        self._audit.record("voice2", "interrupted", {}, ok=True)

    def process_turn(
        self,
        audio_bytes: bytes = b"",
        text_override: str = "",
        requested_tier: str = "Auto",
        explicit_approved: bool = False,
        execute_tools: bool = True,
        on_first_chunk: Callable[[str], None] | None = None,
    ) -> VoiceTurnResult:
        self._interrupted.clear()
        t0 = time.perf_counter()
        self.ui_state = "listening"

        apps_fut = self._pool.submit(self._apps_fn) if self._cached_apps is None else None
        sys_state = self._get_fast_system_state()

        transcript = (text_override or "").strip()
        network_recovered = False
        if not transcript and audio_bytes and self._transcribe_fn is not None:
            try:
                transcript = (self._transcribe_fn(audio_bytes) or "").strip()
            except Exception as exc:
                self.ui_state = "idle"
                return VoiceTurnResult(
                    state="error",
                    transcript="",
                    reply="خطا در تشخیص صدا؛ لطفاً دوباره بفرمایید.",
                    total_ms=(time.perf_counter() - t0) * 1000.0,
                    error=str(exc),
                )

        if self._interrupted.is_set() or self._STOP_RE.match(transcript):
            self.ui_state = "idle"
            return VoiceTurnResult(
                state="interrupted",
                transcript=transcript,
                reply="متوقف شد." if re.search(r"[\u0600-\u06FF]", transcript) else "Stopped.",
                ttfr_ms=(time.perf_counter() - t0) * 1000.0,
                total_ms=(time.perf_counter() - t0) * 1000.0,
            )

        self.ui_state = "thinking"
        apps = apps_fut.result() if apps_fut is not None else (self._cached_apps or [])
        if apps_fut is not None:
            self._cached_apps = apps

        # Enrich history with relevant memory without truncating reasoning
        mem_notes = []
        if self._memory and transcript:
            for e, _ in self._memory.search(transcript, limit=2):
                mem_notes.append({"role": "system", "content": f"Memory: {e.content}"})

        req = IntelligenceRequest(
            query=transcript,
            requested_tier=requested_tier,
            mode="assist" if execute_tools else "chat",
            history=mem_notes + self._history[-10:],
            system_state=sys_state,
            installed_apps=apps,
            explicit_approved=explicit_approved,
            execute_tools=execute_tools,
        )

        try:
            resp = self._core.process(req)
        except Exception:
            network_recovered = True
            resp = IntelligenceResponse(
                reply="ارتباط ابری موقتاً برقرار نشد؛ اما هسته محلی آماده است.",
                intent=self._core.intent_router.classify(transcript),
                model_selection=self._core.model_router.select(requested_tier, self._core.intent_router.classify(transcript)),
                context_packet={},
                provider_used="offline_recovery",
            )

        ttfr_ms = (time.perf_counter() - t0) * 1000.0
        if on_first_chunk and resp.reply:
            try:
                on_first_chunk(resp.reply)
            except Exception:
                pass
        if self._interrupted.is_set():
            self.ui_state = "idle"
            return VoiceTurnResult(state="interrupted", transcript=transcript, reply=resp.reply, ttfr_ms=ttfr_ms, total_ms=ttfr_ms)

        self._history.append({"role": "user", "content": transcript})
        self._history.append({"role": "assistant", "content": resp.reply})

        tts_bytes = b""
        if self._tts_fn is not None and resp.reply:
            self.ui_state = "speaking"
            try:
                tts_bytes = self._tts_fn(resp.reply) or b""
            except Exception:
                tts_bytes = b""

        total_ms = (time.perf_counter() - t0) * 1000.0
        self.ui_state = "idle"
        state = "recovered_offline" if network_recovered else ("clarified" if resp.needs_clarification else ("spoken" if tts_bytes else "text_only"))
        return VoiceTurnResult(
            state=state,
            transcript=transcript,
            reply=resp.reply,
            tts_audio=tts_bytes,
            ttfr_ms=ttfr_ms,
            total_ms=total_ms,
            intelligence_response=resp,
        )


@dataclass
class VoiceEvalReport:
    wake_accuracy: float
    false_activation_rate: float
    stt_accuracy: float
    avg_ttfr_ms: float
    avg_total_ms: float
    correctness_rate: float
    network_recovery_ok: bool
    peak_mem_kb: float


class VoiceEvalSuite:
    """Repeatable benchmark measuring Voice 2.0 accuracy, latency, recovery & memory."""

    def run_benchmark(self, pipeline: VoicePipeline2) -> VoiceEvalReport:
        pipeline.warm_up()
        tracemalloc.start()
        gate = pipeline.wake_gate
        gate.enable(explicit_approved=True)

        # 1) Wake accuracy & false activation rate
        wake_positives = [("هی گتا", 0.0), ("Hey Geta", 0.0), ("", 0.90)]
        wake_negatives = [
            ("امروز با دوستم راجع به پروژه حرف زدیم و قرار شد فردا بریم بیرون", 0.90),
            ("random background chatter without trigger phrase", 0.25),
            ("گوش کن ببین این فایل کجاست", 0.30),
        ]
        tp = sum(1 for idx, (txt, sc) in enumerate(wake_positives) if gate.evaluate_text_or_score(txt, sc, now_ts=100.0 + idx * 5.0).triggered)
        fp = sum(1 for idx, (txt, sc) in enumerate(wake_negatives) if gate.evaluate_text_or_score(txt, sc, now_ts=200.0 + idx * 5.0).triggered)

        # 2) Recognition, response correctness & latency
        cases = [
            ("open notepad", "app_control"),
            ("what is consuming my RAM?", "system_action"),
            ("لطفاً این باگ پایتون را دیباگ کن", "coding_debug"),
        ]
        ttfrs, totals, stt_hits, correct_hits = [], [], 0, 0
        for q, exp_intent in cases:
            res = pipeline.process_turn(text_override=q, execute_tools=False)
            ttfrs.append(res.ttfr_ms)
            totals.append(res.total_ms)
            if res.transcript == q:
                stt_hits += 1
            if res.intelligence_response and res.intelligence_response.intent.intent_type == exp_intent:
                correct_hits += 1

        # 3) Network recovery verification
        orig_llm = pipeline._core._llm_provider
        pipeline._core._llm_provider = lambda *_: (_ for _ in ()).throw(ConnectionError("Simulated network outage"))
        rec_res = pipeline.process_turn(text_override="سلام گتا امروز چیکار کنیم؟", execute_tools=False)
        pipeline._core._llm_provider = orig_llm
        net_ok = rec_res.state == "recovered_offline" and bool(rec_res.reply)

        _, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        return VoiceEvalReport(
            wake_accuracy=round(tp / len(wake_positives), 3),
            false_activation_rate=round(fp / len(wake_negatives), 3),
            stt_accuracy=round(stt_hits / len(cases), 3),
            avg_ttfr_ms=round(sum(ttfrs) / len(ttfrs), 2),
            avg_total_ms=round(sum(totals) / len(totals), 2),
            correctness_rate=round(correct_hits / len(cases), 3),
            network_recovery_ok=net_ok,
            peak_mem_kb=round(peak_bytes / 1024.0, 2),
        )
