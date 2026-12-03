# -*- coding: utf-8 -*-
"""
100% Offline Dual-Hand Background Gesture Engine (MediaPipe 21×2 + 40 Bone Midpoints = 82 Structural Points).
- Instant camera hardware shutdown when disabled (never leaves webcam LED on).
- True simultaneous cursor movement + left/right click & drag (1-hand pinch-hold OR 2-hand Right=Move / Left=Click+Scroll+Zoom).
- 3D joint flexion angles (x, y, z) immune to camera tilt & foreshortening so Left/Right Click never misfires as Zoom.
- 83-dim custom 3D pose recorder + Studio live calibration preview (never shown on desktop).
"""

import base64
from collections import deque
import ctypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
import sys
import threading
import time

import numpy as np
from PyQt6.QtCore import QObject, pyqtSignal

from config import get_app_data_dir

APP_DIR = os.path.dirname(os.path.abspath(__file__))
RESOURCE_DIR = getattr(sys, "_MEIPASS", APP_DIR)

HAND_CONNECTIONS = (
    (0, 1), (1, 2), (2, 3), (3, 4),
    (0, 5), (5, 6), (6, 7), (7, 8),
    (5, 9), (9, 10), (10, 11), (11, 12),
    (9, 13), (13, 14), (14, 15), (15, 16),
    (13, 17), (17, 18), (18, 19), (19, 20),
    (0, 17),
)

GESTURE_DEFS = [
    {"key": "pointer_move", "en": "☝ Index Point (Move Mouse)", "fa": "☝ اشاره با انگشت (حرکت موس)", "default": "move_mouse"},
    {"key": "pinch_index", "en": "🤏 Thumb + Index Pinch (Left Click / Drag)", "fa": "🤏 نیشگون شست و اشاره (کلیک چپ / درگ)", "default": "left_click"},
    {"key": "pinch_middle", "en": "🤌 Thumb + Middle Pinch (Right Click)", "fa": "🤌 نیشگون شست و میانی (کلیک راست)", "default": "right_click"},
    {"key": "pinch_pinky", "en": "🤙 Thumb + Pinky Pinch (Zoom / Custom)", "fa": "🤙 نیشگون شست و کوچک (زوم / دلخواه)", "default": "zoom_in"},
    {"key": "two_fingers", "en": "✌ Two Fingers Up (Smooth Scroll)", "fa": "✌ دو انگشت بالا (اسکرول نرم)", "default": "scroll_vertical"},
    {"key": "three_fingers", "en": "🤟 Three Fingers Up", "fa": "🤟 سه انگشت بالا", "default": "none"},
    {"key": "open_palm", "en": "🖐 Open Palm (5 Fingers)", "fa": "🖐 کف دست باز (۵ انگشت)", "default": "none"},
    {"key": "closed_fist", "en": "✊ Closed Fist", "fa": "✊ مشت بسته", "default": "none"},
    {"key": "thumbs_up", "en": "👍 Thumbs Up", "fa": "👍 شست رو به بالا", "default": "none"},
    {"key": "thumbs_down", "en": "👎 Thumbs Down", "fa": "👎 شست رو به پایین", "default": "none"},
]

WEBCAM_ACTIONS = [
    {"key": "none", "en": "Idle / Safe Pose (Do Nothing)", "fa": "حالت خنثی / بدون دستور"},
    {"key": "move_mouse", "en": "Move Mouse Cursor", "fa": "تکون دادن نشانگر موس"},
    {"key": "left_click", "en": "Left Click (Hold Pinch = Drag)", "fa": "کلیک چپ (نگه‌داشتن = درگ)"},
    {"key": "double_click", "en": "Double Click", "fa": "دابل کلیک"},
    {"key": "right_click", "en": "Right Click", "fa": "کلیک راست"},
    {"key": "scroll_vertical", "en": "Smooth Scroll (Move Hand Up/Down)", "fa": "اسکرول نرم (حرکت دست بالا/پایین)"},
    {"key": "zoom_dynamic", "en": "Dynamic Zoom In/Out (Move Hand Up/Down)", "fa": "زوم داینامیک (بالا=زوم، پایین=زوم‌اوت)"},
    {"key": "zoom_in", "en": "Zoom In (Ctrl + Scroll Up)", "fa": "زوم به داخل (بزرگ‌نمایی)"},
    {"key": "zoom_out", "en": "Zoom Out (Ctrl + Scroll Down)", "fa": "زوم به بیرون (کوچک‌نمایی)"},
    {"key": "vol_up", "en": "Volume Up", "fa": "زیاد کردن صدا"},
    {"key": "vol_down", "en": "Volume Down", "fa": "کم کردن صدا"},
    {"key": "vol_mute", "en": "Mute / Unmute", "fa": "بی‌صدا کردن"},
    {"key": "media_play", "en": "Media Play / Pause", "fa": "پخش / توقف مدیا"},
    {"key": "media_next", "en": "Next Track", "fa": "آهنگ / ویدیو بعدی"},
    {"key": "media_prev", "en": "Previous Track", "fa": "آهنگ / ویدیو قبلی"},
    {"key": "open_geta", "en": "Open Geta Assistant", "fa": "باز کردن دستیار گتا"},
]


def get_custom_gestures_path() -> str:
    return os.path.join(get_app_data_dir(), "custom_hand_gestures.json")


def load_custom_gestures() -> list[dict]:
    p = get_custom_gestures_path()
    if not os.path.exists(p):
        return []
    try:
        with open(p, "r", encoding="utf-8") as f:
            raw = json.load(f)
        out = []
        for it in (raw if isinstance(raw, list) else []):
            if isinstance(it, dict) and it.get("id") and it.get("prototypes"):
                protos = [list(map(float, vec)) for vec in it["prototypes"] if len(vec) in (68, 71, 83)]
                if protos:
                    out.append({
                        "id": str(it["id"]),
                        "name": str(it.get("name") or "Custom Gesture"),
                        "action": str(it.get("action") or "none"),
                        "cal_key": str(it.get("cal_key") or ""),
                        "prototypes": protos,
                        "created_at": float(it.get("created_at") or 0.0),
                    })
        return out
    except Exception:
        return []


def save_custom_gestures(items: list[dict]) -> None:
    p = get_custom_gestures_path()
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False)
    os.replace(tmp, p)


def _resolve_model_path() -> str:
    for cand in (
        os.path.join(RESOURCE_DIR, "assets", "hand_landmarker.task"),
        os.path.join(APP_DIR, "assets", "hand_landmarker.task"),
        os.path.join(get_app_data_dir(), "hand_landmarker.task"),
    ):
        if os.path.isfile(cand):
            return cand
    return ""


