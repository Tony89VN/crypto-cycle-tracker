"""Telegram-friendly dark-theme chart generator (matplotlib, Agg)."""
from __future__ import annotations

import datetime as dt
import json
import urllib.request
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Rectangle  # noqa: E402

COINS = ["BTC", "ETH", "SOL", "LINK", "HYPE", "XRP", "SUI", "NEAR", "HBAR", "RAY", "ZEC"]
BG, FG, MUTED, GRID = "#0e1117", "#e6e6e6", "#8b949e", "#2a2f3a"
UP, DOWN = "#26a69a", "#ef5350"
LIGHT = {"green": "#2ecc71", "yellow": "#f1c40f", "red": "#e74c3c"}
ZONE_COLORS = {"probe": "#3498db", "main": "#2ecc71", "deep": "#9b59b6"}
W, H, DPI = 10.8, 13.5, 100  # 1080x1350 px
OKX = "https://www.okx.com/api/v5/market/"


# ---------- indicators (series, None-padded) ----------
def compute_sma(vals: list[float], n: int) -> list[float | None]:
    out: list[float | None] = [None] * len(vals)
    if n <= 0 or len(vals) < n:
        return out
    s = 0.0
    for i, v in enumerate(vals):
        s += v
        if i >= n:
            s -= vals[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def compute_ema(vals: list[float], n: int) -> list[float | None]:
    out: list[float | None] = [None] * len(vals)
    if n <= 0 or len(vals) < n:
        return out
    e = sum(vals[:n]) / n
    out[n - 1] = e
    k = 2.0 / (n + 1)
    for i in range(n, len(vals)):
        e = vals[i] * k + e * (1 - k)
        out[i] = e
    return out


def compute_rsi(closes: list[float], n: int = 14) -> list[float | None]:
    out: list[float | None] = [None] * len(closes)
    if n <= 0 or len(closes) < n + 1:
        return out
    g = [max(closes[i] - closes[i - 1], 0.0) for i in range(1, n + 1)]
    lo = [max(closes[i - 1] - closes[i], 0.0) for i in range(1, n + 1)]
    ag, al = sum(g) / n, sum(lo) / n

    def _val() -> float:
        return 100.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al)

    out[n] = _val()
    for i in range(n + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        ag = (ag * (n - 1) + max(d, 0.0)) / n
        al = (al * (n - 1) + max(-d, 0.0)) / n
        out[i] = _val()
    return out


# ---------- data ----------
def _get(url: str) -> list:
    req = urllib.request.Request(url, headers={"User-Agent": "crypto-cycle-tracker"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r).get("data") or []


def _parse(rows: list) -> list[dict]:
    out = []
    for r in rows:
        try:
            c = float(r[4])
            vol = float(r[7]) if len(r) > 7 and r[7] else float(r[5]) * c
            out.append({
                "ts": int(r[0]),
                "o": float(r[1]),
                "h": float(r[2]),
                "l": float(r[3]),
                "c": c,
                "vol_usd": vol,
            })
        except (ValueError, IndexError, TypeError):
            continue
    return out


def fetch_candles(sym: str, bar: str = "1D", limit: int = 300) -> list[dict]:
    """Return chronological candles [{ts,o,h,l,c,vol_usd}]; [] if unavailable."""
    inst = f"{sym.upper()}-USDT"
    okx_bar = bar.upper()
    if okx_bar not in ("1D", "4H"):
        okx_bar = bar
    try:
        rows = _get(f"{OKX}candles?instId={inst}&bar={okx_bar}&limit={min(limit, 300)}")
        if not rows:
            return []
        if limit > 100 and len(rows) >= 100:
            hist: list = []
            after = ""
            while len(hist) < limit:
                page = _get(f"{OKX}history-candles?instId={inst}&bar={okx_bar}&limit=100{after}")
                if not page:
                    break
                hist.extend(page)
                after = f"&after={page[-1][0]}"
            if len(hist) >= len(rows):
                top = _get(f"{OKX}candles?instId={inst}&bar={okx_bar}&limit=5")
                seen = {r[0] for r in hist}
                rows = [r for r in top if r[0] not in seen] + hist
    except Exception:
        return []
    candles = _parse(rows[:limit])
    candles.reverse()
    return candles


# ---------- helpers ----------
def _fmt(p: float) -> str:
    if p >= 1000:
        return f"{p:,.0f}"
    if p >= 10:
        return f"{p:,.2f}"
    if p >= 1:
        return f"{p:.3f}"
    return f"{p:.4f}"


def _fmt_vol(v: float, _=None) -> str:
    if v >= 1e9:
        return f"{v / 1e9:.1f}B"
    if v >= 1e6:
        return f"{v / 1e6:.0f}M"
    if v >= 1e3:
        return f"{v / 1e3:.0f}K"
    return f"{v:.0f}"


def _ensure_parent(out_path: str) -> str:
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    return str(out_path)


def _style(ax) -> None:
    ax.set_facecolor(BG)
    ax.grid(color=GRID, lw=0.6)
    ax.tick_params(colors=FG, labelsize=14)
    for s in ax.spines.values():
        s.set_color(GRID)


def _render_empty(title: str, message: str, out_path: str) -> str:
    _ensure_parent(out_path)
    fig = plt.figure(figsize=(W, H), dpi=DPI, facecolor=BG)
    fig.text(0.05, 0.94, title, color=FG, fontsize=30, fontweight="bold")
    fig.text(0.5, 0.5, message, color=MUTED, fontsize=22, ha="center", va="center")
    fig.savefig(out_path, facecolor=BG, format="png")
    plt.close(fig)
    return out_path


# ---------- chart drawing ----------
def _plot(sym: str, candles: list[dict], bars: int, emas: list, extra_ma: list,
          zones: dict | None, title_tf: str, out_path: str) -> str:
    if not candles:
        return _render_empty(f"{sym}/USDT · {title_tf}", "Không có dữ liệu nến", out_path)

    _ensure_parent(out_path)
    n = len(candles)
    cl = [c["c"] for c in candles]
    vols = [c["vol_usd"] for c in candles]
    lo = max(0, n - bars)
    idx = range(lo, n)

    fig = plt.figure(figsize=(W, H), dpi=DPI, facecolor=BG)
    gs = fig.add_gridspec(
        3, 1,
        height_ratios=[6.0, 1.8, 1.8],
        hspace=0.14,
        left=0.10, right=0.87, top=0.84, bottom=0.055,
    )
    a1 = fig.add_subplot(gs[0])
    a2 = fig.add_subplot(gs[1], sharex=a1)
    a3 = fig.add_subplot(gs[2], sharex=a1)
    for a in (a1, a2, a3):
        _style(a)

    # Candlesticks
    for i in idx:
        c = candles[i]
        col = UP if c["c"] >= c["o"] else DOWN
        a1.plot([i, i], [c["l"], c["h"]], color=col, lw=1.25, zorder=2)
        body_h = max(abs(c["c"] - c["o"]), (c["h"] - c["l"]) * 0.01 or 1e-12)
        a1.add_patch(Rectangle(
            (i - 0.36, min(c["o"], c["c"])), 0.72, body_h,
            color=col, lw=0, zorder=3,
        ))

    # Moving averages
    vis = [candles[i] for i in idx]
    ymin = min(c["l"] for c in vis)
    ymax = max(c["h"] for c in vis)
    for name, per, kind, col in emas + extra_ma:
        s = (compute_ema if kind == "ema" else compute_sma)(cl, per)
        pts = [(i, s[i]) for i in idx if s[i] is not None]
        if pts:
            xs, ys = zip(*pts)
            a1.plot(xs, ys, color=col, lw=2.3, label=name,
                    ls="-" if kind == "ema" else "--", zorder=4)
            ymin = min(ymin, min(ys))
            ymax = max(ymax, max(ys))

    # Buy zones (supports both (lo, hi) tuples/lists and scalar price levels)
    if zones:
        for k in ("probe", "main", "deep"):
            v = zones.get(k)
            if v is None:
                continue
            col = ZONE_COLORS.get(k, "#888888")
            try:
                if isinstance(v, (list, tuple)) and len(v) >= 2:
                    lo_z, hi_z = float(min(v[0], v[1])), float(max(v[0], v[1]))
                    mid_z = (lo_z + hi_z) / 2.0
                    is_scalar = False
                else:
                    mid_z = float(v)
                    if mid_z <= 0:
                        continue
                    lo_z, hi_z = mid_z * 0.985, mid_z * 1.015
                    is_scalar = True
            except (TypeError, ValueError):
                continue
            a1.axhspan(lo_z, hi_z, color=col, alpha=0.18, label=f"Vùng {k}", zorder=1)
            if is_scalar:
                a1.axhline(mid_z, color=col, lw=1.0, ls="--", alpha=0.75, zorder=1)
                a1.text(lo + 0.6, hi_z, f" {k}: {_fmt(mid_z)} ", color=col,
                        fontsize=11.5, fontweight="bold", va="bottom", ha="left", zorder=6,
                        bbox=dict(fc=BG, ec="none", alpha=0.78, pad=0.8))
            # Expand y-range only if zone is reasonably close to visible price action
            if hi_z >= ymin * 0.45 and lo_z <= ymax * 1.6:
                ymin = min(ymin, lo_z * 0.97)

    # Last price line + right-axis TradingView-style badge
    last = cl[-1]
    a1.axhline(last, color="#ffffff", lw=1.1, ls=":", alpha=0.85, zorder=5)
    a1.annotate(
        _fmt(last),
        xy=(1.0, last), xycoords=a1.get_yaxis_transform(),
        xytext=(5, 0), textcoords="offset points",
        color="#0e1117", fontsize=14, fontweight="bold",
        va="center", ha="left", clip_on=False, zorder=10,
        bbox=dict(fc="#ffffff", ec="none", boxstyle="round,pad=0.22"),
    )

    span = max(ymax - ymin, abs(last) * 0.05, 1e-6)
    a1.set_ylim(ymin - span * 0.06, ymax + span * 0.06)
    a1.set_xlim(lo - 1.2, n + 0.8)
    a1.yaxis.tick_right()
    a1.tick_params(axis="y", labelsize=14, colors=FG)
    plt.setp(a1.get_xticklabels(), visible=False)

    # Legend cleanly above panel (zero overlap with candlesticks)
    handles, labels = a1.get_legend_handles_labels()
    if handles:
        ncol = 4 if len(handles) <= 8 else 5
        a1.legend(
            handles, labels,
            loc="lower left", bbox_to_anchor=(0.0, 1.01),
            ncol=ncol, frameon=False,
            fontsize=12.5, labelcolor=FG,
            columnspacing=1.0, handlelength=1.6, handletextpad=0.4,
        )

    # Volume panel
    v_colors = [UP if candles[i]["c"] >= candles[i]["o"] else DOWN for i in idx]
    a2.bar(list(idx), [vols[i] for i in idx], color=v_colors, width=0.72, alpha=0.85)
    va = compute_sma(vols, 20)
    vpts = [(i, va[i]) for i in idx if va[i] is not None]
    if vpts:
        a2.plot(*zip(*vpts), color="#f39c12", lw=2.1, label="Vol TB20")
        a2.legend(loc="upper left", fontsize=12.5, facecolor=BG,
                  edgecolor=GRID, labelcolor=FG, framealpha=0.85)
    a2.set_ylabel("Vol $", color=FG, fontsize=14)
    a2.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(_fmt_vol))
    a2.yaxis.tick_right()
    a2.yaxis.set_label_position("left")
    plt.setp(a2.get_xticklabels(), visible=False)

    # RSI14 panel
    r = compute_rsi(cl)
    rpts = [(i, r[i]) for i in idx if r[i] is not None]
    if rpts:
        rx, ry = zip(*rpts)
        a3.plot(rx, ry, color="#e056fd", lw=2.3)
    a3.axhspan(30, 70, color="#ffffff", alpha=0.04)
    for y, c in ((30, UP), (70, DOWN)):
        a3.axhline(y, color=c, lw=1.2, ls="--")
    a3.set_ylim(0, 100)
    a3.set_yticks([30, 50, 70])
    a3.yaxis.tick_right()
    a3.yaxis.set_label_position("left")
    a3.set_ylabel("RSI14", color=FG, fontsize=14)

    # Date ticks
    step = max(1, (n - lo) // 5)
    ticks = list(range(lo, n, step))
    a3.set_xticks(ticks)
    tfmt = "%d/%m" if title_tf == "1D" else "%d/%m %Hh"
    a3.set_xticklabels(
        [dt.datetime.fromtimestamp(candles[i]["ts"] / 1000, dt.timezone.utc).strftime(tfmt)
         for i in ticks],
        fontsize=13.5, color=FG,
    )

    # Header & trend label
    e50 = compute_ema(cl, 50)[-1]
    e200 = compute_ema(cl, 200)[-1]
    if title_tf == "1D":
        ref = e200 if e200 is not None else e50
        trend = "TĂNG" if ref and last > ref else "GIẢM" if ref else "N/A"
    else:
        e20 = compute_ema(cl, 20)[-1]
        trend = "TĂNG" if e50 and e20 and e20 > e50 else "GIẢM" if e50 else "N/A"
    trend_col = UP if trend == "TĂNG" else DOWN if trend == "GIẢM" else MUTED

    fig.text(0.05, 0.948, f"{sym}/USDT  {_fmt(last)}", color=FG, fontsize=30, fontweight="bold")
    rsi_last = r[-1]
    rsi_txt = f" · RSI {rsi_last:.0f}" if rsi_last is not None else ""
    fig.text(0.05, 0.916, f"{title_tf} · Xu hướng: {trend}{rsi_txt}", fontsize=20, color=trend_col)

    fig.savefig(out_path, facecolor=BG, format="png")
    plt.close(fig)
    return out_path


def render_coin_chart(sym: str, candles_1d: list[dict], buy_zones: dict | None, out_path: str) -> str:
    emas = [
        ("EMA20", 20, "ema", "#f1c40f"),
        ("EMA50", 50, "ema", "#3498db"),
        ("EMA200", 200, "ema", "#e74c3c"),
    ]
    mas = [
        ("MA50", 50, "sma", "#1abc9c"),
        ("MA200", 200, "sma", "#ff9ff3"),
    ]
    return _plot(sym, candles_1d, 120, emas, mas, buy_zones, "1D", out_path)


def render_coin_chart_4h(sym: str, candles_4h: list[dict], out_path: str) -> str:
    emas = [
        ("EMA20", 20, "ema", "#f1c40f"),
        ("EMA50", 50, "ema", "#3498db"),
    ]
    return _plot(sym, candles_4h, 120, emas, [], None, "4H", out_path)


def _extract_overview_row(raw: dict) -> dict:
    """Normalize either full stats or report.py's minimal per-coin dict."""
    price = raw.get("price")
    ema200 = raw.get("ema200")
    ema50 = raw.get("ema50")

    d200 = raw.get("dist_ema200")
    if d200 is None and price and ema200 and float(ema200) > 0:
        d200 = (float(price) / float(ema200) - 1.0) * 100.0

    d50 = raw.get("dist_ema50")
    if d50 is None and price and ema50 and float(ema50) > 0:
        d50 = (float(price) / float(ema50) - 1.0) * 100.0

    rsi = raw.get("rsi")
    if rsi is None:
        rsi = raw.get("rsi14")

    vol_ratio = raw.get("vol_ratio")
    if vol_ratio is None:
        vol_ratio = raw.get("volRatio20d")

    light = raw.get("light")
    if not light and isinstance(raw.get("zoneEval"), dict):
        light = raw["zoneEval"].get("light")

    return {
        "dist_ema200": float(d200) if d200 is not None else None,
        "dist_ema50": float(d50) if d50 is not None else None,
        "rsi": float(rsi) if rsi is not None else None,
        "vol_ratio": float(vol_ratio) if vol_ratio is not None else None,
        "light": light or "yellow",
    }


def render_market_overview(per_coin_stats: dict, out_path: str) -> str:
    """Summarise coins: EMA200/EMA50 distance bars, RSI 1D dots, Vol/TB20, traffic light.

    Accepts both `{dist_ema200, dist_ema50, rsi, vol_ratio, light}` and report.py's
    `{price, ema200, ema50, rsi14, volRatio20d, light, zoneEval}` shapes (missing fields
    display cleanly as N/A).
    """
    if not per_coin_stats:
        return _render_empty("Tổng quan thị trường", "Chưa có dữ liệu coin", out_path)

    _ensure_parent(out_path)
    syms = [s for s in COINS if s in per_coin_stats] + [s for s in per_coin_stats if s not in COINS]
    rows = {s: _extract_overview_row(per_coin_stats[s] or {}) for s in syms}
    n = len(syms)

    fig, axes = plt.subplots(
        1, 3,
        figsize=(W, H), dpi=DPI, facecolor=BG,
        gridspec_kw={
            "width_ratios": [3.2, 1.35, 1.35],
            "wspace": 0.10,
            "left": 0.21, "right": 0.96, "top": 0.875, "bottom": 0.055,
        },
    )
    ys = list(range(n))[::-1]

    # Panel 0: traffic-light dot + symbol label (drawn in axis transform: ZERO overlap) + EMA distances
    a = axes[0]
    all_dists = [
        abs(rows[s][k])
        for s in syms
        for k in ("dist_ema200", "dist_ema50")
        if rows[s][k] is not None
    ]
    lim = max(all_dists + [10.0]) * 1.45
    pad = lim * 0.03

    for y, s in zip(ys, syms):
        r = rows[s]
        lcol = LIGHT.get(r["light"], MUTED)
        # Dot sits at x=-0.34, symbol text left-aligned at x=-0.27 (panel starts at 0.0)
        a.scatter([-0.34], [y], s=520, color=lcol,
                  transform=a.get_yaxis_transform(), clip_on=False, zorder=5)
        a.text(-0.27, y, s, color=FG, fontsize=18, fontweight="bold",
               va="center", ha="left", transform=a.get_yaxis_transform(), clip_on=False)

        d200, d50 = r["dist_ema200"], r["dist_ema50"]
        if d200 is None and d50 is None:
            a.text(0, y, "N/A", color=MUTED, fontsize=14, va="center", ha="center",
                   bbox=dict(fc=BG, ec="none", pad=2.0), zorder=4)
            continue
        for off, val, col in ((0.18, d200, "#e74c3c"), (-0.18, d50, "#3498db")):
            if val is None:
                continue
            a.barh(y + off, val, height=0.33, color=col, alpha=0.92)
            disp_val = 0.0 if round(val) == 0 else val
            lbl = "0%" if disp_val == 0.0 else f"{disp_val:+.0f}%"
            a.text(
                val + (pad if val >= 0 else -pad), y + off,
                lbl, color=FG, fontsize=12.5,
                va="center", ha="left" if val >= 0 else "right",
            )

    a.axvline(0, color=FG, lw=1.0, alpha=0.8)
    a.set_xlim(-lim, lim)
    a.set_yticks(ys)
    a.set_yticklabels([])
    a.set_title("Khoảng cách EMA200 (đỏ) / EMA50 (xanh)", color=FG, fontsize=14, pad=10)

    # Panel 1: RSI 1D dots
    b = axes[1]
    for y, s in zip(ys, syms):
        rv = rows[s]["rsi"]
        if rv is None:
            b.text(50, y, "--", color=MUTED, fontsize=13, ha="center", va="center",
                   bbox=dict(fc=BG, ec="none", pad=1.5), zorder=4)
            continue
        dot_col = DOWN if rv > 70 else UP if rv < 30 else "#e6e6e6"
        b.scatter([rv], [y], s=360, color=dot_col, zorder=3)
        b.text(rv, y + 0.36, f"{rv:.0f}", color=FG, fontsize=12, ha="center", va="bottom")
    b.axvspan(30, 70, color="#ffffff", alpha=0.03)
    b.axvline(30, color=UP, ls="--", lw=1.2)
    b.axvline(70, color=DOWN, ls="--", lw=1.2)
    b.set_xlim(0, 100)
    b.set_xticks([30, 70])
    b.set_yticks(ys)
    b.set_yticklabels([])
    b.set_title("RSI 1D", color=FG, fontsize=14, pad=10)

    # Panel 2: Vol / TB20
    c = axes[2]
    all_vr = [rows[s]["vol_ratio"] for s in syms if rows[s]["vol_ratio"] is not None]
    vlim = max(all_vr + [1.5]) * 1.42
    for y, s in zip(ys, syms):
        vr = rows[s]["vol_ratio"]
        if vr is None:
            c.text(vlim * 0.48, y, "--", color=MUTED, fontsize=13, ha="center", va="center",
                   bbox=dict(fc=BG, ec="none", pad=1.5), zorder=4)
            continue
        c.barh(y, vr, height=0.56, color="#f39c12" if vr >= 1.0 else "#7f8c8d")
        c.text(vr + vlim * 0.03, y, f"{vr:.1f}x", color=FG, fontsize=13, va="center", ha="left")
    c.axvline(1.0, color=FG, ls="--", lw=1.0, alpha=0.8)
    c.set_xlim(0, vlim)
    c.set_yticks(ys)
    c.set_yticklabels([])
    c.set_title("Vol / TB20", color=FG, fontsize=14, pad=10)

    for ax in axes:
        _style(ax)
        ax.set_ylim(-0.75, n - 0.25)

    fig.text(0.05, 0.948, "Tổng quan thị trường", color=FG, fontsize=30, fontweight="bold")
    fig.text(0.05, 0.916, "Đèn: xanh = vùng mua · vàng = chờ · đỏ = đứng ngoài", color=MUTED, fontsize=16)

    fig.savefig(out_path, facecolor=BG, format="png")
    plt.close(fig)
    return out_path


def stats_from_candles(candles: list[dict], light: str = "yellow") -> dict:
    if not candles:
        return {"dist_ema200": None, "dist_ema50": None, "rsi": None, "vol_ratio": None, "light": light}
    cl = [c["c"] for c in candles]
    e200 = compute_ema(cl, 200)[-1]
    e50 = compute_ema(cl, 50)[-1]
    rsi = compute_rsi(cl)[-1]
    va = compute_sma([c["vol_usd"] for c in candles], 20)[-1]
    return {
        "dist_ema200": (cl[-1] / e200 - 1.0) * 100.0 if e200 else None,
        "dist_ema50": (cl[-1] / e50 - 1.0) * 100.0 if e50 else None,
        "rsi": rsi,
        "vol_ratio": candles[-1]["vol_usd"] / va if va else None,
        "light": light,
    }
