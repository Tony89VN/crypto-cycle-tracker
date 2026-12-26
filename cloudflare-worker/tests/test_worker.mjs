import test from "node:test";
import assert from "node:assert/strict";
import worker, {
  BOT_COMMANDS,
  createMemoryKv,
  parseTradeText,
  parseCapitalVnd,
  buildMainReplyKeyboard,
  buildCoinPickerKeyboard,
  buildAmountPromptKeyboard,
  buildConfirmKeyboard,
  buildNavKeyboard,
  handleTelegramUpdate,
  timingSafeEqualStr,
} from "../src/index.js";

const SAMPLE_CFG = {
  meta: {
    defaultCapitalVnd: 500_000_000,
    fxVndPerUsd: 25500,
    mode: "4060",
    googleSheetsUrl: "https://docs.google.com/spreadsheets/d/example/edit",
  },
  tranches: [
    { id: 1, name: "Đợt 1 — Thăm dò", btcMin: 44000, btcMax: 48000, pct: 15 },
    { id: 2, name: "Đợt 2 — Chiết khấu TB", btcMin: 38000, btcMax: 42000, pct: 20 },
    { id: 3, name: "Đợt 3 — Chiết khấu sâu", btcMin: 32000, btcMax: 36000, pct: 25 },
    { id: 4, name: "Đợt 4 — Capitulation", btcMin: 0, btcMax: 30000, pct: 25 },
    { id: 5, name: "Đợt 5 — Dự phòng / Fallback", btcMin: null, btcMax: null, pct: 15 },
  ],
  assets: [
    { symbol: "BTC", tier: "Core", weight4060: 25, weight9Alt: 0, buyZones: { probe: 48000, main: 42000, deep: 32000 }, tpMultiples: [2, 3, 4], tpSellPcts: [15, 25, 30] },
    { symbol: "ETH", tier: "Core", weight4060: 15, weight9Alt: 0, buyZones: { probe: 1580, main: 1350, deep: 1050 }, tpMultiples: [2, 3, 4], tpSellPcts: [15, 25, 30] },
    { symbol: "SOL", tier: "Large-Cap", weight4060: 11, weight9Alt: 18, buyZones: { probe: 60, main: 50, deep: 35 }, tpMultiples: [2, 4, 7], tpSellPcts: [25, 25, 20] },
    { symbol: "NEAR", tier: "Mid-Cap", weight4060: 7, weight9Alt: 10, buyZones: { probe: 2.3, main: 1.8, deep: 1.2 }, tpMultiples: [2, 4, 7], tpSellPcts: [25, 25, 20] },
    { symbol: "LINK", tier: "Large-Cap", weight4060: 9, weight9Alt: 15, buyZones: { probe: 8.0, main: 6.8, deep: 5.0 }, tpMultiples: [2, 4, 7], tpSellPcts: [25, 25, 20] },
    { symbol: "HYPE", tier: "Large-Cap", weight4060: 8, weight9Alt: 12, buyZones: { probe: 58, main: 45, deep: 32 }, tpMultiples: [2, 4, 7], tpSellPcts: [25, 25, 20] },
    { symbol: "XRP", tier: "Large-Cap", weight4060: 6, weight9Alt: 8, buyZones: { probe: 0.78, main: 0.65, deep: 0.45 }, tpMultiples: [2, 4, 7], tpSellPcts: [25, 25, 20] },
    { symbol: "SUI", tier: "Mid-Cap", weight4060: 7, weight9Alt: 10, buyZones: { probe: 0.58, main: 0.45, deep: 0.3 }, tpMultiples: [2, 4, 7], tpSellPcts: [25, 25, 20] },
    { symbol: "HBAR", tier: "Mid-Cap", weight4060: 5, weight9Alt: 9, buyZones: { probe: 0.05, main: 0.04, deep: 0.025 }, tpMultiples: [2, 4, 7], tpSellPcts: [25, 25, 20] },
    { symbol: "RAY", tier: "Mid-Cap", weight4060: 4, weight9Alt: 9, buyZones: { probe: 1.25, main: 1.0, deep: 0.65 }, tpMultiples: [2, 4, 7], tpSellPcts: [25, 25, 20] },
    { symbol: "ZEC", tier: "Mid-Cap", weight4060: 3, weight9Alt: 9, buyZones: { probe: 480, main: 420, deep: 300 }, tpMultiples: [2, 4, 7], tpSellPcts: [25, 25, 20] },
  ],
};

const SAMPLE_SNAP = {
  updatedAt: "2026-12-25T15:00:00Z",
  macro: { fngValue: 15, fngClass: "Extreme Fear", btcDominance: 54.4 },
  assets: {
    BTC: { price: 49600, change24h: 2.5, rsi14: 49, rsi14_4h: 62, zoneEval: { light: "yellow" } },
    NEAR: { price: 2.25, change24h: 0.9, rsi14: 40, rsi14_4h: 51, zoneEval: { light: "green" }, entryTrigger: { label: "🎯 4H xác nhận" } },
    SOL: { price: 61.5, change24h: 2.1, rsi14: 49, rsi14_4h: 59, zoneEval: { light: "yellow" } },
    ZEC: { price: 810, change24h: 6.5, rsi14: 56, rsi14_4h: 64, zoneEval: { light: "red" } },
  },
};