class _OneEuroFilter1D:
    """Adaptive low-jitter velocity-aware filter for silky-smooth cursor motion."""

    def __init__(self, min_cutoff: float = 1.4, beta: float = 0.05, d_cutoff: float = 1.0):
        self.min_cutoff = float(min_cutoff)
        self.beta = float(beta)
        self.d_cutoff = float(d_cutoff)
        self._x_prev: float | None = None
        self._dx_prev: float = 0.0
        self._t_prev: float | None = None

    def reset(self):
        self._x_prev = None
        self._dx_prev = 0.0
        self._t_prev = None

    @staticmethod
    def _alpha(cutoff: float, dt: float) -> float:
        tau = 1.0 / (2.0 * math.pi * max(1e-4, cutoff))
        return 1.0 / (1.0 + tau / max(1e-4, dt))

    def filter(self, x: float, t: float) -> float:
        if self._x_prev is None or self._t_prev is None:
            self._x_prev = x
            self._t_prev = t
            self._dx_prev = 0.0
            return x
        dt = max(1e-3, t - self._t_prev)
        dx = (x - self._x_prev) / dt
        a_d = self._alpha(self.d_cutoff, dt)
        dx_hat = a_d * dx + (1.0 - a_d) * self._dx_prev
        cutoff = self.min_cutoff + self.beta * abs(dx_hat)
        a = self._alpha(cutoff, dt)
        x_hat = a * x + (1.0 - a) * self._x_prev
        self._x_prev = x_hat
        self._dx_prev = dx_hat
        self._t_prev = t
        return x_hat


def _dist2(a, b) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)


def _dist3(a, b) -> float:
    az = getattr(a, "z", 0.0)
    bz = getattr(b, "z", 0.0)
    return math.sqrt((a.x - b.x) ** 2 + (a.y - b.y) ** 2 + (az - bz) ** 2)


def _dist_pinch(a, b) -> float:
    """Pinch distance balancing X/Y touch precision with damped monocular Z depth so clicks always trigger cleanly."""
    az = getattr(a, "z", 0.0)
    bz = getattr(b, "z", 0.0)
    return math.sqrt((a.x - b.x) ** 2 + (a.y - b.y) ** 2 + (0.32 * (az - bz)) ** 2)


def _joint_angle_cos3(a, b, c) -> float:
    """Cosine of angle at joint b in 3D (a -> b -> c). ~1.0 = straight finger, <= 0.2 = curled."""
    v1x, v1y, v1z = b.x - a.x, b.y - a.y, getattr(b, "z", 0.0) - getattr(a, "z", 0.0)
    v2x, v2y, v2z = c.x - b.x, c.y - b.y, getattr(c, "z", 0.0) - getattr(b, "z", 0.0)
    n1 = math.sqrt(v1x * v1x + v1y * v1y + v1z * v1z) + 1e-6
    n2 = math.sqrt(v2x * v2x + v2y * v2y + v2z * v2z) + 1e-6
    return (v1x * v2x + v1y * v2y + v1z * v2z) / (n1 * n2)


def extract_dense_skeleton_points(lm) -> list[tuple[float, float]]:
    """Expand 21 base landmarks + 20 anatomical bone midpoints = 41 dense structural joints per hand."""
    pts = [(float(p.x), float(p.y)) for p in lm]
    for a_i, b_i in HAND_CONNECTIONS[:20]:
        pts.append(((float(lm[a_i].x) + float(lm[b_i].x)) * 0.5, (float(lm[a_i].y) + float(lm[b_i].y)) * 0.5))
    return pts


def extract_hand_feature(lm) -> np.ndarray:
    """
    Build an 83-dim invariant 3D hand descriptor:
    - 20 normalized 3D bone vectors (60)
    - 15 true 3D joint flexion cosines across all 5 fingers (15)
    - 8 scale-normalized 3D pinch & fingertip spread ratios (8)
    """
    palm_len = max(_dist3(lm[0], lm[9]), _dist2(lm[0], lm[9]), 1e-4)

    vecs = np.empty((20, 3), dtype=np.float32)
    for bi, (a_i, b_i) in enumerate(HAND_CONNECTIONS[:20]):
        vecs[bi, 0] = (float(lm[b_i].x) - float(lm[a_i].x)) / palm_len
        vecs[bi, 1] = (float(lm[b_i].y) - float(lm[a_i].y)) / palm_len
        vecs[bi, 2] = (float(getattr(lm[b_i], "z", 0.0)) - float(getattr(lm[a_i], "z", 0.0))) / palm_len

    # 15 joint flexion cosines across thumb(1..4), index(5..8), middle(9..12), ring(13..16), pinky(17..20)
    triples = (
        (0, 1, 2), (1, 2, 3), (2, 3, 4),
        (0, 5, 6), (5, 6, 7), (6, 7, 8),
        (0, 9, 10), (9, 10, 11), (10, 11, 12),
        (0, 13, 14), (13, 14, 15), (14, 15, 16),
        (0, 17, 18), (17, 18, 19), (18, 19, 20),
    )
    angles = np.array([_joint_angle_cos3(lm[a], lm[b], lm[c]) for a, b, c in triples], dtype=np.float32) * 0.75

    extras = np.array([
        _dist3(lm[4], lm[17]) / palm_len,
        _dist3(lm[8], lm[5]) / palm_len,
        _dist3(lm[12], lm[9]) / palm_len,
        _dist3(lm[16], lm[13]) / palm_len,
        _dist3(lm[20], lm[17]) / palm_len,
        _dist3(lm[4], lm[8]) / palm_len,
        _dist3(lm[4], lm[12]) / palm_len,
        _dist3(lm[4], lm[20]) / palm_len,
    ], dtype=np.float32) * 1.45

    feat = np.concatenate([vecs.reshape(-1), angles, extras])
    norm = float(np.linalg.norm(feat)) + 1e-6
    return (feat / norm).astype(np.float32)


def match_custom_gesture(feat: np.ndarray, custom_items: list[dict], min_sim: float = 0.942) -> tuple[dict | None, float]:
    """Match an 83-dim descriptor against user-recorded hand poses with margin guard."""
    if not custom_items or feat is None:
        return None, 0.0
    scored = []
    for item in custom_items:
        protos = item.get("_np_protos")
        if protos is None:
            valid = [vec for vec in item["prototypes"] if len(vec) == len(feat)]
            if not valid:
                continue
            protos = np.asarray(valid, dtype=np.float32)
            item["_np_protos"] = protos
        if protos.shape[1] != feat.shape[0]:
            continue
        sims = np.dot(protos, feat)
        scored.append((float(np.max(sims)), item))
    if not scored:
        return None, 0.0
    scored.sort(key=lambda x: x[0], reverse=True)
    top_s, top_item = scored[0]
    if top_s < min_sim:
        return None, top_s
    if len(scored) >= 2 and (top_s - scored[1][0]) < 0.014:
        return None, top_s
    return top_item, top_s


