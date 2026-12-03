# -*- coding: utf-8 -*-
"""Geta Cloud API client + multi-source USD/Gold/USDT/BTC consensus + persistent offline cache."""

import json
import os
import re
import statistics
import time
from concurrent.futures import ThreadPoolExecutor

import requests

from config import get_app_data_dir

_MARKET_POOL = ThreadPoolExecutor(max_workers=8)


def _cache_path() -> str:
    return os.path.join(get_app_data_dir(), "market_cache.json")


def _load_market_cache() -> dict:
    p = _cache_path()
    if not os.path.exists(p):
        return {}
    try:
        with open(p, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save_market_cache(payload: dict) -> None:
    p = _cache_path()
    try:
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp, p)
    except Exception:
        pass


def _parse_num(v):
    try:
        if v is None:
            return None
        if isinstance(v, (int, float)):
            return float(v)
        s = str(v).strip()
        fa_map = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩٫٬", "01234567890123456789.,")
        s = s.translate(fa_map).replace(",", "").replace(" ", "")
        m = re.search(r"-?\d+(?:\.\d+)?", s)
        return float(m.group(0)) if m else None
    except Exception:
        return None


def _median_clean(vals: list[float]) -> float | None:
    valid = [float(x) for x in vals if x is not None and x > 0]
    if not valid:
        return None
    if len(valid) >= 3:
        med = statistics.median(valid)
        # Reject extreme >15% outlier glitches
        filtered = [x for x in valid if abs(x - med) / med < 0.15]
        if filtered:
            return statistics.median(filtered)
    return statistics.median(valid)


class GetaApiClient:
    """HTTP client for Geta Cloud health & multi-source consensus market prices."""

    def __init__(self, server_url: str = ""):
        self.server_url = (server_url or "").strip().rstrip("/")
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) GetaDesktop/1.3"})

    def update_connection(self, server_url: str):
        self.server_url = (server_url or "").strip().rstrip("/")

    def check_health(self, timeout: float = 3.0) -> dict:
        if not self.server_url:
            raise ValueError("Server URL is not set")
        r = self.session.get(f"{self.server_url}/api/health", timeout=timeout)
        r.raise_for_status()
        return r.json()

    def fetch_market(self, range_key: str = "24h") -> dict:
        res = fetch_market_multi_source(self.server_url, range_key)
        if res.get("assets"):
            if not res.get("offline"):
                _save_market_cache(res)
            return res

        cached = _load_market_cache()
        if cached.get("assets"):
            cached["offline"] = True
            cached["source"] = "offline_cache"
            return cached

        return {"ok": False, "offline": True, "assets": [], "updated_ts": int(time.time())}


