#!/usr/bin/env python3
"""Standalone 4-tier opaque-box Playwright E2E test suite for crypto-cycle-tracker.

Derived strictly from:
  - .agents/teamwork/ORIGINAL_REQUEST.md
  - .agents/teamwork/PROJECT.md (Features F1-F10 & Interface Contracts #1-#3)
  - .agents/teamwork/spec_miner_survey_3/handoff.md (15 Edge Cases & DOM Contract)

Kept under tests/e2e/run_e2e.py (not tests/test_*.py) so stdlib
`python3 -m unittest discover -s tests` remains zero-dependency and fast.
"""

from __future__ import annotations

import argparse
import copy
import functools
import http.server
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

# ---------------------------------------------------------------------------
# Constants & Authoritative Contracts (PROJECT.md)
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parents[2]
CHROME_EXECUTABLE = "/usr/bin/google-chrome"
STORAGE_KEY = "crypto_cycle_tracker_v2"
ALL_11_SYMBOLS = ["BTC", "ETH", "SOL", "LINK", "HYPE", "XRP", "SUI", "NEAR", "HBAR", "RAY", "ZEC"]
CORE_SYMBOLS = ["BTC", "ETH"]
ALT_9_SYMBOLS = ["SOL", "LINK", "HYPE", "XRP", "SUI", "NEAR", "HBAR", "RAY", "ZEC"]
REQUIRED_TIER_IDS = ["core", "large", "beta", "watch"]
REQUIRED_FILTER_KEYS = ["all", "core", "large", "beta", "watch", "alts", "green"]
EXISTING_TAB_IDS = ["tab-tech", "tab-portfolio", "tab-va", "tab-ledger", "tab-sim", "tab-telegram"]
SCRATCH_PARENT = Path.home() / ".gemini" / "jetski" / "scratch" / "teamwork_tmp" / "crypto_cycle_e2e"

BAD_TOKEN_RE = re.compile(r"\b(?:NaN|Infinity|undefined)\b")


# ---------------------------------------------------------------------------
# Ephemeral Local HTTP Server (Port 0 — Collision-Free)
# ---------------------------------------------------------------------------

class _QuietHTTPRequestHandler(http.server.SimpleHTTPRequestHandler):
    verbose_http = False

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        if self.verbose_http:
            super().log_message(format, *args)


class EphemeralStaticServer:
    """Context-managed local HTTP server bound to 127.0.0.1:0."""

    def __init__(self, root_dir: Path, verbose: bool = False) -> None:
        self.root_dir = root_dir
        self.verbose = verbose
        self._server: http.server.ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port: int = 0
        self.base_url: str = ""

    def __enter__(self) -> "EphemeralStaticServer":
        handler_cls = type(
            "_BoundQuietHandler",
            (_QuietHTTPRequestHandler,),
            {"verbose_http": self.verbose},
        )
        handler = functools.partial(handler_cls, directory=str(self.root_dir))
        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.port = self._server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None


# ---------------------------------------------------------------------------
# Authoritative Contract Loaders & Math Helpers (PROJECT.md Contract #1 & #3)
# ---------------------------------------------------------------------------

def load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def load_repo_configs() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    portfolio = load_json(REPO_ROOT / "config" / "portfolio.json")
    cycle_research = load_json(REPO_ROOT / "config" / "cycle_research.json")
    snapshot_path = REPO_ROOT / "data" / "market_snapshot.json"
    snapshot = load_json(snapshot_path) if snapshot_path.exists() else {"macro": {}, "assets": {}}
    return portfolio, cycle_research, snapshot


def calc_live_price(asset: dict[str, Any], snapshot: dict[str, Any] | None) -> float | None:
    sym = asset["symbol"]
    snap_price = None
    if snapshot and isinstance(snapshot.get("assets"), dict):
        snap_asset = snapshot["assets"].get(sym)
        if isinstance(snap_asset, dict):
            snap_price = snap_asset.get("price")
    if isinstance(snap_price, (int, float)) and math.isfinite(snap_price) and snap_price > 0:
        return float(snap_price)
    ref = asset.get("refPriceUsd")
    if isinstance(ref, (int, float)) and math.isfinite(ref) and ref > 0:
        return float(ref)
    return None


def calc_blended_entry(asset: dict[str, Any], cycle_research: dict[str, Any]) -> float | None:
    weights = (cycle_research.get("meta") or {}).get("blendedTrancheWeights") or {
        "probe": 0.2,
        "main": 0.4,
        "deep": 0.4,
    }
    bz = asset.get("buyZones") or {}
    probe = bz.get("probe")
    main = bz.get("main")
    deep = bz.get("deep")
    if not all(isinstance(v, (int, float)) and math.isfinite(v) and v > 0 for v in (probe, main, deep)):
        return None
    denom = (weights["probe"] / probe) + (weights["main"] / main) + (weights["deep"] / deep)
    return (1.0 / denom) if denom > 0 else None


def calc_expected_portfolio_metrics(
    portfolio: dict[str, Any],
    cycle_research: dict[str, Any],
    snapshot: dict[str, Any] | None,
    *,
    mode: str = "4060",
    scenario: str = "base",
    entry_basis: str = "spot",
    capital_vnd: float = 500_000_000.0,
    custom_weights: dict[str, float] | None = None,
) -> dict[str, float]:
    """Compute authoritative peak & realized TP multiples per PROJECT.md Contract #3."""
    weight_key = "weight9Alt" if mode == "9alt" else "weight4060"
    weights_map: dict[str, float] = {}
    for asset in portfolio["assets"]:
        sym = asset["symbol"]
        if custom_weights is not None:
            weights_map[sym] = float(custom_weights.get(sym, 0.0))
        else:
            weights_map[sym] = float(asset.get(weight_key, 0.0))

    total_w = sum(w for w in weights_map.values() if w > 0)
    if total_w <= 0:
        return {
            "peak_mult": 0.0,
            "realized_mult": 0.0,
            "projected_vnd": 0.0,
        }

    peak_mult = 0.0
    realized_mult = 0.0
    coins_cfg = cycle_research["coins"]
    for asset in portfolio["assets"]:
        sym = asset["symbol"]
        w = weights_map[sym]
        if w <= 0:
            continue
        entry = (
            calc_blended_entry(asset, cycle_research)
            if entry_basis == "blended"
            else calc_live_price(asset, snapshot)
        )
        target = coins_cfg[sym]["scenarios"][scenario]["targetUsd"]
        coin_mult = (target / entry) if (entry and entry > 0 and target > 0) else 0.0
        share = w / total_w
        peak_mult += share * coin_mult

        # Realized TP ladder multiple (PROJECT.md Contract #3)
        sold_frac = 0.0
        coin_realized = 0.0
        for m_k, p_k in zip(asset.get("tpMultiples", []), asset.get("tpSellPcts", [])):
            frac = float(p_k) / 100.0
            if float(m_k) <= coin_mult:
                coin_realized += frac * float(m_k)
                sold_frac += frac
        rem_frac = max(0.0, 1.0 - sold_frac)
        coin_realized += rem_frac * (0.70 * coin_mult)
        realized_mult += share * coin_realized

    return {
        "peak_mult": peak_mult,
        "realized_mult": realized_mult,
        "projected_vnd": capital_vnd * peak_mult,
    }


# ---------------------------------------------------------------------------
# Text Parsing, Color Contrast & Assertion Helpers
# ---------------------------------------------------------------------------

def _parse_locale_number(raw: str, *, allow_thousands_dot: bool = False) -> float:
    s = raw.strip().replace("\u00a0", "").replace(" ", "")
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        parts = s.split(",")
        if len(parts) > 2 or (len(parts) == 2 and len(parts[1]) == 3 and parts[0] != "0"):
            s = s.replace(",", "")
        else:
            s = s.replace(",", ".")
    elif "." in s:
        parts = s.split(".")
        if len(parts) > 2 or (allow_thousands_dot and len(parts) == 2 and len(parts[1]) == 3 and len(parts[0]) >= 1 and parts[0] != "0"):
            s = s.replace(".", "")
    return float(s)


def parse_multiple(text: str) -> float:
    """Extract numeric multiple from formats like '5.42x', 'x5.42', '5,42×', '0.00x'."""
    m = re.search(r"(\d[\d.,]*)\s*[x×]", text, flags=re.IGNORECASE)
    if m:
        return _parse_locale_number(m.group(1))
    m = re.search(r"[x×]\s*(\d[\d.,]*)", text, flags=re.IGNORECASE)
    if m:
        return _parse_locale_number(m.group(1))
    raise AssertionError(f"Could not parse multiple from text: {text!r}")


def parse_vnd_millions(text: str) -> float:
    """Extract VND value normalized to millions (tr) from strings like '2.71 tỷ VND', '500 tr VND', '0 tr'."""
    lower = text.lower()
    m_ty = re.search(r"(-?\d[\d.,]*)\s*(?:tỷ|ty)\b", lower)
    if m_ty:
        return _parse_locale_number(m_ty.group(1)) * 1000.0
    m_tr = re.search(r"(-?\d[\d.,]*)\s*(?:tr|triệu|trieu)\b", lower)
    if m_tr:
        return _parse_locale_number(m_tr.group(1))
    m_vnd = re.search(r"(-?\d[\d.,]*)\s*(?:vnd|đ)\b", lower)
    if m_vnd:
        return _parse_locale_number(m_vnd.group(1), allow_thousands_dot=True) / 1_000_000.0
    m_any = re.search(r"(-?\d[\d.,]*)", lower)
    if m_any:
        val = _parse_locale_number(m_any.group(1))
        return 0.0 if val == 0 else val
    raise AssertionError(f"Could not parse VND amount from text: {text!r}")


def assert_no_bad_tokens(text: str, label: str = "DOM") -> None:
    match = BAD_TOKEN_RE.search(text or "")
    assert match is None, f"{label} contains forbidden JS leak token {match.group(0)!r}: {text[:240]!r}"


def _parse_rgb_string(css_color: str) -> tuple[int, int, int, float]:
    m = re.match(r"rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)(?:[,/\s]+([\d.]+))?\s*\)", css_color.strip())
    if not m:
        return (0, 0, 0, 0.0)
    r, g, b = int(round(float(m.group(1)))), int(round(float(m.group(2)))), int(round(float(m.group(3))))
    a = float(m.group(4)) if m.group(4) is not None else 1.0
    return (r, g, b, a)


def _rel_luminance(rgb: tuple[int, int, int]) -> float:
    def _chan(c: int) -> float:
        s = c / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4
    r, g, b = rgb
    return 0.2126 * _chan(r) + 0.7152 * _chan(g) + 0.0722 * _chan(b)


def wcag_contrast_ratio(fg_css: str, bg_css: str) -> float:
    fg = _parse_rgb_string(fg_css)[:3]
    bg = _parse_rgb_string(bg_css)[:3]
    l1 = _rel_luminance(fg)
    l2 = _rel_luminance(bg)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


# ---------------------------------------------------------------------------
# Page Session & Network Interception Harness
# ---------------------------------------------------------------------------

@dataclass
class RunEnv:
    browser: Any
    base_url: str
    timeout_ms: int
    verbose: bool


class ErrorCollector:
    """Tracks pageerror and unexpected console.error events."""

    def __init__(self, *, allow_mocked_404_patterns: list[str] | None = None) -> None:
        self.page_errors: list[str] = []
        self.console_errors: list[str] = []
        self.http_404_urls: list[str] = []
        self._allow_404 = allow_mocked_404_patterns or []

    def attach(self, page: Any, local_origin: str) -> None:
        def _on_pageerror(err: Any) -> None:
            self.page_errors.append(str(err))

        def _on_console(msg: Any) -> None:
            if msg.type != "error":
                return
            txt = msg.text or ""
            loc_url = ""
            try:
                loc_url = (msg.location or {}).get("url", "") or ""
            except Exception:
                loc_url = ""
            # Ignore expected browser logs from intentionally blocked external APIs or mocked 404 routes
            is_network_noise = any(
                k in txt for k in ("Failed to load resource", "ERR_FAILED", "ERR_BLOCKED_BY_CLIENT", "status of 404")
            )
            if is_network_noise:
                if loc_url and not loc_url.startswith(local_origin):
                    return
                if any(pat in loc_url or pat in txt for pat in self._allow_404):
                    return
                if "ERR_BLOCKED_BY_CLIENT" in txt or "ERR_FAILED" in txt:
                    return
            self.console_errors.append(f"{txt} ({loc_url})" if loc_url else txt)

        def _on_response(resp: Any) -> None:
            try:
                if resp.url.startswith(local_origin) and resp.status >= 400:
                    if not any(pat in resp.url for pat in self._allow_404):
                        self.http_404_urls.append(f"{resp.status} {resp.url}")
            except Exception:
                pass

        page.on("pageerror", _on_pageerror)
        page.on("console", _on_console)
        page.on("response", _on_response)

    def assert_clean(self, *, check_console: bool = True, check_http: bool = True) -> None:
        assert not self.page_errors, f"Uncaught pageerror(s): {self.page_errors}"
        if check_console:
            assert not self.console_errors, f"Unexpected console.error(s): {self.console_errors}"
        if check_http:
            assert not self.http_404_urls, f"Unexpected local HTTP >=400 response(s): {self.http_404_urls}"


def create_isolated_page(
    env: RunEnv,
    *,
    base_url: str | None = None,
    query: str = "",
    viewport: dict[str, int] | None = None,
    route_overrides: dict[str, Callable[[Any], None]] | None = None,
    allow_mocked_404_patterns: list[str] | None = None,
    init_local_storage: dict[str, Any] | None = None,
    open_cycle_tab: bool = True,
    wait_cycle_ready: bool = True,
) -> tuple[Any, Any, ErrorCollector]:
    """Create a fresh BrowserContext + Page with deterministic external API blocking."""
    origin = base_url or env.base_url
    vp = viewport or {"width": 1440, "height": 900}
    context = env.browser.new_context(viewport=vp)
    if init_local_storage is not None:
        payload = json.dumps(init_local_storage)
        context.add_init_script(f"window.localStorage.setItem({json.dumps(STORAGE_KEY)}, {json.dumps(payload)});")
    page = context.new_page()
    page.set_default_timeout(env.timeout_ms)

    errors = ErrorCollector(allow_mocked_404_patterns=allow_mocked_404_patterns)
    errors.attach(page, origin)

    # 1. Block all non-local external network requests (Hyperliquid, CoinGecko, Alternative.me, OKX, etc.)
    def _intercept_all(route: Any) -> None:
        url = route.request.url
        if not url.startswith(origin):
            route.abort("blockedbyclient")
            return
        route.continue_()

    page.route("**/*", _intercept_all)

    # 2. Apply test-specific route overrides (registered AFTER catch-all so Playwright checks them FIRST)
    if route_overrides:
        for pattern, handler in route_overrides.items():
            page.route(pattern, handler)

    target_url = f"{origin}/{query}" if query else f"{origin}/"
    page.goto(target_url, wait_until="domcontentloaded")
    page.wait_for_selector("#tech-tbody tr", state="attached", timeout=env.timeout_ms)

    if open_cycle_tab:
        tab = page.locator("#tab-cycle")
        tab.wait_for(state="visible", timeout=env.timeout_ms)
        if tab.get_attribute("aria-selected") != "true":
            tab.click()
        page.wait_for_selector("#panel-cycle:not([hidden])", state="visible", timeout=env.timeout_ms)
        if wait_cycle_ready:
            page.wait_for_selector("#cycle-rebound-tbody tr", state="attached", timeout=env.timeout_ms)

    return context, page, errors


def route_json(payload: dict[str, Any], status: int = 200) -> Callable[[Any], None]:
    body = json.dumps(payload)

    def _handler(route: Any) -> None:
        route.fulfill(status=status, content_type="application/json; charset=utf-8", body=body)

    return _handler