const SAMPLE_CYCLE = {
  coins: {
    BTC: { strategicTier: "core", scenarios: { base: { targetUsd: 175000 }, bull: { targetUsd: 240000 } } },
    NEAR: { strategicTier: "beta", scenarios: { base: { targetUsd: 17 }, bull: { targetUsd: 26 } } },
    SOL: { strategicTier: "large", scenarios: { base: { targetUsd: 369 }, bull: { targetUsd: 553 } } },
  },
};

function makeDeps() {
  const kv = createMemoryKv();
  const sent = [];
  const deps = {
    kv,
    fetchJson: async (url) => {
      if (url.includes("portfolio.json")) return SAMPLE_CFG;
      if (url.includes("cycle_research.json")) return SAMPLE_CYCLE;
      if (url.includes("market_snapshot.json")) return SAMPLE_SNAP;
      if (url.includes("okx.com")) return { data: [{ last: "2.25" }] };
      return null;
    },
    tgApi: async (method, payload) => {
      sent.push({ method, payload });
      return { ok: true };
    },
  };
  return { kv, sent, deps };
}

function assertNoWebApp(kb) {
  const s = JSON.stringify(kb);
  assert.ok(!s.includes("web_app"), `Keyboard must not contain web_app: ${s}`);
  for (const row of kb.inline_keyboard || []) {
    for (const btn of row) {
      if (btn.callback_data) {
        assert.ok(Buffer.byteLength(btn.callback_data, "utf8") <= 64, `callback_data too long: ${btn.callback_data}`);
      }
    }
  }
}

test("parseTradeText handles contextual, standalone, VND, USD, comma, and invalid inputs", () => {
  const eth = parseTradeText("200 1600", { defaultSymbol: "ETH" });
  assert.equal(eth.side, "BUY");
  assert.equal(eth.symbol, "ETH");
  assert.equal(eth.currency, "USD");
  assert.equal(eth.amountUsd, 200);
  assert.equal(eth.price, 1600);
  assert.equal(eth.qty, 0.125);

  assert.equal(parseTradeText("$ 200 @ 1600", { defaultSymbol: "ETH" }).amountUsd, 200);
  assert.equal(parseTradeText("200$ 1600", { defaultSymbol: "ETH" }).amountUsd, 200);
  assert.equal(parseTradeText("200,5 1600,5", { defaultSymbol: "ETH" }).amount, 200.5);
  assert.equal(parseTradeText("mua 200$ ETH 1600").qty, 0.125);
  assert.equal(parseTradeText("/mua@cr_tony_bot NEAR 100 2.5").symbol, "NEAR");
  assert.equal(parseTradeText("buy 100 sol 60").symbol, "SOL");
  assert.equal(parseTradeText("bán 20 NEAR 5.5").side, "SELL");
  assert.equal(parseTradeText("mua ETH giá 1600 với 200$").price, 1600);

  const vnd = parseTradeText("5tr 60", { defaultSymbol: "SOL", fx: 25500 });
  assert.equal(vnd.currency, "VND");
  assert.equal(vnd.amount, 5_000_000);
  assert.ok(Math.abs(vnd.amountUsd - 5_000_000 / 25500) < 0.01);

  assert.equal(parseTradeText("3tr5 2.5", { defaultSymbol: "NEAR" }).amount, 3_500_000);
  assert.equal(parseTradeText("5.000.000 60", { defaultSymbol: "SOL" }).currency, "VND");

  // Reject invalid
  assert.equal(parseTradeText("mua 100 DOGE 0.2"), null);
  assert.equal(parseTradeText("mua 0 SOL 60"), null);
  assert.equal(parseTradeText("mua -100 SOL 60"), null);
  assert.equal(parseTradeText("mua bán 100 SOL 60"), null);
  assert.equal(parseTradeText("hello"), null);
  assert.equal(parseTradeText("100"), null);
});

test("parseCapitalVnd parses Vietnamese capital shorthands", () => {
  assert.equal(parseCapitalVnd("/von 500tr"), 500_000_000);
  assert.equal(parseCapitalVnd("/von 1tỷ"), 1_000_000_000);
  assert.equal(parseCapitalVnd("/von 300000000"), 300_000_000);
  assert.equal(parseCapitalVnd("/von 10"), null);
});

