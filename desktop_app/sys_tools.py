# -*- coding: utf-8 -*-
"""Windows system monitoring (CPU, RAM, Disk, Network) & Power/Maintenance utilities."""

import ctypes
from ctypes import wintypes
import os
import shutil
import subprocess
import sys
import tempfile
import time


class _FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def _ft_to_int(ft: _FILETIME) -> int:
    return (ft.dwHighDateTime << 32) | ft.dwLowDateTime


class SystemMetricsReader:
    """Lightweight dependency-free Win32 CPU, RAM, Disk, and Network speed reader."""

    def __init__(self):
        self._prev_idle = 0
        self._prev_kernel = 0
        self._prev_user = 0
        self._prev_net_ts = 0.0
        self._prev_rx = 0
        self._prev_tx = 0

    def _read_cpu_pct(self) -> float:
        if sys.platform != "win32":
            return 0.0
        idle, kernel, user = _FILETIME(), _FILETIME(), _FILETIME()
        if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            return 0.0
        i, k, u = _ft_to_int(idle), _ft_to_int(kernel), _ft_to_int(user)
        if self._prev_kernel == 0 and self._prev_user == 0:
            self._prev_idle, self._prev_kernel, self._prev_user = i, k, u
            return 0.0
        di = i - self._prev_idle
        dk = k - self._prev_kernel
        du = u - self._prev_user
        self._prev_idle, self._prev_kernel, self._prev_user = i, k, u
        total = dk + du
        if total <= 0:
            return 0.0
        busy = max(0, total - di)
        return round(min(100.0, (busy / total) * 100.0), 1)

    def _read_ram(self) -> tuple[float, float, float]:
        if sys.platform != "win32":
            return 0.0, 0.0, 0.0
        mem = _MEMORYSTATUSEX()
        mem.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem))
        total_gb = mem.ullTotalPhys / (1024 ** 3)
        avail_gb = mem.ullAvailPhys / (1024 ** 3)
        used_gb = max(0.0, total_gb - avail_gb)
        return float(mem.dwMemoryLoad), round(used_gb, 1), round(total_gb, 1)

    def _read_net_kbps(self) -> tuple[float, float]:
        # Read network interface counters cleanly using iphlpapi GetIfTable via ctypes or fallback
        if sys.platform != "win32":
            return 0.0, 0.0
        try:
            class _MIB_IFROW(ctypes.Structure):
                _fields_ = [
                    ("wszName", ctypes.c_wchar * 256),
                    ("dwIndex", wintypes.DWORD),
                    ("dwType", wintypes.DWORD),
                    ("dwMtu", wintypes.DWORD),
                    ("dwSpeed", wintypes.DWORD),
                    ("dwPhysAddrLen", wintypes.DWORD),
                    ("bPhysAddr", ctypes.c_ubyte * 8),
                    ("dwAdminStatus", wintypes.DWORD),
                    ("dwOperStatus", wintypes.DWORD),
                    ("dwLastChange", wintypes.DWORD),
                    ("dwInOctets", wintypes.DWORD),
                    ("dwInUcastPkts", wintypes.DWORD),
                    ("dwInNUcastPkts", wintypes.DWORD),
                    ("dwInDiscards", wintypes.DWORD),
                    ("dwInErrors", wintypes.DWORD),
                    ("dwInUnknownProtos", wintypes.DWORD),
                    ("dwOutOctets", wintypes.DWORD),
                    ("dwOutUcastPkts", wintypes.DWORD),
                    ("dwOutNUcastPkts", wintypes.DWORD),
                    ("dwOutDiscards", wintypes.DWORD),
                    ("dwOutErrors", wintypes.DWORD),
                    ("dwOutQLen", wintypes.DWORD),
                    ("dwDescrLen", wintypes.DWORD),
                    ("bDescr", ctypes.c_ubyte * 256),
                ]

            iphlp = ctypes.windll.iphlpapi
            size = wintypes.DWORD(0)
            iphlp.GetIfTable(None, ctypes.byref(size), False)
            buf = ctypes.create_string_buffer(size.value)
            if iphlp.GetIfTable(buf, ctypes.byref(size), False) != 0:
                return 0.0, 0.0
            num_entries = wintypes.DWORD.from_buffer(buf, 0).value
            row_size = ctypes.sizeof(_MIB_IFROW)
            rx_total, tx_total = 0, 0
            for idx in range(num_entries):
                off = 4 + idx * row_size
                if off + row_size > size.value:
                    break
                row = _MIB_IFROW.from_buffer_copy(buf[off:off + row_size])
                if row.dwType == 24:  # skip loopback
                    continue
                rx_total += row.dwInOctets
                tx_total += row.dwOutOctets

            now = time.time()
            if self._prev_net_ts == 0.0:
                self._prev_net_ts, self._prev_rx, self._prev_tx = now, rx_total, tx_total
                return 0.0, 0.0
            dt = max(0.2, now - self._prev_net_ts)
            drx = max(0, rx_total - self._prev_rx) / dt / 1024.0
            dtx = max(0, tx_total - self._prev_tx) / dt / 1024.0
            self._prev_net_ts, self._prev_rx, self._prev_tx = now, rx_total, tx_total
            return round(drx, 1), round(dtx, 1)
        except Exception:
            return 0.0, 0.0

    def sample(self) -> dict:
        cpu = self._read_cpu_pct()
        ram_pct, ram_used, ram_total = self._read_ram()
        try:
            du = shutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\")
            disk_pct = round((du.used / du.total) * 100.0, 1)
            disk_free_gb = round(du.free / (1024 ** 3), 1)
        except Exception:
            disk_pct, disk_free_gb = 0.0, 0.0
        down_kbps, up_kbps = self._read_net_kbps()
        return {
            "cpu_pct": cpu,
            "ram_pct": ram_pct,
            "ram_used_gb": ram_used,
            "ram_total_gb": ram_total,
            "disk_pct": disk_pct,
            "disk_free_gb": disk_free_gb,
            "down_kbps": down_kbps,
            "up_kbps": up_kbps,
        }


