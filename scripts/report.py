#!/usr/bin/env python3
"""
Automated Daily / Weekly / Monthly Crypto Cycle Report Generator & Telegram Sender.
Zero third-party dependencies (Python 3.12 stdlib only) for fast, reliable GitHub Actions runs.
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT_DIR / "config" / "portfolio.json"
ICT = dt.timezone(dt.timedelta(hours=7))

COINGECKO_MARKETS_URL = (
    "https://api.coingecko.com/api/v3/coins/markets"
    "?vs_currency=usd&ids={ids}&price_change_percentage=24h,7d,30d"
)
COINGECKO_GLOBAL_URL = "https://api.coingecko.com/api/v3/global"
FNG_URL = "https://api.alternative.me/fng/?limit=2"
COINPAPRIKA_TICKERS = {
    "BTC": "btc-bitcoin",
    "ETH": "eth-ethereum",
    "SOL": "sol-solana",
    "LINK": "link-chainlink",
    "HYPE": "hype-hyperliquid",
    "XRP": "xrp-xrp",
    "SUI": "sui-sui",
    "NEAR": "near-near-protocol",
    "HBAR": "hbar-hedera-hashgraph",
    "RAY": "ray-raydium",
    "ZEC": "zec-zcash",
}


def http_get_json(url: str, timeout: int = 15) -> Any:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "crypto-cycle-tracker/1.0 (GitHub Actions)",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def load_config(config_path: Path = CONFIG_PATH) -> dict[str, Any]:
    with config_path.open("r", encoding="utf-8") as f:
        cfg = json.load(f)

    override_raw = os.environ.get("PORTFOLIO_OVERRIDE_JSON", "").strip()
    if override_raw:
        try:
            override = json.loads(override_raw)
            if isinstance(override, dict):
                if "meta" in override and isinstance(override["meta"], dict):
                    cfg["meta"].update(override["meta"])
                if "assets" in override and isinstance(override["assets"], list):
                    override_map = {a.get("symbol"): a for a in override["assets"] if a.get("symbol")}
                    for asset in cfg["assets"]:
                        sym = asset["symbol"]
                        if sym in override_map:
                            for k in ("weight4060", "weight9Alt", "avgEntryUsd", "holdingQty", "buyZones"):
                                if k in override_map[sym]:
                                    asset[k] = override_map[sym][k]
        except json.JSONDecodeError as exc:
            print(f"[WARN] Invalid PORTFOLIO_OVERRIDE_JSON secret, using default config: {exc}", file=sys.stderr)
    return cfg


def fetch_market_data(assets: list[dict[str, Any]]) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Fetch live prices (USD), 24h/7d/30d changes, global BTC.D, and Fear & Greed."""
    ids = ",".join(a["coingeckoId"] for a in assets)
    prices: dict[str, dict[str, Any]] = {}
    id_to_sym = {a["coingeckoId"]: a["symbol"] for a in assets}

    # Primary: CoinGecko /coins/markets
    try:
        rows = http_get_json(COINGECKO_MARKETS_URL.format(ids=urllib.parse.quote(ids)))
        for row in rows:
            sym = id_to_sym.get(row.get("id"))
            if not sym:
                continue
            prices[sym] = {
                "price": float(row.get("current_price") or 0),
                "change24h": float(row.get("price_change_percentage_24h_in_currency") or row.get("price_change_percentage_24h") or 0),
                "change7d": float(row.get("price_change_percentage_7d_in_currency") or 0),
                "change30d": float(row.get("price_change_percentage_30d_in_currency") or 0),
                "mcap": float(row.get("market_cap") or 0),
                "source": "CoinGecko",
            }
    except Exception as exc:
        print(f"[WARN] CoinGecko /markets failed ({exc}); trying CoinPaprika fallback...", file=sys.stderr)

    # Fallback per missing symbol via CoinPaprika
    for asset in assets:
        sym = asset["symbol"]
        if sym in prices and prices[sym]["price"] > 0:
            continue
        cp_id = COINPAPRIKA_TICKERS.get(sym)
        if cp_id:
            try:
                data = http_get_json(f"https://api.coinpaprika.com/v1/tickers/{cp_id}", timeout=10)
                q = data.get("quotes", {}).get("USD", {})
                if q.get("price"):
                    prices[sym] = {
                        "price": float(q["price"]),
                        "change24h": float(q.get("percent_change_24h") or 0),
                        "change7d": float(q.get("percent_change_7d") or 0),
                        "change30d": float(q.get("percent_change_30d") or 0),
                        "mcap": float(q.get("market_cap") or 0),
                        "source": "CoinPaprika",
                    }
                    continue
            except Exception as exc:
                print(f"[WARN] CoinPaprika fallback failed for {sym}: {exc}", file=sys.stderr)
        # Last-resort fallback to config reference price (clearly marked stale)
        prices[sym] = {
            "price": float(asset["refPriceUsd"]),
            "change24h": 0.0,
            "change7d": 0.0,
            "change30d": 0.0,
            "mcap": 0.0,
            "source": "Ref(Offline)",
        }

    # Global metrics (BTC.D, Total MCap) & Fear & Greed
    macro: dict[str, Any] = {"btcDominance": None, "totalMcapUsd": None, "fngValue": None, "fngClass": None}
    try:
        g = http_get_json(COINGECKO_GLOBAL_URL, timeout=10).get("data", {})
        macro["btcDominance"] = g.get("market_cap_percentage", {}).get("btc")
        macro["totalMcapUsd"] = g.get("total_market_cap", {}).get("usd")
    except Exception as exc:
        print(f"[WARN] Global market fetch failed: {exc}", file=sys.stderr)

    try:
        fng = http_get_json(FNG_URL, timeout=10).get("data", [])
        if fng:
            macro["fngValue"] = int(fng[0]["value"])
            macro["fngClass"] = fng[0]["value_classification"]
    except Exception as exc:
        print(f"[WARN] Fear & Greed fetch failed: {exc}", file=sys.stderr)

    return prices, macro


