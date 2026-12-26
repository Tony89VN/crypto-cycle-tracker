/**
 * Native Telegram Bot Webhook running 24/7 on Cloudflare Workers (Free Tier).
 * Zero Mini App (web_app) popups — 100% full-width native Telegram chat UI.
 * Private trades live exclusively inside Cloudflare KV (`TRADES_KV`).
 */

const DEFAULT_SYMBOLS = [
  "BTC", "ETH", "SOL", "LINK",
  "HYPE", "XRP", "SUI", "NEAR",
  "HBAR", "RAY", "ZEC",
];

const DEFAULT_GITHUB_RAW_BASE = "https://raw.githubusercontent.com/Tony89VN/crypto-cycle-tracker/main";
const DEFAULT_EXCHANGE_TMPL = "https://app.binance.com/vi/trade/{SYMBOL}_USDT?type=spot";
const OKX_TICKER_BASE = "https://www.okx.com/api/v5/market/ticker?instId=";
const CACHE_TTL_MS = 60_000;
const PENDING_TTL_SEC = 1800;

export const BOT_COMMANDS = [
  { command: "nhap", description: "Nhập lệnh mua/bán coin (VD: 100 60)" },
  { command: "danhmuc", description: "Xem danh mục & lãi/lỗ thực tế" },
  { command: "baocao", description: "Xem báo cáo thị trường 1D/4H mới nhất" },
  { command: "chuky", description: "Đánh giá tiềm năng bật tăng chu kỳ" },
  { command: "va", description: "Kế hoạch giải ngân 5 đợt VA" },
  { command: "chotloi", description: "Thang chốt lời 5 bậc" },
  { command: "bieudo", description: "Hướng dẫn nhận biểu đồ EMA/MA/Volume" },
  { command: "von", description: "Cập nhật tổng vốn VND (VD: /von 500tr)" },
  { command: "xoa", description: "Xóa lệnh vừa nhập gần nhất" },
  { command: "huy", description: "Hủy thao tác đang nhập" },
];

const FALLBACK_ASSETS = DEFAULT_SYMBOLS.map((sym) => ({
  symbol: sym,
  tier: sym === "BTC" || sym === "ETH" ? "Core" : (["SOL", "LINK", "HYPE", "XRP"].includes(sym) ? "Large-Cap" : "Mid-Cap"),
  weight4060: 0,
  weight9Alt: 0,
  buyZones: { probe: 0, main: 0, deep: 0 },
  tpMultiples: [2, 4, 7, 12, 18],
  tpSellPcts: [25, 25, 20, 20, 10],
}));

const FALLBACK_TRANCHES = [
  { id: 1, name: "Đợt 1 — Thăm dò", btcMin: 44000, btcMax: 48000, pct: 15 },
  { id: 2, name: "Đợt 2 — Chiết khấu TB", btcMin: 38000, btcMax: 42000, pct: 20 },
  { id: 3, name: "Đợt 3 — Chiết khấu sâu", btcMin: 32000, btcMax: 36000, pct: 25 },
  { id: 4, name: "Đợt 4 — Capitulation", btcMin: 0, btcMax: 30000, pct: 25 },
  { id: 5, name: "Đợt 5 — Dự phòng / Fallback", btcMin: null, btcMax: null, pct: 15 },
];

let memCache = { ts: 0, data: null };