def route_404() -> Callable[[Any], None]:
    def _handler(route: Any) -> None:
        route.fulfill(status=404, content_type="text/plain", body="Not Found")

    return _handler


def get_effective_contrast(page: Any, selector: str) -> tuple[float, str, str]:
    """Compute WCAG contrast ratio for the first matched element via canvas sRGB color resolution."""
    data = page.evaluate(
        """(sel) => {
            const el = document.querySelector(sel);
            if (!el) return null;
            const canvas = document.createElement('canvas');
            canvas.width = 1;
            canvas.height = 1;
            const ctx = canvas.getContext('2d');

            const cs = getComputedStyle(el);
            const isSvg = el instanceof SVGElement;
            const rawFg = isSvg ? (cs.fill && cs.fill !== 'none' ? cs.fill : cs.color) : cs.color;

            // Collect ancestor background colors from root down to element and alpha-composite them
            const layers = [];
            let cur = el;
            while (cur && cur.nodeType === 1) {
                const bgc = getComputedStyle(cur).backgroundColor;
                if (bgc && bgc !== 'transparent') {
                    layers.push(bgc);
                }
                cur = cur.parentElement;
            }
            layers.reverse();

            // Paint opaque white/dark base fallback then composite each ancestor background in order
            ctx.clearRect(0, 0, 1, 1);
            ctx.fillStyle = 'rgb(255, 255, 255)';
            ctx.fillRect(0, 0, 1, 1);
            for (const layer of layers) {
                ctx.fillStyle = layer;
                ctx.fillRect(0, 0, 1, 1);
            }
            const bgData = ctx.getImageData(0, 0, 1, 1).data;
            const bgRgb = `rgb(${bgData[0]}, ${bgData[1]}, ${bgData[2]})`;

            // Composite foreground on top of effective background to handle translucent fg
            ctx.fillStyle = rawFg;
            ctx.fillRect(0, 0, 1, 1);
            const fgData = ctx.getImageData(0, 0, 1, 1).data;
            const fgRgb = `rgb(${fgData[0]}, ${fgData[1]}, ${fgData[2]})`;

            return { fg: fgRgb, bg: bgRgb, rawFg, layers };
        }""",
        selector,
    )
    assert data is not None, f"Element not found for contrast check: {selector}"
    ratio = wcag_contrast_ratio(data["fg"], data["bg"])
    return ratio, data["fg"], data["bg"]


def assert_zero_horizontal_overflow(page: Any, label: str = "") -> None:
    metrics = page.evaluate(
        "() => ({ scrollWidth: document.documentElement.scrollWidth, innerWidth: window.innerWidth })"
    )
    assert metrics["scrollWidth"] <= metrics["innerWidth"], (
        f"Horizontal overflow detected {label}: scrollWidth={metrics['scrollWidth']} > innerWidth={metrics['innerWidth']}"
    )


# ===========================================================================
# TIER 1 — FEATURE COVERAGE (Happy Paths across F1–F9, 22 Tests)
# ===========================================================================

def t1_01_cycle_research_json_loads_and_schema(env: RunEnv) -> None:
    """F1: config/cycle_research.json serves HTTP 200 and conforms to PROJECT.md Contract #1."""
    ctx, page, errors = create_isolated_page(env, open_cycle_tab=False)
    try:
        resp = page.request.get(f"{env.base_url}/config/cycle_research.json")
        assert resp.status == 200, f"Expected HTTP 200 for config/cycle_research.json, got {resp.status}"
        data = resp.json()
        assert data.get("version") == "1.0", f"Unexpected version: {data.get('version')}"
        meta = data.get("meta", {})
        for key in ("asOfDate", "cycleHorizon", "nextHalvingEstimate", "timeFallbackDate", "currentPhaseId", "disclaimerVi", "blendedTrancheWeights"):
            assert key in meta and meta[key], f"Missing meta.{key}"
        btw = meta["blendedTrancheWeights"]
        assert abs(btw["probe"] + btw["main"] + btw["deep"] - 1.0) < 1e-6, f"blendedTrancheWeights must sum to 1: {btw}"

        tier_ids = [t["id"] for t in data.get("strategicTiers", [])]
        assert tier_ids == REQUIRED_TIER_IDS, f"Expected strategicTiers {REQUIRED_TIER_IDS}, got {tier_ids}"
        for t in data["strategicTiers"]:
            assert t.get("shape") in {"circle", "square", "diamond", "triangle"}, f"Invalid shape on tier {t}"

        cycles = data.get("historicalBtcCycles", [])
        assert len(cycles) == 4, f"Expected 4 historicalBtcCycles, got {len(cycles)}"
        assert cycles[-1].get("isProjected") is True, "4th cycle must have isProjected=true"

        phases = data.get("rotationPhases", [])
        assert [p["id"] for p in phases] == ["phase1", "phase2", "phase3", "phase4"], f"Unexpected rotationPhases IDs: {[p.get('id') for p in phases]}"

        coins = data.get("coins", {})
        assert set(coins.keys()) == set(ALL_11_SYMBOLS), f"Coins keys mismatch: {sorted(coins.keys())}"
        for sym in ALL_11_SYMBOLS:
            c = coins[sym]
            assert c["strategicTier"] in REQUIRED_TIER_IDS, f"{sym} invalid strategicTier: {c.get('strategicTier')}"
            assert 1 <= c["riskScore"] <= 10, f"{sym} riskScore out of [1,10]: {c['riskScore']}"
            assert 0 <= c["reboundScore"] <= 10, f"{sym} reboundScore out of [0,10]: {c['reboundScore']}"
            sc = c["scenarios"]
            assert 0 < sc["conservative"]["targetUsd"] < sc["base"]["targetUsd"] < sc["bull"]["targetUsd"], (
                f"{sym} scenario targetUsd not strictly monotonic: {sc}"
            )
            for sname in ("conservative", "base", "bull"):
                assert sc[sname]["estMcapB"] > 0, f"{sym}.{sname}.estMcapB must be > 0"
        errors.assert_clean()
    finally:
        ctx.close()


def t1_02_deploy_pages_whitelist_includes_cycle_research(env: RunEnv) -> None:
    """F1/F10: .github/workflows/deploy-pages.yml copies config/cycle_research.json into _site/config/."""
    wf_path = REPO_ROOT / ".github" / "workflows" / "deploy-pages.yml"
    text = wf_path.read_text(encoding="utf-8")
    assert "index.html" in text and "styles.css" in text and "app.js" in text, "deploy-pages.yml missing core web files"
    assert "config/portfolio.json" in text or "config/*.json" in text, "deploy-pages.yml missing config/portfolio.json"
    assert "config/cycle_research.json" in text or "config/*.json" in text, (
        "deploy-pages.yml MUST copy config/cycle_research.json (or config/*.json) into _site/config/"
    )


def t1_03_existing_tabs_preserved_and_cycle_tab_activation(env: RunEnv) -> None:
    """F2: All 6 existing tabs preserved + #tab-cycle activates #panel-cycle with valid ARIA attributes."""
    ctx, page, errors = create_isolated_page(env, open_cycle_tab=False)
    try:
        for tid in EXISTING_TAB_IDS + ["tab-cycle"]:
            el = page.locator(f"#{tid}")
            assert el.count() == 1, f"Missing tab #{tid}"
            assert el.get_attribute("role") == "tab", f"#{tid} missing role='tab'"

        assert page.locator("#tab-tech").get_attribute("aria-selected") == "true"
        assert page.locator("#tab-cycle").get_attribute("aria-selected") == "false"

        page.locator("#tab-cycle").click()
        assert page.locator("#tab-cycle").get_attribute("aria-selected") == "true"
        assert page.locator("#tab-tech").get_attribute("aria-selected") == "false"

        panel = page.locator("#panel-cycle")
        assert panel.get_attribute("role") == "tabpanel"
        assert panel.get_attribute("aria-labelledby") == "tab-cycle"
        assert panel.is_visible(), "#panel-cycle must be visible after clicking #tab-cycle"
        assert page.locator("#panel-tech").is_hidden(), "#panel-tech must be hidden when #tab-cycle is active"
        errors.assert_clean()
    finally:
        ctx.close()


def t1_04_disclaimer_banner_and_live_macro_badges(env: RunEnv) -> None:
    """F2: #cycle-disclaimer[role='note'] displays Vietnamese non-advice copy & live macro context."""
    _, _, snapshot = load_repo_configs()
    ctx, page, errors = create_isolated_page(env)
    try:
        banner = page.locator("#cycle-disclaimer")
        assert banner.is_visible(), "#cycle-disclaimer must be visible"
        assert banner.get_attribute("role") == "note", "#cycle-disclaimer must have role='note'"
        text = banner.inner_text()
        lower = text.lower()
        assert any(p in lower for p in ("không phải lời khuyên", "không cam kết", "tham khảo")), (
            f"Disclaimer lacks non-advice Vietnamese phrasing: {text!r}"
        )
        # Live macro context in disclaimer or header badges inside panel-cycle
        panel_text = page.locator("#panel-cycle").inner_text()
        fng_val = str(snapshot.get("macro", {}).get("fngValue", 15))
        assert fng_val in panel_text or fng_val in page.locator("#fng-badge").inner_text(), (
            f"Expected Fear & Greed value {fng_val} to appear in live macro context"
        )
        assert "%" in text or "%" in panel_text, "Expected BTC drawdown % in live macro context"
        assert_no_bad_tokens(text, "#cycle-disclaimer")
        errors.assert_clean()
    finally:
        ctx.close()


def t1_05_simulator_kpis_present_and_match_contract(env: RunEnv) -> None:
    """F3: Strategy Simulator KPIs render and match PROJECT.md Contract #3 formulas (40/60, Base, Spot)."""
    portfolio, cycle_research, snapshot = load_repo_configs()
    expected = calc_expected_portfolio_metrics(
        portfolio, cycle_research, snapshot, mode="4060", scenario="base", entry_basis="spot", capital_vnd=500_000_000.0
    )
    ctx, page, errors = create_isolated_page(env)
    try:
        for sel in (
            "#cycle-strategy-sim",
            "#cycle-sim-mult",
            "#cycle-sim-val-vnd",
            "#cycle-sim-realized-mult",
            "#cycle-sim-reality",
            "#cycle-sim-signals",
            "#cycle-tier-bar",
        ):
            loc = page.locator(sel)
            assert loc.count() == 1 and loc.is_visible(), f"Simulator element {sel} must be visible"

        sim_text = page.locator("#cycle-strategy-sim").inner_text()
        assert_no_bad_tokens(sim_text, "#cycle-strategy-sim")

        actual_peak = parse_multiple(page.locator("#cycle-sim-mult").inner_text())
        actual_realized = parse_multiple(page.locator("#cycle-sim-realized-mult").inner_text())
        actual_vnd_m = parse_vnd_millions(page.locator("#cycle-sim-val-vnd").inner_text())
        expected_vnd_m = expected["projected_vnd"] / 1_000_000.0

        assert abs(actual_peak - expected["peak_mult"]) <= max(0.08, expected["peak_mult"] * 0.03), (
            f"Peak multiple mismatch: actual={actual_peak:.3f}x vs expected={expected['peak_mult']:.3f}x"
        )
        assert abs(actual_realized - expected["realized_mult"]) <= max(0.12, expected["realized_mult"] * 0.05), (
            f"Realized TP multiple mismatch: actual={actual_realized:.3f}x vs expected={expected['realized_mult']:.3f}x"
        )
        assert actual_realized <= actual_peak + 0.02, (
            f"Realized TP multiple ({actual_realized}x) cannot exceed Peak multiple ({actual_peak}x)"
        )
        assert abs(actual_vnd_m - expected_vnd_m) <= max(15.0, expected_vnd_m * 0.04), (
            f"Projected VND mismatch: actual={actual_vnd_m:.1f}tr vs expected={expected_vnd_m:.1f}tr"
        )
        assert len(page.locator("#cycle-sim-reality").inner_text().strip()) >= 10, "#cycle-sim-reality must explain 10x-20x realism"
        errors.assert_clean()
    finally:
        ctx.close()


def t1_06_simulator_tier_bar_shows_four_tiers(env: RunEnv) -> None:
    """F3: #cycle-tier-bar displays 4-tier strategic allocation & value contribution."""
    ctx, page, errors = create_isolated_page(env)
    try:
        bar = page.locator("#cycle-tier-bar")
        assert bar.is_visible()
        bar_text = bar.inner_text()
        assert_no_bad_tokens(bar_text, "#cycle-tier-bar")
        # Must show percentages and multiple segments/items for tiers
        pcts = re.findall(r"\d+(?:\.\d+)?%", bar_text)
        assert len(pcts) >= 4, f"Expected >= 4 percentage readouts in #cycle-tier-bar, got {pcts!r} in {bar_text!r}"
        # Check rendered visual children have non-zero width
        box = bar.bounding_box()
        assert box is not None and box["width"] > 100 and box["height"] > 10, f"Invalid #cycle-tier-bar box: {box}"
        errors.assert_clean()
    finally:
        ctx.close()


def t1_07_simulator_signal_counts_match_snapshot(env: RunEnv) -> None:
    """F3: #cycle-sim-signals reflects green/yellow/red traffic-light counts summing to 11."""
    ctx, page, errors = create_isolated_page(env)
    try:
        sig_text = page.locator("#cycle-sim-signals").inner_text()
        assert "🟢" in sig_text and "🟡" in sig_text and "🔴" in sig_text, (
            f"Expected all 3 traffic-light icons in #cycle-sim-signals: {sig_text!r}"
        )
        nums = [int(n) for n in re.findall(r"\d+", sig_text)]
        assert len(nums) >= 3, f"Expected 3 signal counts in #cycle-sim-signals: {sig_text!r}"
        assert sum(nums[:3]) == 11, f"Green+Yellow+Red signal counts should sum to 11, got {nums[:3]} from {sig_text!r}"
        errors.assert_clean()
    finally:
        ctx.close()


def t1_08_historical_timeline_svg_and_table_fallback(env: RunEnv) -> None:
    """F4: #cycle-timeline-svg has role='img', <title>, 4 cycles, live marker, 30/09/2027, 04/2028, & table fallback."""
    ctx, page, errors = create_isolated_page(env)
    try:
        svg = page.locator("#cycle-timeline-svg")
        assert svg.is_visible(), "#cycle-timeline-svg must be visible"
        assert svg.get_attribute("role") == "img", "#cycle-timeline-svg must have role='img'"
        title_el = svg.locator("title")
        assert title_el.count() >= 1 and len(title_el.first.text_content().strip()) > 5, (
            "#cycle-timeline-svg must contain a descriptive <title>"
        )
        svg_text = svg.text_content() or ""
        for marker in ("2015", "2018", "2022", "2026"):
            assert marker in svg_text, f"Historical timeline SVG missing cycle year {marker!r}"
        upper_svg = svg_text.upper()
        assert any(k in upper_svg for k in ("ĐANG Ở ĐÂY", "HIỆN TẠI", "12/2026")), (
            f"Timeline SVG missing live current-position marker: {svg_text[:300]!r}"
        )
        # Check milestones either inside SVG or enclosing card
        card_text = svg.locator("xpath=ancestor::*[contains(@class,'card')][1]").inner_text()
        combined = svg_text + "\n" + card_text
        assert "30/09/2027" in combined or "2027-09-30" in combined, "Timeline section missing 30/09/2027 Fallback milestone"
        assert "04/2028" in combined or "2028-04" in combined, "Timeline section missing 04/2028 Halving milestone"

        # Collapsible semantic table fallback
        fallback_details = svg.locator("xpath=ancestor::*[contains(@class,'card')][1]//details")
        assert fallback_details.count() >= 1, "Timeline card must provide collapsible <details> table fallback"
        fallback_details.first.locator("summary").click()
        fb_rows = fallback_details.first.locator("table tbody tr")
        assert fb_rows.count() == 4, f"Timeline semantic fallback table must have 4 rows, got {fb_rows.count()}"
        errors.assert_clean()
    finally:
        ctx.close()