def clean_windows_temp() -> dict:
    """Safely remove unlocked temporary files from user %TEMP% and return freed MB."""
    temp_dir = tempfile.gettempdir()
    removed = 0
    freed_bytes = 0
    for root, dirs, files in os.walk(temp_dir, topdown=False):
        for fn in files:
            fp = os.path.join(root, fn)
            try:
                sz = os.path.getsize(fp)
                os.remove(fp)
                freed_bytes += sz
                removed += 1
            except Exception:
                pass
        for dn in dirs:
            dp = os.path.join(root, dn)
            try:
                os.rmdir(dp)
            except Exception:
                pass
    return {"removed_files": removed, "freed_mb": round(freed_bytes / (1024 * 1024), 2)}


def schedule_shutdown(minutes: int) -> tuple[bool, str]:
    if sys.platform != "win32":
        return False, "فقط روی ویندوز"
    sec = max(60, int(minutes) * 60)
    r = subprocess.run(["shutdown", "/s", "/t", str(sec)], capture_output=True, text=True)
    if r.returncode == 0:
        return True, f"سیستم تا {minutes} دقیقه دیگر خاموش می‌شود."
    return False, r.stderr or r.stdout or "خطا در تنظیم تایمر خاموشی"


def cancel_shutdown() -> tuple[bool, str]:
    if sys.platform != "win32":
        return False, "فقط روی ویندوز"
    r = subprocess.run(["shutdown", "/a"], capture_output=True, text=True)
    if r.returncode == 0:
        return True, "تایمر خاموشی لغو شد."
    return False, "در حال حاضر تایمر خاموشی فعالی وجود ندارد."