test("all native keyboards have zero web_app keys and valid callback_data <= 64B", () => {
  assertNoWebApp(buildMainReplyKeyboard());
  assertNoWebApp(buildCoinPickerKeyboard("buy"));
  assertNoWebApp(buildAmountPromptKeyboard("SOL", "buy", SAMPLE_CFG));
  assertNoWebApp(buildConfirmKeyboard());
  assertNoWebApp(buildNavKeyboard(SAMPLE_CFG));
  assert.ok(BOT_COMMANDS.length >= 8);
});

test("full conversational buy -> confirm -> portfolio -> delete flow", async () => {
  const { sent, deps } = makeDeps();
  const env = { TELEGRAM_BOT_TOKEN: "test-tok", TELEGRAM_CHAT_ID: "123456789" };

  // 1. Tap "💵 Nhập mua"
  await handleTelegramUpdate({ message: { chat: { id: 123456789 }, text: "💵 Nhập mua" } }, env, deps);
  assert.match(sent.at(-1).payload.text, /MUA/);
  assertNoWebApp(sent.at(-1).payload.reply_markup);

  // 2. Tap SOL coin button
  await handleTelegramUpdate({ callback_query: { id: "c1", data: "buy:SOL", message: { chat: { id: 123456789 } } } }, env, deps);
  assert.match(sent.at(-1).payload.text, /MUA <b>SOL<\/b>|MUA.*SOL/);

  // 3. Type "150 60"
  await handleTelegramUpdate({ message: { chat: { id: 123456789 }, text: "150 60" } }, env, deps);
  assert.match(sent.at(-1).payload.text, /2\.5 SOL/);

  // 4. Confirm save
  await handleTelegramUpdate({ callback_query: { id: "c2", data: "confirm:save", message: { chat: { id: 123456789 } } } }, env, deps);
  assert.match(sent.at(-1).payload.text, /ĐÃ LƯU MUA 2\.5 SOL/);

  // 5. Portfolio reflects saved trade
  await handleTelegramUpdate({ message: { chat: { id: 123456789 }, text: "💼 Danh mục" } }, env, deps);
  assert.match(sent.at(-1).payload.text, /SOL.*2\.5/);

  // 6. Capital change & views
  await handleTelegramUpdate({ message: { chat: { id: 123456789 }, text: "/von 300tr" } }, env, deps);
  assert.match(sent.at(-1).payload.text, /300\.00 tr VND/);

  for (const v of ["view:tech", "view:cycle", "view:va", "view:sim", "view:charts"]) {
    await handleTelegramUpdate({ callback_query: { id: v, data: v, message: { chat: { id: 123456789 } } } }, env, deps);
    assert.ok(sent.at(-1).payload.text.length > 10 && sent.at(-1).payload.text.length <= 4096);
    assertNoWebApp(sent.at(-1).payload.reply_markup);
  }

  // 7. Delete last trade with confirm
  await handleTelegramUpdate({ message: { chat: { id: 123456789 }, text: "/xoa" } }, env, deps);
  await handleTelegramUpdate({ callback_query: { id: "del", data: "confirm:delete_last", message: { chat: { id: 123456789 } } } }, env, deps);
  assert.match(sent.at(-1).payload.text, /Đã xóa lệnh gần nhất/);
});

test("unauthorized chat_id is strictly ignored", async () => {
  const { sent, deps } = makeDeps();
  const env = { TELEGRAM_BOT_TOKEN: "test-tok", TELEGRAM_CHAT_ID: "123456789" };
  const res = await handleTelegramUpdate({ message: { chat: { id: 999999 }, text: "/danhmuc" } }, env, deps);
  assert.equal(res.unauthorized, true);
  assert.equal(sent.length, 0);
});

test("worker fetch verifies webhook secret header and exposes clean health endpoint", async () => {
  assert.equal(timingSafeEqualStr("abc", "abc"), true);
  assert.equal(timingSafeEqualStr("abc", "abd"), false);
  assert.equal(timingSafeEqualStr("", ""), false);

  const env = { WEBHOOK_SECRET: "super-secret-xyz", TELEGRAM_BOT_TOKEN: "t", TELEGRAM_CHAT_ID: "1" };
  const health = await worker.fetch(new Request("https://example.workers.dev/"), env);
  assert.equal(health.status, 200);
  const body = await health.json();
  assert.equal(body.status, "ok");

  const unauth = await worker.fetch(new Request("https://example.workers.dev/webhook", { method: "POST", body: "{}" }), env);
  assert.equal(unauth.status, 401);

  const bad = await worker.fetch(
    new Request("https://example.workers.dev/webhook", {
      method: "POST",
      headers: { "X-Telegram-Bot-Api-Secret-Token": "wrong" },
      body: "{}",
    }),
    env,
  );
  assert.equal(bad.status, 401);

  const ok = await worker.fetch(
    new Request("https://example.workers.dev/webhook", {
      method: "POST",
      headers: { "X-Telegram-Bot-Api-Secret-Token": "super-secret-xyz", "Content-Type": "application/json" },
      body: JSON.stringify({}),
    }),
    env,
  );
  assert.equal(ok.status, 200);
});