def t1_09_scatter_svg_renders_11_interactive_nodes(env: RunEnv) -> None:
    """F5: #cycle-scatter-svg renders all 11 focusable coin nodes with role='button', tabindex='0', & hit targets."""
    ctx, page, errors = create_isolated_page(env)
    try:
        svg = page.locator("#cycle-scatter-svg")
        assert svg.is_visible()
        assert svg.get_attribute("role") == "img"
        nodes = svg.locator("[data-scatter-coin]")
        assert nodes.count() == 11, f"Expected 11 scatter coin nodes, got {nodes.count()}"
        for sym in ALL_11_SYMBOLS:
            node = svg.locator(f'[data-scatter-coin="{sym}"]')
            assert node.count() == 1, f"Missing scatter node for {sym}"
            assert node.get_attribute("role") == "button", f"{sym} scatter node missing role='button'"
            assert node.get_attribute("tabindex") == "0", f"{sym} scatter node missing tabindex='0'"
            aria_label = node.get_attribute("aria-label") or ""
            assert sym in aria_label and len(aria_label) >= 8, f"{sym} scatter node missing descriptive aria-label: {aria_label!r}"
            box = node.bounding_box()
            assert box is not None and box["width"] >= 20 and box["height"] >= 20, (
                f"{sym} scatter hit target too small: {box}"
            )
        errors.assert_clean()
    finally:
        ctx.close()


def t1_10_scatter_click_updates_spotlight_and_syncs(env: RunEnv) -> None:
    """F5: Clicking scatter coin nodes updates aria-pressed & #cycle-coin-spotlight with CTAs."""
    ctx, page, errors = create_isolated_page(env)
    try:
        for sym in ("LINK", "BTC", "SUI"):
            node = page.locator(f'#cycle-scatter-svg [data-scatter-coin="{sym}"]')
            node.click()
            assert node.get_attribute("aria-pressed") == "true", f"Clicked scatter node {sym} should set aria-pressed='true'"
            spotlight = page.locator("#cycle-coin-spotlight")
            assert spotlight.is_visible()
            sp_text = spotlight.inner_text()
            assert sym in sp_text, f"#cycle-coin-spotlight did not update to {sym}: {sp_text[:200]!r}"
            assert_no_bad_tokens(sp_text, "#cycle-coin-spotlight")
            assert spotlight.locator("[data-qb-open]").count() >= 1, "Spotlight missing [data-qb-open] CTA"
            assert spotlight.locator('a[href*="binance.com"]').count() >= 1, "Spotlight missing Binance Spot link"
            assert spotlight.locator("[data-jump-tech]").count() >= 1, "Spotlight missing [data-jump-tech] CTA"
            assert spotlight.locator("[data-jump-tp]").count() >= 1, "Spotlight missing [data-jump-tp] CTA"
        errors.assert_clean()
    finally:
        ctx.close()


def t1_11_rebound_table_renders_11_rows_and_svg_bars(env: RunEnv) -> None:
    """F6: #cycle-rebound-table renders 11 rows with inline SVG range bars & Traffic-Light pills."""
    ctx, page, errors = create_isolated_page(env)
    try:
        table = page.locator("#cycle-rebound-table")
        assert table.is_visible()
        rows = page.locator("#cycle-rebound-tbody tr")
        assert rows.count() == 11, f"Expected 11 rebound table rows, got {rows.count()}"
        tbody_text = page.locator("#cycle-rebound-tbody").inner_text()
        assert_no_bad_tokens(tbody_text, "#cycle-rebound-tbody")
        for sym in ALL_11_SYMBOLS:
            assert sym in tbody_text, f"Coin {sym} missing from #cycle-rebound-tbody"
        for i in range(11):
            row = rows.nth(i)
            assert row.locator("svg").count() >= 1, f"Row {i} missing inline SVG range bar"
            row_txt = row.inner_text()
            assert any(em in row_txt for em in ("🟢", "🟡", "🔴")), f"Row {i} missing Traffic-Light pill: {row_txt!r}"
        errors.assert_clean()
    finally:
        ctx.close()


def t1_12_rebound_table_sorting_and_aria_sort(env: RunEnv) -> None:
    """F6: Sortable headers place aria-sort ONLY on active <th>, toggle order, and announce via #cycle-status-live."""
    ctx, page, errors = create_isolated_page(env)
    try:
        sort_buttons = page.locator("#cycle-rebound-table th > button[data-cycle-sort]")
        btn_count = sort_buttons.count()
        assert btn_count >= 3, f"Expected >= 3 sortable column buttons, got {btn_count}"

        # Assert no button carries aria-sort and no th carries aria-sort="none"
        assert page.locator("#cycle-rebound-table button[aria-sort]").count() == 0, "aria-sort must be on <th>, never <button>"
        assert page.locator('#cycle-rebound-table th[aria-sort="none"]').count() == 0, "Never set aria-sort='none'"

        # Click two different sortable headers and verify aria-sort exclusivity + direction toggle + live status
        for idx in (0, min(1, btn_count - 1)):
            btn = sort_buttons.nth(idx)
            parent_th = btn.locator("xpath=..")
            btn.click()
            dir1 = parent_th.get_attribute("aria-sort")
            assert dir1 in ("ascending", "descending"), f"Active <th> aria-sort invalid: {dir1!r}"
            assert page.locator("#cycle-rebound-table th[aria-sort]").count() == 1, "Only ONE <th> may have aria-sort"
            assert page.locator("#cycle-rebound-table button[aria-sort]").count() == 0
            status_1 = page.locator("#cycle-status-live").inner_text().strip()
            assert len(status_1) > 0, "#cycle-status-live must announce sort changes"

            # Verify numeric ordering if data-value attributes are present on the sorted column
            col_index = parent_th.evaluate("th => th.cellIndex")
            vals_1 = page.evaluate(
                """(ci) => Array.from(document.querySelectorAll('#cycle-rebound-tbody tr')).map(tr => {
                    const cell = tr.children[ci];
                    if (!cell) return null;
                    const v = cell.getAttribute('data-value');
                    return v !== null ? Number(v) : null;
                })""",
                col_index,
            )
            if all(isinstance(v, (int, float)) and not math.isnan(v) for v in vals_1):
                if dir1 == "ascending":
                    assert vals_1 == sorted(vals_1), f"Column {col_index} not ascending: {vals_1}"
                else:
                    assert vals_1 == sorted(vals_1, reverse=True), f"Column {col_index} not descending: {vals_1}"

            # Second click reverses direction
            btn.click()
            dir2 = parent_th.get_attribute("aria-sort")
            assert dir2 in ("ascending", "descending") and dir2 != dir1, (
                f"Second click did not toggle aria-sort: {dir1!r} -> {dir2!r}"
            )
            assert page.locator("#cycle-rebound-table th[aria-sort]").count() == 1
        errors.assert_clean()
    finally:
        ctx.close()


def t1_13_rebound_table_tier_filter_chips(env: RunEnv) -> None:
    """F6: All 7 filter chips toggle aria-pressed, filter #cycle-rebound-tbody, and update #cycle-status-live."""
    _, cycle_research, _ = load_repo_configs()
    expected_by_tier: dict[str, int] = {}
    for tid in REQUIRED_TIER_IDS:
        expected_by_tier[tid] = sum(1 for c in cycle_research["coins"].values() if c["strategicTier"] == tid)

    ctx, page, errors = create_isolated_page(env)
    try:
        for fkey in REQUIRED_FILTER_KEYS:
            chip = page.locator(f'[data-cycle-tier-filter="{fkey}"]')
            assert chip.count() == 1 and chip.is_visible(), f"Missing filter chip {fkey}"

        # Filter core -> 2 rows (BTC, ETH)
        page.locator('[data-cycle-tier-filter="core"]').click()
        assert page.locator('[data-cycle-tier-filter="core"]').get_attribute("aria-pressed") == "true"
        assert page.locator('[data-cycle-tier-filter="all"]').get_attribute("aria-pressed") == "false"
        assert page.locator("#cycle-rebound-tbody tr").count() == expected_by_tier["core"]
        core_txt = page.locator("#cycle-rebound-tbody").inner_text()
        assert "BTC" in core_txt and "ETH" in core_txt and "SOL" not in core_txt
        assert len(page.locator("#cycle-status-live").inner_text().strip()) > 0

        # Filter alts -> 9 rows
        page.locator('[data-cycle-tier-filter="alts"]').click()
        assert page.locator("#cycle-rebound-tbody tr").count() == 9

        # Filter watch -> expected watch count
        page.locator('[data-cycle-tier-filter="watch"]').click()
        assert page.locator("#cycle-rebound-tbody tr").count() == expected_by_tier["watch"]

        # Filter all -> restores 11 rows
        page.locator('[data-cycle-tier-filter="all"]').click()
        assert page.locator("#cycle-rebound-tbody tr").count() == 11
        errors.assert_clean()
    finally:
        ctx.close()


def t1_14_roadmap_4_phases_and_milestones(env: RunEnv) -> None:
    """F7: #cycle-roadmap renders phase1..phase4 with phase1 data-active='true' and 30/09/2027 & 04/2028."""
    ctx, page, errors = create_isolated_page(env)
    try:
        rm = page.locator("#cycle-roadmap")
        assert rm.is_visible()
        for pid in ("phase1", "phase2", "phase3", "phase4"):
            p = rm.locator(f'[data-roadmap-phase="{pid}"]')
            assert p.count() == 1 and p.is_visible(), f"Missing roadmap phase {pid}"
        assert rm.locator('[data-roadmap-phase="phase1"]').get_attribute("data-active") == "true", (
            "phase1 must have data-active='true'"
        )
        for pid in ("phase2", "phase3", "phase4"):
            assert rm.locator(f'[data-roadmap-phase="{pid}"]').get_attribute("data-active") != "true", (
                f"{pid} should not be marked data-active='true'"
            )
        rm_text = rm.inner_text()
        assert "30/09/2027" in rm_text or "2027-09-30" in rm_text, "Roadmap missing 30/09/2027 Fallback date"
        assert "04/2028" in rm_text or "2028-04" in rm_text, "Roadmap missing 04/2028 Halving date"
        errors.assert_clean()
    finally:
        ctx.close()


def t1_15_roadmap_action_jumps_to_tabs(env: RunEnv) -> None:
    """F7: Action buttons in #cycle-roadmap navigate to their linked strategy tabs (#tab-va, #tab-portfolio, #tab-sim)."""
    ctx, page, errors = create_isolated_page(env)
    try:
        rm = page.locator("#cycle-roadmap")
        action_btns = rm.locator("button")
        assert action_btns.count() >= 2, f"Expected >= 2 quick-jump action buttons in #cycle-roadmap, got {action_btns.count()}"
        visited_tabs: set[str] = set()
        for i in range(action_btns.count()):
            page.locator("#tab-cycle").click()
            rm.locator("button").nth(i).click()
            active_id = page.locator('[role="tab"][aria-selected="true"]').get_attribute("id")
            if active_id and active_id != "tab-cycle":
                visited_tabs.add(active_id)
        assert len(visited_tabs) >= 2, f"Expected roadmap action buttons to navigate to >= 2 other tabs, visited={visited_tabs}"
        assert visited_tabs.intersection({"tab-va", "tab-portfolio", "tab-sim"}), (
            f"Roadmap actions did not jump to expected strategy tabs: {visited_tabs}"
        )
        errors.assert_clean()
    finally:
        ctx.close()


def t1_16_coin_cards_11_non_exclusive_and_valid_summary(env: RunEnv) -> None:
    """F8: #cycle-coin-cards renders 11 non-exclusive <details>, zero headings inside <summary>."""
    ctx, page, errors = create_isolated_page(env)
    try:
        cards = page.locator("#cycle-coin-cards details[data-cycle-coin-card]")
        assert cards.count() == 11, f"Expected 11 coin <details> cards, got {cards.count()}"
        for sym in ALL_11_SYMBOLS:
            card = page.locator(f'#cycle-coin-cards details[data-cycle-coin-card="{sym}"]')
            assert card.count() == 1, f"Missing coin card for {sym}"
            # Modern Web Guidance: NEVER place h1-h6 inside <summary>
            bad_headings = card.locator("summary h1, summary h2, summary h3, summary h4, summary h5, summary h6").count()
            assert bad_headings == 0, f"Card {sym} illegally places heading element inside <summary>"
            # Non-exclusive: should NOT have shared name attribute forcing exclusive accordion
            assert not card.get_attribute("name"), f"Card {sym} should be non-exclusive (no name attribute)"

        # Open two cards and verify BOTH stay open simultaneously
        c_btc = page.locator('#cycle-coin-cards details[data-cycle-coin-card="BTC"]')
        c_eth = page.locator('#cycle-coin-cards details[data-cycle-coin-card="ETH"]')
        if c_btc.get_attribute("open") is None:
            c_btc.locator("summary").click()
        if c_eth.get_attribute("open") is None:
            c_eth.locator("summary").click()
        assert c_btc.get_attribute("open") is not None and c_eth.get_attribute("open") is not None, (
            "Coin cards must be non-exclusive so users can compare BTC and ETH simultaneously"
        )
        errors.assert_clean()
    finally:
        ctx.close()


def t1_17_coin_cards_toggle_all_syncs_aria_expanded(env: RunEnv) -> None:
    """F8: #btn-cycle-toggle-all expands/collapses all 11 cards and syncs aria-expanded."""
    ctx, page, errors = create_isolated_page(env)
    try:
        btn = page.locator("#btn-cycle-toggle-all")
        assert btn.is_visible()
        # First click -> expand all (or collapse if already all open)
        btn.click()
        open_count_1 = page.locator("#cycle-coin-cards details[data-cycle-coin-card][open]").count()
        expanded_1 = btn.get_attribute("aria-expanded")
        assert open_count_1 == 11 and expanded_1 == "true", (
            f"Expected all 11 cards open with aria-expanded='true', got open={open_count_1}, aria-expanded={expanded_1!r}"
        )

        # Second click -> collapse all
        btn.click()
        open_count_2 = page.locator("#cycle-coin-cards details[data-cycle-coin-card][open]").count()
        expanded_2 = btn.get_attribute("aria-expanded")
        assert open_count_2 == 0 and expanded_2 == "false", (
            f"Expected 0 cards open with aria-expanded='false', got open={open_count_2}, aria-expanded={expanded_2!r}"
        )
        errors.assert_clean()
    finally:
        ctx.close()


def t1_18_cross_tab_jump_cycle_from_tech_tab(env: RunEnv) -> None:
    """F9: Clicking [data-jump-cycle='ETH'] on Tab 1 activates #tab-cycle and selects ETH."""
    ctx, page, errors = create_isolated_page(env, open_cycle_tab=False)
    try:
        jump = page.locator('#panel-tech [data-jump-cycle="ETH"]')
        assert jump.count() >= 1 and jump.first.is_visible(), "Tab 1 Tech missing visible [data-jump-cycle='ETH']"
        jump.first.click()
        page.wait_for_selector("#panel-cycle:not([hidden])", state="visible")
        assert page.locator("#tab-cycle").get_attribute("aria-selected") == "true"
        assert "ETH" in page.locator("#cycle-coin-spotlight").inner_text()
        errors.assert_clean()
    finally:
        ctx.close()