def run_quick_action(action: str) -> tuple[bool, str]:
    if sys.platform != "win32":
        return False, "فقط روی ویندوز"
    try:
        if action == "lock":
            ctypes.windll.user32.LockWorkStation()
            return True, "PC locked."
        if action == "sleep":
            ctypes.windll.powrprof.SetSuspendState(0, 1, 0)
            return True, "Sleeping Windows..."
        if action == "hibernate":
            r = subprocess.run(["shutdown", "/h"], capture_output=True, text=True, creationflags=0x08000000)
            return (r.returncode == 0), ("Hibernating..." if r.returncode == 0 else (r.stderr or "Hibernate failed"))
        if action == "shutdown_now":
            r = subprocess.run(["shutdown", "/s", "/t", "5"], capture_output=True, text=True, creationflags=0x08000000)
            if r.returncode == 0:
                return True, "Shutting down in 5s."
            return False, r.stderr or r.stdout or "Shutdown failed"
        if action == "restart_now":
            r = subprocess.run(["shutdown", "/r", "/t", "5"], capture_output=True, text=True, creationflags=0x08000000)
            if r.returncode == 0:
                return True, "Restarting in 5s."
            return False, r.stderr or r.stdout or "Restart failed"
        if action == "screen_off":
            ctypes.windll.user32.SendMessageW(0xFFFF, 0x0112, 0xF170, 2)
            return True, "Display turned off."
        if action in ("empty_bin", "empty_recycle_bin"):
            # SHERB_NOCONFIRMATION=1 | SHERB_NOPROGRESSUI=2 | SHERB_NOSOUND=4
            ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 1 | 2 | 4)
            return True, "Recycle Bin emptied."
        if action == "flush_dns":
            subprocess.run(["ipconfig", "/flushdns"], capture_output=True, creationflags=0x08000000)
            return True, "DNS cache flushed."
        if action in ("taskmgr", "task_manager"):
            subprocess.Popen(["taskmgr"])
            return True, "Task Manager opened."
        if action in ("toggle_win_theme", "toggle_theme"):
            import winreg
            key_path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_ALL_ACCESS) as k:
                cur, _ = winreg.QueryValueEx(k, "AppsUseLightTheme")
                nxt = 0 if cur == 1 else 1
                winreg.SetValueEx(k, "AppsUseLightTheme", 0, winreg.REG_DWORD, nxt)
                winreg.SetValueEx(k, "SystemUsesLightTheme", 0, winreg.REG_DWORD, nxt)
            return True, "Windows theme: " + ("Light" if nxt == 1 else "Dark")
        return False, "Unknown action"
    except Exception as e:
        return False, str(e)


def get_wifi_profiles() -> list[dict]:
    """Return saved Windows Wi-Fi profiles and passwords cleanly."""
    if sys.platform != "win32":
        return []
    import re
    out = []
    try:
        res = subprocess.run(
            ["netsh", "wlan", "show", "profiles"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            creationflags=0x08000000,
        )
        names = re.findall(r":\s*(.+)", res.stdout)
        seen = set()
        for raw_name in names:
            ssid = raw_name.strip()
            if not ssid or ssid in seen or "User profiles" in ssid:
                continue
            seen.add(ssid)
            det = subprocess.run(
                ["netsh", "wlan", "show", "profile", f"name={ssid}", "key=clear"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="ignore",
                creationflags=0x08000000,
            )
            m_pw = re.search(r"Key Content\s*:\s*(.+)", det.stdout)
            pw = m_pw.group(1).strip() if m_pw else "(Open / None)"
            out.append({"ssid": ssid, "password": pw})
            if len(out) >= 25:
                break
    except Exception:
        pass
    return out


def get_startup_apps() -> list[dict]:
    """List current-user Windows Startup programs."""
    if sys.platform != "win32":
        return []
    import winreg
    items = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_READ) as k:
            idx = 0
            while True:
                try:
                    name, val, _ = winreg.EnumValue(k, idx)
                    items.append({"name": name, "cmd": str(val)})
                    idx += 1
                except OSError:
                    break
    except Exception:
        pass
    return items


def launch_target(target: str) -> tuple[bool, str]:
    try:
        os.startfile(target)
        return True, f"Launched: {os.path.basename(target) or target}"
    except Exception as e:
        return False, str(e)


def win_clipboard_get() -> str:
    if sys.platform != "win32":
        return ""
    u32 = ctypes.windll.user32
    k32 = ctypes.windll.kernel32
    u32.GetClipboardData.restype = ctypes.c_void_p
    k32.GlobalLock.argtypes = [ctypes.c_void_p]
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    if not u32.OpenClipboard(None):
        return ""
    try:
        handle = u32.GetClipboardData(13)  # CF_UNICODETEXT
        if not handle:
            return ""
        ptr = k32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            k32.GlobalUnlock(handle)
    except Exception:
        return ""
    finally:
        u32.CloseClipboard()


def win_clipboard_set(text: str) -> bool:
    if sys.platform != "win32":
        return False
    u32 = ctypes.windll.user32
    k32 = ctypes.windll.kernel32
    k32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    k32.GlobalAlloc.restype = ctypes.c_void_p
    k32.GlobalLock.argtypes = [ctypes.c_void_p]
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    u32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
    data = (text or "").encode("utf-16-le") + b"\x00\x00"
    if not u32.OpenClipboard(None):
        return False
    try:
        u32.EmptyClipboard()
        h = k32.GlobalAlloc(0x0042, len(data))
        if not h:
            return False
        ptr = k32.GlobalLock(h)
        ctypes.memmove(ptr, data, len(data))
        k32.GlobalUnlock(h)
        u32.SetClipboardData(13, h)
        return True
    except Exception:
        return False
    finally:
        u32.CloseClipboard()