def _is_finger_extended_3d(lm, mcp_i: int, pip_i: int, dip_i: int, tip_i: int, palm_len: float) -> bool:
    """Strict 3D joint-angle + reach extension check so closed or loosely curled fingers NEVER read as open."""
    c1 = _joint_angle_cos3(lm[0], lm[mcp_i], lm[pip_i])
    c2 = _joint_angle_cos3(lm[mcp_i], lm[pip_i], lm[dip_i])
    c3 = _joint_angle_cos3(lm[pip_i], lm[dip_i], lm[tip_i])
    d_tip_mcp = _dist3(lm[tip_i], lm[mcp_i]) / palm_len
    d_tip_w = _dist3(lm[tip_i], lm[0])
    d_pip_w = _dist3(lm[pip_i], lm[0])
    d_mcp_w = _dist3(lm[mcp_i], lm[0])
    min_reach = 0.45 if mcp_i == 17 else 0.56
    return (
        (c1 > 0.28 and c2 > 0.55 and c3 > 0.46)
        and d_tip_mcp > min_reach
        and d_tip_w > d_pip_w * 1.12
        and d_tip_w > d_mcp_w * 1.24
    )


def classify_hand_landmarks(lm, prev_pinch: str = "") -> dict:
    """
    Accurate 3D hand analyzer supporting smooth cursor control + responsive pinch clicks:
    - Computes rock-steady knuckle anchor (index MCP #5 + middle MCP #9) so pinching never yanks the cursor.
    - Uses depth-damped 3D pinch distances so Left/Right clicks never drop or misfire as Zoom or Fist.
    """
    palm_len = max(_dist3(lm[0], lm[9]), _dist2(lm[0], lm[9]), 1e-4)

    ext_idx = _is_finger_extended_3d(lm, 5, 6, 7, 8, palm_len)
    ext_mid = _is_finger_extended_3d(lm, 9, 10, 11, 12, palm_len)
    ext_rng = _is_finger_extended_3d(lm, 13, 14, 15, 16, palm_len)
    ext_pnk = _is_finger_extended_3d(lm, 17, 18, 19, 20, palm_len)

    pinch_idx_3d = _dist_pinch(lm[4], lm[8]) / palm_len
    pinch_mid_3d = _dist_pinch(lm[4], lm[12]) / palm_len
    pinch_pnk_3d = _dist_pinch(lm[4], lm[20]) / palm_len

    # Generous, comfortable hysteresis thresholds so natural human pad pinches never miss
    th_idx = 0.64 if prev_pinch == "pinch_index" else 0.52
    th_mid = 0.61 if prev_pinch == "pinch_middle" else 0.49
    th_pnk = 0.56 if prev_pinch == "pinch_pinky" else 0.44

    thumb_spread = _dist3(lm[4], lm[17]) / palm_len
    thumb_dy = (lm[4].y - lm[2].y) / palm_len
    up_count = int(ext_idx) + int(ext_mid) + int(ext_rng) + int(ext_pnk)

    # Guard ONLY true tucked closed-fist (pinky tucked + index tip collapsed inward past PIP), never blocking genuine pinches
    tight_fist = (
        up_count == 0
        and (_dist3(lm[20], lm[17]) / palm_len < 0.48)
        and (_dist3(lm[12], lm[9]) / palm_len < 0.52)
        and (_dist3(lm[8], lm[0]) < _dist3(lm[6], lm[0]) * 1.02)
    )

    pinch_pose = "none"
    if not tight_fist:
        if pinch_idx_3d < th_idx and (pinch_idx_3d <= pinch_mid_3d + 0.05):
            pinch_pose = "pinch_index"
        elif pinch_mid_3d < th_mid:
            pinch_pose = "pinch_middle"
        elif pinch_pnk_3d < th_pnk and not ext_idx and not ext_mid:
            pinch_pose = "pinch_pinky"

    # Structural hand pose
    pose = "none"
    if pinch_pose != "none":
        pose = pinch_pose
    elif ext_idx and not ext_mid and not ext_rng and not ext_pnk:
        pose = "pointer_move"
    elif ext_idx and ext_mid and not ext_rng and not ext_pnk:
        pose = "two_fingers"
    elif ext_idx and ext_mid and ext_rng and not ext_pnk:
        pose = "three_fingers"
    elif up_count >= 4 and thumb_spread > 0.65:
        pose = "open_palm"
    elif up_count == 0 and thumb_spread > 0.70 and thumb_dy < -0.36:
        pose = "thumbs_up"
    elif up_count == 0 and thumb_spread > 0.70 and thumb_dy > 0.36:
        pose = "thumbs_down"
    elif up_count == 0:
        pose = "closed_fist"

    # Single-hand cursor eligibility (extended index OR pinching); Dual-hand cursor uses palm/knuckles whenever not fist
    can_move_pointer = (
        pose in ("pointer_move", "pinch_index", "pinch_middle")
        or (ext_idx and not ext_mid and not ext_rng)
    )

    # Knuckle-weighted anchor prevents fingertip curl from jumping cursor on click
    if pose in ("pinch_index", "pinch_middle", "open_palm", "three_fingers", "two_fingers"):
        ptr_x = float(lm[5].x * 0.60 + lm[9].x * 0.40)
        ptr_y = float(lm[5].y * 0.60 + lm[9].y * 0.40)
    else:
        ptr_x = float(lm[5].x * 0.52 + lm[9].x * 0.18 + lm[8].x * 0.30)
        ptr_y = float(lm[5].y * 0.52 + lm[9].y * 0.18 + lm[8].y * 0.30)

    scroll_y = float(lm[9].y * 0.55 + lm[5].y * 0.45)

    return {
        "gesture": pose,
        "pinch_pose": pinch_pose,
        "can_move": can_move_pointer,
        "x": ptr_x,
        "y": ptr_y,
        "scroll_y": scroll_y,
        "pinch_idx": round(pinch_idx_3d, 3),
        "pinch_mid": round(pinch_mid_3d, 3),
        "fingers": (ext_idx, ext_mid, ext_rng, ext_pnk),
    }