def t1_19_quickbuy_dialog_launch_from_cycle_tab(env: RunEnv) -> None:
    """F8/F9: Clicking [data-qb-open] in Cycle tab opens <dialog id='quick-buy-dialog'> pre-selected to coin."""
    ctx, page, errors = create_isolated_page(env)
    try:
        page.locator('#cycle-scatter-svg [data-scatter-coin="LINK"]').click()
        page.locator("#cycle-coin-spotlight [data-qb-open]").first.click()
        dlg = page.locator("#quick-buy-dialog")
        assert dlg.get_attribute("open") is not None and dlg.is_visible(), "Quick-Buy <dialog> did not open"
        assert page.locator("#qb-symbol").input_value() == "LINK", (
            f"Expected #qb-symbol='LINK', got {page.locator('#qb-symbol').input_value()!r}"
        )
        page.locator("#qb-close-btn").click()
        assert dlg.get_attribute("open") is None, "Quick-Buy <dialog> did not close"
        errors.assert_clean()
    finally:
        ctx.close()


def t1_20_binance_spot_url_format_in_cycle_tab(env: RunEnv) -> None:
    """F8/F9: Binance Spot links match https://app.binance.com/vi/trade/{SYMBOL}_USDT?type=spot with rel=noopener."""
    ctx, page, errors = create_isolated_page(env)
    try:
        page.locator('#cycle-scatter-svg [data-scatter-coin="SOL"]').click()
        link = page.locator('#cycle-coin-spotlight a[href*="binance.com"]').first
        href = link.get_attribute("href") or ""
        assert href == "https://app.binance.com/vi/trade/SOL_USDT?type=spot", f"Bad Binance URL: {href!r}"
        assert link.get_attribute("target") == "_blank"
        assert "noopener" in (link.get_attribute("rel") or "")

        # Verify inside expanded card for RAY as well
        ray_card = page.locator('#cycle-coin-cards details[data-cycle-coin-card="RAY"]')
        if ray_card.get_attribute("open") is None:
            ray_card.locator("summary").click()
        ray_href = ray_card.locator('a[href*="binance.com"]').first.get_attribute("href") or ""
        assert ray_href == "https://app.binance.com/vi/trade/RAY_USDT?type=spot", f"Bad RAY Binance URL: {ray_href!r}"
        errors.assert_clean()
    finally:
        ctx.close()


def t1_21_cross_tab_jump_tech_and_tp_from_spotlight(env: RunEnv) -> None:
    """F5/F9: Spotlight [data-jump-tech] switches to #tab-tech; [data-jump-tp] switches to #tab-sim & selects #tp-target."""
    ctx, page, errors = create_isolated_page(env)
    try:
        page.locator('#cycle-scatter-svg [data-scatter-coin="NEAR"]').click()
        page.locator("#cycle-coin-spotlight [data-jump-tech]").first.click()
        assert page.locator("#tab-tech").get_attribute("aria-selected") == "true"
        assert page.locator("#panel-tech").is_visible()

        page.locator("#tab-cycle").click()
        page.locator('#cycle-scatter-svg [data-scatter-coin="NEAR"]').click()
        page.locator("#cycle-coin-spotlight [data-jump-tp]").first.click()
        assert page.locator("#tab-sim").get_attribute("aria-selected") == "true"
        assert page.locator("#panel-sim").is_visible()
        assert page.locator("#tp-target").input_value() == "NEAR", (
            f"Expected #tp-target='NEAR', got {page.locator('#tp-target').input_value()!r}"
        )
        errors.assert_clean()
    finally:
        ctx.close()


def t1_22_scenario_and_entry_controls_defaults(env: RunEnv) -> None:
    """F3: Default scenario is 'base' and default entry basis is 'spot' with proper aria-pressed states."""
    ctx, page, errors = create_isolated_page(env)
    try:
        assert page.locator('[data-cycle-scenario="base"]').get_attribute("aria-pressed") == "true"
        assert page.locator('[data-cycle-scenario="conservative"]').get_attribute("aria-pressed") == "false"
        assert page.locator('[data-cycle-scenario="bull"]').get_attribute("aria-pressed") == "false"
        assert page.locator('[data-cycle-entry="spot"]').get_attribute("aria-pressed") == "true"
        assert page.locator('[data-cycle-entry="blended"]').get_attribute("aria-pressed") == "false"
        errors.assert_clean()
    finally:
        ctx.close()


def assert_telegram_chunk_budget(preview_text: str, label: str, max_chars: int = 3800) -> None:
    """Verify Telegram preview text is non-empty and each chunk stays within the <=3800-char Telegram safety budget."""
    stripped = (preview_text or "").strip()
    assert len(stripped) >= 80, f"Telegram preview ({label}) unexpectedly short ({len(stripped)} chars)"
    assert_no_bad_tokens(stripped, f"Telegram preview ({label})")
    # Split on explicit multi-chunk separators if preview displays multiple Telegram chunks
    chunks = re.split(
        r"\n\s*(?:={4,}|-{4,}|─{4,}|\[?\s*(?:Phần|Part|Chunk|Tin nhắn)\s+\d+[^\n]*)\s*\n",
        stripped,
        flags=re.IGNORECASE,
    )
    chunks = [c.strip() for c in chunks if c.strip()]
    assert chunks, f"Telegram preview ({label}) produced zero chunks"
    for idx, ch in enumerate(chunks, start=1):
        assert len(ch) <= max_chars, (
            f"Telegram preview ({label}) chunk #{idx} exceeded {max_chars}-char budget: {len(ch)} chars"
        )


def t1_23_telegram_preview_daily_weekly_monthly_cycle_content(env: RunEnv) -> None:
    """F0-TG5: #panel-telegram Daily/Weekly/Monthly previews show cycle upside potential, strategy priority & <=3800-char chunks."""
    ctx, page, errors = create_isolated_page(env, open_cycle_tab=False)
    try:
        page.locator("#tab-telegram").click()
        page.wait_for_selector("#panel-telegram:not([hidden])", state="visible")

        previews: dict[str, str] = {}
        for mode in ("daily", "weekly", "monthly"):
            btn = page.locator(f'#panel-telegram [data-preview="{mode}"]')
            assert btn.count() == 1 and btn.is_visible(), f"Missing Telegram preview toggle [data-preview='{mode}']"
            btn.click()
            assert btn.get_attribute("aria-pressed") == "true", f"[data-preview='{mode}'] did not set aria-pressed='true'"
            txt = page.locator("#telegram-preview").inner_text()
            assert_telegram_chunk_budget(txt, mode)
            previews[mode] = txt

        # Daily: Cycle phase / action queue + Traffic-Light + rebound multiple hints
        daily_lo = previews["daily"].lower()
        assert any(k in daily_lo for k in ("pha 1", "chu kỳ", "cycle", "đáy")), (
            f"Daily Telegram preview missing cycle phase context: {previews['daily'][:260]!r}"
        )
        assert any(em in previews["daily"] for em in ("🟢", "🟡", "🔴")), (
            "Daily Telegram preview missing Traffic-Light action indicators"
        )
        assert re.search(r"(?:\d+(?:[.,]\d+)?\s*[x×]|[x×]\s*\d+(?:[.,]\d+)?)", previews["daily"], re.IGNORECASE), (
            f"Daily Telegram preview missing per-coin upside multiples (x): {previews['daily'][:300]!r}"
        )

        # Weekly: 11-coin cycle rebound ranking + Spot vs Blended / tier summary + compact visual bars/markers
        weekly_txt = previews["weekly"]
        weekly_lo = weekly_txt.lower()
        for sym in ("BTC", "ETH", "SOL", "LINK", "SUI", "NEAR", "ZEC"):
            assert sym in weekly_txt, f"Weekly Telegram preview missing coin {sym}"
        assert any(k in weekly_lo for k in ("blended", "5 đợt", "spot", "tầng", "xếp hạng", "bật tăng")), (
            f"Weekly Telegram preview missing cycle rebound ranking / Spot vs Blended strategy summary: {weekly_txt[:300]!r}"
        )
        assert any(ch in weekly_txt for ch in ("▓", "░", "█", "▄", "▪", "▬", "●", "■", "◆", "▲")), (
            "Weekly Telegram preview missing compact Unicode visual bars/tier markers"
        )

        # Monthly: Macro cycle position / milestones + TP discipline + VN legal compliance
        monthly_lo = previews["monthly"].lower()
        assert any(k in monthly_lo for k in ("30/09/2027", "04/2028", "halving", "btc.d", "f&g", "pha ")), (
            f"Monthly Telegram preview missing macro cycle milestones: {previews['monthly'][:300]!r}"
        )
        assert any(k in monthly_lo for k in ("chốt lời", "tp", "tái cân bằng", "rebalance")), (
            "Monthly Telegram preview missing TP / rebalance strategy discipline"
        )
        assert any(k in monthly_lo for k in ("05/2025", "284/2026", "427/2026", "pháp lý")), (
            "Monthly Telegram preview missing Vietnam legal compliance reminders"
        )
        errors.assert_clean()
    finally:
        ctx.close()


def t1_24_telegram_preview_zero_overflow_mobile_and_desktop(env: RunEnv) -> None:
    """F0-TG5/F9: #panel-telegram Daily/Weekly/Monthly render with zero horizontal overflow on 375x812 & 1440x900."""
    for vp_name, vp in (("mobile 375px", {"width": 375, "height": 812}), ("desktop 1440px", {"width": 1440, "height": 900})):
        ctx, page, errors = create_isolated_page(env, viewport=vp, open_cycle_tab=False)
        try:
            page.locator("#tab-telegram").click()
            page.wait_for_selector("#panel-telegram:not([hidden])", state="visible")
            for mode in ("daily", "weekly", "monthly"):
                page.locator(f'#panel-telegram [data-preview="{mode}"]').click()
                assert_zero_horizontal_overflow(page, f"#panel-telegram {mode} {vp_name}")
            errors.assert_clean()
        finally:
            ctx.close()


# ===========================================================================
# TIER 2 — BOUNDARY, ERROR & CORNER CASES (18 Tests)
# ===========================================================================

def t2_01_scenario_switching_strictly_monotonic(env: RunEnv) -> None:
    """Edge Case 8: conservative < base < bull strictly monotonic across Simulator, Scatter & Table."""
    portfolio, cycle_research, snapshot = load_repo_configs()
    ctx, page, errors = create_isolated_page(env)
    try:
        mults: dict[str, float] = {}
        vnds: dict[str, float] = {}
        scatter_labels: dict[str, str] = {}
        for scen in ("conservative", "base", "bull"):
            btn = page.locator(f'[data-cycle-scenario="{scen}"]')
            btn.click()
            assert btn.get_attribute("aria-pressed") == "true"
            mults[scen] = parse_multiple(page.locator("#cycle-sim-mult").inner_text())
            vnds[scen] = parse_vnd_millions(page.locator("#cycle-sim-val-vnd").inner_text())
            scatter_labels[scen] = page.locator('#cycle-scatter-svg [data-scatter-coin="SOL"]').get_attribute("aria-label") or ""
            exp = calc_expected_portfolio_metrics(portfolio, cycle_research, snapshot, scenario=scen)
            assert abs(mults[scen] - exp["peak_mult"]) <= max(0.08, exp["peak_mult"] * 0.03), (
                f"Scenario {scen} mismatch: actual={mults[scen]} vs expected={exp['peak_mult']}"
            )
            assert_no_bad_tokens(page.locator("#panel-cycle").inner_text(), f"scenario={scen}")

        assert mults["conservative"] < mults["base"] < mults["bull"], f"Multiples not strictly monotonic: {mults}"
        assert vnds["conservative"] < vnds["base"] < vnds["bull"], f"VND values not strictly monotonic: {vnds}"
        assert scatter_labels["conservative"] != scatter_labels["bull"], (
            f"Scatter coin aria-label did not update across scenarios: {scatter_labels}"
        )
        errors.assert_clean()
    finally:
        ctx.close()


def t2_02_entry_basis_blended_boosts_multiple(env: RunEnv) -> None:
    """F3: Switching Spot -> 5-Tranche Blended boosts portfolio multiple significantly (+30%..+60%) & matches formula."""
    portfolio, cycle_research, snapshot = load_repo_configs()
    exp_spot = calc_expected_portfolio_metrics(portfolio, cycle_research, snapshot, entry_basis="spot")
    exp_blended = calc_expected_portfolio_metrics(portfolio, cycle_research, snapshot, entry_basis="blended")

    ctx, page, errors = create_isolated_page(env)
    try:
        spot_mult = parse_multiple(page.locator("#cycle-sim-mult").inner_text())
        page.locator('[data-cycle-entry="blended"]').click()
        assert page.locator('[data-cycle-entry="blended"]').get_attribute("aria-pressed") == "true"
        assert page.locator('[data-cycle-entry="spot"]').get_attribute("aria-pressed") == "false"

        blended_mult = parse_multiple(page.locator("#cycle-sim-mult").inner_text())
        assert abs(blended_mult - exp_blended["peak_mult"]) <= max(0.10, exp_blended["peak_mult"] * 0.04), (
            f"Blended multiple mismatch: actual={blended_mult:.3f}x vs expected={exp_blended['peak_mult']:.3f}x"
        )
        ratio = blended_mult / spot_mult
        assert 1.25 <= ratio <= 1.75, (
            f"Expected Blended multiple to boost Spot by ~30%-60%, got ratio={ratio:.3f} ({spot_mult}x -> {blended_mult}x; exp {exp_spot['peak_mult']:.2f}x -> {exp_blended['peak_mult']:.2f}x)"
        )
        errors.assert_clean()
    finally:
        ctx.close()


def t2_03_mode_switch_4060_to_9alt_recalculates_and_ghosts(env: RunEnv) -> None:
    """Edge Case 5: Switching 40/60 -> 9-Alt recalculates KPIs, ghosts BTC/ETH in Scatter, dims 0% rows in table."""
    portfolio, cycle_research, snapshot = load_repo_configs()
    exp_4060 = calc_expected_portfolio_metrics(portfolio, cycle_research, snapshot, mode="4060")
    exp_9alt = calc_expected_portfolio_metrics(portfolio, cycle_research, snapshot, mode="9alt")

    ctx, page, errors = create_isolated_page(env)
    try:
        m_4060 = parse_multiple(page.locator("#cycle-sim-mult").inner_text())
        page.locator("#btn-mode-9alt").click()
        m_9alt = parse_multiple(page.locator("#cycle-sim-mult").inner_text())
        assert m_9alt > m_4060, f"Expected 9-Alt multiple ({m_9alt}x) > 40/60 ({m_4060}x)"
        assert abs(m_9alt - exp_9alt["peak_mult"]) <= max(0.10, exp_9alt["peak_mult"] * 0.04), (
            f"9-Alt multiple mismatch: actual={m_9alt} vs expected={exp_9alt['peak_mult']}"
        )

        # Verify BTC & ETH ghosting in Scatter SVG vs active SOL
        ghost_info = page.evaluate(
            """() => {
                const inspect = (sym) => {
                    const g = document.querySelector(`#cycle-scatter-svg [data-scatter-coin="${sym}"]`);
                    if (!g) return null;
                    const shapes = Array.from(g.querySelectorAll('circle, rect, polygon, path'));
                    const cs = getComputedStyle(g);
                    const hasDash = shapes.some(s => {
                        const d = s.getAttribute('stroke-dasharray') || getComputedStyle(s).strokeDasharray;
                        return d && d !== 'none' && d !== '0px';
                    });
                    const lowOpacity = parseFloat(cs.opacity || '1') < 0.85 || shapes.some(s => {
                        const fo = parseFloat(s.getAttribute('fill-opacity') || getComputedStyle(s).fillOpacity || '1');
                        const op = parseFloat(s.getAttribute('opacity') || getComputedStyle(s).opacity || '1');
                        return (fo > 0 && fo < 0.7) || (op > 0 && op < 0.85);
                    });
                    const cls = (g.getAttribute('class') || '').toLowerCase();
                    const lbl = (g.getAttribute('aria-label') || '').toLowerCase();
                    return {
                        ghosted: hasDash || lowOpacity || cls.includes('ghost') || cls.includes('muted') || cls.includes('zero') || lbl.includes('0%'),
                        hasDash, lowOpacity, cls, lbl
                    };
                };
                return { BTC: inspect('BTC'), ETH: inspect('ETH'), SOL: inspect('SOL') };
            }"""
        )
        assert ghost_info["BTC"] and ghost_info["BTC"]["ghosted"], f"BTC not ghosted in 9-Alt scatter: {ghost_info['BTC']}"
        assert ghost_info["ETH"] and ghost_info["ETH"]["ghosted"], f"ETH not ghosted in 9-Alt scatter: {ghost_info['ETH']}"

        # Verify 0%-weight rows dimmed in table
        btc_row_dim = page.evaluate(
            """() => {
                const rows = Array.from(document.querySelectorAll('#cycle-rebound-tbody tr'));
                const r = rows.find(tr => tr.innerText.includes('BTC'));
                if (!r) return null;
                const op = parseFloat(getComputedStyle(r).opacity || '1');
                const cls = (r.className || '').toLowerCase();
                return { text: r.innerText, dimmed: op < 0.92 || cls.includes('muted') || cls.includes('dim') || cls.includes('zero') };
            }"""
        )
        assert btc_row_dim and "0%" in btc_row_dim["text"], f"BTC table row should show 0% in 9-Alt: {btc_row_dim}"
        assert btc_row_dim["dimmed"], f"BTC table row should be dimmed in 9-Alt: {btc_row_dim}"

        # Toggle back to 40/60
        page.locator("#btn-mode-4060").click()
        m_back = parse_multiple(page.locator("#cycle-sim-mult").inner_text())
        assert abs(m_back - exp_4060["peak_mult"]) <= max(0.08, exp_4060["peak_mult"] * 0.03)
        errors.assert_clean()
    finally:
        ctx.close()


