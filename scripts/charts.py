"""Telegram-friendly dark-theme chart generator (matplotlib, Agg)."""
from __future__ import annotations

import json
import urllib.request

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Rectangle  # noqa: E402

COINS = ["BTC", "ETH", "SOL", "LINK", "HYPE", "XRP", "SUI", "NEAR", "HBAR", "RAY", "ZEC"]
BG, FG, GRID = "#0e1117", "#e6e6e6", "#2a2f3a"
UP, DOWN = "#26a69a", "#ef5350"
LIGHT = {"green": "#2ecc71", "yellow": "#f1c40f", "red": "#e74c3c"}
W, H, DPI = 10.8, 13.5, 100  # 1080x1350
OKX = "https://www.okx.com/api/v5/market/"


# ---------- indicators (series, None-padded) ----------
def compute_sma(vals, n):
    out = [None] * len(vals)
    s = 0.0
    for i, v in enumerate(vals):
        s += v
        if i >= n:
            s -= vals[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def compute_ema(vals, n):
    out = [None] * len(vals)
    if len(vals) < n:
        return out
    e = sum(vals[:n]) / n
    out[n - 1] = e
    k = 2.0 / (n + 1)
    for i in range(n, len(vals)):
        e = vals[i] * k + e * (1 - k)
        out[i] = e
    return out


def compute_rsi(closes, n=14):
    out = [None] * len(closes)
    if len(closes) < n + 1:
        return out
    g = [max(closes[i] - closes[i - 1], 0) for i in range(1, n + 1)]
    l = [max(closes[i - 1] - closes[i], 0) for i in range(1, n + 1)]
    ag, al = sum(g) / n, sum(l) / n

    def val():
        return 100.0 if al == 0 else 100 - 100 / (1 + ag / al)

    out[n] = val()
    for i in range(n + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        ag = (ag * (n - 1) + max(d, 0)) / n
        al = (al * (n - 1) + max(-d, 0)) / n
        out[i] = val()
    return out


# ---------- data ----------
def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "crypto-cycle-tracker"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r).get("data") or []


def _parse(rows):
    out = []
    for r in rows:
        try:
            c = float(r[4])
            vol = float(r[7]) if len(r) > 7 and r[7] else float(r[5]) * c
            out.append({"ts": int(r[0]), "o": float(r[1]), "h": float(r[2]),
                        "l": float(r[3]), "c": c, "vol_usd": vol})
        except (ValueError, IndexError, TypeError):
            continue
    return out


def fetch_candles(sym, bar="1D", limit=300):
    """Return chronological candles [{ts,o,h,l,c,vol_usd}]; [] if unavailable."""
    inst = f"{sym}-USDT"
    rows = []
    try:
        rows = _get(f"{OKX}candles?instId={inst}&bar={bar}&limit={min(limit, 300)}")
        if limit > 100 and len(rows) >= 100:
            rows = []
            after = ""
            while len(rows) < limit:
                page = _get(f"{OKX}history-candles?instId={inst}&bar={bar}&limit=100{after}")
                if not page:
                    break
                rows += page
                after = f"&after={page[-1][0]}"
            if len(rows) < 100:  # fall back
                rows = _get(f"{OKX}candles?instId={inst}&bar={bar}&limit=100")
            if rows and len(rows) > 0:
                # include live candle on top (history-candles may lag)
                top = _get(f"{OKX}candles?instId={inst}&bar={bar}&limit=5")
                seen = {r[0] for r in rows}
                rows = [r for r in top if r[0] not in seen] + rows
    except Exception:
        return []
    c = _parse(rows[:limit])
    c.reverse()
    return c


# ---------- drawing ----------
def _fmt(p):
    if p >= 1000:
        return f"{p:,.0f}"
    if p >= 10:
        return f"{p:,.2f}"
    if p >= 1:
        return f"{p:.3f}"
    return f"{p:.4f}"


def _style(ax):
    ax.set_facecolor(BG)
    ax.grid(color=GRID, lw=0.6)
    ax.tick_params(colors=FG, labelsize=15)
    for s in ax.spines.values():
        s.set_color(GRID)


def _plot(sym, candles, bars, emas, extra_ma, zones, title_tf, out_path):
    n = len(candles)
    cl = [c["c"] for c in candles]
    vols = [c["vol_usd"] for c in candles]
    lo = max(0, n - bars)
    idx = range(lo, n)
    fig = plt.figure(figsize=(W, H), dpi=DPI, facecolor=BG)
    gs = fig.add_gridspec(3, 1, height_ratios=[6, 1.8, 1.8], hspace=0.12,
                          left=0.12, right=0.93, top=0.90, bottom=0.05)
    a1 = fig.add_subplot(gs[0]); a2 = fig.add_subplot(gs[1], sharex=a1); a3 = fig.add_subplot(gs[2], sharex=a1)
    for a in (a1, a2, a3):
        _style(a)
    for i in idx:
        c = candles[i]
        col = UP if c["c"] >= c["o"] else DOWN
        a1.plot([i, i], [c["l"], c["h"]], color=col, lw=1.2)
        a1.add_patch(Rectangle((i - 0.35, min(c["o"], c["c"])), 0.7,
                               max(abs(c["c"] - c["o"]), 1e-12), color=col))
    lines = []
    for name, per, kind, col in emas + extra_ma:
        s = (compute_ema if kind == "ema" else compute_sma)(cl, per)
        pts = [(i, s[i]) for i in idx if s[i] is not None]
        if pts:
            a1.plot(*zip(*pts), color=col, lw=2.2, label=name, ls="-" if kind == "ema" else "--")
    last = cl[-1]
    vis = [candles[i] for i in idx]
    ymin, ymax = min(c["l"] for c in vis), max(c["h"] for c in vis)
    if zones:
        zc = {"probe": "#3498db", "main": "#2ecc71", "deep": "#9b59b6"}
        for k, v in zones.items():
            if not v:
                continue
            try:
                lo_z, hi_z = (min(v), max(v)) if isinstance(v, (list, tuple)) else (v * 0.99, v * 1.01)
            except Exception:
                continue
            a1.axhspan(lo_z, hi_z, color=zc.get(k, "#888"), alpha=0.22, label=f"Vùng {k}")
            if hi_z > ymin * 0.5:
                ymin = min(ymin, lo_z * 0.98)
    a1.axhline(last, color="#ffffff", lw=1.2, ls=":")
    a1.annotate(_fmt(last), (n - 1, last), xytext=(6, 0), textcoords="offset points",
                color="black", fontsize=15, fontweight="bold", va="center",
                bbox=dict(fc="#ffffff", ec="none", pad=2))
    a1.set_ylim(ymin * 0.98, ymax * 1.03)
    a1.set_xlim(lo - 1, n + 3)
    a1.yaxis.tick_right()
    a1.legend(loc="upper left", fontsize=14, facecolor=BG, edgecolor=GRID, labelcolor=FG, ncol=2)
    plt.setp(a1.get_xticklabels(), visible=False)
    # volume
    for i in idx:
        a2.bar(i, vols[i], color=UP if candles[i]["c"] >= candles[i]["o"] else DOWN, width=0.7, alpha=0.8)
    va = compute_sma(vols, 20)
    pts = [(i, va[i]) for i in idx if va[i] is not None]
    if pts:
        a2.plot(*zip(*pts), color="#f39c12", lw=2, label="Vol TB20")
        a2.legend(loc="upper left", fontsize=13, facecolor=BG, edgecolor=GRID, labelcolor=FG)
    a2.set_ylabel("Vol $", color=FG, fontsize=14)
    a2.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(
        lambda v, _: f"{v/1e9:.1f}B" if v >= 1e9 else f"{v/1e6:.0f}M" if v >= 1e6 else f"{v/1e3:.0f}K"))
    plt.setp(a2.get_xticklabels(), visible=False)
    # rsi
    r = compute_rsi(cl)
    pts = [(i, r[i]) for i in idx if r[i] is not None]
    if pts:
        a3.plot(*zip(*pts), color="#e056fd", lw=2.2)
    for y, c in ((30, UP), (70, DOWN)):
        a3.axhline(y, color=c, lw=1.2, ls="--")
    a3.set_ylim(0, 100); a3.set_yticks([30, 50, 70])
    a3.set_ylabel("RSI14", color=FG, fontsize=14)
    # x labels as dates
    import datetime as dt
    ticks = list(range(lo, n, max(1, (n - lo) // 5)))
    a3.set_xticks(ticks)
    fmt = "%d/%m" if title_tf == "1D" else "%d/%m %Hh"
    a3.set_xticklabels([dt.datetime.fromtimestamp(candles[i]["ts"] / 1000, dt.timezone.utc).strftime(fmt)
                        for i in ticks], fontsize=14, color=FG)
    e50 = compute_ema(cl, 50)[-1]
    e200 = compute_ema(cl, 200)[-1]
    if title_tf == "1D":
        ref = e200 or e50
        trend = "Xu hướng: TĂNG" if ref and last > ref else "Xu hướng: GIẢM" if ref else "Xu hướng: N/A"
    else:
        e20 = compute_ema(cl, 20)[-1]
        trend = "4H: TĂNG" if e50 and e20 and e20 > e50 else "4H: GIẢM" if e50 else "4H: N/A"
    fig.text(0.05, 0.955, f"{sym}/USDT  {_fmt(last)}", color=FG, fontsize=30, fontweight="bold")
    fig.text(0.05, 0.925, f"{title_tf} · {trend}", fontsize=21,
             color=UP if "TĂNG" in trend else DOWN if "GIẢM" in trend else FG)
    fig.savefig(out_path, facecolor=BG, format="png")
    plt.close(fig)
    return out_path


def render_coin_chart(sym, candles_1d, buy_zones, out_path):
    emas = [("EMA20", 20, "ema", "#f1c40f"), ("EMA50", 50, "ema", "#3498db"), ("EMA200", 200, "ema", "#e74c3c")]
    mas = [("MA50", 50, "sma", "#1abc9c"), ("MA200", 200, "sma", "#ff9ff3")]
    return _plot(sym, candles_1d, 120, emas, mas, buy_zones, "1D", out_path)


def render_coin_chart_4h(sym, candles_4h, out_path):
    emas = [("EMA20", 20, "ema", "#f1c40f"), ("EMA50", 50, "ema", "#3498db")]
    return _plot(sym, candles_4h, 120, emas, [], None, "4H", out_path)


def render_market_overview(per_coin_stats, out_path):
    """per_coin_stats: {sym: {dist_ema200, dist_ema50 (%), rsi, vol_ratio, light}}"""
    syms = [s for s in COINS if s in per_coin_stats] + [s for s in per_coin_stats if s not in COINS]
    n = len(syms)
    fig, axes = plt.subplots(1, 3, figsize=(W, H), dpi=DPI, facecolor=BG,
                             gridspec_kw={"width_ratios": [3, 1.2, 1.2], "wspace": 0.08,
                                          "left": 0.13, "right": 0.97, "top": 0.90, "bottom": 0.05})
    ys = list(range(n))[::-1]
    g = lambda s, k: (per_coin_stats[s].get(k) or 0)
    a = axes[0]
    for y, s in zip(ys, syms):
        for off, k, col in ((0.18, "dist_ema200", "#e74c3c"), (-0.18, "dist_ema50", "#3498db")):
            v = g(s, k)
            a.barh(y + off, v, height=0.34, color=col, alpha=0.9)
            a.text(v + (1 if v >= 0 else -1), y + off, f"{v:+.0f}%", color=FG, fontsize=13,
                   va="center", ha="left" if v >= 0 else "right")
    a.axvline(0, color=FG, lw=1)
    a.set_yticks(ys)
    a.set_yticklabels(syms, fontsize=20, fontweight="bold")
    for t, s in zip(a.get_yticklabels(), syms):
        t.set_color(LIGHT.get(per_coin_stats[s].get("light"), FG))
    for y, s in zip(ys, syms):
        a.scatter([-0.085], [y], s=700, color=LIGHT.get(per_coin_stats[s].get("light"), "#888"),
                  transform=a.get_yaxis_transform(), clip_on=False, zorder=5)
    lim = max([abs(g(s, k)) for s in syms for k in ("dist_ema200", "dist_ema50")] + [10]) * 1.35
    a.set_xlim(-lim, lim)
    a.set_title("Khoảng cách tới EMA200 (đỏ) / EMA50 (xanh)", color=FG, fontsize=14)
    b = axes[1]
    for y, s in zip(ys, syms):
        r = per_coin_stats[s].get("rsi")
        if r is None:
            continue
        b.scatter([r], [y], s=380, color=DOWN if r > 70 else UP if r < 30 else "#e0e0e0", zorder=3)
        b.text(r, y + 0.42, f"{r:.0f}", color=FG, fontsize=12, ha="center")
    b.axvline(30, color=UP, ls="--"); b.axvline(70, color=DOWN, ls="--")
    b.set_xlim(0, 100); b.set_xticks([30, 70]); b.set_title("RSI 1D", color=FG, fontsize=15)
    c = axes[2]
    for y, s in zip(ys, syms):
        v = per_coin_stats[s].get("vol_ratio") or 0
        c.barh(y, v, height=0.6, color="#f39c12" if v >= 1 else "#7f8c8d")
        c.text(v + 0.03, y, f"{v:.1f}x", color=FG, fontsize=14, va="center")
    c.axvline(1, color=FG, ls="--", lw=1)
    c.set_xlim(0, max([per_coin_stats[s].get("vol_ratio") or 0 for s in syms] + [1.5]) * 1.3)
    c.set_title("Vol / TB20", color=FG, fontsize=15)
    for i, ax in enumerate(axes):
        _style(ax)
        ax.set_ylim(-0.7, n - 0.3)
        if i:
            ax.set_yticklabels([])
    fig.text(0.05, 0.955, "Tổng quan thị trường", color=FG, fontsize=30, fontweight="bold")
    fig.text(0.05, 0.925, "Chấm: xanh=tốt · vàng=chờ · đỏ=rủi ro", color=FG, fontsize=16)
    fig.savefig(out_path, facecolor=BG, format="png")
    plt.close(fig)
    return out_path


def stats_from_candles(candles, light="yellow"):
    cl = [c["c"] for c in candles]
    e200, e50 = compute_ema(cl, 200)[-1], compute_ema(cl, 50)[-1]
    rsi = compute_rsi(cl)[-1]
    va = compute_sma([c["vol_usd"] for c in candles], 20)[-1]
    return {"dist_ema200": (cl[-1] / e200 - 1) * 100 if e200 else 0,
            "dist_ema50": (cl[-1] / e50 - 1) * 100 if e50 else 0,
            "rsi": rsi, "vol_ratio": candles[-1]["vol_usd"] / va if va else 0, "light": light}