def _win32_exec_action(action: str, delta_val: float = 0.0, scroll_speed: float = 1.0, host_callbacks: dict | None = None):
    if sys.platform != "win32":
        return
    u32 = ctypes.windll.user32
    MOUSEEVENTF_LEFTDOWN = 0x0002
    MOUSEEVENTF_LEFTUP = 0x0004
    MOUSEEVENTF_RIGHTDOWN = 0x0008
    MOUSEEVENTF_RIGHTUP = 0x0010
    MOUSEEVENTF_WHEEL = 0x0800
    KEYEVENTF_KEYUP = 0x0002
    VK_CONTROL = 0x11

    if action == "left_click":
        u32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        u32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
    elif action == "left_down":
        u32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    elif action == "left_up":
        u32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
    elif action == "double_click":
        for _ in range(2):
            u32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
            u32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
            time.sleep(0.04)
    elif action == "right_click":
        u32.mouse_event(MOUSEEVENTF_RIGHTDOWN, 0, 0, 0, 0)
        u32.mouse_event(MOUSEEVENTF_RIGHTUP, 0, 0, 0, 0)
    elif action == "scroll_vertical":
        wheel_delta = int(-delta_val * 3200.0 * scroll_speed)
        if abs(wheel_delta) >= 14:
            u32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, wheel_delta, 0)
    elif action == "zoom_dynamic":
        wheel_delta = int(delta_val * 1800.0 * scroll_speed)
        if abs(wheel_delta) >= 22:
            u32.keybd_event(VK_CONTROL, 0, 0, 0)
            u32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, wheel_delta, 0)
            u32.keybd_event(VK_CONTROL, 0, KEYEVENTF_KEYUP, 0)
    elif action == "zoom_in":
        u32.keybd_event(VK_CONTROL, 0, 0, 0)
        u32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, 120, 0)
        u32.keybd_event(VK_CONTROL, 0, KEYEVENTF_KEYUP, 0)
    elif action == "zoom_out":
        u32.keybd_event(VK_CONTROL, 0, 0, 0)
        u32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, -120, 0)
        u32.keybd_event(VK_CONTROL, 0, KEYEVENTF_KEYUP, 0)
    elif action in ("vol_up", "vol_down", "vol_mute", "media_play", "media_next", "media_prev"):
        vk_map = {
            "vol_up": 0xAF,
            "vol_down": 0xAE,
            "vol_mute": 0xAD,
            "media_play": 0xB3,
            "media_next": 0xB0,
            "media_prev": 0xB1,
        }
        vk = vk_map[action]
        u32.keybd_event(vk, 0, 0, 0)
        u32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
    elif action == "open_geta" and host_callbacks and "summon_jarvis" in host_callbacks:
        host_callbacks["summon_jarvis"]("Hand Gesture")


def assign_dual_hand_roles(
    hands_parsed: list[dict],
    mirror_x: bool = True,
    dual_enabled: bool = True,
    last_cursor_cx: float | None = None,
    last_action_cx: float | None = None,
) -> tuple[dict | None, dict | None]:
    """
    Assign Right Hand -> Cursor Steering, Left Hand -> Click & Vertical Scroll in dual-hand mode.
    Also protects against blind-spot swaps: if one hand dips briefly out of frame, holds roles steady
    instead of teleporting the cursor to the Left Action hand!
    """
    if not hands_parsed:
        return None, None
    if len(hands_parsed) >= 2 and dual_enabled:
        ordered = sorted(hands_parsed[:2], key=lambda h: float(h["cx"]))
        if mirror_x:
            return ordered[1], ordered[0]  # cursor=Right, action=Left
        return ordered[0], ordered[1]
    h0 = hands_parsed[0]
    if dual_enabled and last_cursor_cx is not None and last_action_cx is not None:
        cx0 = float(h0["cx"])
        if abs(cx0 - last_action_cx) + 0.07 < abs(cx0 - last_cursor_cx):
            return None, h0
    return h0, None


def map_hand_to_screen(rx: float, ry: float, speed: float, sw: int, sh: int) -> tuple[float, float]:
    """
    Map hand coordinates inside the webcam's distortion-free Safe Inner ROI (avoiding frame-edge blind spots)
    to the full desktop 0..sw, 0..sh pixels.
    """
    pad_x = max(0.15, min(0.30, 0.25 - (speed - 1.0) * 0.06))
    y_top = max(0.10, pad_x * 0.62)
    y_bot = min(0.84, 1.0 - pad_x * 0.88)
    nx = min(1.0, max(0.0, (rx - pad_x) / max(0.22, 1.0 - 2.0 * pad_x)))
    ny = min(1.0, max(0.0, (ry - y_top) / max(0.22, y_bot - y_top)))
    return nx * float(sw), ny * float(sh)