def t2_04_zero_capital_boundary(env: RunEnv) -> None:
    """Edge Case 7a: Zero capital (0 VND) renders cleanly with zero NaN/Infinity."""
    ctx, page, errors = create_isolated_page(env)
    try:
        cap = page.locator("#capital-input")
        cap.fill("0")
        cap.dispatch_event("input")
        cap.dispatch_event("change")
        val_vnd_m = parse_vnd_millions(page.locator("#cycle-sim-val-vnd").inner_text())
        assert val_vnd_m == 0.0, f"Expected 0 VND when capital=0, got {val_vnd_m}"
        assert_no_bad_tokens(page.locator("#panel-cycle").inner_text(), "capital=0")
        errors.assert_clean()
    finally:
        ctx.close()


def t2_05_extreme_capital_50b_boundary(env: RunEnv) -> None:
    """Edge Case 7b: Extreme capital (50,000,000,000 VND) formats cleanly without NaN/Infinity/overflow."""
    portfolio, cycle_research, snapshot = load_repo_configs()
    exp = calc_expected_portfolio_metrics(portfolio, cycle_research, snapshot, capital_vnd=50_000_000_000.0)
    ctx, page, errors = create_isolated_page(env)
    try:
        cap = page.locator("#capital-input")
        cap.fill("50000000000")
        cap.dispatch_event("input")
        cap.dispatch_event("change")
        val_vnd_m = parse_vnd_millions(page.locator("#cycle-sim-val-vnd").inner_text())
        exp_m = exp["projected_vnd"] / 1_000_000.0
        assert abs(val_vnd_m - exp_m) <= max(1000.0, exp_m * 0.04), (
            f"Extreme 50B capital projection mismatch: actual={val_vnd_m:.1f}tr vs expected={exp_m:.1f}tr"
        )
        assert_no_bad_tokens(page.locator("#panel-cycle").inner_text(), "capital=50B")
        assert_zero_horizontal_overflow(page, "capital=50B")
        errors.assert_clean()
    finally:
        ctx.close()


def t2_06_custom_weights_sum_zero_guard(env: RunEnv) -> None:
    """Edge Case 6a: Custom weights summing to 0% display error & 0.00x with zero NaN/Infinity."""
    ctx, page, errors = create_isolated_page(env, open_cycle_tab=False)
    try:
        page.locator("#tab-portfolio").click()
        inputs = page.locator("#portfolio-tbody input[data-weight-sym]")
        assert inputs.count() == 11
        for i in range(11):
            inp = inputs.nth(i)
            inp.fill("0")
            inp.dispatch_event("input")
            inp.dispatch_event("change")

        page.locator("#tab-cycle").click()
        mult = parse_multiple(page.locator("#cycle-sim-mult").inner_text())
        assert mult == 0.0, f"Expected 0.00x when total weights=0%, got {mult}"
        sim_text = page.locator("#cycle-strategy-sim").inner_text()
        assert_no_bad_tokens(sim_text, "weights=0")
        has_err_alert = (
            page.locator("#cycle-strategy-sim .alert-box.err").count() >= 1
            or "0%" in sim_text
        )
        assert has_err_alert, f"Expected error alert/message for 0% total weights in #cycle-strategy-sim: {sim_text!r}"
        errors.assert_clean()
    finally:
        ctx.close()


def t2_07_custom_weights_sum_not_100_warning(env: RunEnv) -> None:
    """Edge Case 6b: Custom weights summing != 100% display warning without NaN/Infinity."""
    ctx, page, errors = create_isolated_page(env, open_cycle_tab=False)
    try:
        page.locator("#tab-portfolio").click()
        btc_inp = page.locator('#portfolio-tbody input[data-weight-sym="BTC"]')
        btc_inp.fill("10")
        btc_inp.dispatch_event("input")
        btc_inp.dispatch_event("change")

        page.locator("#tab-cycle").click()
        mult = parse_multiple(page.locator("#cycle-sim-mult").inner_text())
        assert math.isfinite(mult) and mult > 0, f"Expected valid finite positive multiple for sum=85%, got {mult}"
        sim_text = page.locator("#cycle-strategy-sim").inner_text()
        assert_no_bad_tokens(sim_text, "weights=85%")
        has_warn = (
            page.locator("#cycle-strategy-sim .alert-box.warn").count() >= 1
            or "85%" in sim_text
            or "100%" in sim_text
        )
        assert has_warn, f"Expected non-100% weight warning in #cycle-strategy-sim: {sim_text!r}"
        errors.assert_clean()
    finally:
        ctx.close()


def t2_08_mocked_snapshot_404_fallback(env: RunEnv) -> None:
    """Edge Case 3: HTTP 404 on data/market_snapshot.json falls back cleanly to refPriceUsd with 0 pageerrors."""
    portfolio, cycle_research, _ = load_repo_configs()
    exp_ref = calc_expected_portfolio_metrics(portfolio, cycle_research, snapshot=None, mode="4060", scenario="base", entry_basis="spot")

    ctx, page, errors = create_isolated_page(
        env,
        route_overrides={"**/data/market_snapshot.json*": route_404()},
        allow_mocked_404_patterns=["market_snapshot.json"],
    )
    try:
        assert page.locator("#cycle-rebound-tbody tr").count() == 11
        assert page.locator("#cycle-scatter-svg [data-scatter-coin]").count() == 11
        assert page.locator("#cycle-coin-cards details[data-cycle-coin-card]").count() == 11
        actual_mult = parse_multiple(page.locator("#cycle-sim-mult").inner_text())
        assert abs(actual_mult - exp_ref["peak_mult"]) <= max(0.08, exp_ref["peak_mult"] * 0.03), (
            f"Fallback refPriceUsd multiple mismatch: actual={actual_mult} vs expected={exp_ref['peak_mult']}"
        )
        assert_no_bad_tokens(page.locator("#panel-cycle").inner_text(), "snapshot=404")
        errors.assert_clean()
    finally:
        ctx.close()


def t2_09_mocked_cycle_research_404_graceful_degradation(env: RunEnv) -> None:
    """Edge Case 4: HTTP 404 on config/cycle_research.json shows .alert-box.warn; tabs 1 & 3-7 stay functional."""
    ctx, page, errors = create_isolated_page(
        env,
        route_overrides={"**/config/cycle_research.json*": route_404()},
        allow_mocked_404_patterns=["cycle_research.json"],
        open_cycle_tab=True,
        wait_cycle_ready=False,
    )
    try:
        warn = page.locator("#panel-cycle .alert-box.warn:not([hidden])").first
        warn.wait_for(state="visible", timeout=env.timeout_ms)
        assert len(warn.inner_text().strip()) > 10, "Fallback .alert-box.warn should explain missing cycle data"

        # All other tabs (1 & 3-7) must remain fully functional
        for tid, pid in (
            ("tab-tech", "panel-tech"),
            ("tab-portfolio", "panel-portfolio"),
            ("tab-va", "panel-va"),
            ("tab-ledger", "panel-ledger"),
            ("tab-sim", "panel-sim"),
            ("tab-telegram", "panel-telegram"),
        ):
            page.locator(f"#{tid}").click()
            assert page.locator(f"#{pid}").is_visible(), f"Tab #{tid} broken when cycle_research.json 404s"
        assert page.locator("#tech-tbody tr").count() == 11
        errors.assert_clean()
    finally:
        ctx.close()


def t2_10_mocked_zero_and_null_coin_price_guard(env: RunEnv) -> None:
    """Edge Case 1: Zero/null price for coins displays '--' and prevents NaN/Infinity."""
    portfolio, _, snapshot = load_repo_configs()
    mod_port = copy.deepcopy(portfolio)
    mod_snap = copy.deepcopy(snapshot)
    for asset in mod_port["assets"]:
        if asset["symbol"] in ("RAY", "HBAR"):
            asset["refPriceUsd"] = 0
    if "assets" in mod_snap:
        if "RAY" in mod_snap["assets"]:
            mod_snap["assets"]["RAY"]["price"] = 0
        if "HBAR" in mod_snap["assets"]:
            mod_snap["assets"]["HBAR"]["price"] = None

    ctx, page, errors = create_isolated_page(
        env,
        route_overrides={
            "**/config/portfolio.json*": route_json(mod_port),
            "**/data/market_snapshot.json*": route_json(mod_snap),
        },
    )
    try:
        panel_text = page.locator("#panel-cycle").inner_text()
        assert_no_bad_tokens(panel_text, "zero/null price")
        for sym in ("RAY", "HBAR"):
            row_txt = page.locator("#cycle-rebound-tbody tr", has_text=sym).first.inner_text()
            assert "--" in row_txt, f"Expected '--' guard in {sym} row when price is 0/null: {row_txt!r}"
        errors.assert_clean()
    finally:
        ctx.close()


def t2_11_mocked_price_above_prior_cycle_peak(env: RunEnv) -> None:
    """Edge Case 2: When live price >= priorCyclePeakUsd, display '≥ Đỉnh cũ' instead of '<1x'."""
    _, cycle_research, snapshot = load_repo_configs()
    mod_snap = copy.deepcopy(snapshot)
    btc_peak = cycle_research["coins"]["BTC"]["priorCyclePeakUsd"]
    mod_snap["assets"]["BTC"]["price"] = round(btc_peak * 1.12, 2)

    ctx, page, errors = create_isolated_page(
        env,
        route_overrides={"**/data/market_snapshot.json*": route_json(mod_snap)},
    )
    try:
        btc_row = page.locator("#cycle-rebound-tbody tr", has_text="BTC").first.inner_text()
        assert "≥ Đỉnh cũ" in btc_row or ">= Đỉnh cũ" in btc_row or "≥ ATH" in btc_row, (
            f"Expected '≥ Đỉnh cũ' badge when BTC price > priorCyclePeakUsd, got: {btc_row!r}"
        )
        assert_no_bad_tokens(page.locator("#panel-cycle").inner_text(), "above prior peak")
        errors.assert_clean()
    finally:
        ctx.close()


def t2_12_empty_filter_state_and_reset(env: RunEnv) -> None:
    """Edge Case 9: Filtering 'green' when 0 coins are green shows empty message + reset button & live announcement."""
    portfolio, _, snapshot = load_repo_configs()
    mod_snap = copy.deepcopy(snapshot)
    for asset in portfolio["assets"]:
        sym = asset["symbol"]
        high_price = round(asset["buyZones"]["probe"] * 2.0, 4)
        mod_snap.setdefault("assets", {}).setdefault(sym, {})
        mod_snap["assets"][sym]["price"] = high_price
        mod_snap["assets"][sym]["zoneEval"] = {
            "light": "red",
            "emoji": "🔴",
            "status": "overheated",
            "badge": "🔴 ĐỎ — DỪNG ĐỨNG NGOÀI",
            "shortBadge": "🔴 ĐỨNG NGOÀI",
            "buyZoneText": "",
            "waitZoneText": "",
            "pctAboveProbe": 100.0,
        }

    ctx, page, errors = create_isolated_page(
        env,
        route_overrides={"**/data/market_snapshot.json*": route_json(mod_snap)},
    )
    try:
        page.locator('[data-cycle-tier-filter="green"]').click()
        tbody = page.locator("#cycle-rebound-tbody")
        assert tbody.locator("tr").count() == 1, "Empty filter should render single empty-state row"
        empty_txt = tbody.inner_text()
        assert "0" in page.locator("#cycle-status-live").inner_text() or len(page.locator("#cycle-status-live").inner_text().strip()) > 0
        reset_btn = tbody.locator("button")
        assert reset_btn.count() >= 1 and reset_btn.first.is_visible(), f"Empty filter state missing reset button: {empty_txt!r}"
        reset_btn.first.click()
        assert page.locator("#cycle-rebound-tbody tr").count() == 11, "Clicking empty-state reset button did not restore 11 rows"
        errors.assert_clean()
    finally:
        ctx.close()


def t2_13_deep_link_valid_tab_and_coin(env: RunEnv) -> None:
    """Edge Case 11a: Deep link ?tab=cycle&coin=HYPE activates #tab-cycle, selects HYPE, and opens card."""
    ctx, page, errors = create_isolated_page(env, query="?tab=cycle&coin=HYPE", open_cycle_tab=False)
    try:
        page.wait_for_selector("#panel-cycle:not([hidden])", state="visible")
        assert page.locator("#tab-cycle").get_attribute("aria-selected") == "true"
        assert "HYPE" in page.locator("#cycle-coin-spotlight").inner_text()
        assert page.locator('#cycle-scatter-svg [data-scatter-coin="HYPE"]').get_attribute("aria-pressed") == "true"
        errors.assert_clean()
    finally:
        ctx.close()


def t2_14_deep_link_invalid_params_recovery(env: RunEnv) -> None:
    """Edge Case 11b: Invalid ?tab=bad&coin=NOPE recovers safely with zero console/page errors."""
    ctx, page, errors = create_isolated_page(env, query="?tab=bad&coin=NOPE", open_cycle_tab=False)
    try:
        # Should fall back cleanly to default #tab-tech
        assert page.locator("#tab-tech").get_attribute("aria-selected") == "true"
        page.locator("#tab-cycle").click()
        page.wait_for_selector("#cycle-rebound-tbody tr", state="attached")
        sp_txt = page.locator("#cycle-coin-spotlight").inner_text()
        assert any(sym in sp_txt for sym in ALL_11_SYMBOLS), f"Spotlight failed to recover valid coin: {sp_txt!r}"
        assert_no_bad_tokens(page.locator("#panel-cycle").inner_text(), "invalid deep link")
        errors.assert_clean()
    finally:
        ctx.close()