def fetch_market_multi_source(server_url: str = "", range_key: str = "24h") -> dict:
    """Fetch USD, Gold 18K, USDT, and BTC in parallel from multiple independent sources."""

    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/124.0 Safari/537.36"}

    def _get_json(url, timeout=3.8):
        try:
            r = requests.get(url, timeout=timeout, headers=headers)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
        return None

    def _get_alanchand():
        out = {}
        try:
            r = requests.get("https://alanchand.com/", timeout=3.8, headers=headers)
            if r.status_code == 200:
                for key in ("c.usd", "g.18ayar"):
                    m = re.search(rf'data-live="{re.escape(key)}"[^>]*>([^<]+)<', r.text)
                    if m:
                        val = _parse_num(m.group(1))
                        if val and val > 0:
                            out[key] = val
        except Exception:
            pass
        return out

    def _get_tgju():
        out = {}
        d = _get_json("https://call.tgju.org/ajax.json", timeout=3.8)
        cur = (d or {}).get("current") or {}
        for k in ("price_dollar_rl", "geram18"):
            rec = cur.get(k) or {}
            p = _parse_num(rec.get("p"))
            dp = _parse_num(rec.get("dp"))
            if p and p > 0:
                # TGJU reports in Rials -> divide by 10 for Toman
                sign = -1.0 if (rec.get("dt") == "low" and dp and dp > 0) else 1.0
                out[k] = (p / 10.0, (dp or 0.0) * sign)
        return out

    def _get_cloud():
        if not server_url:
            return {}
        d = _get_json(f"{server_url.rstrip('/')}/api/market?range={range_key}", timeout=3.0)
        if d and d.get("ok") and d.get("assets"):
            return {a.get("id"): a for a in d["assets"] if a.get("price")}
        return {}

    f_ac = _MARKET_POOL.submit(_get_alanchand)
    f_tg = _MARKET_POOL.submit(_get_tgju)
    f_wx = _MARKET_POOL.submit(_get_json, "https://api.wallex.ir/v1/markets", 3.8)
    f_bp = _MARKET_POOL.submit(_get_json, "https://api.bitpin.ir/v1/mkt/markets/", 3.8)
    f_tl = _MARKET_POOL.submit(_get_json, "https://api.tetherland.com/currencies", 3.2)
    f_cb = _MARKET_POOL.submit(_get_json, "https://api.coinbase.com/v2/prices/BTC-USD/spot", 3.5)
    f_cl = _MARKET_POOL.submit(_get_cloud)

    ac = f_ac.result() or {}
    tg = f_tg.result() or {}
    wx = ((f_wx.result() or {}).get("result") or {}).get("symbols") or {}
    bp_list = (f_bp.result() or {}).get("results") or []
    tl = f_tl.result() or {}
    cb = f_cb.result() or {}
    cl = f_cl.result() or {}

    def _wx_stat(sym):
        st = (wx.get(sym) or {}).get("stats") or {}
        return _parse_num(st.get("lastPrice")), _parse_num(st.get("24h_ch"))

    def _bp_stat(code):
        for m in bp_list:
            if m.get("code") == code:
                pi = m.get("price_info") or {}
                return _parse_num(m.get("price")), _parse_num(pi.get("change"))
        return None, None

    # 1) USDT (Wallex + Bitpin + Tetherland)
    usdt_wx, usdt_wx_ch = _wx_stat("USDTTMN")
    usdt_bp, usdt_bp_ch = _bp_stat("USDT_IRT")
    usdt_tl = _parse_num((((tl.get("data") or {}).get("currencies") or {}).get("USDT") or {}).get("price"))
    usdt_vals = [v for v in (usdt_wx, usdt_bp, usdt_tl) if v]
    usdt_spot = _median_clean(usdt_vals)
    usdt_ch = usdt_wx_ch if usdt_wx_ch is not None else (usdt_bp_ch or 0.0)

    # 2) Free USD (Alanchand + TGJU + Cloud + USDT fallback only if all fiat USD sources unavailable)
    tg_usd, tg_usd_ch = tg.get("price_dollar_rl", (None, None))
    cl_usd = _parse_num((cl.get("usd") or {}).get("price"))
    usd_sources = [v for v in (ac.get("c.usd"), tg_usd, cl_usd) if v]
    usd_spot = _median_clean(usd_sources) or usdt_spot
    usd_ch = tg_usd_ch if tg_usd_ch is not None else ((cl.get("usd") or {}).get("change_pct") if cl.get("usd") else usdt_ch)

    # 3) Gold 18K (Alanchand + TGJU + Cloud + PAXG derived)
    tg_g18, tg_g18_ch = tg.get("geram18", (None, None))
    paxg_wx, paxg_ch = _wx_stat("PAXGTMN")
    paxg_bp, paxg_bp_ch = _bp_stat("PAXG_IRT")
    paxg_spot = paxg_wx or paxg_bp
    g18_paxg = (paxg_spot / 31.1034768 * 0.75) if paxg_spot else None
    cl_g18 = _parse_num((cl.get("gold18") or {}).get("price"))
    gold_sources = [v for v in (ac.get("g.18ayar"), tg_g18, cl_g18, g18_paxg) if v]
    gold18_spot = _median_clean(gold_sources)
    gold_ch = tg_g18_ch if tg_g18_ch is not None else (paxg_ch if paxg_ch is not None else (paxg_bp_ch or 0.0))

    # 4) Bitcoin USD (Wallex BTCUSDT + Bitpin BTC_USDT + Coinbase BTC-USD)
    btc_wx, btc_wx_ch = _wx_stat("BTCUSDT")
    btc_bp, btc_bp_ch = _bp_stat("BTC_USDT")
    btc_cb = _parse_num((cb.get("data") or {}).get("amount"))
    btc_sources = [v for v in (btc_wx, btc_bp, btc_cb) if v]
    btc_usd = _median_clean(btc_sources)
    btc_ch = btc_wx_ch if btc_wx_ch is not None else (btc_bp_ch or 0.0)

    assets = []
    for aid, code, sub, spot, ch, unit, n_src in [
        ("usd", "USD", "Dollar", usd_spot, usd_ch, "T", len(usd_sources)),
        ("gold18", "XAU", "Gold 18K", gold18_spot, gold_ch, "T", len(gold_sources)),
        ("usdt", "USDT", "Tether", usdt_spot, usdt_ch, "T", len(usdt_vals)),
        ("btc", "BTC", "Bitcoin", btc_usd, btc_ch, "$", len(btc_sources)),
    ]:
        if spot:
            assets.append({
                "id": aid,
                "code": code,
                "sub": sub,
                "unit": unit,
                "price": round(spot),
                "change_pct": round(float(ch or 0.0), 2),
                "sources": n_src,
            })

    return {
        "ok": bool(assets),
        "offline": not bool(assets),
        "range": range_key,
        "updated_ts": int(time.time()),
        "usd_sources": len(usd_sources),
        "assets": assets,
        "source": "multi_source" if assets else "offline",
    }