class WebcamGestureEngine(QObject):
    """
    Background headless dual-hand webcam tracker:
    - 1 hand OR 2 simultaneous hands (e.g., Right hand moves mouse while Left hand clicks/scrolls/zooms!).
    - Simultaneous Move + Pinch Click/Drag even with 1 hand.
    - Immediately turns physical webcam LED OFF when disabled and not in active preview/recording.
    """

    gesture_changed = pyqtSignal(str, str)
    status_changed = pyqtSignal(bool, str)
    recording_finished = pyqtSignal(bool, str)

    def __init__(self, parent=None, cfg_getter=None, host_callbacks: dict | None = None):
        super().__init__(parent)
        self._cfg_getter = cfg_getter
        self._callbacks = host_callbacks or {}
        self._running = False
        self._stop_evt = threading.Event()
        self._thread: threading.Thread | None = None

        self._preview_until = 0.0
        self._preview_lock = threading.Lock()
        self._preview_b64 = ""
        self._preview_port = 0
        self._http_srv = None

        self._custom_gestures = load_custom_gestures()
        self._rec_lock = threading.Lock()
        self._rec_active = False
        self._rec_name = ""
        self._rec_action = "none"
        self._rec_cal_key = ""
        self._rec_until = 0.0
        self._rec_samples: list[list[float]] = []
        self._rec_status = {"state": "idle", "ok": True, "message": "", "progress": 0}

        self._last_state = {
            "enabled": False,
            "active": False,
            "hands_count": 0,
            "gesture": "none",
            "gesture_label": "",
            "action": "none",
            "confidence": 0.0,
            "error": "",
            "preview_port": 0,
        }
        self._start_preview_http()

    def _start_preview_http(self):
        engine = self

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def do_GET(self):
                if self.path.startswith("/frame.json"):
                    engine.ping_preview(1.6)
                    with engine._preview_lock:
                        img = engine._preview_b64
                    payload = {
                        "ok": True,
                        "img": img,
                        "status": engine.get_status(),
                        "recording": dict(engine._rec_status),
                    }
                    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                else:
                    self.send_response(404)
                    self.end_headers()

        try:
            srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
            self._preview_port = srv.server_address[1]
            self._last_state["preview_port"] = self._preview_port
            self._http_srv = srv
            threading.Thread(target=srv.serve_forever, daemon=True).start()
        except Exception:
            self._preview_port = 0

    def get_status(self) -> dict:
        return dict(self._last_state)

    def reload_custom_gestures(self):
        self._custom_gestures = load_custom_gestures()

    def ping_preview(self, seconds: float = 1.6):
        self._preview_until = max(self._preview_until, time.monotonic() + seconds)
        if not self._running:
            self.start()

    def stop_preview_now(self):
        """Immediately halt camera preview and turn off camera hardware if control is disabled."""
        self._preview_until = 0.0
        wcfg = (self._cfg_getter() or {}).get("webcam", {}) if self._cfg_getter else {}
        if not bool(wcfg.get("enabled", False)):
            self.stop()

    def start_recording_pose(self, name: str, action: str, duration_sec: float = 1.6, cal_key: str = ""):
        self.ping_preview(duration_sec + 2.0)
        with self._rec_lock:
            self._rec_name = (name or "My Gesture").strip()[:40]
            self._rec_action = (action or "none").strip()
            self._rec_cal_key = (cal_key or "").strip()[:32]
            self._rec_samples = []
            self._rec_until = time.monotonic() + duration_sec
            self._rec_active = True
            self._rec_status = {
                "state": "recording",
                "ok": False,
                "message": f"Hold pose for '{self._rec_name}'...",
                "progress": 5,
            }

    def reload_from_config(self, wcfg: dict):
        want_ctrl = bool((wcfg or {}).get("enabled", False))
        self._last_state["enabled"] = want_ctrl
        if not want_ctrl:
            # Turning Camera Control OFF immediately cancels any passive preview & releases physical camera!
            self._preview_until = 0.0
            if self._running and not self._rec_active:
                self.stop()
        elif not self._running:
            self.start()

    def start(self):
        if self._running:
            return
        self._stop_evt.clear()
        self._running = True
        self._thread = threading.Thread(target=self._worker_loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._preview_until = 0.0
        self._running = False
        self._stop_evt.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None
        with self._preview_lock:
            self._preview_b64 = ""
        self._last_state.update({
            "active": False,
            "hands_count": 0,
            "gesture": "none",
            "gesture_label": "",
            "action": "none",
            "confidence": 0.0,
        })
        self.status_changed.emit(False, "Webcam off")

    def shutdown_completely(self):
        self.stop()
        if self._http_srv is not None:
            try:
                self._http_srv.shutdown()
                self._http_srv.server_close()
            except Exception:
                pass
            self._http_srv = None

    def _finalize_pose_recording(self):
        with self._rec_lock:
            if not self._rec_active:
                return
            self._rec_active = False
            samples = list(self._rec_samples)
            self._rec_samples = []
            name = self._rec_name
            action = self._rec_action
            cal_key = self._rec_cal_key
            self._rec_cal_key = ""

        if len(samples) < 8:
            msg = f"فقط {len(samples)} فریم از دست دیده شد — دستتان را کامل‌تر جلوی دوربین بگیرید."
            self._rec_status = {"state": "done", "ok": False, "message": msg, "progress": 0}
            self.recording_finished.emit(False, msg)
            return

        step = max(1, len(samples) // 16)
        protos = samples[::step][:16]
        items = load_custom_gestures()
        if cal_key:
            items = [it for it in items if it.get("cal_key") != cal_key]
        items.append({
            "id": f"cal_{cal_key}" if cal_key else f"hg_{int(time.time() * 1000)}",
            "name": name,
            "action": action,
            "cal_key": cal_key,
            "prototypes": protos,
            "created_at": time.time(),
        })
        save_custom_gestures(items)
        self._custom_gestures = load_custom_gestures()
        msg = f"حرکت «{name}» با {len(protos)} فریم سه‌بعدی و زاویه مفاصل ذخیره شد!"
        self._rec_status = {"state": "done", "ok": True, "message": msg, "progress": 100}
        self.recording_finished.emit(True, msg)

    def _draw_dense_skeleton(self, cv2, frame, lm, is_secondary: bool = False, is_pinching: bool = False):
        h_f, w_f = frame.shape[:2]
        dense = extract_dense_skeleton_points(lm)
        pts_px = [(int(px * w_f), int(py * h_f)) for px, py in dense]
        bone_col = (248, 189, 56) if is_secondary else (68, 68, 239)  # Cyan-Blue (Hand2) vs Crimson (Hand1)
        for a_i, b_i in HAND_CONNECTIONS:
            cv2.line(frame, pts_px[a_i], pts_px[b_i], bone_col, 2, cv2.LINE_AA)
        # Draw all 41 dense joints (21 anatomical + 20 mid-bone points)
        for idx_pt, (px, py) in enumerate(pts_px):
            if idx_pt >= 21:
                cv2.circle(frame, (px, py), 2, (253, 224, 71), -1, cv2.LINE_AA)
            elif idx_pt in (4, 8, 12, 16, 20):
                col = (134, 239, 172) if (is_pinching and idx_pt in (4, 8, 12)) else (255, 255, 255)
                cv2.circle(frame, (px, py), 6 if is_pinching else 5, col, -1, cv2.LINE_AA)
            else:
                cv2.circle(frame, (px, py), 3, (190, 190, 255), -1, cv2.LINE_AA)

    def _worker_loop(self):
        model_path = _resolve_model_path()
        if not model_path:
            self._last_state.update({"active": False, "error": "Hand model file missing"})
            self._running = False
            self.status_changed.emit(False, "Hand model missing")
            return

        try:
            import cv2
            import mediapipe as mp
            from mediapipe.tasks.python import BaseOptions, vision
        except Exception as e:
            self._last_state.update({"active": False, "error": str(e)})
            self._running = False
            self.status_changed.emit(False, f"CV init error: {e}")
            return

        wcfg = (self._cfg_getter() or {}).get("webcam", {}) if self._cfg_getter else {}
        cam_idx = int(wcfg.get("camera_index", 0) or 0)
        min_conf = max(0.50, min(0.92, float(wcfg.get("min_confidence", 0.74) or 0.74)))

        cap = None
        for backend in (getattr(cv2, "CAP_DSHOW", 700), getattr(cv2, "CAP_MSMF", 1400), getattr(cv2, "CAP_ANY", 0)):
            try:
                c = cv2.VideoCapture(cam_idx, backend)
                if c is not None and c.isOpened():
                    c.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
                    c.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
                    c.set(cv2.CAP_PROP_FRAME_HEIGHT, 360)
                    c.set(cv2.CAP_PROP_FPS, 30)
                    c.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                    cap = c
                    break
                if c is not None:
                    c.release()
            except Exception:
                pass

        if cap is None or not cap.isOpened():
            self._last_state.update({"active": False, "error": "Webcam not accessible"})
            self._running = False
            self.status_changed.emit(False, "No webcam detected")
            return

        # Dual-hand 21×2 + 40 midpoint = 82 structural points! Works seamlessly with 1 OR 2 hands!
        opts = vision.HandLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=model_path),
            num_hands=2,
            min_hand_detection_confidence=min_conf,
            min_hand_presence_confidence=min_conf,
            min_tracking_confidence=min_conf,
            running_mode=vision.RunningMode.VIDEO,
        )
        landmarker = vision.HandLandmarker.create_from_options(opts)

        u32 = ctypes.windll.user32 if sys.platform == "win32" else None
        sw = u32.GetSystemMetrics(0) if u32 else 1920
        sh = u32.GetSystemMetrics(1) if u32 else 1080

        fx = _OneEuroFilter1D(min_cutoff=0.65, beta=0.042)
        fy = _OneEuroFilter1D(min_cutoff=0.65, beta=0.042)

        left_mouse_held = False
        left_release_misses = 0
        pinch_freeze_until = 0.0
        pinch_was_active = False
        last_sent_sx: float | None = None
        last_sent_sy: float | None = None
        ema_rx: float | None = None
        ema_ry: float | None = None
        last_cursor_cx: float | None = None
        last_action_cx: float | None = None
        last_dual_ts = 0.0
        zero_hand_ts: float | None = None
        prev_pinch_by_role = {"cursor": "none", "action": "none"}
        hist_action = deque(maxlen=4)
        confirmed_act_key = "none"
        last_discrete_ts = 0.0
        prev_cont_y: float | None = None
        smooth_scroll_y: float | None = None
        last_ts_ms = 0

        self._last_state.update({"active": True, "error": ""})
        self.status_changed.emit(True, "Hand Tracking Active")

        try:
            while self._running and not self._stop_evt.is_set():
                now_mono = time.monotonic()
                wcfg = (self._cfg_getter() or {}).get("webcam", {}) if self._cfg_getter else {}
                ctrl_enabled = bool(wcfg.get("enabled", False))
                preview_on = now_mono < self._preview_until
                if not ctrl_enabled and not preview_on and not self._rec_active:
                    break

                ok, frame = cap.read()
                if not ok or frame is None:
                    time.sleep(0.025)
                    continue

                mirror_x = bool(wcfg.get("mirror_x", True))
                custom_only = bool(wcfg.get("custom_only", False))
                dual_enabled = bool(wcfg.get("dual_hand_enabled", True))
                smooth = float(wcfg.get("pointer_smoothing", 0.78) or 0.78)
                speed = float(wcfg.get("cursor_speed", 1.35) or 1.35)
                scroll_sp = float(wcfg.get("scroll_speed", 1.0) or 1.0)
                conf_slider = float(wcfg.get("min_confidence", 0.74) or 0.74)
                mappings = wcfg.get("mappings") or {}

                cutoff = max(0.18, 1.45 - smooth * 1.15)
                fx.min_cutoff = cutoff
                fy.min_cutoff = cutoff

                if mirror_x:
                    frame = cv2.flip(frame, 1)
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)

                ts_ms = int(time.monotonic() * 1000.0)
                if ts_ms <= last_ts_ms:
                    ts_ms = last_ts_ms + 1
                last_ts_ms = ts_ms

                res = landmarker.detect_for_video(mp_img, ts_ms)
                landmarks_list = res.hand_landmarks or []
                n_hands = len(landmarks_list)

                if n_hands == 0:
                    if zero_hand_ts is None:
                        zero_hand_ts = now_mono
                    miss_dur = now_mono - zero_hand_ts
                    if left_mouse_held and miss_dur >= 0.24:
                        _win32_exec_action("left_up")
                        left_mouse_held = False
                        left_release_misses = 0
                    if self._rec_active and time.monotonic() >= self._rec_until:
                        self._finalize_pose_recording()
                    if miss_dur >= 0.45:
                        pinch_freeze_until = 0.0
                        pinch_was_active = False
                        last_sent_sx = None
                        last_sent_sy = None
                        ema_rx = None
                        ema_ry = None
                        last_cursor_cx = None
                        last_action_cx = None
                        hist_action.clear()
                        prev_cont_y = None
                        smooth_scroll_y = None
                        fx.reset()
                        fy.reset()
                        prev_pinch_by_role = {"cursor": "none", "action": "none"}
                        if confirmed_act_key != "none" or self._last_state.get("hands_count", 0) != 0:
                            confirmed_act_key = "none"
                            self._last_state.update({"hands_count": 0, "gesture": "none", "gesture_label": "", "action": "none", "confidence": 0.0})
                            self.gesture_changed.emit("none", "none")

                    if preview_on:
                        small = cv2.resize(frame, (384, 216))
                        ok_j, jbuf = cv2.imencode(".jpg", small, [int(cv2.IMWRITE_JPEG_QUALITY), 72])
                        if ok_j:
                            b64 = "data:image/jpeg;base64," + base64.b64encode(jbuf.tobytes()).decode("ascii")
                            with self._preview_lock:
                                self._preview_b64 = b64
                    elif self._preview_b64:
                        with self._preview_lock:
                            self._preview_b64 = ""
                    continue

                zero_hand_ts = None

                # Assign Right Hand -> Mouse Cursor & Left Hand -> Click + Vertical Scroll (with blind-spot role memory)
                hands_parsed = []
                sim_thresh = 0.90 + (conf_slider - 0.55) * 0.22
                for idx_h, lm in enumerate(landmarks_list[:2]):
                    feat = extract_hand_feature(lm)
                    hands_parsed.append({"idx": idx_h, "lm": lm, "feat": feat, "cx": float(lm[9].x)})

                use_mem = (now_mono - last_dual_ts) < 1.35
                cursor_h, action_h = assign_dual_hand_roles(
                    hands_parsed,
                    mirror_x=mirror_x,
                    dual_enabled=dual_enabled,
                    last_cursor_cx=last_cursor_cx if use_mem else None,
                    last_action_cx=last_action_cx if use_mem else None,
                )
                if cursor_h is not None and action_h is not None:
                    last_dual_ts = now_mono
                    last_cursor_cx = float(cursor_h["cx"])
                    last_action_cx = float(action_h["cx"])
                elif cursor_h is not None:
                    last_cursor_cx = float(cursor_h["cx"])
                elif action_h is not None:
                    last_action_cx = float(action_h["cx"])

                # Recording picks matching Left/Right hand if 2 hands visible (or sole hand if 1 hand visible)
                if self._rec_active:
                    rec_hand = (
                        action_h
                        if (action_h is not None and (cursor_h is None or self._rec_action not in ("move_mouse", "none")))
                        else (cursor_h or action_h)
                    )
                    if rec_hand is not None:
                        with self._rec_lock:
                            if time.monotonic() < self._rec_until:
                                self._rec_samples.append(rec_hand["feat"].tolist())
                                self._rec_status["progress"] = min(98, int(len(self._rec_samples) / 22.0 * 100))
                            else:
                                self._rec_samples.append(rec_hand["feat"].tolist())
                    if time.monotonic() >= self._rec_until:
                        self._finalize_pose_recording()

                def _eval_hand(h_obj, role_name: str):
                    lm = h_obj["lm"]
                    feat = h_obj["feat"]
                    info = classify_hand_landmarks(lm, prev_pinch=prev_pinch_by_role[role_name])
                    prev_pinch_by_role[role_name] = info["pinch_pose"]

                    custom_hit, custom_sim = match_custom_gesture(feat, self._custom_gestures, min_sim=sim_thresh)
                    # Do NOT let a non-click custom pose (like pointer_move/open_palm) swallow an active pinch click!
                    if custom_hit is not None:
                        in_pinch = info["pinch_pose"] in ("pinch_index", "pinch_middle")
                        is_click_custom = custom_hit.get("action") in ("left_click", "right_click", "double_click")
                        if custom_only or not in_pinch or is_click_custom or custom_sim >= 0.985:
                            return {
                                "key": custom_hit.get("cal_key") or custom_hit["id"],
                                "label": custom_hit["name"],
                                "action": custom_hit["action"],
                                "conf": round(custom_sim, 3),
                                "info": info,
                                "is_custom": True,
                            }
                    if not custom_only:
                        gk = info["gesture"]
                        act_m = str(mappings.get(gk) or "none")
                        return {
                            "key": gk,
                            "label": gk,
                            "action": act_m,
                            "conf": 0.92 if gk != "none" else 0.0,
                            "info": info,
                            "is_custom": False,
                        }
                    return {
                        "key": "none",
                        "label": "",
                        "action": "none",
                        "conf": 0.0,
                        "info": info,
                        "is_custom": False,
                    }

                cur_eval = _eval_hand(cursor_h, "cursor") if cursor_h is not None else None
                act_eval = _eval_hand(action_h, "action") if action_h is not None else None

                # Studio Preview Skeleton Rendering ONLY while #tab-webcam preview is active
                if preview_on:
                    if cursor_h is not None and cur_eval is not None:
                        self._draw_dense_skeleton(
                            cv2, frame, cursor_h["lm"], is_secondary=False,
                            is_pinching=(cur_eval["info"]["pinch_pose"] != "none")
                        )
                    if action_h is not None and act_eval is not None:
                        self._draw_dense_skeleton(
                            cv2, frame, action_h["lm"], is_secondary=True,
                            is_pinching=(act_eval["info"]["pinch_pose"] != "none")
                        )
                    small = cv2.resize(frame, (384, 216))
                    ok_j, jbuf = cv2.imencode(".jpg", small, [int(cv2.IMWRITE_JPEG_QUALITY), 72])
                    if ok_j:
                        b64 = "data:image/jpeg;base64," + base64.b64encode(jbuf.tobytes()).decode("ascii")
                        with self._preview_lock:
                            self._preview_b64 = b64
                elif self._preview_b64:
                    with self._preview_lock:
                        self._preview_b64 = ""

                now = time.monotonic()
                is_dual_active = (action_h is not None and act_eval is not None)

                # 1) CURSOR STEERING (Dual-stage anti-tremor EMA + OneEuro + Safe Blind-Spot ROI)
                want_cursor_move = False
                if cursor_h is not None and cur_eval is not None:
                    if is_dual_active:
                        if custom_only:
                            want_cursor_move = (cur_eval["action"] == "move_mouse")
                        else:
                            ptr_map = str(mappings.get("pointer_move") or "move_mouse")
                            want_cursor_move = (ptr_map == "move_mouse" and cur_eval["key"] != "closed_fist")
                    elif custom_only:
                        want_cursor_move = (cur_eval["action"] == "move_mouse")
                    else:
                        ptr_map = str(mappings.get("pointer_move") or "move_mouse")
                        want_cursor_move = (
                            cur_eval["action"] == "move_mouse"
                            or (ptr_map == "move_mouse" and cur_eval["info"]["can_move"])
                        )
                        if cur_eval["action"] in ("scroll_vertical", "zoom_dynamic"):
                            want_cursor_move = False

                if want_cursor_move and cursor_h is not None and cur_eval is not None and ctrl_enabled and not self._rec_active and u32 is not None:
                    if is_dual_active:
                        rx_raw = float(cursor_h["lm"][5].x * 0.60 + cursor_h["lm"][9].x * 0.40)
                        ry_raw = float(cursor_h["lm"][5].y * 0.60 + cursor_h["lm"][9].y * 0.40)
                    else:
                        rx_raw = cur_eval["info"]["x"]
                        ry_raw = cur_eval["info"]["y"]

                    # Velocity-adaptive input EMA absorbs hand tremor before screen scaling
                    if ema_rx is None or ema_ry is None:
                        ema_rx, ema_ry = rx_raw, ry_raw
                    else:
                        step_norm = math.hypot(rx_raw - ema_rx, ry_raw - ema_ry)
                        still_a = max(0.14, 0.36 - smooth * 0.24)
                        dyn_a = still_a + min(1.0, step_norm / 0.032) * (0.78 - still_a)
                        ema_rx = ema_rx + (rx_raw - ema_rx) * dyn_a
                        ema_ry = ema_ry + (ry_raw - ema_ry) * dyn_a

                    tx, ty = map_hand_to_screen(ema_rx, ema_ry, speed, sw, sh)
                    raw_sx = fx.filter(tx, now)
                    raw_sy = fy.filter(ty, now)

                    is_single_pinching = (not is_dual_active) and (cur_eval["info"]["pinch_pose"] != "none")
                    if is_single_pinching and not pinch_was_active:
                        pinch_freeze_until = now + 0.18
                    pinch_was_active = is_single_pinching

                    if is_single_pinching and now < pinch_freeze_until and last_sent_sx is not None and last_sent_sy is not None:
                        sx_f = last_sent_sx + (raw_sx - last_sent_sx) * 0.14
                        sy_f = last_sent_sy + (raw_sy - last_sent_sy) * 0.14
                    else:
                        sx_f, sy_f = raw_sx, raw_sy

                    move_px = 0.0 if (last_sent_sx is None or last_sent_sy is None) else math.hypot(sx_f - last_sent_sx, sy_f - last_sent_sy)
                    dead_px = max(1.8, 1.8 + smooth * 2.2)
                    if last_sent_sx is None or last_sent_sy is None or move_px >= dead_px:
                        last_sent_sx, last_sent_sy = sx_f, sy_f
                        u32.SetCursorPos(int(round(sx_f)), int(round(sy_f)))

                # 2) ACTION EXECUTION
                src_eval = act_eval if is_dual_active else (cur_eval or act_eval)
                if src_eval is None:
                    continue
                act_name = src_eval["action"]
                src_scroll_y = src_eval["info"]["scroll_y"]
                left_scroll_mode = False
                if is_dual_active and not custom_only:
                    if act_name == "scroll_vertical" or (
                        act_name == "none"
                        and src_eval["info"]["pinch_pose"] == "none"
                        and src_eval["key"] != "closed_fist"
                    ):
                        act_name = "scroll_vertical"
                        left_scroll_mode = True

                disp_label = "Left Hand Scroll ↕" if left_scroll_mode else (src_eval["label"] or ("Right Hand Mouse" if want_cursor_move else "none"))
                disp_act = act_name if act_name != "none" else ("move_mouse" if want_cursor_move else "none")

                # Handle Pinch-Hold Left Click & Drag immediately when confident (1 frame in dual-hand or deep pinch, else 2 frames)
                if act_name == "left_click" and (src_eval["key"] == "pinch_index" or src_eval.get("is_custom")):
                    left_release_misses = 0
                    prev_cont_y = None
                    smooth_scroll_y = None
                    if ctrl_enabled and not self._rec_active:
                        if not left_mouse_held:
                            hist_action.append("left_click")
                            fast_pinch = is_dual_active or (src_eval["info"]["pinch_idx"] < 0.44)
                            if fast_pinch or list(hist_action)[-2:] == ["left_click", "left_click"]:
                                _win32_exec_action("left_down")
                                left_mouse_held = True
                    self._last_state.update({
                        "hands_count": n_hands,
                        "gesture": src_eval["key"],
                        "gesture_label": f"{'L-Hand ' if is_dual_active else ''}{src_eval['label']}",
                        "action": "left_click",
                        "confidence": src_eval["conf"],
                    })
                    continue
                elif left_mouse_held:
                    left_release_misses += 1
                    if left_release_misses >= 2:
                        _win32_exec_action("left_up")
                        left_mouse_held = False
                        left_release_misses = 0
                else:
                    left_release_misses = 0

                hist_action.append((src_eval["key"], act_name))
                is_cont = act_name in ("move_mouse", "scroll_vertical", "zoom_dynamic")
                need_f = 2 if (is_cont or act_name in ("right_click", "double_click")) else 3
                rec_slice = list(hist_action)[-need_f:]
                if not left_scroll_mode and (len(rec_slice) < need_f or not all(x[1] == act_name for x in rec_slice)):
                    self._last_state.update({
                        "hands_count": n_hands,
                        "gesture": src_eval["key"] if src_eval["key"] != "none" else ("pointer_move" if want_cursor_move else "none"),
                        "gesture_label": disp_label,
                        "action": disp_act,
                        "confidence": src_eval["conf"] or (0.92 if want_cursor_move else 0.0),
                    })
                    continue

                prev_conf_key = confirmed_act_key
                confirmed_act_key = act_name if left_scroll_mode else src_eval["key"]
                if confirmed_act_key != prev_conf_key:
                    prev_cont_y = None
                    smooth_scroll_y = None
                    self.gesture_changed.emit(disp_label, disp_act)

                self._last_state.update({
                    "hands_count": n_hands,
                    "gesture": confirmed_act_key if confirmed_act_key != "none" else ("pointer_move" if want_cursor_move else "none"),
                    "gesture_label": disp_label,
                    "action": disp_act,
                    "confidence": src_eval["conf"] or (0.92 if want_cursor_move else 0.0),
                })

                if not ctrl_enabled or self._rec_active or act_name in ("none", "move_mouse"):
                    prev_cont_y = None
                    smooth_scroll_y = None
                    continue

                if act_name in ("scroll_vertical", "zoom_dynamic"):
                    smooth_scroll_y = src_scroll_y if smooth_scroll_y is None else (0.55 * src_scroll_y + 0.45 * smooth_scroll_y)
                    if prev_cont_y is not None:
                        dy = smooth_scroll_y - prev_cont_y
                        if abs(dy) > 0.005:
                            _win32_exec_action(act_name, delta_val=dy * 1.20, scroll_speed=scroll_sp, host_callbacks=self._callbacks)
                    prev_cont_y = smooth_scroll_y
                else:
                    prev_cont_y = None
                    smooth_scroll_y = None
                    edge_trigger = (confirmed_act_key != prev_conf_key) or (
                        act_name in ("zoom_in", "zoom_out", "vol_up", "vol_down") and (now - last_discrete_ts) >= 0.48
                    )
                    if edge_trigger and (now - last_discrete_ts) >= 0.35:
                        last_discrete_ts = now
                        _win32_exec_action(act_name, scroll_speed=scroll_sp, host_callbacks=self._callbacks)
        finally:
            if left_mouse_held:
                try:
                    _win32_exec_action("left_up")
                except Exception:
                    pass
            try:
                cap.release()
            except Exception:
                pass
            try:
                landmarker.close()
            except Exception:
                pass
            with self._preview_lock:
                self._preview_b64 = ""
            self._running = False
            self._last_state.update({
                "active": False,
                "hands_count": 0,
                "gesture": "none",
                "gesture_label": "",
                "action": "none",
                "confidence": 0.0,
            })
            self.status_changed.emit(False, "Webcam off")