def t2_15_keyboard_only_navigation_tabs_and_scatter(env: RunEnv) -> None:
    """Edge Case 12: ArrowRight/ArrowLeft/Home/End on tabs + Enter/Space on Scatter nodes without page scroll."""
    ctx, page, errors = create_isolated_page(env, open_cycle_tab=False)
    try:
        page.locator("#tab-tech").focus()
        page.keyboard.press("ArrowRight")
        assert page.locator("#tab-cycle").get_attribute("aria-selected") == "true", "ArrowRight from #tab-tech must activate #tab-cycle"

        page.keyboard.press("End")
        assert page.locator("#tab-telegram").get_attribute("aria-selected") == "true", "End key must activate last tab"

        page.keyboard.press("Home")
        assert page.locator("#tab-tech").get_attribute("aria-selected") == "true", "Home key must activate first tab"

        page.keyboard.press("ArrowRight")
        assert page.locator("#tab-cycle").get_attribute("aria-selected") == "true"
        page.keyboard.press("ArrowLeft")
        assert page.locator("#tab-tech").get_attribute("aria-selected") == "true"
        page.keyboard.press("ArrowRight")

        # Keyboard Enter on Scatter coin node
        near_node = page.locator('#cycle-scatter-svg [data-scatter-coin="NEAR"]')
        near_node.focus()
        page.keyboard.press("Enter")
        assert "NEAR" in page.locator("#cycle-coin-spotlight").inner_text(), "Enter on NEAR scatter node failed"

        # Keyboard Space on Scatter coin node must select WITHOUT scrolling page
        xrp_node = page.locator('#cycle-scatter-svg [data-scatter-coin="XRP"]')
        xrp_node.scroll_into_view_if_needed()
        xrp_node.focus()
        y_before = page.evaluate("() => window.scrollY")
        page.keyboard.press("Space")
        y_after = page.evaluate("() => window.scrollY")
        assert "XRP" in page.locator("#cycle-coin-spotlight").inner_text(), "Space on XRP scatter node failed"
        assert abs(y_after - y_before) <= 5, f"Space on scatter node scrolled page unexpectedly: {y_before} -> {y_after}"
        errors.assert_clean()
    finally:
        ctx.close()


def t2_16_theme_toggle_light_and_dark_contrast(env: RunEnv) -> None:
    """Edge Case 13: #btn-theme-toggle switches light <-> dark preserving WCAG contrast & 0 errors."""
    ctx, page, errors = create_isolated_page(env)
    try:
        themes_seen: list[str] = []
        for _ in range(2):
            page.locator("#btn-theme-toggle").click()
            theme = page.evaluate("() => document.documentElement.getAttribute('data-theme') || ''")
            themes_seen.append(theme)
            ratio_disc, fg_d, bg_d = get_effective_contrast(page, "#cycle-disclaimer")
            assert ratio_disc >= 4.0, f"Low disclaimer contrast in theme={theme!r}: {ratio_disc:.2f} (fg={fg_d}, bg={bg_d})"
            ratio_mult, fg_m, bg_m = get_effective_contrast(page, "#cycle-sim-mult")
            assert ratio_mult >= 3.0, f"Low KPI contrast in theme={theme!r}: {ratio_mult:.2f} (fg={fg_m}, bg={bg_m})"
            ratio_svg, fg_s, bg_s = get_effective_contrast(page, "#cycle-scatter-svg text")
            assert ratio_svg >= 3.0, f"Low SVG text contrast in theme={theme!r}: {ratio_svg:.2f} (fg={fg_s}, bg={bg_s})"
        assert set(themes_seen) == {"light", "dark"}, f"Expected light and dark themes toggled, got {themes_seen}"
        errors.assert_clean()
    finally:
        ctx.close()


def t2_17_responsive_zero_overflow_mobile_375(env: RunEnv) -> None:
    """Edge Case 14a: Mobile 375x812 viewport has zero horizontal overflow (scrollWidth <= innerWidth)."""
    ctx, page, errors = create_isolated_page(env, viewport={"width": 375, "height": 812})
    try:
        assert_zero_horizontal_overflow(page, "mobile 375px default")
        page.locator('[data-cycle-scenario="bull"]').click()
        assert_zero_horizontal_overflow(page, "mobile 375px bull")
        errors.assert_clean()
    finally:
        ctx.close()


def t2_18_responsive_zero_overflow_desktop_1440(env: RunEnv) -> None:
    """Edge Case 14b: Desktop 1440x900 viewport has zero horizontal overflow and SVGs render non-zero bounds."""
    ctx, page, errors = create_isolated_page(env, viewport={"width": 1440, "height": 900})
    try:
        assert_zero_horizontal_overflow(page, "desktop 1440px")
        for svg_id in ("#cycle-timeline-svg", "#cycle-scatter-svg"):
            box = page.locator(svg_id).bounding_box()
            assert box is not None and box["width"] >= 300 and box["height"] >= 150, f"SVG {svg_id} collapsed: {box}"
        errors.assert_clean()
    finally:
        ctx.close()


def t2_19_telegram_deeplink_mobile_375_cycle_and_coin(env: RunEnv) -> None:
    """F0-TG4/F2: Telegram inline-button deep links (?tab=cycle & ?tab=cycle&coin=SOL) work cleanly on mobile 375x812."""
    # 1. ?tab=cycle on mobile 375x812
    ctx1, page1, err1 = create_isolated_page(
        env, query="?tab=cycle", viewport={"width": 375, "height": 812}, open_cycle_tab=False
    )
    try:
        page1.wait_for_selector("#panel-cycle:not([hidden])", state="visible")
        page1.wait_for_selector("#cycle-rebound-tbody tr", state="attached")
        assert page1.locator("#tab-cycle").get_attribute("aria-selected") == "true"
        assert page1.locator("#cycle-rebound-tbody tr").count() == 11
        assert_no_bad_tokens(page1.locator("#panel-cycle").inner_text(), "?tab=cycle mobile 375px")
        assert_zero_horizontal_overflow(page1, "?tab=cycle mobile 375px")
        err1.assert_clean()
    finally:
        ctx1.close()

    # 2. ?tab=cycle&coin=SOL on mobile 375x812
    ctx2, page2, err2 = create_isolated_page(
        env, query="?tab=cycle&coin=SOL", viewport={"width": 375, "height": 812}, open_cycle_tab=False
    )
    try:
        page2.wait_for_selector("#panel-cycle:not([hidden])", state="visible")
        page2.wait_for_selector("#cycle-rebound-tbody tr", state="attached")
        assert page2.locator("#tab-cycle").get_attribute("aria-selected") == "true"
        assert "SOL" in page2.locator("#cycle-coin-spotlight").inner_text()
        assert page2.locator('#cycle-scatter-svg [data-scatter-coin="SOL"]').get_attribute("aria-pressed") == "true"
        assert_no_bad_tokens(page2.locator("#panel-cycle").inner_text(), "?tab=cycle&coin=SOL mobile 375px")
        assert_zero_horizontal_overflow(page2, "?tab=cycle&coin=SOL mobile 375px")
        err2.assert_clean()
    finally:
        ctx2.close()


# ===========================================================================
# TIER 3 — CROSS-FEATURE PAIRWISE INTERACTIONS (8 Tests)
# ===========================================================================

def t3_01_9alt_blended_bull_localstorage_persistence(env: RunEnv) -> None:
    """Pairwise: 9-Alt + Blended + Bull + Selected coin persist in localStorage across reload."""
    ctx, page, errors = create_isolated_page(env)
    try:
        page.locator("#btn-mode-9alt").click()
        page.locator('[data-cycle-entry="blended"]').click()
        page.locator('[data-cycle-scenario="bull"]').click()
        page.locator('#cycle-scatter-svg [data-scatter-coin="SUI"]').click()

        mult_before = parse_multiple(page.locator("#cycle-sim-mult").inner_text())
        saved_raw = page.evaluate(f"() => window.localStorage.getItem({json.dumps(STORAGE_KEY)})")
        assert saved_raw, f"Expected state saved in localStorage[{STORAGE_KEY!r}]"
        saved = json.loads(saved_raw)
        assert saved.get("cycleScenario") == "bull", f"Saved cycleScenario mismatch: {saved}"
        assert saved.get("cycleEntryBasis") == "blended", f"Saved cycleEntryBasis mismatch: {saved}"
        assert saved.get("cycleSelectedCoin") == "SUI", f"Saved cycleSelectedCoin mismatch: {saved}"

        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector("#tech-tbody tr", state="attached")
        page.locator("#tab-cycle").click()
        page.wait_for_selector("#cycle-rebound-tbody tr", state="attached")

        assert page.locator("#btn-mode-9alt").get_attribute("aria-pressed") == "true"
        assert page.locator('[data-cycle-entry="blended"]').get_attribute("aria-pressed") == "true"
        assert page.locator('[data-cycle-scenario="bull"]').get_attribute("aria-pressed") == "true"
        assert "SUI" in page.locator("#cycle-coin-spotlight").inner_text()
        mult_after = parse_multiple(page.locator("#cycle-sim-mult").inner_text())
        assert abs(mult_after - mult_before) < 0.01, f"Reloaded multiple diverged: {mult_before} -> {mult_after}"
        errors.assert_clean()
    finally:
        ctx.close()


def t3_02_filter_sort_scatter_spotlight_card_sync(env: RunEnv) -> None:
    """Pairwise: Filter 'beta' + Sort by risk asc/desc + Click Scatter beta coin -> Spotlight & Card sync."""
    _, cycle_research, _ = load_repo_configs()
    beta_coins = [sym for sym, cfg in cycle_research["coins"].items() if cfg["strategicTier"] == "beta"]
    assert beta_coins, "Expected at least one coin in 'beta' tier"
    target_coin = beta_coins[0]

    ctx, page, errors = create_isolated_page(env)
    try:
        page.locator('[data-cycle-tier-filter="beta"]').click()
        assert page.locator("#cycle-rebound-tbody tr").count() == len(beta_coins)

        risk_btn = page.locator('#cycle-rebound-table th > button[data-cycle-sort*="risk" i]').first
        assert risk_btn.count() == 1, "Missing risk sort button in #cycle-rebound-table"
        risk_btn.click()
        d1 = risk_btn.locator("xpath=..").get_attribute("aria-sort")
        assert d1 in ("ascending", "descending")
        risk_btn.click()
        d2 = risk_btn.locator("xpath=..").get_attribute("aria-sort")
        assert d2 in ("ascending", "descending") and d2 != d1

        page.locator(f'#cycle-scatter-svg [data-scatter-coin="{target_coin}"]').click()
        assert target_coin in page.locator("#cycle-coin-spotlight").inner_text()
        card = page.locator(f'#cycle-coin-cards details[data-cycle-coin-card="{target_coin}"]')
        assert card.get_attribute("open") is not None, f"Selecting {target_coin} in Scatter should open its breakdown card"
        errors.assert_clean()
    finally:
        ctx.close()


def t3_03_quickbuy_trade_personal_multiple_and_ledger_delete(env: RunEnv) -> None:
    """Edge Case 15: Quick-Buy from Cycle tab -> personal avg-entry multiple in coin card -> Ledger delete removes it."""
    ctx, page, errors = create_isolated_page(env)
    try:
        page.on("dialog", lambda d: d.accept())

        # Inspect SOL card before trade
        sol_card = page.locator('#cycle-coin-cards details[data-cycle-coin-card="SOL"]')
        if sol_card.get_attribute("open") is None:
            sol_card.locator("summary").click()
        before_text = sol_card.inner_text()

        # Open Quick-Buy from Cycle tab for SOL and submit BUY at $50
        page.locator('#cycle-scatter-svg [data-scatter-coin="SOL"]').click()
        page.locator("#cycle-coin-spotlight [data-qb-open]").first.click()
        assert page.locator("#quick-buy-dialog").get_attribute("open") is not None
        assert page.locator("#qb-symbol").input_value() == "SOL"
        page.locator("#qb-amount").fill("25500000")
        page.locator("#qb-price").fill("50")
        page.locator('#qb-form button[type="submit"]').click()

        # Re-check SOL breakdown card -> should now show personal avg-entry ($50) & personal multiple
        if sol_card.get_attribute("open") is None:
            sol_card.locator("summary").click()
        after_text = sol_card.inner_text()
        assert after_text != before_text, "SOL cycle card did not update after logging Quick-Buy trade"
        assert ("50" in after_text) and any(
            k in after_text.lower() for k in ("giá vốn", "của bạn", "cá nhân", "avg")
        ), f"SOL card missing personal avg-entry multiple readout after Quick-Buy: {after_text!r}"

        # Delete trade in Ledger tab
        page.locator("#tab-ledger").click()
        del_btn = page.locator("#ledger-tbody button[data-del-trade]").first
        assert del_btn.is_visible(), "Logged trade not found in #ledger-tbody"
        del_btn.click()
        assert page.locator("#ledger-tbody button[data-del-trade]").count() == 0, "Trade was not deleted in Ledger"

        # Return to Cycle tab -> personal row disappears cleanly
        page.locator("#tab-cycle").click()
        if sol_card.get_attribute("open") is None:
            sol_card.locator("summary").click()
        cleaned_text = sol_card.inner_text()
        assert cleaned_text == before_text or "của bạn" not in cleaned_text.lower(), (
            f"Personal holding row did not disappear after Ledger delete: {cleaned_text!r}"
        )
        errors.assert_clean()
    finally:
        ctx.close()


def t3_04_theme_mobile_expand_all_overflow_check(env: RunEnv) -> None:
    """Pairwise: Mobile 375x812 + Dark Theme + Expand All 11 cards + Bull + Blended -> zero overflow & 0 errors."""
    ctx, page, errors = create_isolated_page(env, viewport={"width": 375, "height": 812})
    try:
        # Ensure dark theme active
        page.locator("#btn-theme-toggle").click()
        if page.evaluate("() => document.documentElement.getAttribute('data-theme')") != "dark":
            page.locator("#btn-theme-toggle").click()
        assert page.evaluate("() => document.documentElement.getAttribute('data-theme')") == "dark"

        page.locator('[data-cycle-scenario="bull"]').click()
        page.locator('[data-cycle-entry="blended"]').click()
        page.locator("#btn-cycle-toggle-all").click()
        assert page.locator("#cycle-coin-cards details[data-cycle-coin-card][open]").count() == 11
        assert_zero_horizontal_overflow(page, "mobile 375px + dark + expand-all")
        assert_no_bad_tokens(page.locator("#panel-cycle").inner_text(), "mobile dark expand-all")
        errors.assert_clean()
    finally:
        ctx.close()


def t3_05_cross_tab_round_trip_tech_cycle_tp(env: RunEnv) -> None:
    """Pairwise: Tab 1 [data-jump-cycle='SUI'] -> #panel-cycle selects SUI -> [data-jump-tp] -> Tab 6 #tp-target='SUI'."""
    ctx, page, errors = create_isolated_page(env, open_cycle_tab=False)
    try:
        page.locator('#panel-tech [data-jump-cycle="SUI"]').first.click()
        page.wait_for_selector("#panel-cycle:not([hidden])", state="visible")
        assert page.locator("#tab-cycle").get_attribute("aria-selected") == "true"
        assert "SUI" in page.locator("#cycle-coin-spotlight").inner_text()

        page.locator("#cycle-coin-spotlight [data-jump-tp]").first.click()
        page.wait_for_selector("#panel-sim:not([hidden])", state="visible")
        assert page.locator("#tab-sim").get_attribute("aria-selected") == "true"
        assert page.locator("#tp-target").input_value() == "SUI"
        errors.assert_clean()
    finally:
        ctx.close()