def fmt_usd(price: float) -> str:
    if price >= 1000:
        return f"${price:,.0f}"
    if price >= 10:
        return f"${price:,.2f}"
    if price >= 0.5:
        return f"${price:,.3f}"
    return f"${price:,.4f}"


def fmt_pct(val: float) -> str:
    sign = "+" if val >= 0 else ""
    return f"{sign}{val:.1f}%"


def fmt_vnd_trieu(vnd: float) -> str:
    return f"{vnd / 1_000_000:,.1f} tr VND"


def classify_buy_zone(price: float, zones: dict[str, float]) -> str | None:
    if price <= zones["deep"]:
        return "🔴 VÙNG 3 (Chiết khấu sâu / Capitulation)"
    if price <= zones["main"]:
        return "🟠 VÙNG 2 (Tích lũy chính)"
    if price <= zones["probe"]:
        return "🟡 VÙNG 1 (Thăm dò)"
    return None


def get_active_btc_tranche(btc_price: float, tranches: list[dict[str, Any]]) -> str:
    for t in tranches:
        bmin, bmax = t.get("btcMin"), t.get("btcMax")
        if bmin is None or bmax is None:
            continue
        if bmin <= btc_price <= bmax:
            return f"{t['name']} ({t['pct']}% vốn)"
    if btc_price > 48000:
        return "Ngoài vùng mua 2027 (> $48,000 — kiên nhẫn chờ hoặc giữ hàng)"
    return "Đợt 4 — Capitulation (< $30,000)"


