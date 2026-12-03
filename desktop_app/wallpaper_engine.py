# -*- coding: utf-8 -*-
"""Windows desktop wallpaper setter and 7-day x 5-slot scheduler."""

import ctypes
import datetime
import os
import sys
from typing import Callable, Optional

from config import WEEKDAY_TO_KEY

SPI_SETDESKWALLPAPER = 20
SPIF_UPDATEINIFILE = 0x01
SPIF_SENDCHANGE = 0x02


def apply_wallpaper(image_path: str) -> tuple[bool, str]:
    """Set the Windows desktop wallpaper immediately."""
    if not image_path or not os.path.isfile(image_path):
        return False, "فایل عکس پیدا نشد."
    abs_path = os.path.abspath(image_path)
    if sys.platform != "win32":
        return False, "تغییر والپیپر فقط روی ویندوز پشتیبانی می‌شود."
    try:
        ok = ctypes.windll.user32.SystemParametersInfoW(
            SPI_SETDESKWALLPAPER,
            0,
            abs_path,
            SPIF_UPDATEINIFILE | SPIF_SENDCHANGE,
        )
        if not ok:
            return False, "خطا در اعمال والپیپر ویندوز."
        return True, f"والپیپر تغییر کرد: {os.path.basename(abs_path)}"
    except Exception as e:
        return False, str(e)


class WallpaperScheduler:
    """Checks the 7x5 schedule and applies due wallpapers without redundant updates."""

    def __init__(self, get_cfg_fn: Callable[[], dict], save_cfg_fn: Callable[[dict], None], on_applied: Optional[Callable[[str], None]] = None):
        self.get_cfg = get_cfg_fn
        self.save_cfg = save_cfg_fn
        self.on_applied = on_applied

    def tick(self) -> Optional[str]:
        cfg = self.get_cfg()
        wp = cfg.get("wallpaper") or {}
        if not wp.get("enabled"):
            return None

        now = datetime.datetime.now()
        day_key = WEEKDAY_TO_KEY.get(now.weekday())
        if not day_key:
            return None

        slots = (wp.get("schedule") or {}).get(day_key) or []
        now_hhmm = now.strftime("%H:%M")

        # Find the latest enabled slot for today whose time <= now_hhmm
        due_idx = -1
        due_slot = None
        due_time = ""
        for idx, slot in enumerate(slots):
            if not slot.get("enabled"):
                continue
            img = (slot.get("image") or "").strip()
            t_str = (slot.get("time") or "").strip()
            if not img or not os.path.isfile(img) or len(t_str) != 5:
                continue
            if t_str <= now_hhmm and t_str >= due_time:
                due_time = t_str
                due_idx = idx
                due_slot = slot

        if due_slot is None:
            return None

        slot_uid = f"{now.strftime('%Y-%m-%d')}_{day_key}_{due_idx}_{due_slot['time']}_{due_slot['image']}"
        if wp.get("last_applied_key") == slot_uid:
            return None

        ok, msg = apply_wallpaper(due_slot["image"])
        if ok:
            wp["last_applied_key"] = slot_uid
            cfg["wallpaper"] = wp
            self.save_cfg(cfg)
            if self.on_applied:
                self.on_applied(msg)
            return msg
        return None