def t3_06_capital_and_fx_change_syncs_cycle_simulator(env: RunEnv) -> None:
    """Pairwise: Doubling #capital-input doubles #cycle-sim-val-vnd while #cycle-sim-mult stays invariant."""
    ctx, page, errors = create_isolated_page(env)
    try:
        mult_1 = parse_multiple(page.locator("#cycle-sim-mult").inner_text())
        vnd_1 = parse_vnd_millions(page.locator("#cycle-sim-val-vnd").inner_text())

        cap = page.locator("#capital-input")
        cap.fill("1000000000")
        cap.dispatch_event("input")
        cap.dispatch_event("change")
        fx = page.locator("#fx-input")
        fx.fill("26000")
        fx.dispatch_event("input")
        fx.dispatch_event("change")

        mult_2 = parse_multiple(page.locator("#cycle-sim-mult").inner_text())
        vnd_2 = parse_vnd_millions(page.locator("#cycle-sim-val-vnd").inner_text())
        assert abs(mult_2 - mult_1) < 0.01, f"Portfolio multiple should not change when capital doubles: {mult_1} -> {mult_2}"
        assert abs((vnd_2 / vnd_1) - 2.0) < 0.04, f"Projected VND should double: {vnd_1} -> {vnd_2}"
        errors.assert_clean()
    finally:
        ctx.close()


def t3_07_corrupted_localstorage_enum_sanitization(env: RunEnv) -> None:
    """Pairwise: Invalid saved cycle enums in localStorage sanitize cleanly to safe defaults."""
    corrupted = {
        "mode": "invalid_mode",
        "cycleScenario": "moon_1000x",
        "cycleEntryBasis": "magic",
        "cycleTierFilter": "nonexistent",
        "cycleSortBy": "bogusField",
        "cycleSortDir": "sideways",
        "cycleSelectedCoin": "DOGE_NOT_IN_LIST",
    }
    ctx, page, errors = create_isolated_page(env, init_local_storage=corrupted)
    try:
        assert page.locator('[data-cycle-scenario="base"]').get_attribute("aria-pressed") == "true"
        assert page.locator('[data-cycle-entry="spot"]').get_attribute("aria-pressed") == "true"
        assert page.locator('[data-cycle-tier-filter="all"]').get_attribute("aria-pressed") == "true"
        assert page.locator("#cycle-rebound-tbody tr").count() == 11
        sp = page.locator("#cycle-coin-spotlight").inner_text()
        assert any(sym in sp for sym in ALL_11_SYMBOLS), f"Spotlight did not sanitize invalid coin: {sp!r}"
        assert_no_bad_tokens(page.locator("#panel-cycle").inner_text(), "corrupted localStorage")
        errors.assert_clean()
    finally:
        ctx.close()


def _extract_deploy_pages_script(workflow_path: Path) -> str:
    """Extract the shell commands from the 'Prepare public site artifact' step of deploy-pages.yml."""
    lines = workflow_path.read_text(encoding="utf-8").splitlines()
    in_step = False
    in_run = False
    run_indent = 0
    cmd_lines: list[str] = []
    for line in lines:
        if "Prepare public site artifact" in line:
            in_step = True
            continue
        if in_step and not in_run and re.match(r"^\s*run:\s*\|", line):
            in_run = True
            run_indent = len(line) - len(line.lstrip())
            continue
        if in_run:
            if line.strip() == "":
                cmd_lines.append("")
                continue
            indent = len(line) - len(line.lstrip())
            if indent <= run_indent:
                break
            cmd_lines.append(line[run_indent + 2 :] if len(line) >= run_indent + 2 else line.lstrip())
    script = "\n".join(cmd_lines).strip()
    assert script, f"Could not extract 'Prepare public site artifact' run script from {workflow_path}"
    return script