export function escHtml(s) {
  return String(s ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");
}

export function fmtUsd(price) {
  const p = Number(price);
  if (!Number.isFinite(p) || p <= 0) return "--";
  if (p >= 1000) return `$${Math.round(p).toLocaleString("en-US")}`;
  if (p >= 10) return `$${p.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  if (p >= 0.5) return `$${p.toLocaleString("en-US", { minimumFractionDigits: 3, maximumFractionDigits: 3 })}`;
  return `$${p.toLocaleString("en-US", { minimumFractionDigits: 4, maximumFractionDigits: 4 })}`;
}

export function fmtQty(q) {
  const v = Number(q);
  if (!Number.isFinite(v) || v <= 0) return "0";
  const fixed = v >= 1 ? v.toFixed(4) : v.toFixed(6);
  return fixed.replace(/\.?0+$/, "");
}

export function fmtTrieu(vnd) {
  const v = Number(vnd) || 0;
  return `${(v / 1_000_000).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} tr VND`;
}

export function fmtPct(val) {
  const v = Number(val) || 0;
  return `${v >= 0 ? "+" : ""}${v.toFixed(1)}%`;
}

export function timingSafeEqualStr(a, b) {
  if (typeof a !== "string" || typeof b !== "string" || a.length === 0 || b.length === 0) return false;
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) {
    diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  }
  return diff === 0;
}

export function createMemoryKv() {
  const map = new Map();
  return {
    async get(key, type) {
      if (!map.has(key)) return null;
      const val = map.get(key);
      return type === "json" ? JSON.parse(val) : val;
    },
    async put(key, value) {
      map.set(key, typeof value === "string" ? value : JSON.stringify(value));
    },
    async delete(key) {
      map.delete(key);
    },
  };
}

function normalizeNumberToken(raw) {
  let s = String(raw || "").trim();
  // Remove currency symbols/suffixes handled separately
  s = s.replace(/\s+/g, "");
  // Vietnamese thousand separators: 5.000.000 -> 5000000
  if (/^\d{1,3}(\.\d{3})+$/.test(s)) return Number(s.replaceAll(".", ""));
  // English thousand separators: 5,000,000 or 1,234.56
  if (/^\d{1,3}(,\d{3})+(\.\d+)?$/.test(s)) return Number(s.replaceAll(",", ""));
  // Comma decimal: 2,24 or 117,5
  if (/^\d+,\d+$/.test(s)) return Number(s.replace(",", "."));
  const n = Number(s);
  return Number.isFinite(n) ? n : NaN;
}

function parseAmountToken(raw) {
  const s = raw.trim().toLowerCase();
  // Shorthand like 3tr5 -> 3.5 triệu VND
  const sh = /^(\d+)tr(\d+)$/.exec(s);
  if (sh) {
    const val = Number(`${sh[1]}.${sh[2]}`) * 1_000_000;
    return { amount: val, currency: "VND", explicit: true };
  }
  // Millions: 5tr, 3.5triệu, 3,5trieu
  const tr = /^([\d.,]+)(?:tr|triệu|trieu|m)$/.exec(s);
  if (tr) {
    const n = normalizeNumberToken(tr[1]);
    if (Number.isFinite(n) && n > 0) return { amount: n * 1_000_000, currency: "VND", explicit: true };
    return null;
  }
  // Explicit VND
  const vnd = /^([\d.,]+)(?:vnd|vnđ|đ|d)$/.exec(s);
  if (vnd) {
    const n = normalizeNumberToken(vnd[1]);
    if (Number.isFinite(n) && n > 0) return { amount: n, currency: "VND", explicit: true };
    return null;
  }
  // Explicit USD
  const usdLeading = /^\$([\d.,]+)$/.exec(s);
  if (usdLeading) {
    const n = normalizeNumberToken(usdLeading[1]);
    if (Number.isFinite(n) && n > 0) return { amount: n, currency: "USD", explicit: true };
    return null;
  }
  const usdTrailing = /^([\d.,]+)(?:\$|usd|usdt)$/.exec(s);
  if (usdTrailing) {
    const n = normalizeNumberToken(usdTrailing[1]);
    if (Number.isFinite(n) && n > 0) return { amount: n, currency: "USD", explicit: true };
    return null;
  }
  // Bare number
  if (/^[\d.,]+$/.test(s)) {
    const n = normalizeNumberToken(s);
    if (Number.isFinite(n) && n > 0) return { amount: n, currency: n >= 100_000 ? "VND" : "USD", explicit: false };
  }
  return null;
}

function parsePriceToken(raw) {
  let s = raw.trim().toLowerCase();
  s = s.replace(/^\$/, "").replace(/(?:\$|usd|usdt)$/, "");
  if (!/^[\d.,]+$/.test(s)) return NaN;
  const n = normalizeNumberToken(s);
  return Number.isFinite(n) && n > 0 ? n : NaN;
}

export function parseCapitalVnd(text) {
  const s = String(text || "").trim().toLowerCase().replace(/^\/von(?:@\w+)?\s+/, "").replace(/\s+/g, "");
  const sh = /^(\d+)tr(\d+)$/.exec(s);
  if (sh) return Math.round(Number(`${sh[1]}.${sh[2]}`) * 1_000_000);
  const ty = /^([\d.,]+)(?:tỷ|ty)$/.exec(s);
  if (ty) {
    const n = normalizeNumberToken(ty[1]);
    return Number.isFinite(n) && n > 0 ? Math.round(n * 1_000_000_000) : null;
  }
  const tr = /^([\d.,]+)(?:tr|triệu|trieu)$/.exec(s);
  if (tr) {
    const n = normalizeNumberToken(tr[1]);
    return Number.isFinite(n) && n > 0 ? Math.round(n * 1_000_000) : null;
  }
  const raw = s.replace(/(?:vnd|vnđ|đ|d)$/, "");
  if (/^[\d.,]+$/.test(raw)) {
    const n = normalizeNumberToken(raw);
    if (Number.isFinite(n) && n >= 1_000_000 && n <= 50_000_000_000) return Math.round(n);
  }
  return null;
}

export function parseTradeText(text, opts = {}) {
  const defaultSymbol = opts.defaultSymbol ? String(opts.defaultSymbol).toUpperCase() : null;
  const defaultSide = opts.defaultSide === "SELL" ? "SELL" : "BUY";
  const knownSymbols = new Set((opts.knownSymbols || DEFAULT_SYMBOLS).map((s) => s.toUpperCase()));
  const fx = Number(opts.fx) > 0 ? Number(opts.fx) : 25500;

  let cleaned = String(text || "").trim();
  if (!cleaned) return null;

  // Detect leading command /mua or /ban
  let side = defaultSide;
  let explicitBuy = false;
  let explicitSell = false;

  const cmdMatch = /^\/(mua|buy|ban|bán|sell)(?:@\w+)?\b/i.exec(cleaned);
  if (cmdMatch) {
    const c = cmdMatch[1].toLowerCase();
    if (c === "mua" || c === "buy") { side = "BUY"; explicitBuy = true; }
    else { side = "SELL"; explicitSell = true; }
    cleaned = cleaned.slice(cmdMatch[0].length).trim();
  }

  // Merge separated units: "3 triệu" -> "3triệu", "117 usd" -> "117usd", "5 tr" -> "5tr"
  cleaned = cleaned
    .replace(/(\d)\s+(triệu|trieu|tr|vnd|vnđ|usd|usdt|đ)\b/gi, "$1$2")
    .replace(/(^|\s)\$\s+(\d)/g, (_, sp, d) => `${sp}$${d}`)
    .replace(/@/g, " ");

  const rawTokens = cleaned.split(/\s+/).filter(Boolean);
  let symbol = null;
  let explicitPriceHint = false;
  const amountCandidates = [];
  let priceFromHint = null;

  for (let i = 0; i < rawTokens.length; i++) {
    const tok = rawTokens[i];
    const low = tok.toLowerCase();
    const up = tok.toUpperCase().replace(/[^A-Z0-9]/g, "");

    if (low === "mua" || low === "buy") { explicitBuy = true; side = "BUY"; continue; }
    if (low === "bán" || low === "ban" || low === "sell") { explicitSell = true; side = "SELL"; continue; }
    if (["với", "voi", "at", "lúc", "luc", "mới", "moi", "đã", "da", "vừa", "vua", "tôi", "toi", "cặp", "cap", "coin"].includes(low)) continue;
    if (["giá", "gia", "price"].includes(low)) { explicitPriceHint = true; continue; }

    if (knownSymbols.has(up) && tok.replace(/[^A-Za-z]/g, "").length === up.length && !/^\d/.test(tok)) {
      if (symbol && symbol !== up) return null; // ambiguous multiple symbols
      symbol = up;
      continue;
    }

    if (explicitPriceHint && priceFromHint === null) {
      const p = parsePriceToken(tok);
      if (Number.isFinite(p)) {
        priceFromHint = p;
        explicitPriceHint = false;
        continue;
      }
      return null;
    }

    const amt = parseAmountToken(tok);
    if (amt) {
      amountCandidates.push({ tok, ...amt });
      continue;
    }
    // Reject negative numbers or garbage unknown symbols
    if (/^-\d/.test(tok)) return null;
  }

  if (explicitBuy && explicitSell) return null;
  const finalSym = symbol || defaultSymbol;
  if (!finalSym || !knownSymbols.has(finalSym)) return null;

  let amountObj = null;
  let price = null;

  if (priceFromHint !== null) {
    if (amountCandidates.length !== 1) return null;
    amountObj = amountCandidates[0];
    price = priceFromHint;
  } else if (amountCandidates.length === 2) {
    const [a, b] = amountCandidates;
    if (a.explicit && !b.explicit) {
      amountObj = a;
      price = parsePriceToken(b.tok);
    } else if (b.explicit && !a.explicit) {
      amountObj = b;
      price = parsePriceToken(a.tok);
    } else {
      amountObj = a;
      price = parsePriceToken(b.tok);
    }
  } else {
    return null;
  }

  if (!amountObj || !(amountObj.amount > 0) || !(Number.isFinite(price) && price > 0)) return null;

  const amountUsd = amountObj.currency === "VND" ? amountObj.amount / fx : amountObj.amount;
  const qty = amountUsd / price;
  if (!(amountUsd > 0) || !(qty > 0)) return null;

  return {
    side,
    symbol: finalSym,
    amount: Number(amountObj.amount.toFixed(2)),
    currency: amountObj.currency,
    amountUsd: Number(amountUsd.toFixed(6)),
    price: Number(price),
    qty: Number(qty.toFixed(6)),
  };
}

export function computeHoldings(trades) {
  const map = {};
  for (const t of Array.isArray(trades) ? trades : []) {
    const sym = String(t.symbol || "").toUpperCase();
    const price = Number(t.price) || 0;
    const qty = Number(t.qty) || 0;
    if (!sym || price <= 0 || qty <= 0) continue;
    if (!map[sym]) map[sym] = { qty: 0, buyQty: 0, buyCostUsd: 0, netCostUsd: 0, avgEntryUsd: 0 };
    const h = map[sym];
    const usd = price * qty;
    if (t.side === "SELL") {
      h.qty = Math.max(0, h.qty - qty);
      h.netCostUsd = Math.max(0, h.netCostUsd - usd);
    } else {
      h.qty += qty;
      h.buyQty += qty;
      h.buyCostUsd += usd;
      h.netCostUsd += usd;
    }
  }
  for (const h of Object.values(map)) {
    h.avgEntryUsd = h.buyQty > 0 ? h.buyCostUsd / h.buyQty : 0;
  }
  return map;
}

export function exchangeSpotUrl(sym, env) {
  const tmpl = env?.EXCHANGE_SPOT_URL_TEMPLATE || DEFAULT_EXCHANGE_TMPL;
  return tmpl.replace("{SYMBOL}", encodeURIComponent(String(sym).toUpperCase()));
}

export function buildMainReplyKeyboard() {
  return {
    keyboard: [
      [{ text: "💵 Nhập mua" }, { text: "💸 Nhập bán" }, { text: "💼 Danh mục" }],
      [{ text: "📊 Báo cáo" }, { text: "🗺️ Chu kỳ" }, { text: "🎯 5 Đợt VA" }],
    ],
    resize_keyboard: true,
    is_persistent: true,
  };
}

export function buildCoinPickerKeyboard(side = "buy", symbols = DEFAULT_SYMBOLS) {
  const rows = [];
  for (let i = 0; i < symbols.length; i += 4) {
    rows.push(symbols.slice(i, i + 4).map((sym) => ({
      text: `${side === "sell" ? "💸" : "💵"} ${sym}`,
      callback_data: `${side}:${sym}`,
    })));
  }
  rows.push([{ text: "❌ Hủy", callback_data: "cancel:flow" }]);
  return { inline_keyboard: rows };
}

export function buildAmountPromptKeyboard(sym, side = "buy", cfg = null, settings = null, env = null) {
  const capitalVnd = Number(settings?.capitalVnd) || Number(cfg?.meta?.defaultCapitalVnd) || 500_000_000;
  const fx = Number(settings?.fx) || Number(cfg?.meta?.fxVndPerUsd) || 25500;
  const mode = settings?.mode || cfg?.meta?.mode || "4060";
  const asset = (cfg?.assets || []).find((a) => a.symbol === sym);
  const weight = asset ? Number(mode === "9alt" ? asset.weight9Alt : asset.weight4060) || 0 : 0;
  const budgetUsd = (capitalVnd * (weight / 100)) / fx;
  const d1 = budgetUsd > 0 ? Math.max(1, Math.round(budgetUsd * 0.15)) : 50;
  const d2 = budgetUsd > 0 ? Math.max(1, Math.round(budgetUsd * 0.20)) : 100;

  const rows = [
    [
      { text: "$50", callback_data: `preset:${side}:${sym}:50` },
      { text: "$100", callback_data: `preset:${side}:${sym}:100` },
      { text: "$200", callback_data: `preset:${side}:${sym}:200` },
    ],
  ];
  if (side === "buy" && budgetUsd >= 20) {
    rows.push([
      { text: `Đợt 1 ($${d1})`, callback_data: `preset:buy:${sym}:${d1}` },
      { text: `Đợt 2 ($${d2})`, callback_data: `preset:buy:${sym}:${d2}` },
    ]);
  }
  rows.push([
    { text: `🟢 ${sym} (Binance)`, url: exchangeSpotUrl(sym, env) },
    { text: "❌ Hủy", callback_data: "cancel:flow" },
  ]);
  return { inline_keyboard: rows };
}

export function buildConfirmKeyboard(confirmCb = "confirm:save") {
  return {
    inline_keyboard: [
      [
        { text: "✅ Xác nhận lưu", callback_data: confirmCb },
        { text: "❌ Hủy", callback_data: "confirm:cancel" },
      ],
    ],
  };
}

export function buildNavKeyboard(cfg, env) {
  const sheetsUrl = cfg?.meta?.googleSheetsUrl || "";
  const rows = [
    [
      { text: "📊 Kỹ thuật", callback_data: "view:tech" },
      { text: "🗺️ Chu kỳ", callback_data: "view:cycle" },
      { text: "💼 Danh mục", callback_data: "view:portfolio" },
    ],
    [
      { text: "🎯 5 Đợt VA", callback_data: "view:va" },
      { text: "💵 Nhập tiền", callback_data: "menu:buy" },
      { text: "📈 Chốt lời", callback_data: "view:sim" },
    ],
  ];
  if (sheetsUrl) rows.push([{ text: "📊 Google Sheets", url: sheetsUrl }]);
  return { inline_keyboard: rows };
}

async function fetchJsonSafe(url, timeoutMs = 4000) {
  const ctrl = new AbortController();
  const id = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const resp = await fetch(url, { signal: ctrl.signal, headers: { "User-Agent": "crypto-cycle-tg-bot/1.0" } });
    if (!resp.ok) return null;
    return await resp.json();
  } catch {
    return null;
  } finally {
    clearTimeout(id);
  }
}

export async function loadContext(env, fetchFn = fetchJsonSafe) {
  const now = Date.now();
  if (memCache.data && now - memCache.ts < CACHE_TTL_MS) return memCache.data;
  const base = (env?.GITHUB_RAW_BASE || DEFAULT_GITHUB_RAW_BASE).replace(/\/+$/, "");
  const [cfg, cycle, snap] = await Promise.all([
    fetchFn(`${base}/config/portfolio.json`),
    fetchFn(`${base}/config/cycle_research.json`),
    fetchFn(`${base}/data/market_snapshot.json`),
  ]);
  const data = {
    cfg: cfg && Array.isArray(cfg.assets) ? cfg : { meta: { defaultCapitalVnd: 500_000_000, fxVndPerUsd: 25500, mode: "4060" }, tranches: FALLBACK_TRANCHES, assets: FALLBACK_ASSETS },
    cycle: cycle && cycle.coins ? cycle : null,
    snap: snap && snap.assets ? snap : { updatedAt: null, macro: {}, assets: {} },
  };
  memCache = { ts: now, data };
  return data;
}

export async function getLivePrice(sym, snap, fetchFn = fetchJsonSafe) {
  const tk = await fetchFn(`${OKX_TICKER_BASE}${encodeURIComponent(sym)}-USDT`, 2500);
  const last = Number(tk?.data?.[0]?.last);
  if (Number.isFinite(last) && last > 0) return last;
  const fallback = Number(snap?.assets?.[sym]?.price);
  return Number.isFinite(fallback) && fallback > 0 ? fallback : 0;
}

function getZoneEmoji(asset, snapItem) {
  const light = snapItem?.zoneEval?.light;
  if (light === "green") return "🟢";
  if (light === "red") return "🔴";
  if (light === "yellow") return "🟡";
  const p = Number(snapItem?.price) || 0;
  const probe = Number(asset?.buyZones?.probe) || 0;
  if (p > 0 && probe > 0) {
    if (p <= probe) return "🟢";
    if (p > probe * 1.2) return "🔴";
  }
  return "🟡";
}

export function formatWelcomeMessage() {
  return [
    "👋 <b>BOT THEO DÕI CRYPTO 2027–2029</b>",
    "Hoạt động <b>trực tiếp 100% trong khung chat Telegram</b> (không dùng Mini App nhỏ).",
    "",
    "<b>Cách nhập lệnh nhanh:</b>",
    "• Chạm <b>💵 Nhập mua</b> → chọn coin → gõ <code>100 60</code>",
    "• Hoặc gõ thẳng 1 dòng bất kỳ lúc nào:",
    "  <code>mua 100$ SOL 60</code>",
    "  <code>mua 5tr SOL 60</code>",
    "  <code>bán 20 NEAR 5.5</code>",
    "",
    "<b>Lệnh sẵn có:</b> /nhap · /danhmuc · /baocao · /chuky · /va · /chotloi · /von · /xoa · /huy",
  ].join("\n");
}

export function formatTradeConfirmMessage(trade, holdings, fx, snap) {
  const sym = trade.symbol;
  const isSell = trade.side === "SELL";
  const vnd = trade.amountUsd * fx;
  const h = holdings[sym] || { qty: 0, buyQty: 0, buyCostUsd: 0, avgEntryUsd: 0 };
  const live = Number(snap?.assets?.[sym]?.price) || 0;

  let avgLine = "";
  if (!isSell) {
    const newQty = h.buyQty + trade.qty;
    const newAvg = newQty > 0 ? (h.buyCostUsd + trade.amountUsd) / newQty : trade.price;
    avgLine = `• Giá vốn TB mới: <code>${fmtUsd(newAvg)}</code>`;
  } else {
    const remain = Math.max(0, h.qty - trade.qty);
    avgLine = `• Còn lại dự kiến: <code>${fmtQty(remain)} ${sym}</code>`;
  }

  return [
    `${isSell ? "💸" : "💵"} <b>XÁC NHẬN LỆNH ${isSell ? "BÁN" : "MUA"} ${escHtml(sym)}</b>`,
    `• Số tiền: <b>${fmtUsd(trade.amountUsd)}</b> (≈ <code>${fmtTrieu(vnd)}</code>)`,
    `• Giá khớp: <code>${fmtUsd(trade.price)}</code>${live > 0 ? ` (giá hiện tại ~<code>${fmtUsd(live)}</code>)` : ""}`,
    `• Số lượng: <b>${fmtQty(trade.qty)} ${escHtml(sym)}</b>`,
    avgLine,
    "",
    "Chạm <b>✅ Xác nhận lưu</b> để ghi vào bộ nhớ riêng (Cloudflare KV).",
  ].join("\n");
}

export function formatPortfolioMessage(trades, cfg, snap, settings) {
  const fx = Number(settings?.fx) || Number(cfg?.meta?.fxVndPerUsd) || 25500;
  const capitalVnd = Number(settings?.capitalVnd) || Number(cfg?.meta?.defaultCapitalVnd) || 500_000_000;
  const holdings = computeHoldings(trades);
  const heldSyms = Object.keys(holdings).filter((s) => holdings[s].qty > 0);

  if (!heldSyms.length) {
    return [
      "💼 <b>DANH MỤC THỰC TẾ</b>",
      `• Tổng vốn cố định: <b>${fmtTrieu(capitalVnd)}</b> (≈ <code>${fmtUsd(capitalVnd / fx)}</code>)`,
      "• Chưa có lệnh mua nào — 100% tiền mặt dự phòng.",
      "",
      "Chạm <b>💵 Nhập mua</b> hoặc gõ <code>mua 100$ SOL 60</code> để ghi lệnh đầu tiên.",
    ].join("\n");
  }

  let totalCostUsd = 0;
  let totalValUsd = 0;
  const rows = [];
  for (const sym of heldSyms) {
    const h = holdings[sym];
    const asset = (cfg?.assets || []).find((a) => a.symbol === sym);
    const live = Number(snap?.assets?.[sym]?.price) || Number(asset?.refPriceUsd) || h.avgEntryUsd;
    const costUsd = h.qty * h.avgEntryUsd;
    const valUsd = h.qty * live;
    totalCostUsd += costUsd;
    totalValUsd += valUsd;
    const pnlPct = costUsd > 0 ? ((valUsd - costUsd) / costUsd) * 100 : 0;
    const em = pnlPct >= 0 ? "🟢" : "🔻";
    rows.push(`${em} <b>${escHtml(sym)}</b>: <code>${fmtQty(h.qty)}</code> @ <code>${fmtUsd(h.avgEntryUsd)}</code> → <code>${fmtUsd(live)}</code> (<b>${fmtPct(pnlPct)}</b> · ${fmtUsd(valUsd)})`);
  }

  const totalCostVnd = totalCostUsd * fx;
  const totalValVnd = totalValUsd * fx;
  const remainVnd = Math.max(0, capitalVnd - totalCostVnd);
  const totalPnlPct = totalCostUsd > 0 ? ((totalValUsd - totalCostUsd) / totalCostUsd) * 100 : 0;
  const deployPct = capitalVnd > 0 ? (totalCostVnd / capitalVnd) * 100 : 0;

  const lines = [
    "💼 <b>DANH MỤC THỰC TẾ (LƯU KÍN KV)</b>",
    `• Đã giải ngân: <b>${fmtTrieu(totalCostVnd)}</b> (<code>${fmtUsd(totalCostUsd)}</code> · ${deployPct.toFixed(1)}% vốn)`,
    `• Giá trị hiện tại: <b>${fmtTrieu(totalValVnd)}</b> (<b>${fmtPct(totalPnlPct)}</b>)`,
    `• Tiền mặt dự phòng: <b>${fmtTrieu(remainVnd)}</b>`,
    "",
    ...rows,
  ];

  const recent = (Array.isArray(trades) ? trades : []).slice(0, 3);
  if (recent.length) {
    lines.push("", "<i>3 lệnh gần nhất:</i>");
    for (const t of recent) {
      lines.push(`· ${t.side === "SELL" ? "BÁN" : "MUA"} ${fmtQty(t.qty)} <b>${escHtml(t.symbol)}</b> @ <code>${fmtUsd(t.price)}</code> (${fmtUsd(t.qty * t.price)})`);
    }
  }
  return lines.join("\n");
}

export function formatTechSummaryMessage(cfg, snap) {
  const macro = snap?.macro || {};
  const assets = cfg?.assets || FALLBACK_ASSETS;
  const green = [];
  const yellow = [];
  const red = [];

  for (const a of assets) {
    const it = snap?.assets?.[a.symbol] || {};
    const px = Number(it.price) || 0;
    const em = getZoneEmoji(a, it);
    const ch = Number(it.change24h) || 0;
    const rsi1d = it.rsi14 != null ? Math.round(Number(it.rsi14)) : "--";
    const rsi4h = it.rsi14_4h != null ? Math.round(Number(it.rsi14_4h)) : "--";
    const line = `${em} <b>${escHtml(a.symbol)}</b> <code>${fmtUsd(px)}</code> (${fmtPct(ch)}) · RSI <code>${rsi1d}/${rsi4h}</code>`;
    if (em === "🟢") green.push(`${line}\n   Mua ≤<code>${fmtUsd(a.buyZones?.probe)}</code> · ${escHtml(it.entryTrigger?.label || "")}`);
    else if (em === "🔴") red.push(`${line}\n   Đứng ngoài — chờ ≤<code>${fmtUsd(a.buyZones?.probe)}</code>`);
    else yellow.push(`${line} · Chờ ≤<code>${fmtUsd(a.buyZones?.probe)}</code>`);
  }

  const lines = [
    "📊 <b>TỔNG QUAN KỸ THUẬT 1D / 4H</b>",
  ];
  if (macro.fngValue != null) lines.push(`• Fear &amp; Greed: <b>${macro.fngValue}/100</b> (${escHtml(macro.fngClass || "")})`);
  if (macro.btcDominance != null) lines.push(`• BTC.D: <b>${Number(macro.btcDominance).toFixed(1)}%</b>`);
  lines.push("", `<b>🟢 MUA ĐƯỢC (${green.length})</b>`, ...(green.length ? green : ["· Chưa có mã nào"]));
  lines.push("", `<b>🟡 CHỜ CHỈNH (${yellow.length})</b>`, ...(yellow.length ? yellow : ["· Không có"]));
  if (red.length) lines.push("", `<b>🔴 ĐỨNG NGOÀI (${red.length})</b>`, ...red);
  lines.push("", "<i>Chạm 💵 Nhập tiền hoặc gõ <code>mua 100$ SOL 60</code> để ghi lệnh.</i>");
  return lines.join("\n").slice(0, 3900);
}

export function formatCycleSummaryMessage(cfg, snap, cycle) {
  if (!cycle?.coins) return "🗺️ Chưa tải được dữ liệu chu kỳ. Thử lại sau vài giây.";
  const scored = (cfg?.assets || []).map((a) => {
    const c = cycle.coins[a.symbol];
    const px = Number(snap?.assets?.[a.symbol]?.price) || Number(a.refPriceUsd) || 0;
    const baseTgt = Number(c?.scenarios?.base?.targetUsd) || 0;
    const bullTgt = Number(c?.scenarios?.bull?.targetUsd) || 0;
    const baseMult = px > 0 && baseTgt > 0 ? baseTgt / px : 0;
    const bullMult = px > 0 && bullTgt > 0 ? bullTgt / px : 0;
    return { sym: a.symbol, tier: c?.strategicTier || "core", px, baseMult, bullMult, em: getZoneEmoji(a, snap?.assets?.[a.symbol]) };
  }).filter((x) => x.baseMult > 0).sort((a, b) => b.baseMult - a.baseMult);

  const lines = [
    "🗺️ <b>TIỀM NĂNG BẬT TĂNG CHU KỲ 2027–2029</b>",
    "<i>Ước tính từ giá hiện tại → Kịch bản Cơ sở (Bùng nổ)</i>",
    "",
  ];
  for (const x of scored) {
    const barN = Math.min(5, Math.max(1, Math.round(x.baseMult / 2)));
    const bar = "▓".repeat(barN) + "░".repeat(5 - barN);
    lines.push(`${x.em} <b>${escHtml(x.sym)}</b> <code>${fmtUsd(x.px)}</code> · ${bar} <b>${x.baseMult.toFixed(1)}x</b> (${x.bullMult.toFixed(1)}x)`);
  }
  lines.push("", "<i>⚠️ Biên độ tham khảo chu kỳ trước — không phải cam kết lợi nhuận.</i>");
  return lines.join("\n");
}

export function formatVaPlanMessage(cfg, snap, settings) {
  const capitalVnd = Number(settings?.capitalVnd) || Number(cfg?.meta?.defaultCapitalVnd) || 500_000_000;
  const fx = Number(settings?.fx) || Number(cfg?.meta?.fxVndPerUsd) || 25500;
  const btcP = Number(snap?.assets?.BTC?.price) || 0;
  const tranches = cfg?.tranches || FALLBACK_TRANCHES;

  const lines = [
    "🎯 <b>KẾ HOẠCH GIẢI NGÂN 5 ĐỢT (VALUE AVERAGING)</b>",
    `• Tổng vốn: <b>${fmtTrieu(capitalVnd)}</b> (≈ <code>${fmtUsd(capitalVnd / fx)}</code>)${btcP > 0 ? ` · BTC: <code>${fmtUsd(btcP)}</code>` : ""}`,
    "",
  ];
  for (const t of tranches) {
    const vnd = capitalVnd * (t.pct / 100);
    const usd = vnd / fx;
    const range = t.btcMin != null && t.btcMax != null
      ? (t.btcMin === 0 ? `&lt; $${t.btcMax.toLocaleString("en-US")}` : `$${t.btcMin.toLocaleString("en-US")}–$${t.btcMax.toLocaleString("en-US")}`)
      : "Fallback / Breakout";
    const active = t.btcMin != null && t.btcMax != null && btcP >= t.btcMin && btcP <= t.btcMax ? " 👈 <b>VÙNG HIỆN TẠI</b>" : "";
    lines.push(`• <b>${escHtml(t.name)}</b> (${t.pct}%): <code>${fmtTrieu(vnd)}</code> (<code>${fmtUsd(usd)}</code>) · ${range}${active}`);
  }
  lines.push("", "<i>Đổi mức vốn riêng: gõ <code>/von 300tr</code> hoặc <code>/von 1tỷ</code></i>");
  return lines.join("\n");
}

export function formatTpLadderMessage(cfg, trades, snap) {
  const holdings = computeHoldings(trades);
  const lines = [
    "📈 <b>THANG CHỐT LỜI 5 BẬC</b>",
    "• <b>Core (BTC, ETH):</b> x2 (15%) → x3 (25%) → x4 (30%) → x5.5 (20%) → x7 (10%)",
    "• <b>9 Altcoin:</b> x2 (25%) → x4 (25%) → x7 (20%) → x12 (20%) → x18 (10%)",
  ];
  const held = Object.keys(holdings).filter((s) => holdings[s].qty > 0);
  if (held.length) {
    lines.push("", "<b>Mục tiêu chốt lời cho coin đang giữ:</b>");
    for (const sym of held) {
      const h = holdings[sym];
      const a = (cfg?.assets || []).find((x) => x.symbol === sym);
      const mults = a?.tpMultiples || [2, 4, 7];
      const targets = mults.slice(0, 3).map((m) => `x${m}:<code>${fmtUsd(h.avgEntryUsd * m)}</code>`).join(" · ");
      const live = Number(snap?.assets?.[sym]?.price) || h.avgEntryUsd;
      const curM = h.avgEntryUsd > 0 ? live / h.avgEntryUsd : 1;
      lines.push(`· <b>${escHtml(sym)}</b> (${curM.toFixed(2)}x): ${targets}`);
    }
  }
  return lines.join("\n");
}

export async function tgApi(token, method, payload, fetchFn = fetch) {
  const resp = await fetchFn(`https://api.telegram.org/bot${token}/${method}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await resp.json().catch(() => ({ ok: false }));
  if (!data.ok) {
    console.warn(`[WARN] Telegram ${method} failed: ${data.description || resp.status}`);
  }
  return data;
}

export async function handleTelegramUpdate(update, env, deps = {}) {
  const kv = deps.kv || env?.TRADES_KV;
  const fetchFn = deps.fetchJson || fetchJsonSafe;
  const apiCall = deps.tgApi || ((method, payload) => tgApi(env.TELEGRAM_BOT_TOKEN, method, payload));
  const allowedChatId = env?.TELEGRAM_CHAT_ID ? String(env.TELEGRAM_CHAT_ID) : "";

  const msg = update?.message;
  const cb = update?.callback_query;
  const chatId = msg?.chat?.id ?? cb?.message?.chat?.id;
  if (chatId === undefined || chatId === null) return { ok: true, ignored: true };
  if (allowedChatId && String(chatId) !== allowedChatId) return { ok: true, unauthorized: true };

  const chatKey = String(chatId);
  const { cfg, cycle, snap } = await loadContext(env, fetchFn);
  const trades = (await kv?.get("trades_v1", "json")) || [];
  const settings = (await kv?.get("settings_v1", "json")) || {
    capitalVnd: Number(env?.DEFAULT_CAPITAL_VND) || Number(cfg?.meta?.defaultCapitalVnd) || 500_000_000,
    fx: Number(env?.DEFAULT_FX) || Number(cfg?.meta?.fxVndPerUsd) || 25500,
    mode: cfg?.meta?.mode || "4060",
  };
  const symbols = (cfg?.assets || FALLBACK_ASSETS).map((a) => a.symbol);
  const knownSet = new Set(symbols);

  const send = (text, reply_markup) =>
    apiCall("sendMessage", { chat_id: chatId, text, parse_mode: "HTML", disable_web_page_preview: true, reply_markup });

  // 1. Handle Inline Keyboard callbacks
  if (cb) {
    const data = String(cb.data || "");
    await apiCall("answerCallbackQuery", { callback_query_id: cb.id });

    if (data === "cancel:flow" || data === "confirm:cancel") {
      await kv?.delete(`pending_v1:${chatKey}`);
      await kv?.delete(`confirm_v1:${chatKey}`);
      await send("Đã hủy thao tác.", buildMainReplyKeyboard());
      return { ok: true };
    }

    if (data === "menu:buy" || data === "menu:sell") {
      const side = data === "menu:sell" ? "sell" : "buy";
      await kv?.delete(`pending_v1:${chatKey}`);
      await send(
        side === "sell" ? "💸 <b>Chọn đồng coin muốn BÁN:</b>" : "💵 <b>Chọn đồng coin muốn MUA:</b>",
        buildCoinPickerKeyboard(side, symbols),
      );
      return { ok: true };
    }

    const coinPick = /^(buy|sell):([A-Z0-9]+)$/.exec(data);
    if (coinPick && knownSet.has(coinPick[2])) {
      const side = coinPick[1];
      const sym = coinPick[2];
      const livePx = await getLivePrice(sym, snap, fetchFn);
      await kv?.put(`pending_v1:${chatKey}`, JSON.stringify({ side: side.toUpperCase(), symbol: sym, livePrice: livePx }), { expirationTtl: PENDING_TTL_SEC });
      const samplePx = livePx > 0 ? (livePx >= 10 ? livePx.toFixed(2) : livePx.toFixed(4)) : "2.24";
      await send(
        [
          `${side === "sell" ? "💸" : "💵"} <b>${side === "sell" ? "BÁN" : "MUA"} ${escHtml(sym)}</b>${livePx > 0 ? ` · Giá hiện tại ~<code>${fmtUsd(livePx)}</code>` : ""}`,
          "",
          `Nhập <b>số $ và giá ${side === "sell" ? "bán" : "mua"}</b> ngay vào khung chat:`,
          `VD: <code>117 ${samplePx}</code> hoặc <code>5tr ${samplePx}</code>`,
          "<i>Hoặc chọn nhanh mức tiền bên dưới:</i>",
        ].join("\n"),
        buildAmountPromptKeyboard(sym, side, cfg, settings, env),
      );
      return { ok: true };
    }

    const preset = /^preset:(buy|sell):([A-Z0-9]+):([\d.]+)$/.exec(data);
    if (preset && knownSet.has(preset[2])) {
      const side = preset[1].toUpperCase();
      const sym = preset[2];
      const amtUsd = Number(preset[3]);
      const livePx = await getLivePrice(sym, snap, fetchFn);
      if (!(amtUsd > 0 && livePx > 0)) {
        await send("⚠️ Chưa lấy được giá hiện tại. Bạn hãy gõ trực tiếp: <code>100 giá_mua</code>", buildMainReplyKeyboard());
        return { ok: true };
      }
      const trade = {
        side,
        symbol: sym,
        amount: amtUsd,
        currency: "USD",
        amountUsd: amtUsd,
        price: livePx,
        qty: Number((amtUsd / livePx).toFixed(6)),
        date: new Date().toISOString().slice(0, 10),
      };
      await kv?.put(`confirm_v1:${chatKey}`, JSON.stringify(trade), { expirationTtl: PENDING_TTL_SEC });
      await send(formatTradeConfirmMessage(trade, computeHoldings(trades), settings.fx, snap), buildConfirmKeyboard("confirm:save"));
      return { ok: true };
    }

    if (data === "confirm:save") {
      const pendingTrade = await kv?.get(`confirm_v1:${chatKey}`, "json");
      if (!pendingTrade) {
        await send("Không còn lệnh chờ xác nhận. Gõ /nhap để bắt đầu lại.", buildMainReplyKeyboard());
        return { ok: true };
      }
      const updated = [pendingTrade, ...trades].slice(0, 500);
      await kv?.put("trades_v1", JSON.stringify(updated));
      await kv?.delete(`pending_v1:${chatKey}`);
      await kv?.delete(`confirm_v1:${chatKey}`);
      await send(
        [
          `✅ <b>ĐÃ LƯU ${pendingTrade.side === "SELL" ? "BÁN" : "MUA"} ${fmtQty(pendingTrade.qty)} ${escHtml(pendingTrade.symbol)} @ ${fmtUsd(pendingTrade.price)}</b>`,
          "",
          formatPortfolioMessage(updated, cfg, snap, settings),
        ].join("\n"),
        buildMainReplyKeyboard(),
      );
      return { ok: true, saved: pendingTrade };
    }

    if (data === "confirm:delete_last") {
      if (!trades.length) {
        await send("Danh mục đang trống.", buildMainReplyKeyboard());
        return { ok: true };
      }
      const [removed, ...rest] = trades;
      await kv?.put("trades_v1", JSON.stringify(rest));
      await send(`🗑️ Đã xóa lệnh gần nhất: ${removed.side === "SELL" ? "BÁN" : "MUA"} <b>${fmtQty(removed.qty)} ${escHtml(removed.symbol)}</b> @ <code>${fmtUsd(removed.price)}</code>`, buildMainReplyKeyboard());
      return { ok: true, deleted: removed };
    }

    if (data === "view:portfolio") { await send(formatPortfolioMessage(trades, cfg, snap, settings), buildNavKeyboard(cfg, env)); return { ok: true }; }
    if (data === "view:tech") { await send(formatTechSummaryMessage(cfg, snap), buildNavKeyboard(cfg, env)); return { ok: true }; }
    if (data === "view:cycle") { await send(formatCycleSummaryMessage(cfg, snap, cycle), buildNavKeyboard(cfg, env)); return { ok: true }; }
    if (data === "view:va") { await send(formatVaPlanMessage(cfg, snap, settings), buildNavKeyboard(cfg, env)); return { ok: true }; }
    if (data === "view:sim") { await send(formatTpLadderMessage(cfg, trades, snap), buildNavKeyboard(cfg, env)); return { ok: true }; }
    if (data === "view:charts") {
      await send("📈 Ảnh biểu đồ EMA/MA/Volume được GitHub Actions tự gửi mỗi sáng 08:07 ICT (và Chủ nhật / mùng 1).", buildNavKeyboard(cfg, env));
      return { ok: true };
    }
    return { ok: true };
  }

  // 2. Handle Text Messages & Commands
  const text = String(msg?.text || "").trim();
  if (!text) return { ok: true };
  const cmd = text.split(/\s+/)[0].toLowerCase().replace(/@\w+$/, "");

  if (cmd === "/start" || cmd === "/help") {
    await send(formatWelcomeMessage(), buildMainReplyKeyboard());
    return { ok: true };
  }
  if (cmd === "/huy") {
    await kv?.delete(`pending_v1:${chatKey}`);
    await kv?.delete(`confirm_v1:${chatKey}`);
    await send("Đã hủy thao tác đang chờ.", buildMainReplyKeyboard());
    return { ok: true };
  }
  if (cmd === "/nhap" || text === "💵 Nhập mua") {
    await kv?.delete(`pending_v1:${chatKey}`);
    await send("💵 <b>Chọn đồng coin muốn MUA:</b>", buildCoinPickerKeyboard("buy", symbols));
    return { ok: true };
  }
  if (text === "💸 Nhập bán") {
    await kv?.delete(`pending_v1:${chatKey}`);
    await send("💸 <b>Chọn đồng coin muốn BÁN:</b>", buildCoinPickerKeyboard("sell", symbols));
    return { ok: true };
  }
  if (cmd === "/danhmuc" || text === "💼 Danh mục") {
    await send(formatPortfolioMessage(trades, cfg, snap, settings), buildNavKeyboard(cfg, env));
    return { ok: true };
  }
  if (cmd === "/baocao" || text === "📊 Báo cáo") {
    await send(formatTechSummaryMessage(cfg, snap), buildNavKeyboard(cfg, env));
    return { ok: true };
  }
  if (cmd === "/chuky" || text === "🗺️ Chu kỳ") {
    await send(formatCycleSummaryMessage(cfg, snap, cycle), buildNavKeyboard(cfg, env));
    return { ok: true };
  }
  if (cmd === "/va" || text === "🎯 5 Đợt VA") {
    await send(formatVaPlanMessage(cfg, snap, settings), buildNavKeyboard(cfg, env));
    return { ok: true };
  }
  if (cmd === "/chotloi") {
    await send(formatTpLadderMessage(cfg, trades, snap), buildNavKeyboard(cfg, env));
    return { ok: true };
  }
  if (cmd === "/bieudo") {
    await send("📈 Biểu đồ EMA/MA/Volume dạng ảnh được gửi kèm báo cáo tự động mỗi sáng 08:07 ICT. Để xem lại chỉ số 1D/4H ngay lúc này, chạm <b>📊 Báo cáo</b>.", buildNavKeyboard(cfg, env));
    return { ok: true };
  }
  if (cmd === "/von") {
    const newCap = parseCapitalVnd(text);
    if (!newCap) {
      await send(`Tổng vốn hiện tại: <b>${fmtTrieu(settings.capitalVnd)}</b>.\nĐổi bằng cách gõ: <code>/von 500tr</code> hoặc <code>/von 1tỷ</code>`, buildMainReplyKeyboard());
      return { ok: true };
    }
    const nextSettings = { ...settings, capitalVnd: newCap };
    await kv?.put("settings_v1", JSON.stringify(nextSettings));
    await send(`✅ Đã cập nhật tổng vốn cố định: <b>${fmtTrieu(newCap)}</b> (≈ <code>${fmtUsd(newCap / settings.fx)}</code>).`, buildMainReplyKeyboard());
    return { ok: true };
  }
  if (cmd === "/xoa") {
    if (!trades.length) {
      await send("Danh mục đang trống — không có lệnh để xóa.", buildMainReplyKeyboard());
      return { ok: true };
    }
    const last = trades[0];
    await send(
      `🗑️ Xóa lệnh gần nhất?\n<b>${last.side === "SELL" ? "BÁN" : "MUA"} ${fmtQty(last.qty)} ${escHtml(last.symbol)}</b> @ <code>${fmtUsd(last.price)}</code> (${fmtUsd(last.qty * last.price)})`,
      buildConfirmKeyboard("confirm:delete_last"),
    );
    return { ok: true };
  }

  // Try natural trade parsing (standalone OR contextual with pending coin)
  const pending = await kv?.get(`pending_v1:${chatKey}`, "json");
  const parsed = parseTradeText(text, {
    defaultSymbol: pending?.symbol || null,
    defaultSide: pending?.side || "BUY",
    knownSymbols: symbols,
    fx: settings.fx,
  });
  if (parsed) {
    const trade = { ...parsed, date: new Date().toISOString().slice(0, 10) };
    await kv?.put(`confirm_v1:${chatKey}`, JSON.stringify(trade), { expirationTtl: PENDING_TTL_SEC });
    await send(formatTradeConfirmMessage(trade, computeHoldings(trades), settings.fx, snap), buildConfirmKeyboard("confirm:save"));
    return { ok: true, pendingConfirm: trade };
  }

  if (pending) {
    await send(
      `Chưa hiểu định dạng cho <b>${escHtml(pending.symbol)}</b>. Hãy nhập: <code>số$ giá_mua</code> (VD: <code>117 2.24</code> hoặc <code>5tr 2.24</code>), hoặc /huy.`,
      buildAmountPromptKeyboard(pending.symbol, pending.side.toLowerCase(), cfg, settings, env),
    );
    return { ok: true };
  }

  await send(
    "Chạm <b>💵 Nhập mua</b> hoặc gõ 1 dòng:\n<code>mua 100$ SOL 60</code> · /danhmuc · /baocao · /chuky",
    buildMainReplyKeyboard(),
  );
  return { ok: true };
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (request.method === "GET" && url.pathname === "/") {
      return Response.json({ status: "ok", service: "crypto-cycle-tg-bot" });
    }
    if (request.method === "POST" && url.pathname === "/webhook") {
      const secret = env?.WEBHOOK_SECRET || "";
      const hdr = request.headers.get("X-Telegram-Bot-Api-Secret-Token") || "";
      if (!timingSafeEqualStr(secret, hdr)) {
        return new Response("Unauthorized", { status: 401 });
      }
      let update;
      try {
        update = await request.json();
      } catch {
        return new Response("Bad Request", { status: 400 });
      }
      try {
        await handleTelegramUpdate(update, env);
      } catch (err) {
        console.warn("[WARN] webhook update error:", err?.message || String(err));
      }
      return Response.json({ ok: true });
    }
    return new Response("Not Found", { status: 404 });
  },
};