def compute_portfolio_status(cfg: dict[str, Any], prices: dict[str, dict[str, Any]]) -> dict[str, Any]:
    mode = cfg["meta"].get("mode", "4060")
    fx = float(cfg["meta"].get("fxVndPerUsd", 25500))
    total_cost_vnd = 0.0
    total_val_vnd = 0.0
    rebalance_alerts: list[str] = []
    tp_alerts: list[str] = []
    zone_hits: list[str] = []

    asset_values: dict[str, float] = {}
    for a in cfg["assets"]:
        sym = a["symbol"]
        w = a["weight4060"] if mode == "4060" else a["weight9Alt"]
        p = prices[sym]["price"]
        qty = float(a.get("holdingQty") or 0)
        entry = float(a.get("avgEntryUsd") or 0)

        if w > 0:
            z = classify_buy_zone(p, a["buyZones"])
            if z:
                zone_hits.append(f"• <b>{sym}</b> ({fmt_usd(p)}): {z}")

        if qty > 0 and entry > 0:
            val_vnd = qty * p * fx
            cost_vnd = qty * entry * fx
            total_val_vnd += val_vnd
            total_cost_vnd += cost_vnd
            asset_values[sym] = val_vnd
            mult = p / entry
            for m, sell_p in zip(a["tpMultiples"], a["tpSellPcts"]):
                if mult >= m:
                    tp_alerts.append(
                        f"🎯 <b>{sym}</b> đạt <b>{mult:.2f}x</b> (vượt mốc x{m} → xem xét chốt {sell_p}%)"
                    )
                    break

    if total_val_vnd > 0:
        for a in cfg["assets"]:
            sym = a["symbol"]
            target_w = (a["weight4060"] if mode == "4060" else a["weight9Alt"]) / 100.0
            actual_w = asset_values.get(sym, 0.0) / total_val_vnd
            drift = (actual_w - target_w) * 100.0
            if abs(drift) >= 5.0:
                direction = "VƯỢT" if drift > 0 else "THIẾU"
                rebalance_alerts.append(
                    f"⚖️ <b>{sym}</b>: Thực tế {actual_w*100:.1f}% vs Mục tiêu {target_w*100:.1f}% ({direction} {abs(drift):.1f}%)"
                )

    return {
        "hasHoldings": total_val_vnd > 0,
        "totalCostVnd": total_cost_vnd,
        "totalValVnd": total_val_vnd,
        "pnlVnd": total_val_vnd - total_cost_vnd,
        "pnlPct": ((total_val_vnd - total_cost_vnd) / total_cost_vnd * 100.0) if total_cost_vnd > 0 else 0.0,
        "zoneHits": zone_hits,
        "tpAlerts": tp_alerts,
        "rebalanceAlerts": rebalance_alerts,
    }