def t3_08_deploy_pages_yml_site_parity(env: RunEnv) -> None:
    """F10: Build scratch _site/ using ONLY deploy-pages.yml copy commands, serve it, and verify 0 404s & full render."""
    SCRATCH_PARENT.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix="deploy_parity_", dir=str(SCRATCH_PARENT)))
    site_dir = tmp_dir / "_site"
    try:
        raw_script = _extract_deploy_pages_script(REPO_ROOT / ".github" / "workflows" / "deploy-pages.yml")
        # Rewrite _site target path to scratch dir so repo working tree stays untouched
        rewritten = re.sub(r"\b_site\b", str(site_dir), raw_script)
        res = subprocess.run(
            ["bash", "-euo", "pipefail", "-c", rewritten],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, f"deploy-pages.yml staging script failed:\nSTDOUT:{res.stdout}\nSTDERR:{res.stderr}"
        assert (site_dir / "index.html").is_file(), "Staged _site missing index.html"
        assert (site_dir / "config" / "cycle_research.json").is_file(), (
            "Staged _site missing config/cycle_research.json — deploy-pages.yml did not copy it!"
        )

        with EphemeralStaticServer(site_dir, verbose=env.verbose) as site_srv:
            ctx, page, errors = create_isolated_page(env, base_url=site_srv.base_url)
            try:
                assert page.locator("#cycle-timeline-svg").is_visible()
                assert page.locator("#cycle-scatter-svg [data-scatter-coin]").count() == 11
                assert page.locator("#cycle-rebound-tbody tr").count() == 11
                assert page.locator("#cycle-roadmap [data-roadmap-phase]").count() == 4
                assert page.locator("#cycle-coin-cards details[data-cycle-coin-card]").count() == 11
                assert_no_bad_tokens(page.locator("#panel-cycle").inner_text(), "deploy-pages _site")
                errors.assert_clean(check_console=True, check_http=True)
            finally:
                ctx.close()
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def t3_09_telegram_preview_syncs_with_mode_and_capital_changes(env: RunEnv) -> None:
    """Pairwise: Changing mode (40/60 -> 9-Alt) & capital dynamically updates #telegram-preview within <=3800-char chunks."""
    ctx, page, errors = create_isolated_page(env, open_cycle_tab=False)
    try:
        page.locator("#tab-telegram").click()
        page.wait_for_selector("#panel-telegram:not([hidden])", state="visible")
        page.locator('#panel-telegram [data-preview="weekly"]').click()
        weekly_4060 = page.locator("#telegram-preview").inner_text()
        assert_telegram_chunk_budget(weekly_4060, "weekly 40/60")

        page.locator("#btn-mode-9alt").click()
        cap = page.locator("#capital-input")
        cap.fill("1000000000")
        cap.dispatch_event("input")
        cap.dispatch_event("change")

        weekly_9alt = page.locator("#telegram-preview").inner_text()
        assert_telegram_chunk_budget(weekly_9alt, "weekly 9-Alt 1B")
        assert weekly_9alt != weekly_4060, "Weekly Telegram preview did not update after switching to 9-Alt & 1B VND"
        errors.assert_clean()
    finally:
        ctx.close()


# ===========================================================================
# TIER 4 — REAL-WORLD USER APPLICATION WORKLOADS (6 End-to-End Journeys)
# ===========================================================================

def t4_01_new_vn_investor_mobile_10x_evaluation(env: RunEnv) -> None:
    """Workload A: New VN investor on mobile 375x812 evaluates 500M VND across 40/60 vs 9-Alt, Spot vs Blended, & risk coins."""
    ctx, page, errors = create_isolated_page(env, viewport={"width": 375, "height": 812}, open_cycle_tab=False)
    try:
        # 1. Enter 500,000,000 VND capital and open Cycle & Strategy tab
        cap = page.locator("#capital-input")
        cap.fill("500000000")
        cap.dispatch_event("change")
        page.locator("#tab-cycle").click()
        page.wait_for_selector("#cycle-rebound-tbody tr", state="attached")
        assert page.locator("#cycle-disclaimer").is_visible()

        # 2. Compare 40/60 Spot vs 9-Alt Spot vs 9-Alt 5-Tranche Blended
        m_4060_spot = parse_multiple(page.locator("#cycle-sim-mult").inner_text())
        page.locator("#btn-mode-9alt").click()
        m_9alt_spot = parse_multiple(page.locator("#cycle-sim-mult").inner_text())
        page.locator('[data-cycle-entry="blended"]').click()
        m_9alt_blend = parse_multiple(page.locator("#cycle-sim-mult").inner_text())
        assert m_4060_spot < m_9alt_spot < m_9alt_blend, (
            f"Expected progressive upside 40/60 Spot < 9-Alt Spot < 9-Alt Blended: {m_4060_spot}, {m_9alt_spot}, {m_9alt_blend}"
        )
        assert len(page.locator("#cycle-sim-reality").inner_text().strip()) >= 10

        # 3. Inspect 🔴 warning coins HYPE and ZEC in Spotlight & Breakdown Cards
        for sym in ("HYPE", "ZEC"):
            page.locator(f'#cycle-scatter-svg [data-scatter-coin="{sym}"]').click()
            assert sym in page.locator("#cycle-coin-spotlight").inner_text()
            card = page.locator(f'#cycle-coin-cards details[data-cycle-coin-card="{sym}"]')
            if card.get_attribute("open") is None:
                card.locator("summary").click()
            assert len(card.inner_text().strip()) > 60

        # 4. Filter 🟢 buyable coins and check buy discipline
        page.locator('[data-cycle-tier-filter="green"]').click()
        green_rows = page.locator("#cycle-rebound-tbody tr")
        assert green_rows.count() >= 1
        assert_zero_horizontal_overflow(page, "Workload A mobile 375px")
        assert_no_bad_tokens(page.locator("#panel-cycle").inner_text(), "Workload A")
        errors.assert_clean()
    finally:
        ctx.close()


def t4_02_active_accumulator_tech_to_cycle_to_quickbuy_to_portfolio(env: RunEnv) -> None:
    """Workload B: Active accumulator jumps Tab 1 -> NEAR cycle card -> logs Quick-Buy -> verifies Portfolio & personal multiple."""
    ctx, page, errors = create_isolated_page(env, open_cycle_tab=False)
    try:
        # 1. Jump from Tab 1 Tech to NEAR in Cycle tab
        page.locator('#panel-tech [data-jump-cycle="NEAR"]').first.click()
        page.wait_for_selector("#panel-cycle:not([hidden])", state="visible")
        assert "NEAR" in page.locator("#cycle-coin-spotlight").inner_text()

        # 2. Log a 15,000,000 VND buy at $2.00 via Quick-Buy
        page.locator("#cycle-coin-spotlight [data-qb-open]").first.click()
        assert page.locator("#qb-symbol").input_value() == "NEAR"
        page.locator("#qb-amount").fill("15000000")
        page.locator("#qb-price").fill("2.0")
        page.locator("#qb-note").fill("Đợt 1 - E2E Workload B")
        page.locator('#qb-form button[type="submit"]').click()

        # 3. Verify header real summary & NEAR card personal entry update
        header_summary = page.locator("#header-real-summary").inner_text()
        assert "15" in header_summary, f"Header real summary did not reflect 15tr buy: {header_summary!r}"
        near_card = page.locator('#cycle-coin-cards details[data-cycle-coin-card="NEAR"]')
        if near_card.get_attribute("open") is None:
            near_card.locator("summary").click()
        near_txt = near_card.inner_text()
        assert "2" in near_txt and any(k in near_txt.lower() for k in ("giá vốn", "của bạn", "cá nhân")), (
            f"NEAR card missing personal avg entry readout: {near_txt!r}"
        )

        # 4. Verify trade appears in Ledger & Portfolio tab
        page.locator("#tab-ledger").click()
        assert "NEAR" in page.locator("#ledger-tbody").inner_text()
        page.locator("#tab-portfolio").click()
        assert "NEAR" in page.locator("#portfolio-tbody").inner_text()
        errors.assert_clean()
    finally:
        ctx.close()


def t4_03_strategist_scenario_mcap_realized_tp_to_ladder(env: RunEnv) -> None:
    """Workload C: Strategist inspects all 3 scenarios, Realized TP vs Peak, 2028-2029 Mcap, Roadmap, and jumps to TP Ladder."""
    ctx, page, errors = create_isolated_page(env)
    try:
        peaks: list[float] = []
        for scen in ("conservative", "base", "bull"):
            page.locator(f'[data-cycle-scenario="{scen}"]').click()
            p_mult = parse_multiple(page.locator("#cycle-sim-mult").inner_text())
            r_mult = parse_multiple(page.locator("#cycle-sim-realized-mult").inner_text())
            assert r_mult <= p_mult + 0.02, f"Realized TP ({r_mult}x) > Peak ({p_mult}x) in {scen}"
            peaks.append(p_mult)
        assert peaks[0] < peaks[1] < peaks[2], f"Scenarios not monotonic: {peaks}"

        # Inspect 2028-2029 Mcap & % Circ data in table
        table_txt = page.locator("#cycle-rebound-table").inner_text()
        assert "%" in table_txt and ("$" in table_txt or "B" in table_txt), "Expected Mcap & % Circ values in rebound table"

        # Inspect 4-phase roadmap
        assert page.locator('#cycle-roadmap [data-roadmap-phase="phase1"]').get_attribute("data-active") == "true"

        # Select SOL and jump to Take-Profit Ladder
        page.locator('#cycle-scatter-svg [data-scatter-coin="SOL"]').click()
        page.locator("#cycle-coin-spotlight [data-jump-tp]").first.click()
        assert page.locator("#tab-sim").get_attribute("aria-selected") == "true"
        assert page.locator("#tp-target").input_value() == "SOL"
        assert page.locator("#tp-tbody tr").count() == 5, "Expected 5 TP ladder rows for SOL"
        errors.assert_clean()
    finally:
        ctx.close()


def t4_04_keyboard_only_dark_mode_full_tour(env: RunEnv) -> None:
    """Workload D: Keyboard-only dark-mode user navigates full app without mouse, verifying ARIA states & 0 errors."""
    ctx, page, errors = create_isolated_page(env, open_cycle_tab=False)
    try:
        # Activate dark mode via keyboard
        page.locator("#btn-theme-toggle").focus()
        page.keyboard.press("Enter")
        if page.evaluate("() => document.documentElement.getAttribute('data-theme')") != "dark":
            page.keyboard.press("Enter")
        assert page.evaluate("() => document.documentElement.getAttribute('data-theme')") == "dark"

        # Navigate tabs strictly with keyboard
        page.locator("#tab-tech").focus()
        page.keyboard.press("ArrowRight")
        assert page.locator("#tab-cycle").get_attribute("aria-selected") == "true"
        page.wait_for_selector("#cycle-rebound-tbody tr", state="attached")

        # Switch scenario & entry basis via keyboard
        page.locator('[data-cycle-scenario="bull"]').focus()
        page.keyboard.press("Enter")
        assert page.locator('[data-cycle-scenario="bull"]').get_attribute("aria-pressed") == "true"

        page.locator('[data-cycle-entry="blended"]').focus()
        page.keyboard.press("Space")
        assert page.locator('[data-cycle-entry="blended"]').get_attribute("aria-pressed") == "true"

        # Select coin in scatter via Enter & Space
        page.locator('#cycle-scatter-svg [data-scatter-coin="ETH"]').focus()
        page.keyboard.press("Enter")
        assert "ETH" in page.locator("#cycle-coin-spotlight").inner_text()

        # Expand & collapse all coin cards via keyboard
        page.locator("#btn-cycle-toggle-all").focus()
        page.keyboard.press("Enter")
        assert page.locator("#btn-cycle-toggle-all").get_attribute("aria-expanded") == "true"
        assert page.locator("#cycle-coin-cards details[data-cycle-coin-card][open]").count() == 11

        page.keyboard.press("Enter")
        assert page.locator("#btn-cycle-toggle-all").get_attribute("aria-expanded") == "false"
        assert page.locator("#cycle-coin-cards details[data-cycle-coin-card][open]").count() == 0
        errors.assert_clean()
    finally:
        ctx.close()


def t4_05_offline_stale_snapshot_github_pages_resilience(env: RunEnv) -> None:
    """Workload E: External APIs blocked + snapshot 404 -> full graceful operation across all interactive controls."""
    ctx, page, errors = create_isolated_page(
        env,
        route_overrides={"**/data/market_snapshot.json*": route_404()},
        allow_mocked_404_patterns=["market_snapshot.json"],
    )
    try:
        assert page.locator("#cycle-timeline-svg").is_visible()
        assert page.locator("#cycle-scatter-svg [data-scatter-coin]").count() == 11
        assert page.locator("#cycle-rebound-tbody tr").count() == 11
        assert page.locator("#cycle-roadmap [data-roadmap-phase]").count() == 4
        assert page.locator("#cycle-coin-cards details[data-cycle-coin-card]").count() == 11

        # Exercise interactive controls under offline fallback
        m_base = parse_multiple(page.locator("#cycle-sim-mult").inner_text())
        page.locator('[data-cycle-scenario="bull"]').click()
        m_bull = parse_multiple(page.locator("#cycle-sim-mult").inner_text())
        assert m_bull > m_base

        page.locator('[data-cycle-entry="blended"]').click()
        m_blend = parse_multiple(page.locator("#cycle-sim-mult").inner_text())
        assert m_blend > m_bull

        page.locator("#btn-mode-9alt").click()
        m_9alt = parse_multiple(page.locator("#cycle-sim-mult").inner_text())
        assert m_9alt > m_blend

        assert_no_bad_tokens(page.locator("#panel-cycle").inner_text(), "Workload E offline resilience")
        errors.assert_clean()
    finally:
        ctx.close()


def t4_06_telegram_first_mobile_user_preview_to_companion_cycle(env: RunEnv) -> None:
    """Workload F: Telegram-first investor on mobile 375x812 opens ?tab=cycle -> reviews Telegram Previews -> deep-links SOL Quick-Buy."""
    ctx, page, errors = create_isolated_page(
        env, query="?tab=cycle", viewport={"width": 375, "height": 812}, open_cycle_tab=False
    )
    try:
        # 1. Lands directly on Cycle companion tab from Telegram inline button
        page.wait_for_selector("#panel-cycle:not([hidden])", state="visible")
        page.wait_for_selector("#cycle-rebound-tbody tr", state="attached")
        assert page.locator("#tab-cycle").get_attribute("aria-selected") == "true"
        assert parse_multiple(page.locator("#cycle-sim-mult").inner_text()) > 1.0
        assert_zero_horizontal_overflow(page, "Workload F ?tab=cycle mobile")

        # 2. Switches to Telegram Preview tab and inspects Daily / Weekly / Monthly reports
        page.locator("#tab-telegram").click()
        page.wait_for_selector("#panel-telegram:not([hidden])", state="visible")
        for mode in ("daily", "weekly", "monthly"):
            page.locator(f'#panel-telegram [data-preview="{mode}"]').click()
            assert_telegram_chunk_budget(page.locator("#telegram-preview").inner_text(), f"Workload F {mode}")
            assert_zero_horizontal_overflow(page, f"Workload F telegram {mode} mobile")

        # 3. Opens coin deep link ?tab=cycle&coin=SOL and launches Quick-Buy dialog
        page.goto(f"{env.base_url}/?tab=cycle&coin=SOL", wait_until="domcontentloaded")
        page.wait_for_selector("#panel-cycle:not([hidden])", state="visible")
        assert "SOL" in page.locator("#cycle-coin-spotlight").inner_text()
        page.locator("#cycle-coin-spotlight [data-qb-open]").first.click()
        assert page.locator("#quick-buy-dialog").get_attribute("open") is not None
        assert page.locator("#qb-symbol").input_value() == "SOL"
        page.locator("#qb-close-btn").click()
        assert_zero_horizontal_overflow(page, "Workload F ?tab=cycle&coin=SOL mobile")
        errors.assert_clean()
    finally:
        ctx.close()


# ===========================================================================
# Registry & CLI Runner
# ===========================================================================

TIERS: dict[int, list[tuple[str, Callable[[RunEnv], None]]]] = {
    1: [
        ("t1_01_cycle_research_json_loads_and_schema", t1_01_cycle_research_json_loads_and_schema),
        ("t1_02_deploy_pages_whitelist_includes_cycle_research", t1_02_deploy_pages_whitelist_includes_cycle_research),
        ("t1_03_existing_tabs_preserved_and_cycle_tab_activation", t1_03_existing_tabs_preserved_and_cycle_tab_activation),
        ("t1_04_disclaimer_banner_and_live_macro_badges", t1_04_disclaimer_banner_and_live_macro_badges),
        ("t1_05_simulator_kpis_present_and_match_contract", t1_05_simulator_kpis_present_and_match_contract),
        ("t1_06_simulator_tier_bar_shows_four_tiers", t1_06_simulator_tier_bar_shows_four_tiers),
        ("t1_07_simulator_signal_counts_match_snapshot", t1_07_simulator_signal_counts_match_snapshot),
        ("t1_08_historical_timeline_svg_and_table_fallback", t1_08_historical_timeline_svg_and_table_fallback),
        ("t1_09_scatter_svg_renders_11_interactive_nodes", t1_09_scatter_svg_renders_11_interactive_nodes),
        ("t1_10_scatter_click_updates_spotlight_and_syncs", t1_10_scatter_click_updates_spotlight_and_syncs),
        ("t1_11_rebound_table_renders_11_rows_and_svg_bars", t1_11_rebound_table_renders_11_rows_and_svg_bars),
        ("t1_12_rebound_table_sorting_and_aria_sort", t1_12_rebound_table_sorting_and_aria_sort),
        ("t1_13_rebound_table_tier_filter_chips", t1_13_rebound_table_tier_filter_chips),
        ("t1_14_roadmap_4_phases_and_milestones", t1_14_roadmap_4_phases_and_milestones),
        ("t1_15_roadmap_action_jumps_to_tabs", t1_15_roadmap_action_jumps_to_tabs),
        ("t1_16_coin_cards_11_non_exclusive_and_valid_summary", t1_16_coin_cards_11_non_exclusive_and_valid_summary),
        ("t1_17_coin_cards_toggle_all_syncs_aria_expanded", t1_17_coin_cards_toggle_all_syncs_aria_expanded),
        ("t1_18_cross_tab_jump_cycle_from_tech_tab", t1_18_cross_tab_jump_cycle_from_tech_tab),
        ("t1_19_quickbuy_dialog_launch_from_cycle_tab", t1_19_quickbuy_dialog_launch_from_cycle_tab),
        ("t1_20_binance_spot_url_format_in_cycle_tab", t1_20_binance_spot_url_format_in_cycle_tab),
        ("t1_21_cross_tab_jump_tech_and_tp_from_spotlight", t1_21_cross_tab_jump_tech_and_tp_from_spotlight),
        ("t1_22_scenario_and_entry_controls_defaults", t1_22_scenario_and_entry_controls_defaults),
        ("t1_23_telegram_preview_daily_weekly_monthly_cycle_content", t1_23_telegram_preview_daily_weekly_monthly_cycle_content),
        ("t1_24_telegram_preview_zero_overflow_mobile_and_desktop", t1_24_telegram_preview_zero_overflow_mobile_and_desktop),
    ],
    2: [
        ("t2_01_scenario_switching_strictly_monotonic", t2_01_scenario_switching_strictly_monotonic),
        ("t2_02_entry_basis_blended_boosts_multiple", t2_02_entry_basis_blended_boosts_multiple),
        ("t2_03_mode_switch_4060_to_9alt_recalculates_and_ghosts", t2_03_mode_switch_4060_to_9alt_recalculates_and_ghosts),
        ("t2_04_zero_capital_boundary", t2_04_zero_capital_boundary),
        ("t2_05_extreme_capital_50b_boundary", t2_05_extreme_capital_50b_boundary),
        ("t2_06_custom_weights_sum_zero_guard", t2_06_custom_weights_sum_zero_guard),
        ("t2_07_custom_weights_sum_not_100_warning", t2_07_custom_weights_sum_not_100_warning),
        ("t2_08_mocked_snapshot_404_fallback", t2_08_mocked_snapshot_404_fallback),
        ("t2_09_mocked_cycle_research_404_graceful_degradation", t2_09_mocked_cycle_research_404_graceful_degradation),
        ("t2_10_mocked_zero_and_null_coin_price_guard", t2_10_mocked_zero_and_null_coin_price_guard),
        ("t2_11_mocked_price_above_prior_cycle_peak", t2_11_mocked_price_above_prior_cycle_peak),
        ("t2_12_empty_filter_state_and_reset", t2_12_empty_filter_state_and_reset),
        ("t2_13_deep_link_valid_tab_and_coin", t2_13_deep_link_valid_tab_and_coin),
        ("t2_14_deep_link_invalid_params_recovery", t2_14_deep_link_invalid_params_recovery),
        ("t2_15_keyboard_only_navigation_tabs_and_scatter", t2_15_keyboard_only_navigation_tabs_and_scatter),
        ("t2_16_theme_toggle_light_and_dark_contrast", t2_16_theme_toggle_light_and_dark_contrast),
        ("t2_17_responsive_zero_overflow_mobile_375", t2_17_responsive_zero_overflow_mobile_375),
        ("t2_18_responsive_zero_overflow_desktop_1440", t2_18_responsive_zero_overflow_desktop_1440),
        ("t2_19_telegram_deeplink_mobile_375_cycle_and_coin", t2_19_telegram_deeplink_mobile_375_cycle_and_coin),
    ],
    3: [
        ("t3_01_9alt_blended_bull_localstorage_persistence", t3_01_9alt_blended_bull_localstorage_persistence),
        ("t3_02_filter_sort_scatter_spotlight_card_sync", t3_02_filter_sort_scatter_spotlight_card_sync),
        ("t3_03_quickbuy_trade_personal_multiple_and_ledger_delete", t3_03_quickbuy_trade_personal_multiple_and_ledger_delete),
        ("t3_04_theme_mobile_expand_all_overflow_check", t3_04_theme_mobile_expand_all_overflow_check),
        ("t3_05_cross_tab_round_trip_tech_cycle_tp", t3_05_cross_tab_round_trip_tech_cycle_tp),
        ("t3_06_capital_and_fx_change_syncs_cycle_simulator", t3_06_capital_and_fx_change_syncs_cycle_simulator),
        ("t3_07_corrupted_localstorage_enum_sanitization", t3_07_corrupted_localstorage_enum_sanitization),
        ("t3_08_deploy_pages_yml_site_parity", t3_08_deploy_pages_yml_site_parity),
        ("t3_09_telegram_preview_syncs_with_mode_and_capital_changes", t3_09_telegram_preview_syncs_with_mode_and_capital_changes),
    ],
    4: [
        ("t4_01_new_vn_investor_mobile_10x_evaluation", t4_01_new_vn_investor_mobile_10x_evaluation),
        ("t4_02_active_accumulator_tech_to_cycle_to_quickbuy_to_portfolio", t4_02_active_accumulator_tech_to_cycle_to_quickbuy_to_portfolio),
        ("t4_03_strategist_scenario_mcap_realized_tp_to_ladder", t4_03_strategist_scenario_mcap_realized_tp_to_ladder),
        ("t4_04_keyboard_only_dark_mode_full_tour", t4_04_keyboard_only_dark_mode_full_tour),
        ("t4_05_offline_stale_snapshot_github_pages_resilience", t4_05_offline_stale_snapshot_github_pages_resilience),
        ("t4_06_telegram_first_mobile_user_preview_to_companion_cycle", t4_06_telegram_first_mobile_user_preview_to_companion_cycle),
    ],
}

TIER_TITLES: dict[int, str] = {
    1: "Tier 1 — Feature Coverage (F1–F9 Happy Paths)",
    2: "Tier 2 — Boundary, Error & Corner Cases",
    3: "Tier 3 — Cross-Feature Pairwise Interactions",
    4: "Tier 4 — Real-World User Application Workloads",
}


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_e2e.py",
        description="Standalone 4-tier opaque-box Playwright E2E test suite for crypto-cycle-tracker.",
    )
    parser.add_argument(
        "--tier",
        choices=["1", "2", "3", "4", "all"],
        default="all",
        help="Which test tier to execute (1, 2, 3, 4, or all). Default: all.",
    )
    parser.add_argument(
        "--filter",
        default="",
        help="Optional substring filter to run only matching test names.",
    )
    parser.add_argument(
        "--timeout-ms",
        type=int,
        default=15000,
        help="Default Playwright locator/navigation timeout in milliseconds (default: 15000).",
    )
    parser.add_argument(
        "--fail-fast",
        action="store_true",
        help="Stop immediately on first failing test.",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Print full stack traces on failures and HTTP server access logs.",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="List all selected tests without launching a browser.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    selected_tiers = [1, 2, 3, 4] if args.tier == "all" else [int(args.tier)]
    plan: list[tuple[int, str, Callable[[RunEnv], None]]] = []
    for t_num in selected_tiers:
        for name, fn in TIERS[t_num]:
            if args.filter and args.filter.lower() not in name.lower():
                continue
            plan.append((t_num, name, fn))

    if args.list:
        for t_num in selected_tiers:
            t_items = [name for num, name, _ in plan if num == t_num]
            print(f"{TIER_TITLES[t_num]} ({len(t_items)} tests)")
            for name in t_items:
                print(f"  - {name}")
        print(f"Total: {len(plan)} tests")
        return 0

    if not plan:
        print("ERROR: No tests matched selection.", file=sys.stderr)
        return 1

    if not os.path.exists(CHROME_EXECUTABLE):
        print(f"ERROR: Chrome executable not found at {CHROME_EXECUTABLE}", file=sys.stderr)
        return 1

    from playwright.sync_api import sync_playwright

    tier_stats: dict[int, dict[str, int]] = {t: {"passed": 0, "failed": 0} for t in selected_tiers}
    failures: list[tuple[int, str, str]] = []
    suite_start = time.monotonic()

    with EphemeralStaticServer(REPO_ROOT, verbose=args.verbose) as srv:
        print(f"E2E Server: {srv.base_url} (serving {REPO_ROOT})")
        print(f"Browser:    {CHROME_EXECUTABLE} (headless)")
        print(f"Selected:   --tier {args.tier} ({len(plan)} tests)")

        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=CHROME_EXECUTABLE, headless=True)
            env = RunEnv(browser=browser, base_url=srv.base_url, timeout_ms=args.timeout_ms, verbose=args.verbose)
            try:
                current_tier = None
                stop = False
                for t_num, name, fn in plan:
                    if stop:
                        break
                    if t_num != current_tier:
                        current_tier = t_num
                        print(f"\n=== {TIER_TITLES[t_num]} ===")
                    t0 = time.monotonic()
                    try:
                        fn(env)
                        dt = time.monotonic() - t0
                        tier_stats[t_num]["passed"] += 1
                        print(f"  [PASS] {name} ({dt:.2f}s)")
                    except Exception as exc:
                        dt = time.monotonic() - t0
                        tier_stats[t_num]["failed"] += 1
                        err_summary = f"{type(exc).__name__}: {exc}"
                        failures.append((t_num, name, err_summary))
                        print(f"  [FAIL] {name} ({dt:.2f}s) -> {err_summary}")
                        if args.verbose:
                            traceback.print_exc()
                        if args.fail_fast:
                            stop = True
            finally:
                browser.close()

    total_passed = sum(s["passed"] for s in tier_stats.values())
    total_failed = sum(s["failed"] for s in tier_stats.values())
    total_run = total_passed + total_failed
    elapsed = time.monotonic() - suite_start

    print("\n================ E2E SUMMARY ================")
    for t_num in selected_tiers:
        s = tier_stats[t_num]
        status = "PASS" if s["failed"] == 0 else "FAIL"
        print(f"  Tier {t_num}: {s['passed']}/{s['passed'] + s['failed']} passed [{status}]")
    print(f"  TOTAL:  {total_passed}/{total_run} passed, {total_failed} failed in {elapsed:.2f}s")
    print("=============================================")

    if failures:
        print("\nFailed tests:")
        for t_num, name, msg in failures:
            print(f"  - [Tier {t_num}] {name}: {msg}")
        return 1

    return 0 if total_run > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
