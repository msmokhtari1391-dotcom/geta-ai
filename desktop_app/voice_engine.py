# -*- coding: utf-8 -*-
"""Clean Audio Capture, Anti-Phantom 'Hey Geta' Wake Engine, DTW Offline Commands & Playback."""

import collections
import io
import math
import os
import subprocess
import sys
import threading
import time
import wave

import numpy as np
from PyQt6.QtCore import QBuffer, QIODevice, QObject, QTimer, QUrl, pyqtSignal
from PyQt6.QtMultimedia import (
    QAudio,
    QAudioFormat,
    QAudioOutput,
    QAudioSource,
    QMediaDevices,
    QMediaPlayer,
)

from config import get_app_data_dir

SAMPLE_RATE = 16000
CHANNELS = 1


def get_wake_samples_path() -> str:
    return os.path.join(get_app_data_dir(), "wake_samples.npz")


def get_offline_commands_path() -> str:
    return os.path.join(get_app_data_dir(), "offline_voice_commands.npz")


def pcm_to_wav_bytes(pcm_bytes: bytes, sr: int = SAMPLE_RATE) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(CHANNELS)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def _mel_filterbank(n_fft: int = 512, sr: int = SAMPLE_RATE, n_mels: int = 20) -> np.ndarray:
    f_min, f_max = 90.0, min(7400.0, sr / 2.0 - 100.0)
    mel_min = 2595.0 * np.log10(1.0 + f_min / 700.0)
    mel_max = 2595.0 * np.log10(1.0 + f_max / 700.0)
    mels = np.linspace(mel_min, mel_max, n_mels + 2)
    hz = 700.0 * (10.0 ** (mels / 2595.0) - 1.0)
    bins = np.floor((n_fft + 1) * hz / sr).astype(int)
    fb = np.zeros((n_mels, n_fft // 2 + 1), dtype=np.float32)
    for m in range(1, n_mels + 1):
        f_l, f_c, f_r = bins[m - 1], bins[m], bins[m + 1]
        if f_c > f_l:
            for k in range(f_l, f_c):
                fb[m - 1, k] = (k - f_l) / (f_c - f_l)
        if f_r > f_c:
            for k in range(f_c, f_r):
                fb[m - 1, k] = (f_r - k) / (f_r - f_c)
    return fb


_MEL_FB = _mel_filterbank(512, SAMPLE_RATE, 20)
_HANN_WIN = np.hanning(400).astype(np.float32)


def compute_mfcc_features(pcm_i16: np.ndarray) -> np.ndarray | None:
    """Compute normalized 20-dim Log-Mel spectral feature sequence from 16kHz mono int16 audio."""
    if pcm_i16 is None or len(pcm_i16) < 2400:
        return None
    x = pcm_i16.astype(np.float32) / 32768.0
    x = x - np.mean(x)
    hop = 160
    win_len = 400
    if len(x) < win_len + hop * 4:
        return None

    x = np.append(x[0], x[1:] - 0.97 * x[:-1])
    n_frames = 1 + (len(x) - win_len) // hop
    if n_frames < 8:
        return None
    frames = np.lib.stride_tricks.sliding_window_view(x, win_len)[::hop][:n_frames]
    energies = np.sqrt(np.mean(frames ** 2, axis=1) + 1e-12)
    peak_e = float(np.max(energies))
    if peak_e < 0.005:
        return None
    active = np.where(energies >= peak_e * 0.12)[0]
    if len(active) < 6:
        return None
    i0 = max(0, int(active[0]) - 2)
    i1 = min(n_frames, int(active[-1]) + 3)
    frames = frames[i0:i1]
    if len(frames) < 6 or len(frames) > 220:
        return None

    windowed = frames * _HANN_WIN[None, :]
    spec = np.abs(np.fft.rfft(windowed, n=512)) ** 2
    mel_e = np.log(np.dot(spec, _MEL_FB.T) + 1e-6)
    mel_e = mel_e - np.mean(mel_e, axis=0, keepdims=True)
    norms = np.linalg.norm(mel_e, axis=1, keepdims=True) + 1e-6
    return (mel_e / norms).astype(np.float32)


def dtw_cosine_distance(a: np.ndarray, b: np.ndarray) -> float:
    """Fast length-normalized cosine DTW distance in [0.0 .. 2.0] (lower = closer match)."""
    if a is None or b is None or len(a) < 4 or len(b) < 4:
        return 2.0
    ratio = max(len(a), len(b)) / max(1, min(len(a), len(b)))
    if ratio > 2.35:
        return 2.0

    dist_mat = np.clip(1.0 - np.dot(a, b.T), 0.0, 2.0)
    n, m = dist_mat.shape
    dp = np.full((n + 1, m + 1), 1e9, dtype=np.float32)
    dp[0, 0] = 0.0
    for i in range(1, n + 1):
        row_d = dist_mat[i - 1]
        prev_dp = dp[i - 1]
        cur_dp = dp[i]
        for j in range(1, m + 1):
            cur_dp[j] = row_d[j - 1] + min(prev_dp[j], cur_dp[j - 1], prev_dp[j - 1])
    return float(dp[n, m] / (n + m))


def load_wake_templates() -> list[dict]:
    p = get_wake_samples_path()
    if not os.path.exists(p):
        return []
    try:
        data = np.load(p, allow_pickle=True)
        raw_items = data["items"].tolist() if "items" in data else []
        out = []
        for it in raw_items:
            if isinstance(it, dict) and "feat" in it:
                out.append({
                    "id": str(it.get("id") or ""),
                    "label": str(it.get("label") or "Hey Geta"),
                    "feat": np.asarray(it["feat"], dtype=np.float32),
                    "created_at": float(it.get("created_at") or 0),
                })
        return out
    except Exception:
        return []


def save_wake_templates(items: list[dict]) -> None:
    p = get_wake_samples_path()
    tmp = p + ".tmp.npz"
    arr = np.array(items, dtype=object)
    np.savez(tmp, items=arr)
    os.replace(tmp, p)


def load_offline_voice_commands() -> list[dict]:
    p = get_offline_commands_path()
    if not os.path.exists(p):
        return []
    try:
        data = np.load(p, allow_pickle=True)
        raw_items = data["items"].tolist() if "items" in data else []
        out = []
        for it in raw_items:
            if isinstance(it, dict) and "feat" in it and it.get("action_key"):
                out.append({
                    "id": str(it.get("id") or ""),
                    "label": str(it.get("label") or it["action_key"]),
                    "action_key": str(it["action_key"]),
                    "action_param": str(it.get("action_param") or ""),
                    "feat": np.asarray(it["feat"], dtype=np.float32),
                    "created_at": float(it.get("created_at") or 0),
                })
        return out
    except Exception:
        return []


def save_offline_voice_commands(items: list[dict]) -> None:
    p = get_offline_commands_path()
    tmp = p + ".tmp.npz"
    arr = np.array(items, dtype=object)
    np.savez(tmp, items=arr)
    os.replace(tmp, p)


def delete_offline_voice_command(cmd_id: str) -> bool:
    items = load_offline_voice_commands()
    kept = [it for it in items if it.get("id") != cmd_id]
    if len(kept) == len(items):
        return False
    save_offline_voice_commands(kept)
    return True


def _wav_bytes_to_pcm_i16(wav_bytes: bytes) -> np.ndarray | None:
    if not wav_bytes or len(wav_bytes) < 60:
        return None
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            frames = wf.readframes(wf.getnframes())
            return np.frombuffer(frames[: (len(frames) // 2) * 2], dtype=np.int16)
    except Exception:
        return None


def match_offline_voice_command(wav_bytes: bytes, threshold: float = 0.31) -> dict | None:
    """Match recorded WAV speech ONLY against explicit user-recorded DTW offline voice commands."""
    tmpls = load_offline_voice_commands()
    if not tmpls:
        return None
    pcm = _wav_bytes_to_pcm_i16(wav_bytes)
    feat = compute_mfcc_features(pcm) if pcm is not None else None
    if feat is None or len(feat) < 12:
        return None
    best_d = 2.0
    best_item = None
    for tmpl in tmpls:
        tfeat = tmpl.get("feat")
        if tfeat is None or len(tfeat) < 8:
            continue
        ratio = len(feat) / float(len(tfeat))
        if ratio < 0.55 or ratio > 1.85:
            continue
        d = dtw_cosine_distance(feat, tfeat)
        if d < best_d:
            best_d = d
            best_item = tmpl
    strict_limit = max(0.14, min(0.21, float(threshold) * 0.45))
    if best_item is not None and best_d <= strict_limit:
        return {
            "action_key": best_item["action_key"],
            "action_param": best_item.get("action_param") or "",
            "label": best_item.get("label") or best_item["action_key"],
            "distance": round(best_d, 3),
        }
    return None


def recognize_wav_offline_sapi(wav_bytes: bytes, lang: str = "auto") -> str:
    """Strictly English-only high-confidence offline SAPI command recognizer (never guesses on Persian)."""
    if sys.platform != "win32" or lang != "en" or not wav_bytes or len(wav_bytes) < 3200:
        return ""
    tmp_wav = os.path.join(get_app_data_dir(), "offline_cmd.wav")
    try:
        with open(tmp_wav, "wb") as f:
            f.write(wav_bytes)
        safe_wav = tmp_wav.replace("\\", "\\\\")
        ps_script = f"""
Add-Type -AssemblyName System.Speech
$rec = $null
try {{
    $rec = New-Object System.Speech.Recognition.SpeechRecognitionEngine([System.Globalization.CultureInfo]::GetCultureInfo("en-US"))
}} catch {{ exit 0 }}
$phrases = @(
    "open chrome", "close chrome", "open edge", "close edge",
    "open notepad", "close notepad", "open calculator", "close calculator",
    "open explorer", "open settings", "open terminal", "open task manager",
    "sleep windows", "shut down", "shutdown windows", "restart windows",
    "cancel shutdown", "lock pc", "volume up", "volume down", "mute"
)
$c = New-Object System.Speech.Recognition.Choices
$c.Add([string[]]$phrases)
$wg = New-Object System.Speech.Recognition.Grammar((New-Object System.Speech.Recognition.GrammarBuilder($c)))
$wg.Name = "CmdGrammar"
$wg.Weight = 0.55
$rec.LoadGrammar($wg)
try {{
    $rGb = New-Object System.Speech.Recognition.GrammarBuilder
    $rGb.AppendWildcard()
    $rg = New-Object System.Speech.Recognition.Grammar($rGb)
    $rg.Name = "NoiseCatch"
    $rg.Weight = 0.45
    $rec.LoadGrammar($rg)
}} catch {{}}
$rec.SetInputToWaveFile("{safe_wav}")
$res = $rec.Recognize()
if ($res -ne $null -and $res.Grammar -ne $null -and $res.Grammar.Name -eq "CmdGrammar" -and $res.Confidence -ge 0.78) {{
    [Console]::Out.WriteLine($res.Text)
}}
"""
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        r = subprocess.run(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=5,
            startupinfo=si,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return (r.stdout or "").strip().splitlines()[0].strip() if (r.stdout or "").strip() else ""
    except Exception:
        return ""


class _DefaultGetaSpeechWatcher:
    """Streaming Windows SpeechRecognizer with unified WakeGrammar, parent-PID watchdog, and orphan cleanup."""

    def __init__(self, on_detected):
        self._on_detected = on_detected
        self._proc = None
        self._stop = False
        self._paused = False
        self._followup = False
        self._thread = None

    def start(self):
        if sys.platform != "win32" or self._thread is not None:
            return
        self._stop = False
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def set_paused(self, paused: bool):
        self._paused = bool(paused)

    def set_followup(self, followup: bool):
        self._followup = bool(followup)

    def stop(self):
        self._stop = True
        if self._proc is not None:
            try:
                self._proc.terminate()
            except Exception:
                pass
            self._proc = None

    def _run_loop(self):
        # Clean up any stale orphaned GetaWakeEvt PowerShell instances from earlier crashes/kills
        try:
            si_c = subprocess.STARTUPINFO()
            si_c.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            subprocess.run(
                [
                    "powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command",
                    "Get-CimInstance Win32_Process -Filter \"Name='powershell.exe'\" -EA SilentlyContinue | "
                    "Where-Object { $_.CommandLine -like '*GetaWakeEvt*' -and $_.ProcessId -ne $PID } | "
                    "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -EA SilentlyContinue }",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=4.0,
                startupinfo=si_c,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception:
            pass

        parent_pid = os.getpid()
        ps_script = r"""
$parentPid = __PARENT_PID__
Add-Type -AssemblyName System.Speech
$rec = $null
try {
    $rec = New-Object System.Speech.Recognition.SpeechRecognitionEngine([System.Globalization.CultureInfo]::GetCultureInfo("en-US"))
} catch {
    try { $rec = New-Object System.Speech.Recognition.SpeechRecognitionEngine } catch { exit 1 }
}
$choices = New-Object System.Speech.Recognition.Choices
$choices.Add([string[]]@(
    "Hey Geta", "Hey Getta", "Hey Gita", "Hey Geeta", "Hey Gata", "Hi Geta", "A Geta",
    "Geta", "Getta", "Gitta", "Geeta", "Gita", "Gheta", "Ghetta"
))
$gb = New-Object System.Speech.Recognition.GrammarBuilder($choices)
$wg = New-Object System.Speech.Recognition.Grammar($gb)
$wg.Name = "WakeGrammar"
$wg.Weight = 0.85
$rec.LoadGrammar($wg)

try {
    $rGb = New-Object System.Speech.Recognition.GrammarBuilder
    $rGb.AppendWildcard()
    $rg = New-Object System.Speech.Recognition.Grammar($rGb)
    $rg.Name = "NoiseCatch"
    $rg.Weight = 0.15
    $rec.LoadGrammar($rg)
} catch {}
try { $rec.SetInputToDefaultAudioDevice() } catch { exit 1 }
$rec.BabbleTimeout = [TimeSpan]::FromSeconds(0)
$null = Register-ObjectEvent -InputObject $rec -EventName SpeechRecognized -SourceIdentifier "GetaWakeEvt"
$rec.RecognizeAsync([System.Speech.Recognition.RecognizeMode]::Multiple)
while ($true) {
    if (-not (Get-Process -Id $parentPid -ErrorAction SilentlyContinue)) { break }
    $ev = Wait-Event -SourceIdentifier "GetaWakeEvt" -Timeout 2
    if ($ev -ne $null) {
        try {
            $res = $ev.SourceEventArgs.Result
            if ($res -ne $null -and $res.Grammar -ne $null -and $res.Grammar.Name -eq "WakeGrammar") {
                $durMs = 700
                if ($res.Audio -ne $null) { $durMs = $res.Audio.Duration.TotalMilliseconds }
                if ($res.Words.Count -ge 2 -and $res.Confidence -ge 0.50) {
                    if ($durMs -ge 340 -and $durMs -le 2400) {
                        [Console]::Out.WriteLine("WAKE:" + $res.Text + "|" + [Math]::Round($res.Confidence, 2))
                        [Console]::Out.Flush()
                    }
                } elseif ($res.Words.Count -eq 1 -and $res.Confidence -ge 0.58) {
                    if ($durMs -ge 220 -and $durMs -le 1800) {
                        [Console]::Out.WriteLine("FOLLOWUP:" + $res.Text + "|" + [Math]::Round($res.Confidence, 2))
                        [Console]::Out.Flush()
                    }
                }
            }
        } catch {}
        Remove-Event -EventIdentifier $ev.EventIdentifier -ErrorAction SilentlyContinue
    }
}
try { $rec.RecognizeAsyncCancel(); $rec.Dispose() } catch {}
""".replace("__PARENT_PID__", str(parent_pid))
        while not self._stop:
            rc = 0
            try:
                si = subprocess.STARTUPINFO()
                si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                self._proc = subprocess.Popen(
                    ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_script],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    startupinfo=si,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                for line in self._proc.stdout:
                    if self._stop:
                        break
                    s = (line or "").strip()
                    if s.startswith("WAKE:") and not self._paused:
                        self._on_detected("wake", s[5:])
                    elif s.startswith("FOLLOWUP:") and not self._paused and self._followup:
                        self._on_detected("followup", s[9:])
                rc = self._proc.wait()
            except Exception:
                rc = 1
            if self._stop or rc == 1:
                break
            time.sleep(2.5)


class VoiceCaptureEngine(QObject):
    """Clean QtMultimedia mic capture with universal PCM resampling, calibrated dB, Wake, and Command VAD."""

    level_changed = pyqtSignal(float)
    wake_triggered = pyqtSignal(str)
    command_audio_ready = pyqtSignal(bytes)
    command_no_speech = pyqtSignal()
    training_finished = pyqtSignal(bool, str, int)

    MODE_STANDBY = "standby"
    MODE_COMMAND = "command"
    MODE_TRAINING = "training"
    MODE_PAUSED = "paused"

    def __init__(
        self,
        parent=None,
        standby_enabled: bool = True,
        default_geta_enabled: bool = True,
        sensitivity: float = 0.30,
    ):
        super().__init__(parent)
        self._standby_enabled = bool(standby_enabled)
        self._default_geta_enabled = bool(default_geta_enabled)
        self._sensitivity = max(0.20, min(0.45, float(sensitivity)))
        self._mode = self.MODE_STANDBY if standby_enabled else self.MODE_PAUSED
        self._templates = load_wake_templates()

        self._audio_src: QAudioSource | None = None
        self._io_dev: QIODevice | None = None
        self._cap_sr = SAMPLE_RATE
        self._cap_ch = CHANNELS
        self._cap_fmt = QAudioFormat.SampleFormat.Int16

        self._preroll = collections.deque(maxlen=48)  # ~0.5s
        self._active_buf = bytearray()
        self._speech_started = False
        self._speech_start_ts = 0.0
        self._last_voice_ts = 0.0
        self._cmd_open_ts = 0.0
        self._cmd_voiced_chunks = 0
        self._cmd_peak_rms = 0.0

        self._last_standby_voice_ts = 0.0
        self._standby_voice_streak = 0
        self._ambient_rms = 0.008
        self._last_wake_ts = 0.0
        self._followup_open = False

        self._mic_wd = QTimer(self)
        self._mic_wd.timeout.connect(self.ensure_mic_active)
        self._mic_wd.start(5000)

        self._train_label = "Hey Geta / هی گتا"
        self._train_action_key = ""
        self._train_action_param = ""
        self._train_buf = bytearray()
        self._train_end_ts = 0.0
        self._train_done_guard = True
        self._train_timer = QTimer(self)
        self._train_timer.setSingleShot(True)
        self._train_timer.timeout.connect(self._finalize_training)

        self._sapi_watcher = _DefaultGetaSpeechWatcher(self._on_sapi_wake)
        self._setup_audio()

    def reload_settings(self, standby_enabled: bool, default_geta_enabled: bool, sensitivity: float):
        self._standby_enabled = bool(standby_enabled)
        self._default_geta_enabled = bool(default_geta_enabled)
        self._sensitivity = max(0.20, min(0.45, float(sensitivity)))
        self._templates = load_wake_templates()
        if self._mode in (self.MODE_STANDBY, self.MODE_PAUSED):
            self._mode = self.MODE_STANDBY if self._standby_enabled else self.MODE_PAUSED
        self._sync_sapi_state()

    def reload_templates(self):
        self._templates = load_wake_templates()

    def _sync_sapi_state(self):
        if self._standby_enabled and (self._default_geta_enabled or self._followup_open):
            self._sapi_watcher.set_paused(self._mode != self.MODE_STANDBY)
            self._sapi_watcher.set_followup(self._followup_open)
            self._sapi_watcher.start()
        else:
            self._sapi_watcher.set_followup(False)
            self._sapi_watcher.set_paused(True)

    def _on_sapi_wake(self, kind: str, detail: str):
        now = time.monotonic()
        cooldown = 1.4 if self._followup_open else 3.2
        if self._mode != self.MODE_STANDBY or (now - self._last_wake_ts) < cooldown:
            return
        if kind == "followup" and not self._followup_open:
            return
        try:
            conf_val = float(detail.rsplit("|", 1)[-1])
        except Exception:
            conf_val = 0.0
        if self._audio_src is not None and conf_val < 0.70 and (now - self._last_standby_voice_ts) > 3.5:
            return
        self._last_wake_ts = now
        lbl = f"Geta ({detail})" if kind == "followup" else f"Hey Geta ({detail})"
        self.wake_triggered.emit(lbl)

    def ensure_mic_active(self):
        if not self.has_microphone():
            return
        try:
            if self._audio_src is None or self._io_dev is None or self._audio_src.state() == QAudio.State.StoppedState:
                self._setup_audio()
        except Exception:
            pass

    def has_microphone(self) -> bool:
        try:
            dev = QMediaDevices.defaultAudioInput()
            return dev is not None and not dev.isNull()
        except Exception:
            return False

    def _setup_audio(self):
        if not self.has_microphone():
            self._sync_sapi_state()
            return
        try:
            fmt = QAudioFormat()
            fmt.setSampleRate(SAMPLE_RATE)
            fmt.setChannelCount(CHANNELS)
            fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
            dev = QMediaDevices.defaultAudioInput()
            if not dev.isFormatSupported(fmt):
                fmt = dev.preferredFormat()
            self._cap_sr = max(8000, int(fmt.sampleRate() or SAMPLE_RATE))
            self._cap_ch = max(1, int(fmt.channelCount() or CHANNELS))
            self._cap_fmt = fmt.sampleFormat()
            self._audio_src = QAudioSource(dev, fmt, self)
            self._audio_src.setBufferSize(self._cap_sr * self._cap_ch * 4)
            self._io_dev = self._audio_src.start()
            if self._io_dev is not None:
                self._io_dev.readyRead.connect(self._on_audio_ready)
        except Exception:
            self._audio_src = None
            self._io_dev = None
        self._sync_sapi_state()

    def _to_16k_mono_int16(self, raw: bytes) -> np.ndarray:
        if not raw:
            return np.empty(0, dtype=np.int16)
        sf = self._cap_fmt
        if sf == QAudioFormat.SampleFormat.Float:
            n = len(raw) // 4
            if n == 0:
                return np.empty(0, dtype=np.int16)
            arr = np.frombuffer(raw[: n * 4], dtype=np.float32)
        elif sf == QAudioFormat.SampleFormat.Int32:
            n = len(raw) // 4
            if n == 0:
                return np.empty(0, dtype=np.int16)
            arr = np.frombuffer(raw[: n * 4], dtype=np.int32).astype(np.float32) / 2147483648.0
        elif sf == QAudioFormat.SampleFormat.UInt8:
            arr = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
        else:
            n = len(raw) // 2
            if n == 0:
                return np.empty(0, dtype=np.int16)
            arr = np.frombuffer(raw[: n * 2], dtype=np.int16).astype(np.float32) / 32768.0

        if self._cap_ch > 1:
            frames = len(arr) // self._cap_ch
            if frames == 0:
                return np.empty(0, dtype=np.int16)
            arr = arr[: frames * self._cap_ch].reshape(frames, self._cap_ch).mean(axis=1)

        if self._cap_sr != SAMPLE_RATE and len(arr) > 4:
            new_len = max(1, int(round(len(arr) * SAMPLE_RATE / float(self._cap_sr))))
            arr = np.interp(
                np.linspace(0.0, len(arr) - 1.0, new_len, dtype=np.float32),
                np.arange(len(arr), dtype=np.float32),
                arr,
            )

        return np.clip(arr * 32767.0, -32768.0, 32767.0).astype(np.int16)

    def start_command_listen(self):
        self.ensure_mic_active()
        self._active_buf.clear()
        self._preroll.clear()
        self._speech_started = False
        self._followup_open = False
        now = time.monotonic()
        self._speech_start_ts = now
        self._last_voice_ts = now
        self._cmd_open_ts = now
        self._cmd_voiced_chunks = 0
        self._cmd_peak_rms = 0.0
        self._mode = self.MODE_COMMAND
        self._sync_sapi_state()

    def finish_command_now(self):
        """Manually finish and submit currently captured command audio (if clear speech exists)."""
        if self._mode != self.MODE_COMMAND:
            return
        if self._speech_started and self._cmd_voiced_chunks >= 9 and self._cmd_peak_rms >= 0.017 and len(self._active_buf) >= 4800:
            wav_bytes = pcm_to_wav_bytes(bytes(self._active_buf))
            self._active_buf.clear()
            self._speech_started = False
            self._mode = self.MODE_PAUSED
            self._sync_sapi_state()
            self.command_audio_ready.emit(wav_bytes)
        else:
            self._active_buf.clear()
            self._speech_started = False
            self.set_standby(follow_up=True)
            self.command_no_speech.emit()

    def start_training_capture(
        self,
        label: str = "Hey Geta / هی گتا",
        duration_sec: float = 1.7,
        action_key: str = "",
        action_param: str = "",
    ):
        self._train_label = (label or "Hey Geta / هی گتا").strip()[:40]
        self._train_action_key = (action_key or "").strip()
        self._train_action_param = (action_param or "").strip()
        self._train_buf.clear()
        self._train_done_guard = False
        self._train_end_ts = time.monotonic() + duration_sec
        self._mode = self.MODE_TRAINING
        self._sync_sapi_state()
        self._train_timer.start(int(duration_sec * 1000) + 150)

    def _finalize_training(self):
        if self._train_done_guard:
            return
        self._train_done_guard = True
        self._train_timer.stop()
        if self._io_dev is not None:
            try:
                extra = bytes(self._io_dev.readAll())
                if extra:
                    pcm_ex = self._to_16k_mono_int16(extra)
                    if len(pcm_ex):
                        self._train_buf.extend(pcm_ex.tobytes())
            except Exception:
                pass
        raw_bytes = bytes(self._train_buf)
        self._train_buf.clear()
        self.set_standby()

        if len(raw_bytes) < 2400:
            self.training_finished.emit(False, "میکروفون صدایی دریافت نکرد — دسترسی میکروفون ویندوز را چک کنید.", len(self._templates))
            return
        pcm = np.frombuffer(raw_bytes[: (len(raw_bytes) // 2) * 2], dtype=np.int16)
        feat = compute_mfcc_features(pcm)
        if feat is None:
            self.training_finished.emit(False, "صدای واضحی تشخیص داده نشد — نزدیک‌تر صحبت کنید و دوباره بزنید.", len(self._templates))
            return
        if self._train_action_key:
            cmds = load_offline_voice_commands()
            item = {
                "id": f"oc_{int(time.time()*1000)}",
                "label": self._train_label,
                "action_key": self._train_action_key,
                "action_param": self._train_action_param,
                "feat": feat,
                "created_at": time.time(),
            }
            cmds.append(item)
            cmds = cmds[-24:]
            save_offline_voice_commands(cmds)
            self.training_finished.emit(True, f"دستور صوتی آفلاین «{self._train_label}» ذخیره شد.", len(cmds))
        else:
            item = {
                "id": f"w_{int(time.time()*1000)}",
                "label": self._train_label,
                "feat": feat,
                "created_at": time.time(),
            }
            self._templates.append(item)
            self._templates = self._templates[-8:]
            save_wake_templates(self._templates)
            self.training_finished.emit(True, f"صدای بیدارباش «{self._train_label}» ذخیره شد ({len(self._templates)} نمونه).", len(self._templates))

    def set_standby(self, follow_up: bool = False):
        self._active_buf.clear()
        self._speech_started = False
        self._followup_open = bool(follow_up)
        self._mode = self.MODE_STANDBY if self._standby_enabled else self.MODE_PAUSED
        self._sync_sapi_state()

    def set_paused(self):
        self._active_buf.clear()
        self._speech_started = False
        self._mode = self.MODE_PAUSED
        self._sync_sapi_state()

    def stop(self):
        self._mic_wd.stop()
        self._train_timer.stop()
        self._sapi_watcher.stop()
        if self._audio_src is not None:
            try:
                self._audio_src.stop()
            except Exception:
                pass

    def _on_audio_ready(self):
        if self._io_dev is None:
            return
        raw = bytes(self._io_dev.readAll())
        if len(raw) < 4:
            return

        samples = self._to_16k_mono_int16(raw)
        if len(samples) == 0:
            return
        pcm_16k_bytes = samples.tobytes()
        rms = float(np.sqrt(np.mean((samples.astype(np.float32) / 32768.0) ** 2) + 1e-12))
        db = 20.0 * math.log10(max(rms, 1e-5))
        norm_level = min(1.0, max(0.0, (db + 52.0) / 38.0))
        self.level_changed.emit(norm_level)

        if self._mode == self.MODE_PAUSED:
            return

        if self._mode == self.MODE_TRAINING:
            self._train_buf.extend(pcm_16k_bytes)
            if time.monotonic() >= self._train_end_ts:
                self._finalize_training()
            return

        now = time.monotonic()

        if self._mode == self.MODE_COMMAND:
            cmd_thresh = max(0.0085, min(0.028, self._ambient_rms * 1.85))
            is_cmd_voice = rms > cmd_thresh
            if not self._speech_started:
                self._preroll.append(pcm_16k_bytes)
                if is_cmd_voice:
                    self._speech_started = True
                    self._speech_start_ts = now
                    self._last_voice_ts = now
                    self._cmd_voiced_chunks = 1
                    self._cmd_peak_rms = rms
                    for chunk in self._preroll:
                        self._active_buf.extend(chunk)
                    self._preroll.clear()
            else:
                self._active_buf.extend(pcm_16k_bytes)
                if is_cmd_voice:
                    self._last_voice_ts = now
                    self._cmd_voiced_chunks += 1
                    if rms > self._cmd_peak_rms:
                        self._cmd_peak_rms = rms
                elapsed = now - self._speech_start_ts
                silence = now - self._last_voice_ts
                if (silence >= 0.45 and elapsed >= 0.35) or elapsed >= 15.0:
                    if self._cmd_voiced_chunks >= 4 and self._cmd_peak_rms >= 0.0095 and len(self._active_buf) >= 3200:
                        wav_bytes = pcm_to_wav_bytes(bytes(self._active_buf))
                        self._active_buf.clear()
                        self._speech_started = False
                        self._mode = self.MODE_PAUSED
                        self._sync_sapi_state()
                        self.command_audio_ready.emit(wav_bytes)
                    else:
                        self._active_buf.clear()
                        self._speech_started = False
                        self.set_standby(follow_up=True)
                        self.command_no_speech.emit()
            return

        # MODE_STANDBY: sustained vocal-burst tracking + optional DTW wake templates (+ follow-up single-word "گتا / Geta" while island is open)
        thresh = max(0.0085, self._ambient_rms * (1.70 if self._followup_open else 1.85))
        is_voice = rms > thresh
        streak_need = 2
        if is_voice:
            self._standby_voice_streak += 1
            if self._standby_voice_streak >= streak_need:
                self._last_standby_voice_ts = now
        else:
            self._standby_voice_streak = 0
            if not self._speech_started and rms < max(0.018, self._ambient_rms * 1.6):
                self._ambient_rms = 0.96 * self._ambient_rms + 0.04 * rms

        if self._templates:
            if not self._speech_started:
                self._preroll.append(pcm_16k_bytes)
                if is_voice:
                    self._speech_started = True
                    self._speech_start_ts = now
                    self._last_voice_ts = now
                    self._active_buf.clear()
                    for chunk in self._preroll:
                        self._active_buf.extend(chunk)
                    self._preroll.clear()
            else:
                self._active_buf.extend(pcm_16k_bytes)
                if is_voice:
                    self._last_voice_ts = now
                elapsed = now - self._speech_start_ts
                silence = now - self._last_voice_ts
                min_el = 0.20 if self._followup_open else 0.30
                min_sil = 0.20 if self._followup_open else 0.26
                if (silence >= min_sil and elapsed >= min_el) or elapsed >= 2.2:
                    pcm = np.frombuffer(bytes(self._active_buf[: (len(self._active_buf) // 2) * 2]), dtype=np.int16)
                    self._active_buf.clear()
                    self._speech_started = False
                    cooldown = 1.4 if self._followup_open else 4.0
                    min_fr = 10 if self._followup_open else 14
                    eff_sens = min(0.49, self._sensitivity + (0.06 if self._followup_open else 0.0))
                    if (now - self._last_wake_ts) >= cooldown:
                        feat = compute_mfcc_features(pcm)
                        if feat is not None and len(feat) >= min_fr:
                            best_d = 2.0
                            best_lbl = "Voice Wake"
                            for tmpl in self._templates:
                                tf = tmpl.get("feat")
                                d = dtw_cosine_distance(feat, tf)
                                if self._followup_open and tf is not None and len(tf) >= 24:
                                    # Also match just the 'Geta / گتا' second half when island is already open
                                    d_tail = dtw_cosine_distance(feat, tf[len(tf) // 2:])
                                    d = min(d, d_tail)
                                if d < best_d:
                                    best_d = d
                                    best_lbl = tmpl.get("label") or "Voice Wake"
                            if best_d <= eff_sens:
                                self._last_wake_ts = now
                                self.wake_triggered.emit(f"{best_lbl} ({best_d:.2f})")


class AudioReplyPlayer(QObject):
    """Plays Geta Neural TTS WAV/MP3 bytes cleanly with reliable stop/cancel suppression."""

    speaking_started = pyqtSignal()
    speaking_finished = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._player = QMediaPlayer(self)
        self._out = QAudioOutput(self)
        self._out.setVolume(0.96)
        self._player.setAudioOutput(self._out)
        self._player.playbackStateChanged.connect(self._on_state_changed)
        self._is_playing = False
        self._play_gen = 0

    def stop(self):
        self._play_gen += 1
        if sys.platform == "win32":
            try:
                import winsound
                winsound.PlaySound(None, winsound.SND_PURGE)
            except Exception:
                pass
        try:
            self._player.stop()
        except Exception:
            pass
        if self._is_playing:
            self._is_playing = False
            self.speaking_finished.emit()

    def _on_state_changed(self, state):
        if state == QMediaPlayer.PlaybackState.PlayingState:
            if not self._is_playing:
                self._is_playing = True
                self.speaking_started.emit()
        elif state == QMediaPlayer.PlaybackState.StoppedState:
            if self._is_playing:
                self._is_playing = False
                self.speaking_finished.emit()

    def play_audio_bytes(self, audio_bytes: bytes, mime: str = "audio/wav") -> bool:
        if not audio_bytes or len(audio_bytes) < 200:
            return False
        ext = ".mp3" if "mpeg" in (mime or "").lower() or "mp3" in (mime or "").lower() else ".wav"
        fpath = os.path.join(get_app_data_dir(), f"jarvis_reply{ext}")
        try:
            with open(fpath, "wb") as f:
                f.write(audio_bytes)
        except Exception:
            return False

        self._play_gen += 1
        cur_gen = self._play_gen

        if sys.platform == "win32" and ext == ".wav":
            def _wav_worker():
                import winsound
                self._is_playing = True
                self.speaking_started.emit()
                try:
                    winsound.PlaySound(fpath, winsound.SND_FILENAME)
                except Exception:
                    pass
                finally:
                    if cur_gen == self._play_gen and self._is_playing:
                        self._is_playing = False
                        self.speaking_finished.emit()

            try:
                import winsound
                winsound.PlaySound(None, winsound.SND_PURGE)
                threading.Thread(target=_wav_worker, daemon=True).start()
                return True
            except Exception:
                pass

        try:
            self._player.stop()
            self._player.setSource(QUrl.fromLocalFile(fpath))
            self._player.play()
            return True
        except Exception:
            return False

    def speak_local_sapi_en(self, text: str) -> bool:
        if sys.platform != "win32" or not text.strip():
            return False
        if any("\u0600" <= c <= "\u06ff" for c in text):
            return False
        clean = text.replace('"', "'")[:400]
        self._play_gen += 1
        cur_gen = self._play_gen

        def _worker():
            self._is_playing = True
            self.speaking_started.emit()
            try:
                si = subprocess.STARTUPINFO()
                si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                ps = f'Add-Type -AssemblyName System.Speech; (New-Object System.Speech.Synthesis.SpeechSynthesizer).Speak("{clean}")'
                subprocess.run(
                    ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                    timeout=18,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    startupinfo=si,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except Exception:
                pass
            finally:
                if cur_gen == self._play_gen and self._is_playing:
                    self._is_playing = False
                    self.speaking_finished.emit()

        threading.Thread(target=_worker, daemon=True).start()
        return True