def build_report(report_type: str, cfg: dict[str, Any], prices: dict[str, dict[str, Any]], macro: dict[str, Any], now: dt.datetime | None = None) -> str:
    now = now or dt.datetime.now(ICT)
    date_str = now.strftime("%d/%m/%Y %H:%M ICT")
    meta = cfg["meta"]
    btc_p = prices["BTC"]["price"]
    eth_p = prices["ETH"]["price"]
    btc_ath = float(meta.get("btcAthUsd", 126080))
    dd_ath = (1.0 - btc_p / btc_ath) * 100.0
    eth_btc = eth_p / btc_p if btc_p > 0 else 0.0
    tranche_status = get_active_btc_tranche(btc_p, cfg["tranches"])
    port = compute_portfolio_status(cfg, prices)

    titles = {
        "daily": "📊 BÁO CÁO CRYPTO HẰNG NGÀY",
        "weekly": "📈 BÁO CÁO TỔNG KẾT CRYPTO TUẦN",
        "monthly": "🗓️ BÁO CÁO CHU KỲ &amp; PHÁP LÝ THÁNG",
    }
    header = titles.get(report_type, titles["daily"])
    lines: list[str] = [
        f"<b>{header}</b>",
        f"🕒 <i>{date_str}</i> | Chế độ: <code>{'40/60 Chuẩn' if meta.get('mode') == '4060' else '100% 9 Altcoin'}</code>",
        "",
        "<b>1. TỔNG QUAN THỊ TRƯỜNG</b>",
        f"• <b>BTC</b>: <code>{fmt_usd(btc_p)}</code> ({fmt_pct(prices['BTC']['change24h'])} 24h | {fmt_pct(prices['BTC']['change7d'])} 7d) | Cách ATH: <b>-{dd_ath:.1f}%</b>",
        f"• <b>ETH</b>: <code>{fmt_usd(eth_p)}</code> ({fmt_pct(prices['ETH']['change24h'])} 24h | ETH/BTC: <code>{eth_btc:.5f}</code>)",
    ]

    if macro.get("btcDominance") is not None:
        mcap_t = (macro["totalMcapUsd"] or 0) / 1e12
        lines.append(f"• Vốn hóa toàn thị trường: <b>${mcap_t:.2f}T</b> | BTC.D: <b>{macro['btcDominance']:.1f}%</b>")
    if macro.get("fngValue") is not None:
        lines.append(f"• Tâm lý (Fear &amp; Greed): <b>{macro['fngValue']}/100 ({html.escape(str(macro['fngClass']))})</b>")
    lines.append(f"• Vùng Value Averaging BTC: <b>{html.escape(tranche_status)}</b>")

    # Asset price table
    lines.append("")
    if report_type == "daily":
        lines.append("<b>2. BẢNG GIÁ 9 ALTCOIN TRỌNG TÂM (24H)</b>")
        for a in cfg["assets"]:
            if a["tier"] == "Core":
                continue
            s = a["symbol"]
            p = prices[s]
            icon = "🟢" if p["change24h"] >= 0 else "🔻"
            lines.append(f"{icon} <b>{s:4s}</b>: <code>{fmt_usd(p['price'])}</code> ({fmt_pct(p['change24h'])})")
    elif report_type == "weekly":
        lines.append("<b>2. HIỆU SUẤT 7 NGÀY — 9 ALTCOIN TRỌNG TÂM</b>")
        alts = [a for a in cfg["assets"] if a["tier"] != "Core"]
        alts_sorted = sorted(alts, key=lambda x: prices[x["symbol"]]["change7d"], reverse=True)
        for a in alts_sorted:
            s = a["symbol"]
            p = prices[s]
            icon = "🟢" if p["change7d"] >= 0 else "🔻"
            lines.append(f"{icon} <b>{s:4s}</b>: <code>{fmt_usd(p['price'])}</code> | 7d: <b>{fmt_pct(p['change7d'])}</b> (24h: {fmt_pct(p['change24h'])})")
    else:
        lines.append("<b>2. HIỆU SUẤT 30 NGÀY &amp; TRẠNG THÁI CHU KỲ</b>")
        for a in cfg["assets"]:
            s = a["symbol"]
            p = prices[s]
            icon = "🟢" if p["change30d"] >= 0 else "🔻"
            lines.append(f"{icon} <b>{s:4s}</b>: <code>{fmt_usd(p['price'])}</code> | 30d: <b>{fmt_pct(p['change30d'])}</b> | 7d: {fmt_pct(p['change7d'])}")

    # Buy zone alerts
    lines.append("")
    lines.append("<b>3. TÍN HIỆU VÙNG GIẢI NGÂN (VALUE AVERAGING)</b>")
    if port["zoneHits"]:
        lines.extend(port["zoneHits"])
    else:
        lines.append("• Hiện chưa có mã nào nằm trong vùng chiết khấu mua mới.")

    # Personal holdings & PnL / Rebalancing / Take-Profit (if populated)
    if port["hasHoldings"]:
        lines.append("")
        lines.append("<b>4. TÌNH TRẠNG DANH MỤC THỰC TẾ</b>")
        lines.append(
            f"• Vốn đã giải ngân: <b>{fmt_vnd_trieu(port['totalCostVnd'])}</b> → Giá trị hiện tại: <b>{fmt_vnd_trieu(port['totalValVnd'])}</b> "
            f"(<b>{fmt_pct(port['pnlPct'])}</b>)"
        )
        if port["tpAlerts"]:
            lines.extend(port["tpAlerts"])
        if port["rebalanceAlerts"]:
            lines.extend(port["rebalanceAlerts"])
        elif report_type in ("weekly", "monthly"):
            lines.append("• Tỷ trọng thực tế đang nằm trong biên độ ổn định (&lt; 5% lệch).")

    # Weekly & Monthly strategic checklists
    if report_type == "weekly":
        lines.extend([
            "",
            "<b>📌 LƯU Ý QUẢN TRỊ RỦI RO TUẦN NÀY</b>",
            "• <b>HYPE</b>: Theo dõi áp lực cung sau các kỳ unlock, không FOMO đuổi &gt; $65.",
            "• <b>SOL + RAY</b>: Kiểm tra tổng tỷ trọng hệ Solana không vượt 15% (chế độ 40/60).",
            "• <b>ZEC</b>: Chỉ cân nhắc nếu chiết khấu sâu &lt; $480 và theo dõi tính hợp pháp niêm yết tại VN.",
            "• <b>SUI</b>: Ưu tiên mua sau ngày unlock token định kỳ hàng tháng.",
        ])

    if report_type == "monthly":
        lines.extend([
            "",
            "<b>🏛️ RÀ SOÁT PHÁP LÝ VIỆT NAM &amp; BẢO MẬT THÁNG NÀY</b>",
            "• Kiểm tra thông báo Bộ Tài chính: Sàn giao dịch tài sản mã hóa thí điểm đầu tiên đã được cấp phép chưa? (Kích hoạt mốc chuyển tiếp <b>6 tháng</b> theo NQ 05/2025 &amp; NĐ 284/2026).",
            "• Rà soát hạn <b>Time-based Fallback (30/09/2027)</b>: Nếu các đợt chiết khấu sâu chưa khớp trước Q4/2027, chuyển tiền dự phòng sang DCA đều trước Halving 04/2028.",
            "• Kiểm tra 4 chỉ báo đỉnh chu kỳ (MVRV Z-Score, Fear &amp; Greed &gt; 85 kéo dài, Retail FOMO, nến tuần thủng EMA 21).",
            "• Đối chiếu sao kê ngân hàng &amp; cập nhật đầy đủ tab <code>Nhat_Ky_Giao_Dich</code>.",
        ])

    sheets_url = meta.get("googleSheetsUrl")
    if sheets_url:
        lines.extend([
            "",
            f"🔗 <a href=\"{html.escape(sheets_url)}\">Mở Google Sheets theo dõi danh mục</a>",
        ])

    lines.append("<i>⚠️ Báo cáo tự động phục vụ theo dõi kỷ luật cá nhân — không phải lời khuyên đầu tư.</i>")
    return "\n".join(lines)


def send_telegram_message(token: str, chat_id: str, html_text: str) -> None:
    """Send HTML message via Telegram Bot API, splitting cleanly if > 3900 chars."""
    chunks: list[str] = []
    current: list[str] = []
    cur_len = 0
    for line in html_text.splitlines():
        if cur_len + len(line) + 1 > 3900 and current:
            chunks.append("\n".join(current))
            current = [line]
            cur_len = len(line)
        else:
            current.append(line)
            cur_len += len(line) + 1
    if current:
        chunks.append("\n".join(current))

    api_url = f"https://api.telegram.org/bot{token}/sendMessage"
    for idx, chunk in enumerate(chunks, start=1):
        payload = json.dumps(
            {
                "chat_id": chat_id,
                "text": chunk,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            api_url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                if not body.get("ok"):
                    raise RuntimeError(f"Telegram API returned ok=false: {body}")
                print(f"[OK] Sent Telegram chunk {idx}/{len(chunks)} (message_id={body['result']['message_id']})")
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Telegram HTTP {exc.code}: {err_body}") from exc


def already_sent_today_on_schedule(
    workflow_file: str,
    repo: str,
    token: str,
    current_run_id: str = "",
    now: dt.datetime | None = None,
) -> bool:
    """Return True if another scheduled run of workflow_file already succeeded today (ICT)."""
    if not workflow_file or not repo or not token:
        return False
    now = now or dt.datetime.now(ICT)
    today_ict = now.date()
    url = (
        f"https://api.github.com/repos/{repo}/actions/workflows/"
        f"{urllib.parse.quote(workflow_file)}/runs?event=schedule&status=success&per_page=10"
    )
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "crypto-cycle-tracker/1.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        for run in data.get("workflow_runs", []):
            if str(run.get("id", "")) == str(current_run_id):
                continue
            created = run.get("created_at")
            if not created:
                continue
            created_dt = dt.datetime.fromisoformat(created.replace("Z", "+00:00")).astimezone(ICT)
            if created_dt.date() == today_ict:
                return True
    except Exception as exc:
        print(f"[WARN] Dedupe check skipped ({exc}); proceeding to send.", file=sys.stderr)
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Crypto Cycle Telegram Report Generator")
    parser.add_argument("--type", choices=["daily", "weekly", "monthly"], default="daily")
    parser.add_argument("--dry-run", action="store_true", help="Print report to stdout without calling Telegram API")
    parser.add_argument(
        "--dedupe-workflow",
        default="",
        help="Workflow filename (e.g. daily-report.yml) to skip backup schedule runs if already sent today (ICT)",
    )
    args = parser.parse_args()

    if (
        not args.dry_run
        and args.dedupe_workflow
        and os.environ.get("GITHUB_EVENT_NAME") == "schedule"
    ):
        if already_sent_today_on_schedule(
            workflow_file=args.dedupe_workflow,
            repo=os.environ.get("GITHUB_REPOSITORY", ""),
            token=os.environ.get("GITHUB_TOKEN", ""),
            current_run_id=os.environ.get("GITHUB_RUN_ID", ""),
        ):
            print(f"[INFO] {args.dedupe_workflow} already succeeded today (ICT). Skipping backup slot.")
            return 0

    cfg = load_config()
    prices, macro = fetch_market_data(cfg["assets"])
    report_html = build_report(args.type, cfg, prices, macro)

    if args.dry_run:
        print(report_html)
        return 0

    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        print(
            "[ERROR] Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID secret.\n"
            "Add both in GitHub Repo -> Settings -> Secrets and variables -> Actions.",
            file=sys.stderr,
        )
        print("\n--- Preview of generated report ---\n")
        print(report_html)
        return 1

    send_telegram_message(token, chat_id, report_html)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
