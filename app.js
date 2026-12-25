(() => {
  const STORAGE_KEY = 'crypto_cycle_tracker_v2';
  const LEGACY_KEY = 'crypto_cycle_tracker_v1';

  let baseConfig = null;
  let cycleResearch = null;
  let marketSnapshot = null;
  let lastSavedTrade = null;
  let activateTabById = null;

  const tg = window.Telegram?.WebApp || null;
  const isTelegramMiniApp = Boolean(
    tg && (
      (typeof tg.initData === 'string' && tg.initData.length > 0) ||
      (typeof tg.platform === 'string' && tg.platform !== 'unknown')
    )
  );
  let lastQbCopyMessage = '';
  let qbCopyTimer = null;
  let qbCalcState = { symbol: 'SOL', usd: 0, qty: 0 };

  let state = {
    mode: '4060',
    capitalVnd: 500000000,
    fx: 25500,
    weights: {},
    trades: [],
    tranchesActive: [true, true, true, false, false],
    theme: 'auto',
    previewType: 'daily',
    techFilter: 'all',
    cycleScenario: 'base',
    cycleEntryBasis: 'spot',
    cycleTierFilter: 'all',
    cycleSortBy: 'activeMult',
    cycleSortDir: 'desc',
    cycleSelectedCoin: 'SOL',
  };

  let liveData = {};
  let macro = { btcDominance: null, totalMcapUsd: null, fngValue: null, fngClass: null };

  const $ = (id) => document.getElementById(id);
  const fmtTrieu = (vnd) => `${(vnd / 1e6).toLocaleString('vi-VN', { maximumFractionDigits: 1 })} tr`;
  const fmtVndSmart = (vnd) => {
    if (vnd === null || vnd === undefined || !Number.isFinite(vnd)) return '0 tr';
    if (Math.abs(vnd) >= 1e9) return `${(vnd / 1e9).toLocaleString('vi-VN', { maximumFractionDigits: 2 })} tỷ`;
    return `${(vnd / 1e6).toLocaleString('vi-VN', { maximumFractionDigits: 1 })} tr`;
  };
  const fmtUsd = (p) => {
    if (p === null || p === undefined || !Number.isFinite(p) || p < 0) return '--';
    if (p === 0) return '$0';
    if (p >= 1000) return `$${Math.round(p).toLocaleString('en-US')}`;
    if (p >= 10) return `$${p.toFixed(2)}`;
    if (p >= 0.5) return `$${p.toFixed(3)}`;
    return `$${p.toFixed(4)}`;
  };
  const fmtCompactUsd = (val) => {
    if (!val || !Number.isFinite(val) || val <= 0) return '--';
    if (val >= 1e9) return `$${(val / 1e9).toFixed(2)}B`;
    if (val >= 1e6) return `$${(val / 1e6).toFixed(1)}M`;
    return `$${(val / 1e3).toFixed(0)}K`;
  };
  const fmtMcapB = (b) => {
    if (b === null || b === undefined || !Number.isFinite(b) || b <= 0) return '--';
    if (b >= 1000) return `$${(b / 1000).toFixed(2)}T`;
    return `$${b >= 100 ? b.toFixed(0) : b.toFixed(1)}B`;
  };
  const fmtMult = (m) => {
    if (m === null || m === undefined || !Number.isFinite(m) || m <= 0) return '--';
    return `x${m >= 10 ? m.toFixed(1) : m.toFixed(2)}`;
  };
  const fmtPct = (v) => `${v >= 0 ? '+' : ''}${v.toFixed(1)}%`;
  const escapeHtml = (s) => String(s ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');

  function formatBinanceQty(qty) {
    if (!Number.isFinite(qty) || qty <= 0) return '';
    let dec = 2;
    if (qty < 0.01) dec = 6;
    else if (qty < 1) dec = 5;
    else if (qty < 100) dec = 4;
    return qty.toFixed(dec).replace(/\.?0+$/, '');
  }

  function legacyCopyText(text) {
    const previousFocus = document.activeElement;
    const field = Object.assign(document.createElement('textarea'), { value: text });
    field.setAttribute('readonly', '');
    field.style.cssText = 'position:fixed;inset-block-start:0;opacity:0';
    document.body.append(field);
    field.select();
    try {
      return document.execCommand('copy');
    } catch (_) {
      return false;
    } finally {
      field.remove();
      previousFocus?.focus?.({ preventScroll: true });
    }
  }

  async function copyTextWithFallback(text) {
    if (!text) return false;
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(text);
        return true;
      }
    } catch (_) {}
    return legacyCopyText(text);
  }

  function getValidPrice(p) {
    return typeof p === 'number' && Number.isFinite(p) && p > 0 ? p : null;
  }

  const CLOUD_KEY = 'crypto_cycle_tma_v1';
  let cloudSaveTimer = null;

  function sanitizeTradeEntry(t) {
    if (!t || typeof t !== 'object') return null;
    const sym = String(t.symbol || '').toUpperCase().trim();
    const price = Number(t.price);
    const qty = Number(t.qty);
    if (!sym || !(price > 0) || !(qty > 0)) return null;
    const side = t.side === 'SELL' ? 'SELL' : 'BUY';
    const date = /^\d{4}-\d{2}-\d{2}$/.test(String(t.date || '')) ? String(t.date) : new Date().toISOString().slice(0, 10);
    return { date, symbol: sym, side, price, qty, note: String(t.note || '').slice(0, 200) };
  }

  function sanitizeBackupPayload(parsed) {
    if (!parsed || typeof parsed !== 'object') return null;
    const out = {};
    if (Number.isFinite(Number(parsed.capitalVnd)) && Number(parsed.capitalVnd) >= 1000000) {
      out.capitalVnd = Math.min(50000000000, Math.round(Number(parsed.capitalVnd)));
    }
    if (Number.isFinite(Number(parsed.fx)) && Number(parsed.fx) >= 15000 && Number(parsed.fx) <= 50000) {
      out.fx = Math.round(Number(parsed.fx));
    }
    if (parsed.mode === '4060' || parsed.mode === '9alt') out.mode = parsed.mode;
    if (parsed.theme === 'auto' || parsed.theme === 'light' || parsed.theme === 'dark') out.theme = parsed.theme;
    if (parsed.customWeights && typeof parsed.customWeights === 'object') {
      const cw = {};
      for (const [k, v] of Object.entries(parsed.customWeights)) {
        const n = Number(v);
        if (Number.isFinite(n) && n >= 0 && n <= 100) cw[String(k).toUpperCase()] = n;
      }
      out.customWeights = cw;
    }
    if (Array.isArray(parsed.trades)) {
      out.trades = parsed.trades.map(sanitizeTradeEntry).filter(Boolean).slice(0, 300);
    }
    if (Array.isArray(parsed.tranchesActive) && parsed.tranchesActive.length === 5) {
      out.tranchesActive = parsed.tranchesActive.map(Boolean);
    }
    if (Number.isFinite(Number(parsed.updatedAt)) && Number(parsed.updatedAt) > 0) {
      out.updatedAt = Number(parsed.updatedAt);
    }
    return out;
  }

  function saveToTelegramCloud() {
    if (!isTelegramMiniApp || !tg?.CloudStorage?.setItem) return;
    clearTimeout(cloudSaveTimer);
    cloudSaveTimer = setTimeout(() => {
      try {
        let tradesSlice = Array.isArray(state.trades) ? state.trades.slice(0, 30) : [];
        let payload = JSON.stringify({
          capitalVnd: state.capitalVnd,
          fx: state.fx,
          mode: state.mode,
          theme: state.theme,
          customWeights: state.customWeights,
          trades: tradesSlice,
          updatedAt: state.updatedAt || Date.now(),
        });
        while (payload.length > 3800 && tradesSlice.length > 0) {
          tradesSlice = tradesSlice.slice(0, -1);
          payload = JSON.stringify({
            capitalVnd: state.capitalVnd,
            fx: state.fx,
            mode: state.mode,
            theme: state.theme,
            trades: tradesSlice,
            updatedAt: state.updatedAt || Date.now(),
          });
        }
        if (payload.length <= 4000) {
          tg.CloudStorage.setItem(CLOUD_KEY, payload, () => {});
        }
      } catch (_) {}
    }, 250);
  }

  function loadFromTelegramCloud() {
    return new Promise((resolve) => {
      if (!isTelegramMiniApp || !tg?.CloudStorage?.getItem) {
        resolve(false);
        return;
      }
      try {
        tg.CloudStorage.getItem(CLOUD_KEY, (err, raw) => {
          if (err || !raw) {
            resolve(false);
            return;
          }
          try {
            const clean = sanitizeBackupPayload(JSON.parse(raw));
            if (!clean) { resolve(false); return; }
            const localTrades = Array.isArray(state.trades) ? state.trades.length : 0;
            const cloudTrades = Array.isArray(clean.trades) ? clean.trades.length : 0;
            const cloudNewer = (clean.updatedAt || 0) > (state.updatedAt || 0);
            if (cloudNewer || (localTrades === 0 && cloudTrades > 0)) {
              state = { ...state, ...clean };
              try { localStorage.setItem(STORAGE_KEY, JSON.stringify(state)); } catch (_) {}
              resolve(true);
              return;
            }
          } catch (_) {}
          resolve(false);
        });
      } catch (_) {
        resolve(false);
      }
    });
  }

  function saveState() {
    state.updatedAt = Date.now();
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify(state)); } catch (_) {}
    saveToTelegramCloud();
  }

  function loadSavedState() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY) || localStorage.getItem(LEGACY_KEY);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (parsed && typeof parsed === 'object') {
          state = { ...state, ...parsed };
          const clean = sanitizeBackupPayload(parsed);
          if (clean) state = { ...state, ...clean };
        }
      }
    } catch (_) {}
    if (!['conservative', 'base', 'bull'].includes(state.cycleScenario)) state.cycleScenario = 'base';
    if (!['spot', 'blended'].includes(state.cycleEntryBasis)) state.cycleEntryBasis = 'spot';
    if (!['all', 'core', 'large', 'beta', 'watch', 'alts', 'green'].includes(state.cycleTierFilter)) state.cycleTierFilter = 'all';
    if (!['symbol', 'signal', 'athMult', 'activeMult', 'mcap', 'risk', 'weight'].includes(state.cycleSortBy)) state.cycleSortBy = 'activeMult';
    if (!['asc', 'desc'].includes(state.cycleSortDir)) state.cycleSortDir = 'desc';
    if (typeof state.cycleSelectedCoin !== 'string' || !state.cycleSelectedCoin) state.cycleSelectedCoin = 'SOL';
  }

  function getResolvedTheme() {
    if (state.theme === 'light' || state.theme === 'dark') return state.theme;
    if (isTelegramMiniApp && (tg.colorScheme === 'dark' || tg.colorScheme === 'light')) return tg.colorScheme;
    return window.matchMedia?.('(prefers-color-scheme: dark)')?.matches ? 'dark' : 'light';
  }

  function syncTelegramChrome() {
    if (!isTelegramMiniApp) return;
    const resolved = getResolvedTheme();
    const headerBg = resolved === 'dark' ? '#111827' : '#ffffff';
    const pageBg = resolved === 'dark' ? '#0b1120' : '#f8fafc';
    try { tg.setHeaderColor?.(headerBg); } catch (_) {}
    try { tg.setBackgroundColor?.(pageBg); } catch (_) {}
    try { tg.setBottomBarColor?.(headerBg); } catch (_) {}
  }

  function syncTelegramBackButton(show) {
    if (!isTelegramMiniApp || !tg?.BackButton) return;
    try {
      if (show) tg.BackButton.show?.();
      else tg.BackButton.hide?.();
    } catch (_) {}
  }

  function tgHapticImpact(style = 'light') {
    if (!isTelegramMiniApp) return;
    try { tg.HapticFeedback?.impactOccurred?.(style); } catch (_) {}
  }

  function tgHapticNotify(type = 'success') {
    if (!isTelegramMiniApp) return;
    try { tg.HapticFeedback?.notificationOccurred?.(type); } catch (_) {}
  }

  function initTelegramMiniApp() {
    if (!isTelegramMiniApp) return;
    document.documentElement.setAttribute('data-tma', 'true');
    try { tg.ready?.(); } catch (_) {}
    try { tg.expand?.(); } catch (_) {}
    applyTheme();
    try {
      tg.onEvent?.('themeChanged', () => {
        if (state.theme === 'auto') applyTheme();
      });
    } catch (_) {}
    try {
      tg.BackButton?.onClick?.(() => {
        const dlg = $('quick-buy-dialog');
        if (dlg?.open) dlg.close();
      });
    } catch (_) {}
    syncTelegramBackButton(Boolean($('quick-buy-dialog')?.open));
    document.addEventListener('click', (e) => {
      const anchor = e.target.closest?.('a[href]');
      if (!anchor || e.defaultPrevented) return;
      const href = anchor.getAttribute('href') || '';
      if (!href || href === '#') return;
      const isExternalTarget = anchor.classList.contains('binance-btn')
        || href.startsWith('https://app.binance.com/')
        || href.startsWith('https://docs.google.com/');
      if (!isExternalTarget) return;
      if (typeof tg.openLink === 'function') {
        try {
          tg.openLink(anchor.href);
          e.preventDefault();
        } catch (_) {}
      }
    });
  }

  function applyTheme() {
    const root = document.documentElement;
    const meta = document.querySelector('meta[name="color-scheme"]');
    const pinned = (state.theme === 'light' || state.theme === 'dark')
      ? state.theme
      : (isTelegramMiniApp && (tg.colorScheme === 'dark' || tg.colorScheme === 'light') ? tg.colorScheme : null);
    if (pinned) {
      root.setAttribute('data-theme', pinned);
      if (meta) meta.setAttribute('content', pinned);
    } else {
      root.removeAttribute('data-theme');
      if (meta) meta.setAttribute('content', 'light dark');
    }
    syncTelegramChrome();
  }

  function getWeight(asset) {
    if (state.weights && typeof state.weights[asset.symbol] === 'number') return state.weights[asset.symbol];
    return state.mode === '4060' ? asset.weight4060 : asset.weight9Alt;
  }

  function evaluateZones(price, z, rsi14 = null) {
    if (!getValidPrice(price) || !z || !(z.probe > 0)) {
      return {
        light: 'yellow',
        status: 'unknown',
        cls: 'signal-yellow',
        badge: '🟡 THIẾU GIÁ',
        buyText: z ? `${fmtUsd(z.main)} – ${fmtUsd(z.probe)}` : '--',
        waitText: 'Đang chờ dữ liệu giá hợp lệ',
      };
    }
    const pctAbove = z.probe > 0 ? ((price - z.probe) / z.probe) * 100 : 0;
    if (price > z.probe * 1.20 || (price > z.probe && rsi14 !== null && rsi14 >= 70)) {
      return {
        light: 'red',
        status: 'stop',
        cls: 'signal-red',
        badge: `🔴 ĐỨNG NGOÀI (+${pctAbove.toFixed(0)}%)`,
        buyText: `${fmtUsd(z.main)} – ${fmtUsd(z.probe)}`,
        waitText: `Quá nóng — không FOMO, chờ <= ${fmtUsd(z.probe)}`,
      };
    }
    if (price <= z.deep) {
      return {
        light: 'green',
        status: 'deep',
        cls: 'signal-green',
        badge: '🟢 MUA MẠNH (Sâu)',
        buyText: `<= ${fmtUsd(z.deep)}`,
        waitText: 'Đã ở vùng chiết khấu sâu nhất (Đợt 3–4)',
      };
    }
    if (price <= z.main) {
      return {
        light: 'green',
        status: 'main',
        cls: 'signal-green',
        badge: '🟢 MUA CHÍNH',
        buyText: `${fmtUsd(z.deep)} – ${fmtUsd(z.main)}`,
        waitText: `Vùng mua sâu hơn <= ${fmtUsd(z.deep)}`,
      };
    }
    if (price <= z.probe) {
      return {
        light: 'green',
        status: 'probe',
        cls: 'signal-green',
        badge: '🟢 MUA ĐƯỢC (Thăm dò)',
        buyText: `${fmtUsd(z.main)} – ${fmtUsd(z.probe)}`,
        waitText: `Vùng mua mạnh ${fmtUsd(z.deep)} – ${fmtUsd(z.main)}`,
      };
    }
    return {
      light: 'yellow',
      status: 'wait',
      cls: 'signal-yellow',
      badge: `🟡 CHỜ (+${pctAbove.toFixed(1)}%)`,
      buyText: `${fmtUsd(z.main)} – ${fmtUsd(z.probe)}`,
      waitText: `Chờ chỉnh về <= ${fmtUsd(z.probe)}`,
    };
  }

  function evaluateEntryTrigger(zoneEval, trend4h, rsi4h) {
    const light = zoneEval?.light || 'yellow';
    const code4h = trend4h?.code || 'unknown';
    if (light === 'red') return { code: 'stay_out', label: '🔴 1D Đỏ — đứng ngoài (bỏ qua 4H)' };
    if (light === 'yellow') {
      if (code4h === 'hot_up' || (typeof rsi4h === 'number' && rsi4h >= 65)) {
        return { code: 'wait_hot', label: '⏳ 4H đang nóng — tuyệt đối không FOMO' };
      }
      return { code: 'wait_dip', label: '⏳ Chờ chỉnh thêm về vùng mua' };
    }
    if (['up', 'rebound', 'turning_up'].includes(code4h)) {
      return { code: 'buy_now', label: '🎯 Bấm cò đẹp — 4H xác nhận bật lên' };
    }
    if (code4h === 'hot_up') return { code: 'buy_pullback', label: '✅ Trong vùng mua — canh nhịp test EMA20 4H' };
    if (code4h === 'oversold_down') return { code: 'buy_split_oversold', label: '🎯 4H quá bán — rải mua từng phần' };
    if (code4h === 'pullback') return { code: 'buy_limit', label: '✅ Mua dần quanh hỗ trợ 4H' };
    if (code4h === 'down') return { code: 'buy_cautious', label: '⚠️ 4H đang rơi — mua 50% + Limit thấp hơn 3–5%' };
    return { code: 'buy_ok', label: '✅ Trong vùng mua — giải ngân theo kế hoạch' };
  }

  function getAssetMarket(asset) {
    const snap = marketSnapshot?.assets?.[asset.symbol] || {};
    const live = liveData[asset.symbol] || {};
    const price = getValidPrice(live.price) ?? getValidPrice(snap.price) ?? getValidPrice(asset.refPriceUsd) ?? 0;
    const rsi14 = snap.rsi14 ?? null;
    const zoneEval = evaluateZones(price, asset.buyZones, rsi14);
    const entryTrigger = evaluateEntryTrigger(zoneEval, snap.trend4h, snap.rsi14_4h);
    return {
      ...snap,
      ...live,
      price,
      change24h: live.change24h ?? snap.change24h ?? 0,
      change7d: snap.change7d ?? 0,
      change30d: snap.change30d ?? 0,
      vol24hUsd: live.vol24hUsd || snap.vol24hUsd || 0,
      oiUsd: snap.oiUsd || live.oiUsd || null,
      fundingRatePct: live.fundingRatePct ?? snap.fundingRatePct ?? null,
      zoneEval,
      entryTrigger,
    };
  }

  function computeHoldingsMap() {
    const map = {};
    for (const a of baseConfig.assets) map[a.symbol] = { qty: 0, buyCostUsd: 0, buyQty: 0, netCostUsd: 0 };
    for (const t of state.trades) {
      const h = map[t.symbol];
      if (!h) continue;
      const usd = t.price * t.qty;
      if (t.side === 'BUY') {
        h.qty += t.qty;
        h.buyQty += t.qty;
        h.buyCostUsd += usd;
        h.netCostUsd += usd;
      } else {
        h.qty = Math.max(0, h.qty - t.qty);
        h.netCostUsd = Math.max(0, h.netCostUsd - usd);
      }
    }
    for (const sym of Object.keys(map)) {
      map[sym].avgEntryUsd = map[sym].buyQty > 0 ? map[sym].buyCostUsd / map[sym].buyQty : 0;
    }
    return map;
  }

  async function loadSnapshotAndLive() {
    const badge = $('price-status-badge');
    badge.textContent = 'Đang tải dữ liệu kỹ thuật...';
    badge.className = 'badge';

    // 1. Load public OKX technical snapshot (EMA20/50/200, RSI14, Vol vs TB20, OB, OI for all 11 coins)
    try {
      const sResp = await fetch(`./data/market_snapshot.json?t=${Date.now()}`);
      if (sResp.ok) {
        marketSnapshot = await sResp.json();
        if (marketSnapshot.macro) macro = { ...macro, ...marketSnapshot.macro };
      }
    } catch (_) {}

    // 2. Overlay real-time Hyperliquid prices, 24h volume, OI & funding directly from browser (CORS: *)
    try {
      const hlResp = await fetch('https://api.hyperliquid.xyz/info', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ type: 'metaAndAssetCtxs' }),
      });
      if (hlResp.ok) {
        const [meta, ctxs] = await hlResp.json();
        meta.universe.forEach((u, i) => {
          const c = ctxs[i];
          const px = Number(c.markPx || 0);
          const prev = Number(c.prevDayPx || px);
          if (px > 0) {
            liveData[u.name] = {
              price: px,
              change24h: prev ? ((px - prev) / prev) * 100 : 0,
              vol24hUsd: Number(c.dayNtlVlm || 0),
              oiUsd: Number(c.openInterest || 0) * px,
              fundingRatePct: Number(c.funding || 0) * 8 * 100,
              source: 'Live Hyperliquid',
            };
          }
        });
      }
    } catch (_) {}

    // 3. Refresh RAY (and any missing) from CoinGecko simple price + Fear & Greed
    try {
      const cgResp = await fetch('https://api.coingecko.com/api/v3/simple/price?ids=raydium,bitcoin,ethereum&vs_currencies=usd&include_24hr_change=true');
      if (cgResp.ok) {
        const d = await cgResp.json();
        if (d.raydium?.usd) {
          liveData.RAY = {
            ...(liveData.RAY || {}),
            price: Number(d.raydium.usd),
            change24h: Number(d.raydium.usd_24h_change || 0),
            source: 'Live CoinGecko',
          };
        }
      }
    } catch (_) {}

    try {
      const fResp = await fetch('https://api.alternative.me/fng/?limit=1');
      if (fResp.ok) {
        const f = await fResp.json();
        if (f.data?.[0]) {
          macro.fngValue = Number(f.data[0].value);
          macro.fngClass = f.data[0].value_classification;
        }
      }
    } catch (_) {}

    const nowStr = new Date().toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit' });
    badge.textContent = `Trực tiếp • ${nowStr}`;
    badge.className = 'badge ok';
    if (macro.fngValue !== null) {
      $('fng-badge').textContent = `Fear & Greed: ${macro.fngValue}/100 (${macro.fngClass})`;
    }
    if (marketSnapshot?.updatedAt) {
      const snapTime = new Date(marketSnapshot.updatedAt).toLocaleString('vi-VN', { timeZone: 'Asia/Ho_Chi_Minh' });
      $('tech-updated-note').textContent = `EMA/OB/OI nền OKX cập nhật ${snapTime} • Giá & Funding làm mới trực tiếp từ Hyperliquid/CoinGecko`;
    }

    renderAll();
  }

  function renderHeader(holdings) {
    $('capital-input').value = state.capitalVnd;
    $('fx-input').value = state.fx;
    $('capital-usd-label').textContent = `≈ ${fmtUsd(state.capitalVnd / state.fx)}`;
    $('btn-mode-4060').setAttribute('aria-pressed', String(state.mode === '4060'));
    $('btn-mode-9alt').setAttribute('aria-pressed', String(state.mode === '9alt'));

    const btcM = getAssetMarket(baseConfig.assets[0]);
    const btcP = getValidPrice(btcM.price);
    const ath = baseConfig.meta.btcAthUsd || 126080;
    if (btcP) {
      $('btc-cycle-banner').textContent = btcP >= ath
        ? `BTC: ${fmtUsd(btcP)} • Vượt ATH $126,080 (+${(((btcP - ath) / ath) * 100).toFixed(1)}%)`
        : `BTC: ${fmtUsd(btcP)} • Cách ATH $126,080: -${((1 - btcP / ath) * 100).toFixed(1)}%`;
    } else {
      $('btc-cycle-banner').textContent = 'BTC: -- • Cách ATH $126,080: --%';
    }

    let totalCostVnd = 0, totalValVnd = 0;
    for (const a of baseConfig.assets) {
      const h = holdings[a.symbol];
      if (h.qty > 0 && h.avgEntryUsd > 0) {
        totalCostVnd += h.qty * h.avgEntryUsd * state.fx;
        totalValVnd += h.qty * getAssetMarket(a).price * state.fx;
      }
    }
    $('header-real-summary').textContent = `${fmtTrieu(totalCostVnd)} / ${fmtTrieu(state.capitalVnd)} VND`;
    if (totalCostVnd > 0) {
      const pnl = totalValVnd - totalCostVnd;
      const pct = (pnl / totalCostVnd) * 100;
      $('header-pnl-summary').innerHTML = `Giá trị: <strong>${fmtTrieu(totalValVnd)}</strong> (<span class="${pnl >= 0 ? 'text-success' : 'text-danger'}">${fmtPct(pct)}</span>)`;
    } else {
      $('header-pnl-summary').textContent = 'Chưa có lệnh mua — 100% tiền mặt dự phòng';
    }
  }

  function getExchangeUrl(symbol) {
    const tmpl = baseConfig?.meta?.exchangeSpotUrlTemplate || 'https://app.binance.com/vi/trade/{SYMBOL}_USDT?type=spot';
    return tmpl.replace('{SYMBOL}', encodeURIComponent(symbol.toUpperCase()));
  }

  function renderTechTable() {
    const filter = state.techFilter || 'all';
    const exName = baseConfig?.meta?.exchangeName || 'Binance';

    const allWithMarket = baseConfig.assets.map((a) => ({ a, m: getAssetMarket(a) }));
    const cntGreen = allWithMarket.filter((x) => x.m.zoneEval.light === 'green').length;
    const cntYellow = allWithMarket.filter((x) => x.m.zoneEval.light === 'yellow').length;
    const cntRed = allWithMarket.filter((x) => x.m.zoneEval.light === 'red').length;
    if ($('cnt-all')) $('cnt-all').textContent = String(allWithMarket.length);
    if ($('cnt-green')) $('cnt-green').textContent = String(cntGreen);
    if ($('cnt-yellow')) $('cnt-yellow').textContent = String(cntYellow);
    if ($('cnt-red')) $('cnt-red').textContent = String(cntRed);

    document.querySelectorAll('button[data-tfilter]').forEach((btn) => {
      btn.setAttribute('aria-pressed', String(btn.getAttribute('data-tfilter') === filter));
    });

    const rows = allWithMarket.filter(({ a, m }) => {
      if (filter === 'green') return m.zoneEval.light === 'green';
      if (filter === 'yellow') return m.zoneEval.light === 'yellow';
      if (filter === 'red') return m.zoneEval.light === 'red';
      if (filter === 'alts') return a.tier !== 'Core';
      return true;
    });

    $('tech-tbody').innerHTML = rows.map(({ a, m }) => {
      const z = m.zoneEval;
      const volRatio = m.volRatio20d ? `${m.volRatio20d.toFixed(2)}x TB20` : '--';
      const volCls = m.volRatio20d >= 1.5 ? 'text-success' : (m.volRatio20d && m.volRatio20d < 0.75 ? 'text-warning' : 'muted');

      const ob = m.ob;
      const bidPct = ob ? ob.bidPct : 50;
      const askPct = ob ? ob.askPct : 50;
      const obHtml = ob
        ? `<div class="tech-stack">
             <div>Mua <strong class="text-success">${bidPct.toFixed(0)}%</strong> / Bán <span class="text-danger">${askPct.toFixed(0)}%</span></div>
             <div class="ob-bar"><div class="ob-bid" style="width:${bidPct}%"></div><div class="ob-ask" style="width:${askPct}%"></div></div>
             <div class="muted mono">Tường: ${fmtUsd(ob.buyWall)} / ${fmtUsd(ob.sellWall)}</div>
           </div>`
        : '<span class="muted">--</span>';

      const fundStr = m.fundingRatePct !== null && m.fundingRatePct !== undefined
        ? `${m.fundingRatePct >= 0 ? '+' : ''}${m.fundingRatePct.toFixed(4)}%`
        : '--';

      const cycleCoin = cycleResearch?.coins?.[a.symbol];
      const baseCycleMult = cycleCoin && getValidPrice(m.price)
        ? calcMultiple(cycleCoin.scenarios?.base?.targetUsd, m.price)
        : null;
      const cycleJumpHtml = cycleCoin
        ? `<div style="margin-top:4px;"><button type="button" class="cycle-jump-pill mono" data-jump-cycle="${a.symbol}" title="Xem đánh giá chu kỳ 2027–2029 của ${a.symbol}">📈 ${baseCycleMult ? `${fmtMult(baseCycleMult)} Cơ sở` : 'Chu kỳ'}</button></div>`
        : '';

      return `
        <tr data-tech-row="${a.symbol}">
          <th>
            <div style="display:flex;align-items:center;gap:6px;">
              <button type="button" class="coin-pick-btn" data-coin-buy="${a.symbol}" title="Bấm để nhập số $ &amp; giá mua ${a.symbol}">${a.symbol}</button>
              <span class="badge">${a.tier}</span>
            </div>
            <div class="mono" style="margin-top:2px;">${fmtUsd(m.price)} <span class="${m.change24h >= 0 ? 'text-success' : 'text-danger'}">${m.change24h >= 0 ? '▲' : '▼'}${fmtPct(m.change24h)}</span></div>
            ${cycleJumpHtml}
          </th>
          <td data-label="EMA & RSI (1D / 4H)">
            <div class="tech-stack mono">
              <div><strong>1D</strong> 20: ${fmtUsd(m.ema20)} • 50: ${fmtUsd(m.ema50)}</div>
              <div>200: ${fmtUsd(m.ema200)}${m.rsi14 ? ` • RSI: <strong>${m.rsi14.toFixed(0)}</strong>` : ''}</div>
              <div class="muted"><strong>4H</strong> 20: ${fmtUsd(m.ema20_4h)} • 50: ${fmtUsd(m.ema50_4h)}${m.rsi14_4h ? ` • RSI: <strong>${m.rsi14_4h.toFixed(0)}</strong>` : ''}</div>
            </div>
          </td>
          <td data-label="Vol & OI">
            <div class="tech-stack mono">
              <div>Vol: <strong>${fmtCompactUsd(m.vol24hUsd)}</strong> <span class="${volCls}">(${volRatio})</span></div>
              <div>OI: <strong>${fmtCompactUsd(m.oiUsd)}</strong> • Fund: ${fundStr}</div>
            </div>
          </td>
          <td data-label="Order Book (OB)">${obHtml}</td>
          <td data-label="Xu hướng (1D & 4H)">
            <div class="tech-stack">
              <div><strong>1D:</strong> ${m.trend?.label || 'Đang cập nhật'}</div>
              <div><strong>4H:</strong> ${m.trend4h?.label || 'Đang cập nhật'}</div>
              <div class="muted">${a.watchNote}</div>
            </div>
          </td>
          <td data-label="Đèn 1D & Bấm Cò 4H">
            <div class="tech-stack">
              <div><span class="signal-pill ${z.cls}">${z.badge}</span></div>
              <div><strong>${m.entryTrigger?.label || ''}</strong></div>
              <div>Mua: <strong class="mono">${z.buyText}</strong></div>
              <div class="muted">${z.waitText}</div>
            </div>
          </td>
          <td data-label="Hành động" class="center">
            <div style="display:flex;flex-direction:column;gap:4px;min-width:118px;">
              <a class="btn-link binance-btn ${z.cls}" href="${getExchangeUrl(a.symbol)}" target="_blank" rel="noopener noreferrer" style="justify-content:center;padding:5px 8px;" title="Mở ${a.symbol}/USDT trên ${exName}">${z.light === 'green' ? '🟢' : (z.light === 'red' ? '🔴' : '🟡')} ${a.symbol}</a>
              <button type="button" class="primary" data-qb-open="${a.symbol}" style="justify-content:center;padding:5px 8px;">💵 Nhập $</button>
            </div>
          </td>
        </tr>`;
    }).join('');

    $('tech-tbody').querySelectorAll('button[data-coin-buy]').forEach((btn) => {
      btn.addEventListener('click', () => {
        tgHapticImpact('light');
        openQuickBuy(btn.getAttribute('data-coin-buy'), undefined, { currency: 'USD' });
      });
    });
    $('tech-tbody').querySelectorAll('button[data-qb-open]').forEach((btn) => {
      btn.addEventListener('click', () => openQuickBuy(btn.getAttribute('data-qb-open')));
    });
    $('tech-tbody').querySelectorAll('button[data-jump-cycle]').forEach((btn) => {
      btn.addEventListener('click', () => jumpToCycleCoin(btn.getAttribute('data-jump-cycle')));
    });
  }

  function renderPortfolio(holdings) {
    const sumW = baseConfig.assets.reduce((s, a) => s + getWeight(a), 0);
    const sumBadge = $('weight-sum-badge');
    sumBadge.textContent = `Tổng: ${sumW}%`;
    sumBadge.className = sumW === 100 ? 'badge ok mono' : 'badge err mono';

    const alerts = [];
    const wMap = Object.fromEntries(baseConfig.assets.map((a) => [a.symbol, getWeight(a)]));
    if (sumW !== 100) alerts.push({ cls: 'err', text: `Tổng tỷ trọng đang là ${sumW}% — hãy chỉnh về đúng 100%.` });
    if ((wMap.BTC || 0) + (wMap.ETH || 0) === 0) alerts.push({ cls: 'warn', text: 'Chế độ 100% 9 Altcoin (0% BTC/ETH): biến động rất lớn, drawdown có thể -70% đến -85%.' });
    if ((wMap.SOL || 0) + (wMap.RAY || 0) > 20) alerts.push({ cls: 'warn', text: `Tổng hệ Solana (SOL + RAY = ${(wMap.SOL || 0) + (wMap.RAY || 0)}%) vượt 20% — lưu ý tương quan.` });
    if ((wMap.ZEC || 0) > 5) alerts.push({ cls: 'err', text: `ZEC chiếm ${wMap.ZEC}% (> 5% trần khuyến nghị). Rủi ro định giá nóng & hạn chế Privacy Coin tại VN.` });
    $('risk-alerts').innerHTML = alerts.map((al) => `<div class="alert-box ${al.cls}">${al.text}</div>`).join('');

    const tiers = [
      { label: 'Core (BTC, ETH)', pct: baseConfig.assets.filter((a) => a.tier === 'Core').reduce((s, a) => s + getWeight(a), 0), color: 'var(--chart-1)' },
      { label: 'Large-Cap (SOL, LINK, HYPE, XRP)', pct: baseConfig.assets.filter((a) => a.tier === 'Large-Cap').reduce((s, a) => s + getWeight(a), 0), color: 'var(--chart-2)' },
      { label: 'Mid-Cap (SUI, NEAR, HBAR, RAY, ZEC)', pct: baseConfig.assets.filter((a) => a.tier === 'Mid-Cap').reduce((s, a) => s + getWeight(a), 0), color: 'var(--chart-3)' },
    ];
    const total = Math.max(1, tiers.reduce((s, t) => s + t.pct, 0));
    const r = 68, cx = 90, cy = 90, circ = 2 * Math.PI * r;
    let off = 0;
    const arcs = tiers.filter((t) => t.pct > 0).map((t) => {
      const len = (t.pct / total) * circ;
      const str = `<circle cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="${t.color}" stroke-width="24" stroke-dasharray="${len} ${circ - len}" stroke-dashoffset="${-off}" transform="rotate(-90 ${cx} ${cy})" />`;
      off += len;
      return str;
    }).join('');
    $('donut-wrap').innerHTML = `
      <svg viewBox="0 0 180 180" width="180" height="180" role="img" aria-label="Biểu đồ tỷ trọng theo tầng rủi ro">
        <circle cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="var(--border)" stroke-width="24" opacity="0.35" />
        ${arcs}
        <text x="${cx}" y="${cy - 3}" text-anchor="middle" fill="var(--text)" font-size="16" font-weight="700" font-family="monospace">${fmtTrieu(state.capitalVnd)}</text>
        <text x="${cx}" y="${cy + 14}" text-anchor="middle" fill="var(--muted)" font-size="12">VND</text>
      </svg>`;
    $('donut-legend').innerHTML = tiers.map((t) => `
      <div style="display:flex;justify-content:space-between;gap:8px;align-items:center;">
        <span style="display:flex;align-items:center;gap:6px;"><span style="width:10px;height:10px;border-radius:50%;background:${t.color};display:inline-block;"></span>${t.label}</span>
        <strong class="mono">${t.pct}%</strong>
      </div>`).join('');

    const exName = baseConfig?.meta?.exchangeName || 'Binance';
    $('portfolio-tbody').innerHTML = baseConfig.assets.map((a) => {
      const w = getWeight(a);
      const m = getAssetMarket(a);
      const z = m.zoneEval;
      const budgetVnd = state.capitalVnd * (w / 100);
      const h = holdings[a.symbol];
      const pnlPct = h.qty > 0 && h.avgEntryUsd > 0 ? ((m.price - h.avgEntryUsd) / h.avgEntryUsd) * 100 : null;
      return `
        <tr class="${w === 0 ? 'row-muted' : ''}">
          <th><button type="button" class="coin-pick-btn" data-coin-buy="${a.symbol}" title="Bấm để nhập số $ &amp; giá mua ${a.symbol}">${a.symbol}</button><div class="muted" style="font-weight:400;font-size:0.74rem;">${a.name}</div></th>
          <td data-label="Tầng"><span class="badge">${a.tier}</span></td>
          <td data-label="Giá" class="num mono">${fmtUsd(m.price)}</td>
          <td data-label="% Mục tiêu" class="center">
            <input type="number" min="0" max="100" step="1" value="${w}" data-weight-sym="${a.symbol}" class="mono" style="width:64px;text-align:center;" aria-label="Tỷ trọng ${a.symbol}" />
          </td>
          <td data-label="Ngân sách" class="num mono">${fmtTrieu(budgetVnd)}</td>
          <td data-label="Đã mua / Vốn TB" class="num mono">${h.qty > 0 ? `${h.qty.toLocaleString('en-US', { maximumFractionDigits: 4 })}<div class="muted">${fmtUsd(h.avgEntryUsd)}</div>` : '<span class="muted">0</span>'}</td>
          <td data-label="PnL" class="num mono ${pnlPct === null ? 'muted' : (pnlPct >= 0 ? 'text-success' : 'text-danger')}">${pnlPct === null ? '--' : fmtPct(pnlPct)}</td>
          <td data-label="Mua" class="center">
            <div class="btn-row" style="justify-content:center;gap:4px;">
              <a class="btn-link binance-btn ${z.cls}" href="${getExchangeUrl(a.symbol)}" target="_blank" rel="noopener noreferrer" style="padding:4px 7px;" title="Mở ${a.symbol}/USDT trên ${exName}">${z.light === 'green' ? '🟢' : (z.light === 'red' ? '🔴' : '🟡')}</a>
              <button type="button" data-qb-open="${a.symbol}" style="padding:4px 7px;">💵 $</button>
            </div>
          </td>
        </tr>`;
    }).join('');

    $('portfolio-tbody').querySelectorAll('button[data-coin-buy]').forEach((btn) => {
      btn.addEventListener('click', () => {
        tgHapticImpact('light');
        openQuickBuy(btn.getAttribute('data-coin-buy'), undefined, { currency: 'USD' });
      });
    });
    $('portfolio-tbody').querySelectorAll('input[data-weight-sym]').forEach((inp) => {
      inp.addEventListener('change', (e) => {
        state.weights[e.target.getAttribute('data-weight-sym')] = Math.max(0, Math.min(100, Number(e.target.value) || 0));
        saveState();
        renderAll();
      });
    });
    $('portfolio-tbody').querySelectorAll('button[data-qb-open]').forEach((btn) => {
      btn.addEventListener('click', () => openQuickBuy(btn.getAttribute('data-qb-open')));
    });
  }

  function renderVA() {
    const btcP = getAssetMarket(baseConfig.assets[0]).price;
    const samplePrices = [46500, 40000, 34000, 28000, 45000];
    let activeZoneText = 'Ngoài vùng mua 2027 (> $48k)';
    for (const t of baseConfig.tranches) {
      if (t.btcMin !== null && t.btcMax !== null && btcP >= t.btcMin && btcP <= t.btcMax) activeZoneText = `${t.name} (${t.pct}% vốn)`;
    }
    if (btcP < 30000) activeZoneText = 'Đợt 4 — Capitulation (< $30k)';
    $('va-live-zone').textContent = activeZoneText;

    let actPct = 0, btcUsdSum = 0, btcQtySum = 0;
    baseConfig.tranches.forEach((t, idx) => {
      if (state.tranchesActive[idx]) {
        actPct += t.pct;
        const usd = (state.capitalVnd * (t.pct / 100)) / state.fx;
        btcUsdSum += usd;
        btcQtySum += usd / samplePrices[idx];
      }
    });
    const disbursed = state.capitalVnd * (actPct / 100);
    $('va-disbursed-vnd').textContent = `${fmtTrieu(disbursed)} VND (${actPct}%)`;
    $('va-dry-vnd').textContent = `${fmtTrieu(Math.max(0, state.capitalVnd - disbursed))} VND (${Math.max(0, 100 - actPct)}%)`;
    $('va-avg-btc').textContent = btcQtySum > 0 ? fmtUsd(btcUsdSum / btcQtySum) : 'Chưa chọn đợt';

    $('va-tbody').innerHTML = baseConfig.tranches.map((t, idx) => {
      const zStr = t.btcMin !== null && t.btcMax !== null
        ? (t.btcMin === 0 ? `< $${t.btcMax.toLocaleString('en-US')}` : `$${t.btcMin.toLocaleString('en-US')} – $${t.btcMax.toLocaleString('en-US')}`)
        : 'Breakout / Q4 2027';
      return `
        <tr>
          <th class="center"><input type="checkbox" ${state.tranchesActive[idx] ? 'checked' : ''} data-va-idx="${idx}" aria-label="Bật mô phỏng ${t.name}" /></th>
          <td data-label="Đợt">${t.name}</td>
          <td data-label="Vùng BTC" class="mono">${zStr}</td>
          <td data-label="Giá BTC mẫu" class="num mono">${fmtUsd(samplePrices[idx])}</td>
          <td data-label="% Vốn" class="center mono">${t.pct}%</td>
          <td data-label="Ngân sách" class="num mono">${fmtTrieu(state.capitalVnd * t.pct / 100)}</td>
          <td data-label="Chiến thuật" class="muted">${t.note}</td>
        </tr>`;
    }).join('');

    $('va-tbody').querySelectorAll('input[data-va-idx]').forEach((cb) => {
      cb.addEventListener('change', (e) => {
        state.tranchesActive[Number(e.target.getAttribute('data-va-idx'))] = e.target.checked;
        saveState();
        renderVA();
      });
    });
  }

  function renderLedger() {
    const tbody = $('ledger-tbody');
    if (!state.trades.length) {
      tbody.innerHTML = '<tr><td colspan="9" class="center muted" style="padding:20px;">Chưa có lệnh nào. Bấm "🛒 Nhập lệnh mua nhanh" hoặc nhập ở biểu mẫu phía trên.</td></tr>';
      return;
    }
    tbody.innerHTML = state.trades.map((t, idx) => {
      const usd = t.price * t.qty;
      return `
        <tr>
          <th class="mono">${t.date}</th>
          <td data-label="Mã"><strong>${t.symbol}</strong></td>
          <td data-label="Loại"><span class="badge ${t.side === 'BUY' ? 'ok' : 'warn'}">${t.side === 'BUY' ? 'MUA' : 'BÁN'}</span></td>
          <td data-label="Giá khớp" class="num mono">${fmtUsd(t.price)}</td>
          <td data-label="Số lượng" class="num mono">${t.qty.toLocaleString('en-US', { maximumFractionDigits: 6 })}</td>
          <td data-label="USD" class="num mono">${fmtUsd(usd)}</td>
          <td data-label="VND" class="num mono">${fmtTrieu(usd * state.fx)}</td>
          <td data-label="Ghi chú" class="muted">${t.note || '—'}</td>
          <td data-label="Xóa" class="center"><button type="button" class="danger-btn" data-del-trade="${idx}" style="padding:3px 8px;">✕</button></td>
        </tr>`;
    }).join('');
    tbody.querySelectorAll('button[data-del-trade]').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.trades.splice(Number(btn.getAttribute('data-del-trade')), 1);
        saveState();
        renderAll();
      });
    });
  }

  function calcScenario(coreM, largeM, midM, failPct) {
    const wCore = baseConfig.assets.filter((a) => a.tier === 'Core').reduce((s, a) => s + getWeight(a), 0) / 100;
    const wLarge = baseConfig.assets.filter((a) => a.tier === 'Large-Cap').reduce((s, a) => s + getWeight(a), 0) / 100;
    const wMid = baseConfig.assets.filter((a) => a.tier === 'Mid-Cap').reduce((s, a) => s + getWeight(a), 0) / 100;
    const f = failPct / 100;
    return state.capitalVnd * wCore * coreM
      + state.capitalVnd * wLarge * ((1 - f * 0.5) * largeM + (f * 0.5) * 0.15)
      + state.capitalVnd * wMid * ((1 - f) * midM + f * 0.15);
  }

  function renderSimAndTP(holdings) {
    const coreM = Number($('sim-core').value);
    const largeM = Number($('sim-large').value);
    const midM = Number($('sim-mid').value);
    const failPct = Number($('sim-fail').value);
    $('sim-core-val').textContent = `${coreM.toFixed(1)}x`;
    $('sim-large-val').textContent = `${largeM.toFixed(1)}x`;
    $('sim-mid-val').textContent = `${midM.toFixed(1)}x`;
    $('sim-fail-val').textContent = `${failPct}%`;

    const finalVnd = calcScenario(coreM, largeM, midM, failPct);
    const pnl = finalVnd - state.capitalVnd;
    const bearVnd = calcScenario(0.58, 0.30, 0.22, 25);
    const dd = bearVnd - state.capitalVnd;

    $('sim-val-vnd').textContent = `${fmtTrieu(finalVnd)} VND`;
    $('sim-pnl-vnd').textContent = `${pnl >= 0 ? '+' : ''}${fmtTrieu(pnl)} VND`;
    $('sim-pnl-vnd').className = `kpi-val mono ${pnl >= 0 ? 'text-success' : 'text-danger'}`;
    $('sim-mult').textContent = `${state.capitalVnd > 0 ? (finalVnd / state.capitalVnd).toFixed(2) : '0.00'}x`;
    $('sim-dd-vnd').textContent = `${fmtTrieu(dd)} (${state.capitalVnd > 0 ? ((dd / state.capitalVnd) * 100).toFixed(0) : 0}%)`;

    const target = $('tp-target').value;
    const isCore = target === 'CORE_ALL' || target === 'BTC' || target === 'ETH';
    let basisVnd = 0, basePriceUsd = null;
    if (target === 'ALT_ALL') {
      basisVnd = state.capitalVnd * (baseConfig.assets.filter((a) => a.tier !== 'Core').reduce((s, a) => s + getWeight(a), 0) / 100);
    } else if (target === 'CORE_ALL') {
      basisVnd = state.capitalVnd * (baseConfig.assets.filter((a) => a.tier === 'Core').reduce((s, a) => s + getWeight(a), 0) / 100);
    } else {
      const asset = baseConfig.assets.find((a) => a.symbol === target);
      if (asset) {
        basisVnd = state.capitalVnd * (getWeight(asset) / 100);
        const h = holdings[asset.symbol];
        basePriceUsd = h.avgEntryUsd > 0 ? h.avgEntryUsd : getAssetMarket(asset).price;
      }
    }
    const mults = isCore ? [2, 3, 4, 5.5, 7] : [2, 4, 7, 12, 18];
    const sells = isCore ? [15, 25, 30, 20, 10] : [25, 25, 20, 20, 10];
    const names = isCore
      ? ['Nấc 1 — Phòng thủ', 'Nấc 2 — Thu hồi gốc', 'Nấc 3 — Khóa lãi', 'Nấc 4 — Vùng nóng', 'Nấc 5 — Giữ dài hạn']
      : ['Nấc 1 — Giảm áp lực', 'Nấc 2 — Hoàn 100% gốc', 'Nấc 3 — Khóa lãi lớn', 'Nấc 4 — Mục tiêu x10+', 'Nấc 5 — Moonbag 10%'];

    let cum = 0;
    $('tp-tbody').innerHTML = mults.map((m, i) => {
      const cash = basisVnd * (sells[i] / 100) * m;
      cum += cash;
      const recPct = basisVnd > 0 ? (cum / basisVnd) * 100 : 0;
      return `
        <tr>
          <th>${names[i]}</th>
          <td data-label="Bội số" class="num mono">x${m}</td>
          <td data-label="Giá mục tiêu" class="num mono">${basePriceUsd ? fmtUsd(basePriceUsd * m) : 'Theo từng mã'}</td>
          <td data-label="% Bán" class="num mono">${sells[i]}%</td>
          <td data-label="Tiền mặt thu về" class="num mono">${fmtTrieu(cash)}</td>
          <td data-label="Lũy kế hoàn vốn" class="num mono ${recPct >= 100 ? 'text-success' : ''}">${fmtTrieu(cum)} (${recPct.toFixed(0)}%)</td>
        </tr>`;
    }).join('');
  }

  let lastTelegramCopyText = '';

  function tgMakeBar(value, maxValue, width = 5) {
    if (!(maxValue > 0) || !Number.isFinite(value)) return '░'.repeat(width);
    const ratio = Math.max(0, Math.min(1, value / maxValue));
    const filled = Math.max(0, Math.min(width, Math.round(ratio * width)));
    return '▓'.repeat(filled) + '░'.repeat(width - filled);
  }

  function tgUpsideBar(baseMult) {
    if (!(baseMult > 0) || !Number.isFinite(baseMult)) return '░░░░░';
    const bm = Math.round(baseMult * 10) / 10;
    const filled = bm >= 10 ? 5 : (bm >= 7.5 ? 4 : (bm >= 5.5 ? 3 : (bm >= 3.5 ? 2 : 1)));
    return '▓'.repeat(filled) + '░'.repeat(5 - filled);
  }

  function tgFmtPxShort(price) {
    if (!getValidPrice(price)) return '--';
    if (price >= 100000) return `${(price / 1000).toFixed(0)}k`;
    if (price >= 10000) return `${(price / 1000).toFixed(1)}k`;
    if (price >= 1000) return `${(price / 1000).toFixed(2)}k`;
    if (price >= 100) return price.toFixed(0);
    if (price >= 10) return price.toFixed(1);
    if (price >= 0.5) return price.toFixed(2);
    if (price >= 0.01) return price.toFixed(3);
    return price.toFixed(4).slice(0, 5);
  }

  function tgFmtMultShort(m) {
    if (!(m > 0) || !Number.isFinite(m)) return '--';
    if (Math.round(m * 10) / 10 >= 10) return `${Math.round(m)}x`;
    return `${m.toFixed(1)}x`;
  }

  function tgFmtMult1d(m) {
    if (!(m > 0) || !Number.isFinite(m)) return '--';
    return `${m.toFixed(1)}x`;
  }

  function tgTriggerPriority(code) {
    const map = {
      buy_now: 0,
      buy_split_oversold: 1,
      buy_limit: 2,
      buy_ok: 3,
      buy_pullback: 4,
      buy_cautious: 5,
      wait_dip: 6,
      wait_hot: 7,
      stay_out: 8,
    };
    return map[code] ?? 5;
  }

  function tgShortTriggerHint(code, zoneStatus) {
    if (code === 'buy_now') return '🎯 4H xác nhận';
    if (code === 'buy_split_oversold') return '⚡ 4H quá bán (rải mua)';
    if (code === 'buy_cautious') return '⚠️ 4H rơi (mua 50% + Limit)';
    if (code === 'buy_pullback') return '✅ Canh test EMA20 4H';
    if (zoneStatus === 'deep') return '🔥 Vùng sâu nhất';
    if (zoneStatus === 'main') return '✅ Vùng mua chính';
    return '✅ Vùng thăm dò';
  }

  function tgActiveBtcTranche(btcPrice) {
    if (!getValidPrice(btcPrice)) return 'Chưa có dữ liệu giá BTC';
    for (const t of (baseConfig.tranches || [])) {
      if (t.btcMin !== null && t.btcMax !== null && btcPrice >= t.btcMin && btcPrice <= t.btcMax) {
        return `${t.name} (${t.pct}% vốn)`;
      }
    }
    if (btcPrice > 48000) return 'Ngoài vùng (> $48k — chờ chỉnh)';
    return 'Đợt 4 — Capitulation (< $30k)';
  }

  function tgBtcAthLine(btcPrice) {
    const btcAth = Number(baseConfig?.meta?.btcAthUsd) || 126080;
    if (!getValidPrice(btcPrice) || !(btcAth > 0)) return 'Cách ATH: <b>--</b>';
    if (btcPrice >= btcAth) {
      const above = ((btcPrice / btcAth) - 1) * 100;
      return `Vượt ATH: <b>+${above.toFixed(1)}%</b>`;
    }
    const dd = (1 - btcPrice / btcAth) * 100;
    return `Cách ATH: <b>-${dd.toFixed(1)}%</b> ${tgMakeBar(dd, 100)}`;
  }

  function splitTelegramChunks(htmlText, maxLen = 3800) {
    if (!htmlText || !htmlText.trim()) return [];
    const atomic = [];
    let cur = [];
    let openBlockTag = null;
    for (const line of htmlText.split('\n')) {
      if (!openBlockTag) {
        if (!line.trim()) {
          if (cur.length) {
            atomic.push(cur.join('\n'));
            cur = [];
          }
          continue;
        }
        cur.push(line);
        if (/<blockquote(?:\s+expandable)?>/.test(line) && !line.includes('</blockquote>')) {
          openBlockTag = 'blockquote';
        } else if (line.includes('<pre>') && !line.includes('</pre>')) {
          openBlockTag = 'pre';
        }
      } else {
        cur.push(line);
        if (line.includes(`</${openBlockTag}>`)) openBlockTag = null;
      }
    }
    if (cur.length) atomic.push(cur.join('\n'));

    const normalized = [];
    for (const blk of atomic) {
      if (blk.length <= maxLen) {
        normalized.push(blk);
        continue;
      }
      const m = blk.trim().match(/^(<blockquote(?:\s+expandable)?>|<pre>)([\s\S]*)(<\/blockquote>|<\/pre>)$/);
      const openTag = m ? m[1] : '';
      const inner = m ? m[2] : blk;
      const closeTag = m ? m[3] : '';
      let sub = [];
      for (const ln of inner.split('\n')) {
        const cand = `${openTag}${sub.length ? `${sub.join('\n')}\n${ln}` : ln}${closeTag}`;
        if (sub.length && cand.length > maxLen) {
          normalized.push(`${openTag}${sub.join('\n')}${closeTag}`);
          sub = [ln];
        } else {
          sub.push(ln);
        }
      }
      if (sub.length) normalized.push(`${openTag}${sub.join('\n')}${closeTag}`);
    }

    const chunks = [];
    let curBlocks = [];
    for (const blk of normalized) {
      const cand = curBlocks.length ? `${curBlocks.join('\n\n')}\n\n${blk}` : blk;
      if (curBlocks.length && cand.length > maxLen) {
        chunks.push(curBlocks.join('\n\n'));
        curBlocks = [blk];
      } else {
        curBlocks.push(blk);
      }
    }
    if (curBlocks.length) chunks.push(curBlocks.join('\n\n'));
    return chunks;
  }

  function buildTgExpandableTechBlocks(type) {
    const tf = type === 'monthly' ? '30D' : (type === 'weekly' ? '7D' : '1D/4H');
    const chLbl = type === 'monthly' ? '30d' : (type === 'weekly' ? '7d' : '24h');
    const formatCoin = (asset) => {
      const m = getAssetMarket(asset);
      const ch = type === 'monthly' ? (m.change30d || 0) : (type === 'weekly' ? (m.change7d || 0) : (m.change24h || 0));
      const arr = ch >= 0 ? '▲' : '▼';
      const icon = m.zoneEval?.light === 'green' ? '🟢' : (m.zoneEval?.light === 'red' ? '🔴' : '🟡');
      const rsiParts = [];
      if (m.rsi14 !== null && m.rsi14 !== undefined) rsiParts.push(`1D:<b>${Math.round(m.rsi14)}</b>`);
      if (m.rsi14_4h !== null && m.rsi14_4h !== undefined) rsiParts.push(`4H:<b>${Math.round(m.rsi14_4h)}</b>`);
      const rsiTxt = rsiParts.length ? ` | RSI ${rsiParts.join('/')}` : '';
      const volRatio = m.volRatio20d !== null && m.volRatio20d !== undefined ? ` (${Number(m.volRatio20d).toFixed(1)}x)` : '';
      const obTxt = m.ob ? `OB: <b>${Math.round(m.ob.bidPct)}</b>/${Math.round(m.ob.askPct)}%` : 'OB: --';
      const oiSrc = m.oiSource ? `(${escapeHtml(m.oiSource)})` : '';
      const trendRaw = m.trend?.label || '--';
      const trendShort = escapeHtml(trendRaw.includes('(') ? trendRaw.split('(')[0].trim() : trendRaw);
      return [
        `${icon} <b>${escapeHtml(asset.symbol)}</b> <code>${fmtUsd(m.price)}</code> (${arr} ${fmtPct(ch)} ${chLbl})${rsiTxt}`,
        `  1D EMA20/50/200: <code>${fmtUsd(m.ema20)} / ${fmtUsd(m.ema50)} / ${fmtUsd(m.ema200)}</code>`,
        `  4H EMA20/50: <code>${fmtUsd(m.ema20_4h)} / ${fmtUsd(m.ema50_4h)}</code> · Vol24h: <code>${fmtCompactUsd(m.vol24hUsd)}</code>${volRatio}`,
        `  ${obTxt} · OI${oiSrc}: <code>${fmtCompactUsd(m.oiUsd)}</code> · Xu hướng: ${trendShort}`,
      ].join('\n');
    };
    const coreLarge = baseConfig.assets.filter((a) => a.tier === 'Core' || a.tier === 'Large-Cap');
    const midCap = baseConfig.assets.filter((a) => a.tier === 'Mid-Cap');
    const blocks = [];
    if (coreLarge.length) {
      blocks.push(`<blockquote expandable><b>📡 KỸ THUẬT ${tf} — CORE &amp; LARGE-CAP (${coreLarge.length} mã)</b>\n${coreLarge.map(formatCoin).join('\n')}</blockquote>`);
    }
    if (midCap.length) {
      blocks.push(`<blockquote expandable><b>📡 KỸ THUẬT ${tf} — MID-CAP (${midCap.length} mã)</b>\n${midCap.map(formatCoin).join('\n')}</blockquote>`);
    }
    return blocks;
  }

  function calcTgPortfolioStats(rows, modeKey) {
    const totalW = baseConfig.assets.reduce((acc, a) => acc + (Number(a[modeKey]) || 0), 0);
    if (!(totalW > 0) || !cycleResearch?.coins) {
      return { spotBase: 0, spotBull: 0, spotRealized: 0, blendBase: 0, blendBull: 0, blendRealized: 0, gainPct: 0 };
    }
    let sb = 0, su = 0, sr = 0, bb = 0, bu = 0, br = 0;
    for (const r of rows) {
      const w = (Number(r.asset[modeKey]) || 0) / totalW;
      if (!(w > 0)) continue;
      const sc = r.coin?.scenarios || {};
      const mSb = calcMultiple(sc.base?.targetUsd, r.livePrice) || 0;
      const mSu = calcMultiple(sc.bull?.targetUsd, r.livePrice) || 0;
      const mBb = calcMultiple(sc.base?.targetUsd, r.blendedPrice) || 0;
      const mBu = calcMultiple(sc.bull?.targetUsd, r.blendedPrice) || 0;
      sb += w * mSb;
      su += w * mSu;
      sr += w * calcRealizedTpMult(mSb, r.asset.tpMultiples, r.asset.tpSellPcts);
      bb += w * mBb;
      bu += w * mBu;
      br += w * calcRealizedTpMult(mBb, r.asset.tpMultiples, r.asset.tpSellPcts);
    }
    const gainPct = sb > 0 ? ((bb - sb) / sb) * 100 : 0;
    return { spotBase: sb, spotBull: su, spotRealized: sr, blendBase: bb, blendBull: bu, blendRealized: br, gainPct };
  }

  function buildTelegramReportHtml(type, holdings) {
    const rows = buildCycleRows(holdings);
    const bySym = Object.fromEntries(rows.map((r) => [r.asset.symbol, r]));
    const now = new Date();
    const pad2 = (n) => String(n).padStart(2, '0');
    const ictNow = new Date(now.toLocaleString('en-US', { timeZone: 'Asia/Ho_Chi_Minh' }));
    const shortDate = `${pad2(ictNow.getDate())}/${pad2(ictNow.getMonth() + 1)} ${pad2(ictNow.getHours())}:${pad2(ictNow.getMinutes())} ICT`;
    const fullDate = `${pad2(ictNow.getDate())}/${pad2(ictNow.getMonth() + 1)}/${ictNow.getFullYear()} ${pad2(ictNow.getHours())}:${pad2(ictNow.getMinutes())} ICT`;
    const modeLabel = state.mode === '4060' ? '40/60 Chuẩn' : '100% 9 Altcoin';
    const btcRow = bySym.BTC;
    const ethRow = bySym.ETH;
    const btcP = btcRow?.livePrice || null;
    const ethP = ethRow?.livePrice || null;
    const ethBtc = btcP && ethP ? ethP / btcP : 0;

    const p40 = calcTgPortfolioStats(rows, 'weight4060');
    const p9 = calcTgPortfolioStats(rows, 'weight9Alt');
    const activePort = state.mode === '4060' ? p40 : p9;
    const capVnd = Math.max(0, Number(state.capitalVnd) || 0);

    const prioritySort = (a, b) => {
      const ta = tgTriggerPriority(a.market.entryTrigger?.code);
      const tb = tgTriggerPriority(b.market.entryTrigger?.code);
      if (ta !== tb) return ta - tb;
      const ba = a.spotBaseMult || 0;
      const bb = b.spotBaseMult || 0;
      if (bb !== ba) return bb - ba;
      return (b.coin?.reboundScore || 0) - (a.coin?.reboundScore || 0);
    };

    const greens = rows.filter((r) => r.market.zoneEval?.light === 'green').sort(prioritySort);
    const yellows = rows.filter((r) => r.market.zoneEval?.light === 'yellow').sort((a, b) => (b.spotBaseMult || 0) - (a.spotBaseMult || 0));
    const reds = rows.filter((r) => r.market.zoneEval?.light === 'red').sort((a, b) => {
      const pa = a.livePrice && a.asset.buyZones?.probe ? (a.livePrice - a.asset.buyZones.probe) / a.asset.buyZones.probe : 0;
      const pb = b.livePrice && b.asset.buyZones?.probe ? (b.livePrice - b.asset.buyZones.probe) / b.asset.buyZones.probe : 0;
      return pb - pa;
    });

    // Holdings summary block (if user has logged trades)
    const heldAssets = baseConfig.assets.filter((a) => (holdings[a.symbol]?.qty || 0) > 0);
    let holdingsBlock = '';
    if (heldAssets.length) {
      let costVnd = 0;
      let valVnd = 0;
      heldAssets.forEach((a) => {
        costVnd += holdings[a.symbol].qty * holdings[a.symbol].avgEntryUsd * state.fx;
        valVnd += holdings[a.symbol].qty * getAssetMarket(a).price * state.fx;
      });
      const pnlPct = costVnd > 0 ? ((valVnd - costVnd) / costVnd) * 100 : 0;
      const secNum = type === 'monthly' ? 3 : (type === 'weekly' ? 6 : 5);
      holdingsBlock = `<b>${secNum}. 💼 DANH MỤC THỰC TẾ</b>\n• Vốn: <b>${fmtVndSmart(costVnd)}</b> → Hiện tại: <b>${fmtVndSmart(valVnd)}</b> (<b>${fmtPct(pnlPct)}</b>)`;
    }

    const blocks = [];

    if (type === 'daily') {
      const activePhase = (cycleResearch?.rotationPhases || []).find((p) => p.status === 'active');
      const phaseTitle = activePhase?.titleVi || 'Pha 1: Tích lũy Đáy Bear';
      const btc24 = btcRow?.market?.change24h || 0;
      const btc7 = btcRow?.market?.change7d || 0;
      const btcArr = btc24 >= 0 ? '▲' : '▼';

      blocks.push(`<b>📊 CRYPTO NGÀY • ${shortDate}</b>\n<i>${escapeHtml(phaseTitle)} • Chế độ ${escapeHtml(modeLabel)}</i>`);

      const macroLines = [
        '<blockquote><b>🌍 1. VĨ MÔ &amp; VỊ TRÍ CHU KỲ</b>',
        `• <b>BTC</b> <code>${fmtUsd(btcP)}</code> (${btcArr} ${fmtPct(btc24)} 24h | ${fmtPct(btc7)} 7d)`,
        `• ${tgBtcAthLine(btcP)} · ETH/BTC <code>${ethBtc.toFixed(4)}</code>`,
      ];
      if (macro.fngValue !== null && macro.fngValue !== undefined) {
        macroLines.push(`• F&amp;G: <b>${macro.fngValue}/100</b> (${escapeHtml(macro.fngClass || '')}) ${tgMakeBar(macro.fngValue, 100)}`);
      }
      if (macro.btcDominance !== null && macro.btcDominance !== undefined) {
        const mcapT = (Number(macro.totalMcapUsd) || 0) / 1e12;
        macroLines.push(`• Vốn hóa: <b>$${mcapT.toFixed(2)}T</b> · BTC.D: <b>${Number(macro.btcDominance).toFixed(1)}%</b>`);
      }
      macroLines.push(`• VA 2027: <b>${escapeHtml(tgActiveBtcTranche(btcP))}</b></blockquote>`);
      blocks.push(macroLines.join('\n'));

      const gLines = [
        `<b>🟢 2. ƯU TIÊN MUA NGAY (${greens.length} mã)</b>`,
        '<i>Xếp theo xác nhận 4H &amp; tiềm năng bật tăng</i>',
      ];
      if (greens.length) {
        greens.forEach((r, idx) => {
          const ch24 = r.market.change24h || 0;
          const arr = ch24 >= 0 ? '▲' : '▼';
          const peakTxt = r.recovery?.abovePeak ? '≥ đỉnh cũ' : (r.recovery?.mult ? `${tgFmtMultShort(r.recovery.mult)} đỉnh cũ` : '-- đỉnh cũ');
          gLines.push(`${idx + 1}. 🟢 <b>${escapeHtml(r.asset.symbol)}</b> <code>${fmtUsd(r.livePrice)}</code> (${arr} ${fmtPct(ch24)})`);
          if (r.spotBaseMult) {
            gLines.push(`   ${tgUpsideBar(r.spotBaseMult)} <b>${tgFmtMultShort(r.spotBaseMult)}</b> cơ sở · ${peakTxt}`);
          }
          gLines.push(`   ${tgShortTriggerHint(r.market.entryTrigger?.code, r.market.zoneEval?.status)} · Mua ≤<code>${fmtUsd(r.asset.buyZones?.probe)}</code>`);
        });
      } else {
        gLines.push('• Chưa có mã nào về vùng 🟢 — giữ kỷ luật chờ chỉnh.');
      }
      blocks.push(gLines.join('\n'));

      const yLines = [`<b>🟡 3. CHỜ CHỈNH VỀ VÙNG MUA (${yellows.length} mã)</b>`];
      if (yellows.length) {
        yellows.forEach((r) => {
          const multPart = r.spotBaseMult ? ` · ${tgUpsideBar(r.spotBaseMult)} <b>${tgFmtMultShort(r.spotBaseMult)}</b> cs` : '';
          yLines.push(`• 🟡 <b>${escapeHtml(r.asset.symbol)}</b> <code>${fmtUsd(r.livePrice)}</code>${multPart} · Chờ ≤<code>${fmtUsd(r.asset.buyZones?.probe)}</code>`);
        });
      } else {
        yLines.push('• Không có mã ở vùng chờ.');
      }
      blocks.push(yLines.join('\n'));

      const rLines = [`<b>🔴 4. ĐỨNG NGOÀI — KHÔNG FOMO (${reds.length} mã)</b>`];
      if (reds.length) {
        reds.forEach((r) => {
          const pctAb = r.livePrice && r.asset.buyZones?.probe ? ((r.livePrice - r.asset.buyZones.probe) / r.asset.buyZones.probe) * 100 : 0;
          const multPart = r.spotBaseMult && r.blendedBaseMult ? ` · ${tgFmtMultShort(r.spotBaseMult)}→<b>${tgFmtMultShort(r.blendedBaseMult)}</b> nếu ≤<code>${fmtUsd(r.asset.buyZones?.main)}</code>` : ` · Chờ ≤<code>${fmtUsd(r.asset.buyZones?.main)}</code>`;
          rLines.push(`• 🔴 <b>${escapeHtml(r.asset.symbol)}</b> <code>${fmtUsd(r.livePrice)}</code> (+${pctAb.toFixed(0)}%)${multPart}`);
          const note = r.asset.symbol === 'HYPE'
            ? `FDV ~$66.8B, mới ${r.coin?.circPctNow ?? 24.8}% lưu hành (unlock lớn)`
            : (r.asset.symbol === 'ZEC'
              ? 'Tăng nóng ~105x · Rủi ro EU 10/07/27 &amp; sàn VN'
              : escapeHtml(r.coin?.unlockRiskVi || 'Đang tăng nóng — tuyệt đối không FOMO'));
          rLines.push(`  <i>${note}</i>`);
        });
      } else {
        rLines.push('• Không có mã quá nóng.');
      }
      blocks.push(rLines.join('\n'));

      if (holdingsBlock) blocks.push(holdingsBlock);
      blocks.push(...buildTgExpandableTechBlocks('daily'));
      blocks.push('👇 <i>Chạm nút dưới: Mở Binance Spot, Ghi lệnh hoặc xem Bản đồ Chu kỳ.</i>\n<i>⚠️ Mô hình chu kỳ &amp; kỹ thuật hỗ trợ kỷ luật cá nhân — không phải lời khuyên đầu tư.</i>');
    } else if (type === 'weekly') {
      blocks.push(`<b>📈 BẢN ĐỒ TIỀM NĂNG CHU KỲ TUẦN (2027–2029)</b>\n<i>${fullDate} • Chế độ ${escapeHtml(modeLabel)} • Vốn ${escapeHtml(fmtVndSmart(capVnd))}</i>`);

      const histLines = [
        'CK1 15-17  116x  DD -84% ▓▓▓▓▓',
        'CK2 18-21 21.9x  DD -78% ▓▓▓░░',
        'CK3 22-25  8.1x  DD -68% ▓▓░░░',
        'CK4 26-29  ~4-6x (Dự phóng)',
      ];
      blocks.push(`<b>1. QUY LUẬT CHU KỲ BTC (2015–2029)</b>\n<pre>${escapeHtml(histLines.join('\n'))}</pre>\n<i>Lợi suất BTC giảm dần theo vốn hóa (~$1T); cơ hội 6x–18x nằm ở Altcoin chiết khấu sâu &amp; gom đúng vùng.</i>`);

      const tierOrder = [
        ['beta', '-- MID-CAP BẬT MẠNH --'],
        ['large', '-- LARGE-CAP TĂNG TRƯỞNG --'],
        ['core', '-- MỎ NEO CORE --'],
        ['watch', '-- NÓNG / CHỜ CHIẾT KHẤU --'],
      ];
      const matLines = ['MÃ     GIÁ  ĐỈNH   CS   LQ BẬT'];
      for (const [tid, hdr] of tierOrder) {
        const tRows = rows.filter((r) => r.tierId === tid).sort((a, b) => (b.spotBaseMult || 0) - (a.spotBaseMult || 0));
        if (!tRows.length) continue;
        matLines.push(hdr);
        tRows.forEach((r) => {
          const sym = r.asset.symbol.padEnd(4, ' ');
          const px = tgFmtPxShort(r.livePrice).padStart(5, ' ');
          const pk = (r.recovery?.abovePeak ? '>=ĐC' : tgFmtMultShort(r.recovery?.mult)).padStart(5, ' ');
          const sc = r.coin?.scenarios || {};
          const cs = tgFmtMultShort(calcMultiple(sc.base?.targetUsd, r.livePrice)).padStart(4, ' ');
          const lq = tgFmtMultShort(calcMultiple(sc.bull?.targetUsd, r.livePrice)).padStart(4, ' ');
          const bar = tgUpsideBar(r.spotBaseMult);
          matLines.push(`${sym} ${px} ${pk} ${cs} ${lq} ${bar}`);
        });
      }
      blocks.push(`<b>2. XẾP HẠNG TIỀM NĂNG BẬT TĂNG 11 MÃ</b>\n<i>(ĐỈNH=x về đỉnh cũ · CS=Cơ sở · LQ=Lạc quan)</i>\n<pre>${escapeHtml(matLines.join('\n'))}</pre>`);

      const pLines = [
        'CHIẾN LƯỢC    CƠSỞ LQUAN   TP',
        `${'40/60 Spot'.padEnd(12, ' ')} ${tgFmtMult1d(p40.spotBase).padStart(5, ' ')} ${tgFmtMult1d(p40.spotBull).padStart(5, ' ')} ${tgFmtMult1d(p40.spotRealized).padStart(4, ' ')}`,
        `${'40/60 Gom 5Đ'.padEnd(12, ' ')} ${tgFmtMult1d(p40.blendBase).padStart(5, ' ')} ${tgFmtMult1d(p40.blendBull).padStart(5, ' ')} ${tgFmtMult1d(p40.blendRealized).padStart(4, ' ')}`,
        `${'9-Alt Spot'.padEnd(12, ' ')} ${tgFmtMult1d(p9.spotBase).padStart(5, ' ')} ${tgFmtMult1d(p9.spotBull).padStart(5, ' ')} ${tgFmtMult1d(p9.spotRealized).padStart(4, ' ')}`,
        `${'9-Alt Gom 5Đ'.padEnd(12, ' ')} ${tgFmtMult1d(p9.blendBase).padStart(5, ' ')} ${tgFmtMult1d(p9.blendBull).padStart(5, ' ')} ${tgFmtMult1d(p9.blendRealized).padStart(4, ' ')}`,
      ];
      const gainLo = Math.max(0, Math.min(p40.gainPct, p9.gainPct));
      const gainHi = Math.max(0, Math.max(p40.gainPct, p9.gainPct));
      const estPeakVnd = capVnd * (activePort.blendBase || 0);
      const estRealVnd = capVnd * (activePort.blendRealized || 0);
      const capProjLine = activePort.blendBase > 0
        ? `• Vốn <b>${escapeHtml(fmtVndSmart(capVnd))}</b> (${escapeHtml(modeLabel)}): Gom 5Đ Cơ sở ~<b>${escapeHtml(fmtVndSmart(estPeakVnd))}</b> (TP thực nhận ~<b>${escapeHtml(fmtVndSmart(estRealVnd))}</b>).`
        : `• Vốn kế hoạch: <b>${escapeHtml(fmtVndSmart(capVnd))}</b> (${escapeHtml(modeLabel)}).`;
      blocks.push([
        '<b>3. THỰC TẾ 10x–20x: SPOT vs GOM 5 ĐỢT</b>',
        `<pre>${escapeHtml(pLines.join('\n'))}</pre>`,
        `• Gom chuẩn 5 Đợt tăng hiệu suất <b>+${gainLo.toFixed(0)}% đến +${gainHi.toFixed(0)}%</b> so với mua 1 cục.`,
        capProjLine,
      ].join('\n'));

      blocks.push([
        '<b>4. LỘ TRÌNH CHIẾN LƯỢC 4 PHA (2026–2029)</b>',
        '▶ <b>Pha 1 (Đang ở đây • Q4/26–09/27):</b> Tích lũy Đợt 1–4, chỉ mua 🟢 + lọc 4H.',
        '○ <b>Pha 2 (Q4/27–Q2/28):</b> Fallback 30/09/27 → Đợt 5 trước Halving 04/28.',
        '○ <b>Pha 3 (Q3/28–Q1/29):</b> BTC vượt ATH, xoay vòng Large-Cap, chốt Nấc 1–2.',
        '○ <b>Pha 4 (Q2–Q4/29):</b> Altseason cao trào, chốt Nấc 3–5, thoát khi gãy EMA21W.',
      ].join('\n'));

      const gTxt = greens.length ? greens.map((r) => r.asset.symbol).join(', ') : 'Chưa có';
      const yTxt = yellows.length ? yellows.map((r) => r.asset.symbol).join(', ') : 'Không có';
      const rTxt = reds.length ? reds.map((r) => r.asset.symbol).join(', ') : 'Không có';
      blocks.push([
        '<b>5. 🚦 ĐÈN TUẦN &amp; CẢNH BÁO RỦI RO</b>',
        `🟢 <b>MUA (${greens.length}):</b> ${escapeHtml(gTxt)}`,
        `🟡 <b>CHỜ (${yellows.length}):</b> ${escapeHtml(yTxt)}`,
        `🔴 <b>ĐỨNG NGOÀI (${reds.length}):</b> ${escapeHtml(rTxt)}`,
        '• <b>HYPE:</b> FDV $66.8B, mới 24.8% lưu hành — chờ rũ sau unlock ≤<code>$45</code>.',
        '• <b>SUI:</b> Mới 41.6% lưu hành — ưu tiên gom sau ngày unlock đầu tháng.',
        '• <b>SOL + RAY:</b> Giữ trần tổng ≤ <b>15%</b> (chế độ 40/60).',
        '• <b>ZEC:</b> EU cấm 10/07/2027 &amp; rủi ro sàn VN — không mua đuổi &gt;<code>$480</code>.',
      ].join('\n'));

      if (holdingsBlock) blocks.push(holdingsBlock);
      blocks.push(...buildTgExpandableTechBlocks('weekly'));
      blocks.push('👇 <i>Mở Web App tab Chiến lược Chu kỳ để stress-test 10x–20x &amp; lọc kịch bản.</i>\n<i>⚠️ Mô hình chu kỳ &amp; kỹ thuật hỗ trợ kỷ luật cá nhân — không phải lời khuyên đầu tư.</i>');
    } else {
      // Monthly
      const btc30 = btcRow?.market?.change30d || 0;
      const msDay = 86400000;
      const todayUtc = Date.UTC(ictNow.getFullYear(), ictNow.getMonth(), ictNow.getDate());
      const daysFallback = Math.round((Date.UTC(2027, 8, 30) - todayUtc) / msDay);
      const daysEu = Math.round((Date.UTC(2027, 6, 10) - todayUtc) / msDay);
      const monthsHalving = Math.max(0, Math.round((Date.UTC(2028, 3, 15) - todayUtc) / (msDay * 30.4375)));
      const btcdStr = macro.btcDominance !== null && macro.btcDominance !== undefined ? `<b>${Number(macro.btcDominance).toFixed(1)}%</b>` : '<b>--</b>';
      const fngStr = macro.fngValue !== null && macro.fngValue !== undefined
        ? `<b>${macro.fngValue}/100</b> (${escapeHtml(macro.fngClass || '')}) ${tgMakeBar(macro.fngValue, 100)}`
        : '<b>--</b>';

      blocks.push(`<b>🗓️ BÁO CÁO CHU KỲ &amp; PHÁP LÝ THÁNG</b>\n<i>${fullDate} • Chế độ ${escapeHtml(modeLabel)}</i>`);
      blocks.push([
        '<blockquote><b>🌍 1. THẺ ĐIỂM CHU KỲ &amp; XOAY VÒNG VỐN</b>',
        `• <b>BTC</b> <code>${fmtUsd(btcP)}</code> (${fmtPct(btc30)} 30d) · ${tgBtcAthLine(btcP)}`,
        `• <b>BTC.D:</b> ${btcdStr} (Pha 1: 52–62% · Altseason &lt;48%)`,
        `• <b>F&amp;G:</b> ${fngStr} · ETH/BTC <code>${ethBtc.toFixed(4)}</code>`,
        '• <b>Mốc kỷ luật:</b>',
        `  ⏳ Fallback 30/09/2027: ${daysFallback > 0 ? `còn <b>${daysFallback} ngày</b>` : '<b>Đã đến mốc</b>'}`,
        `  ⛏️ Halving ~04/2028: ${monthsHalving > 0 ? `còn <b>~${monthsHalving} tháng</b>` : '<b>Đã qua mốc</b>'}`,
        `  ⚖️ EU cấm Privacy 10/07/2027: ${daysEu > 0 ? `còn <b>${daysEu} ngày</b>` : '<b>Đã có hiệu lực</b>'}</blockquote>`,
      ].join('\n'));

      const tw40 = { core: 0, large: 0, beta: 0, watch: 0 };
      const tw9 = { core: 0, large: 0, beta: 0, watch: 0 };
      rows.forEach((r) => {
        tw40[r.tierId] = (tw40[r.tierId] || 0) + (Number(r.asset.weight4060) || 0);
        tw9[r.tierId] = (tw9[r.tierId] || 0) + (Number(r.asset.weight9Alt) || 0);
      });
      const tierLines = [
        'TẦNG CHIẾN LƯỢC   40/60  9-ALT',
        `${'● Mỏ neo Core'.padEnd(18, ' ')} ${String(tw40.core).padStart(3, ' ')}%   ${String(tw9.core).padStart(3, ' ')}%`,
        `${'■ Large-Cap'.padEnd(18, ' ')} ${String(tw40.large).padStart(3, ' ')}%   ${String(tw9.large).padStart(3, ' ')}%`,
        `${'◆ Mid-Cap Bật mạnh'.padEnd(18, ' ')} ${String(tw40.beta).padStart(3, ' ')}%   ${String(tw9.beta).padStart(3, ' ')}%`,
        `${'▲ Nóng / Đặc biệt'.padEnd(18, ' ')} ${String(tw40.watch).padStart(3, ' ')}%   ${String(tw9.watch).padStart(3, ' ')}%`,
      ];
      const solRay40 = (bySym.SOL?.asset?.weight4060 || 0) + (bySym.RAY?.asset?.weight4060 || 0);
      const zec40 = bySym.ZEC?.asset?.weight4060 || 0;
      blocks.push([
        '<b>2. KIỂM TOÁN 4 TẦNG TỶ TRỌNG &amp; KỶ LUẬT TP</b>',
        `<pre>${escapeHtml(tierLines.join('\n'))}</pre>`,
        `• Kiểm tra trần rủi ro: <b>SOL+RAY = ${solRay40}%</b> (${solRay40 <= 15 ? '≤15% ✅' : '&gt;15% ⚠️'}) · <b>ZEC = ${zec40}%</b> (${zec40 <= 5 ? '≤5% ✅' : '&gt;5% ⚠️'})`,
        `• Kỷ luật chốt lời: 40/60 gom 5Đ cho <b>${tgFmtMult1d(p40.blendBase)} đỉnh → ${tgFmtMult1d(p40.blendRealized)} thực nhận</b> (9-Alt: <b>${tgFmtMult1d(p9.blendBase)} → ${tgFmtMult1d(p9.blendRealized)}</b>).`,
        '• <b>4 Chỉ báo Đỉnh chu kỳ:</b> MVRV Z-Score nóng · F&amp;G &gt; 85 kéo dài · Retail FOMO · BTC tuần thủng EMA21.',
      ].join('\n'));

      blocks.push(
        holdingsBlock || '<b>3. 💼 DANH MỤC THỰC TẾ &amp; TÁI CÂN BẰNG</b>\n• Chưa đồng bộ vị thế thực — dùng nút <b>Sao chép JSON cho Secret GitHub</b> bên cạnh để cập nhật.'
      );

      blocks.push([
        '<b>🏛️ 4. CHECKLIST PHÁP LÝ VN &amp; BẢO MẬT THÁNG</b>',
        '• <b>NQ 05/2025 &amp; NĐ 284/2026:</b> Kiểm tra thông báo Bộ Tài chính về sàn cấp phép đầu tiên (mốc chuyển tiếp <b>6 tháng</b>, tránh phạt 30–50tr VND).',
        '• <b>NĐ 427/2026:</b> Lưu đầy đủ sao kê ngân hàng &amp; lịch sử lệnh <b>≥ $1,000/ngày</b>.',
        '• <b>ZEC &amp; Mid-Cap:</b> Đánh giá rủi ro không được niêm yết tại sàn VN 2027 &amp; lệnh cấm EU 10/07/2027.',
        '• <b>Bảo mật:</b> Kiểm tra ví lạnh, seed phrase offline &amp; 2FA.',
      ].join('\n'));

      blocks.push(...buildTgExpandableTechBlocks('monthly'));
      blocks.push('👇 <i>Chạm nút dưới để rà soát Bản đồ Chu kỳ hoặc ghi lệnh định kỳ trên Web App.</i>\n<i>⚠️ Thông tin chu kỳ &amp; pháp lý mang tính tham khảo kỷ luật cá nhân — không phải lời khuyên đầu tư.</i>');
    }

    return {
      html: blocks.join('\n\n'),
      topGreens: greens.slice(0, 4),
    };
  }

  function renderTgChunkBodyHtml(chunkHtml) {
    const blocks = [];
    let cur = [];
    let openBlock = null;
    for (const line of chunkHtml.split('\n')) {
      if (!openBlock) {
        if (!line.trim()) {
          if (cur.length) {
            blocks.push(cur.join('\n'));
            cur = [];
          }
          continue;
        }
        cur.push(line);
        if (/<blockquote(?:\s+expandable)?>/.test(line) && !line.includes('</blockquote>')) openBlock = 'blockquote';
        else if (line.includes('<pre>') && !line.includes('</pre>')) openBlock = 'pre';
      } else {
        cur.push(line);
        if (line.includes(`</${openBlock}>`)) openBlock = null;
      }
    }
    if (cur.length) blocks.push(cur.join('\n'));

    return blocks.map((blk) => {
      const expMatch = blk.match(/^<blockquote expandable>([\s\S]*)<\/blockquote>$/);
      if (expMatch) {
        const inner = expMatch[1];
        const nlIdx = inner.indexOf('\n');
        const head = nlIdx >= 0 ? inner.slice(0, nlIdx) : inner;
        const body = nlIdx >= 0 ? inner.slice(nlIdx + 1) : '';
        return `<details class="tg-expandable"><summary>${head}</summary><div class="tg-expandable-body">${body}</div></details>`;
      }
      const qMatch = blk.match(/^<blockquote>([\s\S]*)<\/blockquote>$/);
      if (qMatch) {
        return `<blockquote class="tg-quote">${qMatch[1]}</blockquote>`;
      }
      if (blk.includes('<pre>')) {
        return blk.split(/(<pre>[\s\S]*?<\/pre>)/g).filter(Boolean).map((part) => {
          const preM = part.match(/^<pre>([\s\S]*)<\/pre>$/);
          if (preM) return `<pre class="tg-pre">${preM[1]}</pre>`;
          const trimmed = part.replace(/^\n+|\n+$/g, '');
          return trimmed ? `<div class="tg-block-text">${trimmed}</div>` : '';
        }).join('');
      }
      return `<div class="tg-block-text">${blk}</div>`;
    }).join('');
  }

  function stripTgHtmlToPlain(htmlText) {
    return htmlText
      .replace(/<\/?(?:b|i|code|pre|blockquote(?:\s+expandable)?)>/g, '')
      .replaceAll('&amp;', '&')
      .replaceAll('&lt;', '<')
      .replaceAll('&gt;', '>')
      .replaceAll('&quot;', '"');
  }

  function renderTelegramPreview(holdings) {
    const container = $('telegram-preview');
    if (!container) return;
    const type = state.previewType || 'daily';
    const { html: reportHtml, topGreens } = buildTelegramReportHtml(type, holdings);
    const chunks = splitTelegramChunks(reportHtml, 3800);
    const maxChunkLen = chunks.reduce((m, c) => Math.max(m, c.length), 0);

    const metaEl = $('telegram-preview-meta');
    if (metaEl) {
      metaEl.textContent = `${chunks.length} tin nhắn · tối đa ${maxChunkLen.toLocaleString('en-US')}/3,800 ký tự`;
    }

    lastTelegramCopyText = chunks
      .map((ch, idx) => `--- Tin nhắn ${idx + 1}/${chunks.length} (${ch.length} ký tự) ---\n${stripTgHtmlToPlain(ch)}`)
      .join('\n\n');

    const kbRows = [];
    topGreens.forEach((r) => {
      const sym = r.asset.symbol;
      kbRows.push(`
        <div class="tg-kb-row">
          <a class="tg-kb-btn" href="${getExchangeUrl(sym)}" target="_blank" rel="noopener noreferrer">🟢 ${escapeHtml(sym)}</a>
          <button type="button" class="tg-kb-btn" data-tg-qb="${escapeHtml(sym)}">📝 Ghi lệnh ${escapeHtml(sym)}</button>
        </div>`);
    });
    kbRows.push(`
      <div class="tg-kb-row">
        <button type="button" class="tg-kb-btn tg-kb-primary" data-tg-open-cycle="1">📊 Chiến lược Chu kỳ</button>
        <button type="button" class="tg-kb-btn" data-tg-qb-default="1">🛒 Ghi lệnh nhanh</button>
      </div>`);

    const bubblesHtml = chunks.map((ch, idx) => `
      <article class="tg-bubble">
        <div class="tg-bubble-head">
          <span>Tin nhắn ${idx + 1}/${chunks.length} · ${ch.length.toLocaleString('en-US')} ký tự (≤ 3,800)</span>
        </div>
        <div class="tg-bubble-body">${renderTgChunkBodyHtml(ch)}</div>
      </article>`).join('');

    container.innerHTML = `${bubblesHtml}<div class="tg-inline-kb" aria-label="Nút hành động Telegram">${kbRows.join('')}</div>`;
  }

  /* ---------- Quick-Buy Native Modal Dialog ---------- */
  function updateQuickBuyCalc() {
    const sym = $('qb-symbol').value;
    const asset = baseConfig.assets.find((a) => a.symbol === sym);
    if (!asset) return;
    const m = getAssetMarket(asset);
    const z = m.zoneEval;
    const banner = $('qb-zone-banner');
    banner.className = `alert-box ${z.cls}`;
    banner.innerHTML = `<strong>${z.badge}</strong> — <strong>${m.entryTrigger?.label || ''}</strong><br/>Mua: <code>${z.buyText}</code> | ${z.waitText}<br/><span class="muted">1D: ${m.trend?.label || '--'} • 4H: ${m.trend4h?.label || '--'}</span>`;

    const exName = baseConfig?.meta?.exchangeName || 'Binance';
    const bLink = $('qb-binance-link');
    if (bLink) {
      bLink.href = getExchangeUrl(sym);
      bLink.className = `btn-link binance-btn ${z.cls}`;
      const actionText = z.light === 'green' ? '🟢 Mở app' : (z.light === 'red' ? '🔴 Xem trên app' : '🟡 Xem trên app');
      bLink.textContent = `${actionText} ${exName} cặp ${sym}/USDT (Spot)`;
    }

    const cur = $('qb-currency').value;
    const amt = Math.max(0, Number($('qb-amount').value) || 0);
    const px = Math.max(0, Number($('qb-price').value) || 0);
    const usd = cur === 'VND' ? amt / state.fx : amt;
    const vnd = cur === 'VND' ? amt : amt * state.fx;
    const qty = px > 0 ? usd / px : 0;
    qbCalcState = { symbol: sym, usd, qty };

    $('qb-calc-qty').textContent = `${qty.toLocaleString('en-US', { maximumFractionDigits: qty < 1 ? 6 : 4 })} ${sym}`;
    $('qb-calc-conv').textContent = cur === 'VND' ? fmtUsd(usd) : `${fmtTrieu(vnd)} VND`;

    const holdings = computeHoldingsMap();
    const h = holdings[sym];
    const newBuyQty = h.buyQty + qty;
    const newAvg = newBuyQty > 0 ? (h.buyCostUsd + usd) / newBuyQty : 0;
    $('qb-calc-new-avg').textContent = newAvg > 0 ? fmtUsd(newAvg) : '--';

    const targetBudgetVnd = state.capitalVnd * (getWeight(asset) / 100);
    const usedVnd = h.netCostUsd * state.fx + vnd;
    $('qb-calc-budget-pct').textContent = targetBudgetVnd > 0 ? `${((usedVnd / targetBudgetVnd) * 100).toFixed(0)}% (${fmtTrieu(usedVnd)} / ${fmtTrieu(targetBudgetVnd)})` : '0%';
  }

  function clearQbCopyFeedback() {
    clearTimeout(qbCopyTimer);
    ['qb-copy-usdt', 'qb-copy-qty'].forEach((id) => {
      const b = $(id);
      b?.removeAttribute('data-copied');
      b?.removeAttribute('data-failed');
    });
    const status = $('qb-copy-status');
    if (status) {
      status.classList.remove('is-visible', 'is-error');
      status.textContent = '';
    }
  }

  function reportQbCopy(button, ok, msg) {
    clearQbCopyFeedback();
    if (!button) return;
    const status = $('qb-copy-status');
    button.setAttribute(ok ? 'data-copied' : 'data-failed', '');
    let text = msg || (ok ? 'Đã copy!' : 'Không copy được');
    if (text === lastQbCopyMessage) text += '\u00A0';
    lastQbCopyMessage = text;
    if (status) {
      status.classList.toggle('is-error', !ok);
      requestAnimationFrame(() => {
        status.textContent = text;
        status.classList.add('is-visible');
      });
    }
    if (ok) tgHapticNotify('success');
    else tgHapticNotify('error');
    qbCopyTimer = setTimeout(clearQbCopyFeedback, 2200);
  }

  function flashQbEntryBox() {
    const box = $('qb-entry-box');
    if (!box) return;
    box.classList.remove('is-flash');
    void box.offsetWidth;
    box.classList.add('is-flash');
  }

  function syncQbCurrencyUI() {
    const curEl = $('qb-currency');
    const cur = curEl ? curEl.value : 'VND';
    const sym = $('qb-symbol')?.value || 'SOL';
    document.querySelectorAll('button[data-qb-cur]').forEach((btn) => {
      btn.setAttribute('aria-pressed', String(btn.getAttribute('data-qb-cur') === cur));
    });
    const lblEl = $('qb-amount-label');
    if (lblEl) lblEl.textContent = cur === 'USD' ? 'Số $ muốn / đã mua (USD)' : 'Số tiền (VND)';
    const headingEl = $('qb-entry-heading');
    if (headingEl) {
      headingEl.innerHTML = cur === 'USD'
        ? `💵 Nhập số $ &amp; giá mua <strong>${escapeHtml(sym)}</strong>`
        : `💵 Nhập số tiền &amp; giá mua <strong>${escapeHtml(sym)}</strong>`;
    }
    const amtEl = $('qb-amount');
    if (amtEl) amtEl.placeholder = cur === 'USD' ? 'VD: 100' : 'VD: 10000000';
    const c1 = $('qb-cash-1');
    const c2 = $('qb-cash-2');
    const c3 = $('qb-cash-3');
    if (c1) c1.textContent = cur === 'USD' ? '$50' : '5tr';
    if (c2) c2.textContent = cur === 'USD' ? '$100' : '10tr';
    if (c3) c3.textContent = cur === 'USD' ? '$200' : '20tr';
  }

  function openQuickBuy(symbol, overridePrice, opts = {}) {
    const dlg = $('quick-buy-dialog');
    const sym = symbol || 'SOL';
    const asset = baseConfig.assets.find((a) => a.symbol === sym) || baseConfig.assets[0];
    $('qb-symbol').value = asset.symbol;
    $('qb-date').value = /^\d{4}-\d{2}-\d{2}$/.test(opts?.date || '') ? opts.date : new Date().toISOString().slice(0, 10);
    const parsedOverride = Number(overridePrice);
    const safeOverride = Number.isFinite(parsedOverride) && parsedOverride > 0 ? parsedOverride : null;
    $('qb-price').value = safeOverride || Number(getAssetMarket(asset).price.toPrecision(6));
    if (opts?.currency === 'USD' || opts?.currency === 'VND') {
      $('qb-currency').value = opts.currency;
    }
    syncQbCurrencyUI();
    const parsedAmt = Number(opts?.amount);
    $('qb-amount').value = Number.isFinite(parsedAmt) && parsedAmt > 0 ? String(parsedAmt) : '';
    $('qb-note').value = typeof opts?.note === 'string' ? opts.note.slice(0, 160) : '';
    clearQbCopyFeedback();
    updateQuickBuyCalc();
    if (!dlg.open) dlg.showModal();
    syncTelegramBackButton(true);
  }

  function showBuyToast(trade) {
    lastSavedTrade = trade;
    const usd = trade.price * trade.qty;
    $('buy-toast-msg').textContent = `✅ Đã lưu lệnh MUA ${trade.qty.toLocaleString('en-US', { maximumFractionDigits: 5 })} ${trade.symbol} tại ${fmtUsd(trade.price)} (${fmtTrieu(usd * state.fx)} VND).`;
    $('buy-toast').hidden = false;
  }

  function buildPrivateOverrideJson(holdings) {
    return {
      meta: { mode: state.mode, defaultCapitalVnd: state.capitalVnd, fxVndPerUsd: state.fx },
      assets: baseConfig.assets.map((a) => ({
        symbol: a.symbol,
        weight4060: state.mode === '4060' ? getWeight(a) : a.weight4060,
        weight9Alt: state.mode === '9alt' ? getWeight(a) : a.weight9Alt,
        holdingQty: Number((holdings[a.symbol]?.qty || 0).toFixed(8)),
        avgEntryUsd: Number((holdings[a.symbol]?.avgEntryUsd || 0).toFixed(6)),
      })),
    };
  }

  /* ---------- Cycle Rebound Research & Visual Strategy Hub ---------- */
  const TIER_META = {
    core: { glyph: '●', cls: 'tier-core', color: 'var(--tier-core)', labelVi: 'Mỏ neo Core' },
    large: { glyph: '■', cls: 'tier-large', color: 'var(--tier-large)', labelVi: 'Large-Cap Tăng trưởng' },
    beta: { glyph: '◆', cls: 'tier-beta', color: 'var(--tier-beta)', labelVi: 'Mid-Cap Bật mạnh' },
    watch: { glyph: '▲', cls: 'tier-watch', color: 'var(--tier-watch)', labelVi: 'Nóng / Đặc biệt' },
  };
  const SCENARIO_LABELS = {
    conservative: 'Thận trọng',
    base: 'Cơ sở',
    bull: 'Lạc quan',
  };
  const CYCLE_COLLATOR = new Intl.Collator('vi', { numeric: true, sensitivity: 'base' });
  const prefersReducedMotion = () => window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches;

  function blendedEntryPrice(asset) {
    const z = asset?.buyZones;
    if (!z || !(z.probe > 0) || !(z.main > 0) || !(z.deep > 0)) return null;
    const bw = cycleResearch?.meta?.blendedTrancheWeights || { probe: 0.2, main: 0.4, deep: 0.4 };
    const denom = (bw.probe / z.probe) + (bw.main / z.main) + (bw.deep / z.deep);
    return denom > 0 && Number.isFinite(denom) ? 1 / denom : null;
  }

  function activeEntryPrice(asset, livePrice) {
    if (state.cycleEntryBasis === 'blended') return blendedEntryPrice(asset);
    return getValidPrice(livePrice);
  }

  function calcMultiple(targetUsd, entryPrice) {
    if (!(entryPrice > 0) || !(targetUsd > 0) || !Number.isFinite(entryPrice) || !Number.isFinite(targetUsd)) return null;
    return targetUsd / entryPrice;
  }

  function calcRecoveryToPeak(priorCyclePeakUsd, livePrice) {
    const p = getValidPrice(livePrice);
    if (!p || !(priorCyclePeakUsd > 0) || !Number.isFinite(priorCyclePeakUsd)) {
      return { valid: false, abovePeak: false, mult: null, drawdownPct: null, label: '--', subLabel: 'Thiếu dữ liệu giá', sortVal: -1 };
    }
    if (p >= priorCyclePeakUsd) {
      const pctAbove = ((p - priorCyclePeakUsd) / priorCyclePeakUsd) * 100;
      return {
        valid: true,
        abovePeak: true,
        pctAbove,
        mult: priorCyclePeakUsd / p,
        drawdownPct: pctAbove,
        label: `≥ Đỉnh cũ (+${pctAbove.toFixed(0)}%)`,
        subLabel: `Đã vượt mốc ${fmtUsd(priorCyclePeakUsd)}`,
        sortVal: 0,
      };
    }
    const mult = priorCyclePeakUsd / p;
    const dd = ((p - priorCyclePeakUsd) / priorCyclePeakUsd) * 100;
    return {
      valid: true,
      abovePeak: false,
      mult,
      drawdownPct: dd,
      label: `x${mult.toFixed(2)}`,
      subLabel: `${dd.toFixed(1)}% vs ${fmtUsd(priorCyclePeakUsd)}`,
      sortVal: mult,
    };
  }

  function calcRealizedTpMult(peakMult, tpMultiples, tpSellPcts) {
    if (!(peakMult > 0) || !Number.isFinite(peakMult) || !Array.isArray(tpMultiples) || !Array.isArray(tpSellPcts)) return 0;
    let soldFrac = 0;
    let realized = 0;
    const len = Math.min(tpMultiples.length, tpSellPcts.length);
    for (let i = 0; i < len; i += 1) {
      const m = Number(tpMultiples[i]);
      const frac = (Number(tpSellPcts[i]) || 0) / 100;
      if (m > 0 && m <= peakMult) {
        realized += frac * m;
        soldFrac += frac;
      }
    }
    const remaining = Math.max(0, 1 - soldFrac);
    if (remaining > 0) realized += remaining * (0.70 * peakMult);
    return realized;
  }

  function buildCycleRows(holdings) {
    const scenario = state.cycleScenario;
    return baseConfig.assets.map((asset) => {
      const coin = cycleResearch?.coins?.[asset.symbol] || {};
      const market = getAssetMarket(asset);
      const livePrice = getValidPrice(market.price);
      const blendedPrice = blendedEntryPrice(asset);
      const entryPrice = activeEntryPrice(asset, livePrice);
      const weight = getWeight(asset);
      const sc = coin.scenarios || {};
      const consMult = calcMultiple(sc.conservative?.targetUsd, entryPrice);
      const baseMult = calcMultiple(sc.base?.targetUsd, entryPrice);
      const bullMult = calcMultiple(sc.bull?.targetUsd, entryPrice);
      const activeSc = sc[scenario] || sc.base || {};
      const activeMult = calcMultiple(activeSc.targetUsd, entryPrice);
      const spotBaseMult = calcMultiple(sc.base?.targetUsd, livePrice);
      const blendedBaseMult = calcMultiple(sc.base?.targetUsd, blendedPrice);
      const recovery = calcRecoveryToPeak(coin.priorCyclePeakUsd, livePrice);
      const realizedMult = activeMult ? calcRealizedTpMult(activeMult, asset.tpMultiples, asset.tpSellPcts) : 0;
      const tierId = TIER_META[coin.strategicTier] ? coin.strategicTier : 'beta';
      const tierInfo = TIER_META[tierId];
      const signalOrder = market.zoneEval?.light === 'green' ? 1 : (market.zoneEval?.light === 'yellow' ? 2 : 3);
      return {
        asset,
        coin,
        market,
        livePrice,
        blendedPrice,
        entryPrice,
        weight,
        consMult,
        baseMult,
        bullMult,
        activeMult,
        activeTargetUsd: activeSc.targetUsd || null,
        activeMcapB: activeSc.estMcapB || null,
        spotBaseMult,
        blendedBaseMult,
        recovery,
        realizedMult,
        tierId,
        tierInfo,
        signalOrder,
        holding: holdings[asset.symbol] || { qty: 0, avgEntryUsd: 0 },
      };
    });
  }

  function announceCycleStatus(msg) {
    const el = $('cycle-status-live');
    if (!el) return;
    el.textContent = '';
    requestAnimationFrame(() => { el.textContent = msg; });
  }

  function jumpToCycleCoin(symbol) {
    if (!symbol) return;
    const valid = baseConfig?.assets?.some((a) => a.symbol === symbol);
    if (!valid) return;
    state.cycleSelectedCoin = symbol;
    saveState();
    if (activateTabById) activateTabById('tab-cycle');
    if (cycleResearch) {
      renderCycleHub(computeHoldingsMap());
      selectCycleCoin(symbol, { openCard: true, scrollToCard: true });
    }
  }

  function jumpToTechCoin(symbol) {
    if (activateTabById) activateTabById('tab-tech');
    if (state.techFilter !== 'all') {
      state.techFilter = 'all';
      saveState();
      renderTechTable();
    }
    const row = document.querySelector(`tr[data-tech-row="${CSS.escape(symbol)}"]`);
    if (row) {
      row.scrollIntoView({ behavior: prefersReducedMotion() ? 'auto' : 'smooth', block: 'center' });
    }
  }

  function jumpToTpCoin(symbol) {
    if (activateTabById) activateTabById('tab-sim');
    const sel = $('tp-target');
    if (sel && Array.from(sel.options).some((o) => o.value === symbol)) {
      sel.value = symbol;
      renderSimAndTP(computeHoldingsMap());
    }
    const tpTitle = $('tp-table-title');
    if (tpTitle) tpTitle.scrollIntoView({ behavior: prefersReducedMotion() ? 'auto' : 'smooth', block: 'start' });
  }

  function syncToggleAllButton() {
    const btn = $('btn-cycle-toggle-all');
    const cards = Array.from(document.querySelectorAll('#cycle-coin-cards > details[data-cycle-coin-card]'));
    if (!btn || !cards.length) return;
    const allOpen = cards.every((d) => d.open);
    btn.setAttribute('aria-expanded', String(allOpen));
    btn.textContent = allOpen ? 'Thu gọn tất cả' : 'Mở rộng tất cả';
  }

  function selectCycleCoin(symbol, opts = {}) {
    if (!cycleResearch || !baseConfig) return;
    const valid = baseConfig.assets.some((a) => a.symbol === symbol);
    if (!valid) return;
    state.cycleSelectedCoin = symbol;
    saveState();

    const rows = buildCycleRows(computeHoldingsMap());
    renderCycleSpotlight(rows);

    document.querySelectorAll('#cycle-scatter-svg [data-scatter-coin]').forEach((node) => {
      const isSel = node.getAttribute('data-scatter-coin') === symbol;
      node.classList.toggle('is-selected', isSel);
      node.setAttribute('aria-pressed', String(isSel));
    });
    document.querySelectorAll('#cycle-rebound-tbody tr[data-coin-row]').forEach((tr) => {
      tr.classList.toggle('row-selected', tr.getAttribute('data-coin-row') === symbol);
    });
    document.querySelectorAll('#cycle-coin-cards > details[data-cycle-coin-card]').forEach((card) => {
      const isSel = card.getAttribute('data-cycle-coin-card') === symbol;
      card.classList.toggle('is-selected', isSel);
      if (isSel && opts.openCard) card.open = true;
    });
    syncToggleAllButton();

    if (opts.scrollToCard) {
      const card = document.querySelector(`details[data-cycle-coin-card="${CSS.escape(symbol)}"]`);
      if (card) card.scrollIntoView({ behavior: prefersReducedMotion() ? 'auto' : 'smooth', block: 'nearest' });
    }
  }

  function renderCycleDisclaimer(rows) {
    const meta = cycleResearch.meta || {};
    if ($('cycle-disclaimer-text') && meta.disclaimerVi) $('cycle-disclaimer-text').textContent = meta.disclaimerVi;
    if ($('cycle-methodology-note') && meta.methodologyNoteVi) $('cycle-methodology-note').textContent = meta.methodologyNoteVi;

    const btcRow = rows.find((r) => r.asset.symbol === 'BTC');
    const ath = baseConfig.meta.btcAthUsd || 126080;
    const btcDdEl = $('cycle-badge-btcdd');
    if (btcDdEl) {
      if (btcRow?.livePrice) {
        if (btcRow.livePrice >= ath) {
          const pctAbove = ((btcRow.livePrice - ath) / ath) * 100;
          btcDdEl.textContent = `BTC: Vượt ATH (+${pctAbove.toFixed(1)}%)`;
        } else {
          const dd = ((btcRow.livePrice - ath) / ath) * 100;
          btcDdEl.textContent = `BTC cách ATH: ${dd.toFixed(1)}%`;
        }
      } else {
        btcDdEl.textContent = 'BTC cách ATH: --';
      }
    }

    const fngEl = $('cycle-badge-fng');
    if (fngEl) {
      fngEl.textContent = macro.fngValue !== null ? `F&G: ${macro.fngValue}/100 (${macro.fngClass || ''})` : 'F&G: --';
    }
    const btcdEl = $('cycle-badge-btcd');
    if (btcdEl) {
      btcdEl.textContent = typeof macro.btcDominance === 'number' && Number.isFinite(macro.btcDominance)
        ? `BTC.D: ${macro.btcDominance.toFixed(1)}%`
        : 'BTC.D: --';
    }
    const freshEl = $('cycle-freshness-badge');
    if (freshEl) {
      if (marketSnapshot?.updatedAt) {
        const snapTime = new Date(marketSnapshot.updatedAt).toLocaleDateString('vi-VN', { timeZone: 'Asia/Ho_Chi_Minh' });
        freshEl.textContent = `Snapshot ${snapTime} + Giá trực tiếp`;
      } else if (Object.keys(liveData).length > 0) {
        freshEl.textContent = 'Giá trực tiếp (Live API)';
      } else {
        freshEl.textContent = 'Giá tham chiếu cấu hình';
      }
    }
  }

  function renderCycleSimulator(rows) {
    document.querySelectorAll('[data-cycle-scenario]').forEach((btn) => {
      btn.setAttribute('aria-pressed', String(btn.getAttribute('data-cycle-scenario') === state.cycleScenario));
    });
    document.querySelectorAll('[data-cycle-entry]').forEach((btn) => {
      btn.setAttribute('aria-pressed', String(btn.getAttribute('data-cycle-entry') === state.cycleEntryBasis));
    });

    const modeLabel = state.mode === '4060' ? '40/60 Chuẩn (40% Core + 60% 9 Altcoin)' : 'Chỉ 9 Altcoin (0% BTC/ETH)';
    const entryLabel = state.cycleEntryBasis === 'blended' ? 'Gom kỷ luật 5 Đợt (Blended)' : 'Giá hiện tại (Spot)';
    const scLabel = SCENARIO_LABELS[state.cycleScenario] || 'Cơ sở';
    if ($('cycle-sim-mode-note')) {
      $('cycle-sim-mode-note').textContent = `Chế độ hiện tại: ${modeLabel} • Vốn: ${fmtVndSmart(state.capitalVnd)} VND • Giá vốn: ${entryLabel}`;
    }

    const rawTotalW = rows.reduce((s, r) => s + r.weight, 0);
    const validRows = rows.filter((r) => r.activeMult !== null && r.weight > 0);
    const validTotalW = validRows.reduce((s, r) => s + r.weight, 0);

    const wAlert = $('cycle-weight-alert');
    if (wAlert) {
      if (rawTotalW === 0) {
        wAlert.hidden = false;
        wAlert.className = 'alert-box err';
        wAlert.textContent = 'Tổng tỷ trọng = 0% — không thể tính bội số danh mục. Hãy chỉnh tỷ trọng ở Tab 3 (Phân bổ 11 Mã).';
      } else if (rawTotalW !== 100) {
        wAlert.hidden = false;
        wAlert.className = 'alert-box warn';
        wAlert.textContent = `Tổng tỷ trọng hiện tại là ${rawTotalW}% (khác 100%). Bội số được chuẩn hóa theo tỷ trọng đang bật; tổng vốn phân bổ thực tế = ${fmtVndSmart(state.capitalVnd * (rawTotalW / 100))} VND.`;
      } else {
        wAlert.hidden = true;
      }
    }

    const investedVnd = rawTotalW > 0 ? state.capitalVnd * (rawTotalW / 100) : 0;
    const peakMult = validTotalW > 0
      ? validRows.reduce((s, r) => s + (r.weight / validTotalW) * r.activeMult, 0)
      : 0;
    const realizedMult = validTotalW > 0
      ? validRows.reduce((s, r) => s + (r.weight / validTotalW) * r.realizedMult, 0)
      : 0;
    const projectedVnd = investedVnd * peakMult;
    const profitVnd = projectedVnd - investedVnd;

    const cntGreen = rows.filter((r) => r.market.zoneEval?.light === 'green').length;
    const cntYellow = rows.filter((r) => r.market.zoneEval?.light === 'yellow').length;
    const cntRed = rows.filter((r) => r.market.zoneEval?.light === 'red').length;

    $('cycle-sim-mult').textContent = `${peakMult.toFixed(2)}x`;
    $('cycle-sim-mult-sub').textContent = `Kịch bản ${scLabel} • ${entryLabel}`;
    $('cycle-sim-val-vnd').textContent = `${fmtVndSmart(projectedVnd)} VND`;
    $('cycle-sim-profit-sub').textContent = investedVnd > 0
      ? `Lãi ròng dự kiến: ${profitVnd >= 0 ? '+' : ''}${fmtVndSmart(profitVnd)} VND`
      : 'Vốn = 0 VND (nhập vốn ở thanh tiêu đề)';
    $('cycle-sim-realized-mult').textContent = `${realizedMult.toFixed(2)}x`;
    $('cycle-sim-realized-sub').textContent = investedVnd > 0
      ? `≈ ${fmtVndSmart(investedVnd * realizedMult)} VND sau chốt 5 nấc`
      : 'Theo thang chốt lời hiện hành (70% trailing)';
    $('cycle-sim-signals').textContent = `${cntGreen} 🟢 / ${cntYellow} 🟡 / ${cntRed} 🔴`;

    // Honest 10x-20x reality check
    const realityEl = $('cycle-sim-reality');
    if (realityEl) {
      if (rawTotalW === 0) {
        realityEl.innerHTML = '<strong>Kiểm chứng kỳ vọng 10x–20x:</strong> Danh mục chưa có tỷ trọng (0%). Hãy chọn chế độ <strong>40/60 Chuẩn</strong> hoặc <strong>Chỉ 9 Altcoin</strong> ở góc trên.';
      } else {
        let verdict = '';
        if (peakMult < 5) {
          verdict = `Ở kịch bản <strong>${scLabel}</strong> (${entryLabel}), bội số danh mục khoảng <strong>${peakMult.toFixed(2)}x</strong> — thiên về bảo toàn vốn và đi bền qua bear market. Chuyển sang <strong>Gom kỷ luật 5 Đợt</strong> (không mua đuổi mã 🔴) giúp nâng hiệu suất lên khoảng <strong>+42% đến +50%</strong> so với mua 1 cục hôm nay.`;
        } else if (peakMult < 10) {
          verdict = `Bội số đỉnh đạt <strong>${peakMult.toFixed(2)}x</strong> (thực nhận sau thang chốt lời 5 nấc: <strong>${realizedMult.toFixed(2)}x</strong>) — cân bằng tốt giữa tăng trưởng và an toàn gốc. Để tiến sát mục tiêu <strong>10x+</strong> mà không cờ bạc, yếu tố quyết định là hạ giá vốn qua Đợt 2–4 và tránh FOMO nhóm 🔴 (HYPE, ZEC).`;
        } else {
          verdict = `Bội số đỉnh chạm vùng <strong>${peakMult.toFixed(2)}x</strong> (vượt mốc 10x lý thuyết; thực nhận theo thang chốt lời an toàn hiện tại: <strong>${realizedMult.toFixed(2)}x</strong>). <strong>Cảnh báo kỷ luật:</strong> Mức này đòi hỏi chịu được drawdown bear market sâu <strong>-70% đến -85%</strong> và rủi ro 1–2 altcoin không phá lại đỉnh cũ — bắt buộc hoàn 100% gốc tại Nấc 2.`;
        }
        realityEl.innerHTML = `<strong>Đánh giá thẳng thắn so với kỳ vọng 10x–20x:</strong> ${verdict}`;
      }
    }

    // 4-Tier Allocation vs Projected Value Stacked Bar
    const tierIds = ['core', 'large', 'beta', 'watch'];
    const tierStats = tierIds.map((id) => {
      const tMeta = TIER_META[id];
      const tRows = rows.filter((r) => r.tierId === id);
      const wPct = tRows.reduce((s, r) => s + r.weight, 0);
      const wShare = rawTotalW > 0 ? (wPct / rawTotalW) * 100 : 0;
      const budgetVnd = state.capitalVnd * (wPct / 100);
      const projVnd = validTotalW > 0
        ? tRows.reduce((s, r) => s + (r.activeMult ? investedVnd * (r.weight / validTotalW) * r.activeMult : 0), 0)
        : 0;
      const valShare = projectedVnd > 0 ? (projVnd / projectedVnd) * 100 : 0;
      return { id, ...tMeta, wPct, wShare, budgetVnd, projVnd, valShare };
    });

    const bar1Segs = tierStats.filter((t) => t.wShare > 0)
      .map((t) => `<div class="tier-bar-seg" style="width:${t.wShare.toFixed(2)}%;background:${t.color};" title="${t.labelVi}: ${t.wPct}% vốn"></div>`).join('');
    const bar2Segs = tierStats.filter((t) => t.valShare > 0)
      .map((t) => `<div class="tier-bar-seg" style="width:${t.valShare.toFixed(2)}%;background:${t.color};" title="${t.labelVi}: ${t.valShare.toFixed(1)}% giá trị dự kiến"></div>`).join('');

    $('cycle-tier-bar').innerHTML = `
      <div class="tier-bar-row">
        <div class="tier-bar-label-row">
          <span>Tỷ trọng vốn phân bổ (${rawTotalW}%)</span>
          <span class="mono">${fmtVndSmart(investedVnd)} VND</span>
        </div>
        <div class="tier-bar-track" role="img" aria-label="Thanh tỷ trọng vốn 4 tầng">${bar1Segs || '<div style="width:100%;"></div>'}</div>
      </div>
      <div class="tier-bar-row">
        <div class="tier-bar-label-row">
          <span>Đóng góp giá trị dự kiến (${scLabel})</span>
          <span class="mono">${fmtVndSmart(projectedVnd)} VND</span>
        </div>
        <div class="tier-bar-track" role="img" aria-label="Thanh đóng góp giá trị dự kiến 4 tầng">${bar2Segs || '<div style="width:100%;"></div>'}</div>
      </div>
      <div class="tier-bar-legend">
        ${tierStats.map((t) => `
          <div class="tier-legend-card">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
              <span><span class="tier-glyph ${t.cls}" aria-hidden="true">${t.glyph}</span> <strong>${t.labelVi}</strong></span>
              <span class="mono">${t.wPct}% vốn</span>
            </div>
            <div class="muted mono">Ngân sách: ${fmtVndSmart(t.budgetVnd)} • Đóng góp: <strong>${t.valShare.toFixed(1)}%</strong> (${fmtVndSmart(t.projVnd)})</div>
          </div>
        `).join('')}
      </div>
    `;
  }

  function renderCycleTimeline(rows) {
    const cycles = cycleResearch.historicalBtcCycles || [];
    const svg = $('cycle-timeline-svg');
    const btcRow = rows.find((r) => r.asset.symbol === 'BTC');
    const ath = baseConfig.meta.btcAthUsd || 126080;
    const liveDdText = btcRow?.livePrice
      ? (btcRow.livePrice >= ath ? `Vượt ATH (+${(((btcRow.livePrice - ath) / ath) * 100).toFixed(1)}%)` : `${(((btcRow.livePrice - ath) / ath) * 100).toFixed(1)}% từ ATH`)
      : '--';
    const fngText = macro.fngValue !== null ? `F&G ${macro.fngValue}` : 'F&G --';

    if (svg && cycles.length) {
      const W = 880, baseLineY = 192, topY = 48, chartH = baseLineY - topY;
      const maxLog = Math.log10(130);
      const colW = 172, gap = 34, startX = 48;

      const bars = cycles.map((c, idx) => {
        const x = startX + idx * (colW + gap);
        const cx = x + colW / 2;
        const mult = Number(c.troughToPeakMult) || 1;
        const h = Math.max(22, (Math.log10(mult + 1) / maxLog) * chartH);
        const y = baseLineY - h;
        const fill = c.isProjected ? 'var(--brand)' : (idx === 2 ? 'var(--tier-large)' : 'var(--tier-core)');
        const fillOp = c.isProjected ? '0.28' : '0.82';
        const strokeAttr = c.isProjected ? 'stroke="var(--brand)" stroke-width="2" stroke-dasharray="5 4"' : '';
        const peakTxt = c.isProjected ? `~${mult.toFixed(1)}x (Dự phóng)` : `~${mult.toFixed(1)}x`;
        const subTxt = c.isProjected
          ? `Fallback 30/09/27 • Halv 04/28`
          : `Đỉnh ${fmtUsd(c.peakUsd)} • Bear ${c.bearDrawdownPct}%`;
        return { x, cx, y, h, fill, fillOp, strokeAttr, peakTxt, subTxt, period: c.period, isProjected: !!c.isProjected };
      });

      const curvePts = bars.map((b) => `${b.cx},${b.y}`).join(' ');
      const c4 = bars[bars.length - 1];

      svg.innerHTML = `
        <title>Biểu đồ 4 chu kỳ Bitcoin 2015–2029 với hiệu ứng lợi suất giảm dần và vị trí hiện tại</title>
        <line x1="36" y1="${baseLineY}" x2="${W - 36}" y2="${baseLineY}" stroke="var(--svg-grid)" stroke-width="1.5" />
        <line x1="36" y1="${topY + 35}" x2="${W - 36}" y2="${topY + 35}" stroke="var(--svg-grid)" stroke-width="1" stroke-dasharray="3 4" opacity="0.55" />
        <line x1="36" y1="${topY + 90}" x2="${W - 36}" y2="${topY + 90}" stroke="var(--svg-grid)" stroke-width="1" stroke-dasharray="3 4" opacity="0.55" />

        <polyline points="${curvePts}" fill="none" stroke="var(--muted)" stroke-width="2" stroke-dasharray="5 4" opacity="0.7" />

        ${bars.map((b) => `
          <g>
            <rect x="${b.x + 26}" y="${b.y}" width="${colW - 52}" height="${b.h}" rx="8" fill="${b.fill}" fill-opacity="${b.fillOp}" ${b.strokeAttr} />
            <circle cx="${b.cx}" cy="${b.y}" r="4.5" fill="${b.fill}" />
            <text x="${b.cx}" y="${b.y - 10}" text-anchor="middle" fill="var(--text)" font-size="13" font-weight="700" font-family="ui-monospace, monospace">${b.peakTxt}</text>
            <text x="${b.cx}" y="${baseLineY + 20}" text-anchor="middle" fill="var(--text)" font-size="12.5" font-weight="700">${escapeHtml(b.period)}</text>
            <text x="${b.cx}" y="${baseLineY + 38}" text-anchor="middle" fill="var(--muted)" font-size="10.8">${escapeHtml(b.subTxt)}</text>
          </g>
        `).join('')}

        ${c4 ? `
          <g>
            <rect x="${c4.x - 14}" y="10" width="${colW + 28}" height="46" rx="8" fill="var(--surface-alt)" stroke="var(--brand)" stroke-width="1.5" />
            <text x="${c4.cx}" y="29" text-anchor="middle" fill="var(--brand)" font-size="11.5" font-weight="700">● BẠN ĐANG Ở ĐÂY (12/2026)</text>
            <text x="${c4.cx}" y="46" text-anchor="middle" fill="var(--text)" font-size="10.8" font-family="ui-monospace, monospace">BTC ${escapeHtml(liveDdText)} • ${escapeHtml(fngText)}</text>
            <line x1="${c4.cx}" y1="56" x2="${c4.cx}" y2="${c4.y - 24}" stroke="var(--brand)" stroke-width="1.5" stroke-dasharray="3 3" />
          </g>
        ` : ''}

        <text x="48" y="254" fill="var(--muted)" font-size="11">Mốc kỷ luật Chu kỳ 4:</text>
        <text x="200" y="254" fill="var(--text)" font-size="11" font-weight="600">• 30/09/2027 (Time-based Fallback)</text>
        <text x="455" y="254" fill="var(--text)" font-size="11" font-weight="600">• ~04/2028 (BTC Halving)</text>
        <text x="640" y="254" fill="var(--text)" font-size="11" font-weight="600">• Q2–Q4/2029 (Vùng phân phối đỉnh)</text>
      `;
    }

    const tbody = $('cycle-history-tbody');
    if (tbody) {
      tbody.innerHTML = cycles.map((c) => `
        <tr>
          <th>${escapeHtml(c.labelVi || c.period)}</th>
          <td data-label="Halving" class="mono">${escapeHtml(c.halvingDate)}</td>
          <td data-label="Đáy → Đỉnh BTC" class="num mono">${fmtUsd(c.troughUsd)} → ${fmtUsd(c.peakUsd)}</td>
          <td data-label="Bội số BTC" class="num mono"><strong>${c.isProjected ? `~${c.troughToPeakMult}x (Dự phóng)` : `~${c.troughToPeakMult}x`}</strong></td>
          <td data-label="Sụt giảm Bear" class="num mono text-danger">${c.bearDrawdownPct}%</td>
          <td data-label="Đặc điểm dòng tiền" class="muted">${escapeHtml(c.altHighlightVi || c.noteVi)}</td>
        </tr>
      `).join('');
    }
  }

  function renderTierShapeSvg(shape, cx, cy, r, fill, isZeroW) {
    const stroke = isZeroW ? fill : 'var(--surface)';
    const strokeW = isZeroW ? 2 : 1.5;
    const dash = isZeroW ? 'stroke-dasharray="3 2"' : '';
    const fillOp = isZeroW ? '0.22' : '0.92';
    if (shape === 'square') {
      const s = r * 1.75;
      return `<rect x="${(cx - s / 2).toFixed(1)}" y="${(cy - s / 2).toFixed(1)}" width="${s.toFixed(1)}" height="${s.toFixed(1)}" rx="3" fill="${fill}" fill-opacity="${fillOp}" stroke="${stroke}" stroke-width="${strokeW}" ${dash} />`;
    }
    if (shape === 'diamond') {
      const d = r * 1.25;
      const pts = `${cx},${cy - d} ${cx + d},${cy} ${cx},${cy + d} ${cx - d},${cy}`;
      return `<polygon points="${pts}" fill="${fill}" fill-opacity="${fillOp}" stroke="${stroke}" stroke-width="${strokeW}" ${dash} />`;
    }
    if (shape === 'triangle') {
      const h = r * 1.25;
      const w = r * 1.2;
      const pts = `${cx},${cy - h} ${cx + w},${cy + h * 0.85} ${cx - w},${cy + h * 0.85}`;
      return `<polygon points="${pts}" fill="${fill}" fill-opacity="${fillOp}" stroke="${stroke}" stroke-width="${strokeW}" ${dash} />`;
    }
    return `<circle cx="${cx}" cy="${cy}" r="${r}" fill="${fill}" fill-opacity="${fillOp}" stroke="${stroke}" stroke-width="${strokeW}" ${dash} />`;
  }

  function renderCycleScatterAndSpotlight(rows) {
    const svg = $('cycle-scatter-svg');
    const scLabel = SCENARIO_LABELS[state.cycleScenario] || 'Cơ sở';
    const entryShort = state.cycleEntryBasis === 'blended' ? 'Gom 5 Đợt' : 'Spot';
    if ($('cycle-scatter-subtitle')) {
      $('cycle-scatter-subtitle').textContent = `Kịch bản ${scLabel} (${entryShort}) • Trục X: Rủi ro (1–10) • Trục Y: Bội số (x)`;
    }

    const plotted = rows.filter((r) => r.activeMult !== null && Number.isFinite(r.activeMult) && r.activeMult > 0);
    const missing = rows.filter((r) => r.activeMult === null || !Number.isFinite(r.activeMult) || r.activeMult <= 0);
    const missEl = $('cycle-scatter-missing');
    if (missEl) {
      if (missing.length) {
        missEl.hidden = false;
        missEl.textContent = `Thiếu dữ liệu giá hợp lệ (ẩn khỏi tọa độ): ${missing.map((m) => m.asset.symbol).join(', ')}.`;
      } else {
        missEl.hidden = true;
      }
    }

    if (svg) {
      const padL = 62, padR = 34, padT = 30, padB = 56;
      const plotW = 640 - padL - padR;
      const plotH = 380 - padT - padB;
      const maxM = plotted.reduce((mx, r) => Math.max(mx, r.activeMult), 6);
      const yMax = Math.max(8, Math.ceil(maxM * 1.15));
      const yMidVal = yMax >= 12 ? Math.round(yMax / 2) : 5;

      const xScale = (risk) => padL + ((Math.max(1, Math.min(10, risk)) - 1) / 9) * plotW;
      const yScale = (mult) => padT + plotH - (Math.max(0, Math.min(yMax, mult)) / yMax) * plotH;

      const xMid = xScale(5.5);
      const yMid = yScale(yMidVal);

      // Compute points + deterministic collision-avoiding label positions
      const pts = plotted.map((r) => {
        const risk = Number(r.coin.riskScore) || 5;
        const px = xScale(risk);
        const py = yScale(r.activeMult);
        const radius = r.weight > 0 ? Math.max(8, Math.min(16, 7 + Math.sqrt(r.weight) * 1.4)) : 7;
        const off = r.coin.labelOffset || { dx: 10, dy: -10 };
        let lx = px + (off.dx || 10);
        let ly = py + (off.dy || -10);
        lx = Math.max(padL + 16, Math.min(padL + plotW - 22, lx));
        ly = Math.max(padT + 14, Math.min(padT + plotH - 8, ly));
        return { r, px, py, radius, lx, ly };
      });

      // Deterministic collision-avoidance pass
      pts.sort((a, b) => a.py - b.py || a.px - b.px);
      for (let iter = 0; iter < 4; iter += 1) {
        for (let i = 0; i < pts.length; i += 1) {
          for (let j = i + 1; j < pts.length; j += 1) {
            const dx = Math.abs(pts[i].lx - pts[j].lx);
            const dy = Math.abs(pts[i].ly - pts[j].ly);
            if (dx < 42 && dy < 15) {
              pts[i].ly = Math.max(padT + 14, pts[i].ly - 8);
              pts[j].ly = Math.min(padT + plotH - 8, pts[j].ly + 8);
            }
          }
        }
      }

      const yTicks = [0, yMidVal, yMax];
      const xTicks = [2, 4, 6, 8, 10];
      const tierShapes = { core: 'circle', large: 'square', beta: 'diamond', watch: 'triangle' };

      svg.innerHTML = `
        <title>Bản đồ Rủi ro vs Tiềm năng bật tăng của 11 đồng coin (${escapeHtml(scLabel)} - ${escapeHtml(entryShort)})</title>
        <rect x="${padL}" y="${padT}" width="${xMid - padL}" height="${yMid - padT}" fill="var(--svg-quad-bg)" />
        <rect x="${padL}" y="${padT}" width="${plotW}" height="${plotH}" fill="none" stroke="var(--svg-grid)" stroke-width="1" />

        ${yTicks.map((v) => {
          const y = yScale(v);
          return `
            <line x1="${padL}" y1="${y}" x2="${padL + plotW}" y2="${y}" stroke="var(--svg-grid)" stroke-width="1" stroke-dasharray="${v === yMidVal ? '4 4' : '2 4'}" opacity="${v === yMidVal ? '0.85' : '0.45'}" />
            <text x="${padL - 8}" y="${y + 4}" text-anchor="end" fill="var(--muted)" font-size="11" font-family="ui-monospace, monospace">${v}x</text>`;
        }).join('')}

        ${xTicks.map((v) => {
          const x = xScale(v);
          return `
            <line x1="${x}" y1="${padT}" x2="${x}" y2="${padT + plotH}" stroke="var(--svg-grid)" stroke-width="1" stroke-dasharray="2 4" opacity="0.45" />
            <text x="${x}" y="${padT + plotH + 18}" text-anchor="middle" fill="var(--muted)" font-size="11" font-family="ui-monospace, monospace">${v}</text>`;
        }).join('')}

        <line x1="${xMid}" y1="${padT}" x2="${xMid}" y2="${padT + plotH}" stroke="var(--svg-grid)" stroke-width="1.2" stroke-dasharray="5 4" />

        <text x="${padL + 8}" y="${padT + 16}" fill="var(--muted)" font-size="10.5" font-weight="600">Bật tốt • Rủi ro thấp</text>
        <text x="${padL + plotW - 8}" y="${padT + 16}" text-anchor="end" fill="var(--muted)" font-size="10.5" font-weight="600">High-Beta • Bất đối xứng</text>
        <text x="${padL + 8}" y="${padT + plotH - 8}" fill="var(--muted)" font-size="10.5">Mỏ neo phòng thủ</text>
        <text x="${padL + plotW - 8}" y="${padT + plotH - 8}" text-anchor="end" fill="var(--muted)" font-size="10.5">Rủi ro cao / Cần chiết khấu</text>

        <text x="${padL + plotW / 2}" y="366" text-anchor="middle" fill="var(--muted)" font-size="11.5" font-weight="600">Điểm Rủi ro / Biến động (1 = Bền vững → 10 = Biến động cực cao)</text>
        <text x="16" y="${padT + plotH / 2}" text-anchor="middle" fill="var(--muted)" font-size="11.5" font-weight="600" transform="rotate(-90 16 ${padT + plotH / 2})">Bội số ${escapeHtml(scLabel)} (x)</text>

        ${pts.map(({ r, px, py, radius, lx, ly }) => {
          const sym = r.asset.symbol;
          const isSel = state.cycleSelectedCoin === sym;
          const isZeroW = r.weight === 0;
          const shape = tierShapes[r.tierId] || 'circle';
          const ariaTxt = `${sym}: Rủi ro ${r.coin.riskScore}/10, Kịch bản ${scLabel} ${fmtMult(r.activeMult)}, Tầng ${r.tierInfo.labelVi}${isZeroW ? ' (0% trong chế độ hiện tại — tham chiếu)' : `, Tỷ trọng ${r.weight}%`}`;
          return `
            <g class="scatter-node ${isSel ? 'is-selected' : ''}" data-scatter-coin="${sym}" role="button" tabindex="0" aria-pressed="${isSel}" aria-label="${escapeHtml(ariaTxt)}">
              <circle cx="${px.toFixed(1)}" cy="${py.toFixed(1)}" r="18" fill="transparent" />
              <circle class="scatter-focus-ring" cx="${px.toFixed(1)}" cy="${py.toFixed(1)}" r="${(radius + 6).toFixed(1)}" fill="none" stroke="transparent" stroke-width="2" opacity="0" />
              <circle class="scatter-halo" cx="${px.toFixed(1)}" cy="${py.toFixed(1)}" r="${(radius + 4).toFixed(1)}" fill="none" stroke="var(--text)" stroke-width="2" opacity="0" />
              ${renderTierShapeSvg(shape, Number(px.toFixed(1)), Number(py.toFixed(1)), radius, r.tierInfo.color, isZeroW)}
              <text x="${lx.toFixed(1)}" y="${ly.toFixed(1)}" text-anchor="middle" fill="var(--text)" font-size="11" font-weight="700" font-family="ui-monospace, monospace">${sym}</text>
            </g>`;
        }).join('')}
      `;

      svg.querySelectorAll('[data-scatter-coin]').forEach((node) => {
        const sym = node.getAttribute('data-scatter-coin');
        node.addEventListener('click', () => selectCycleCoin(sym, { openCard: true }));
        node.addEventListener('keydown', (e) => {
          if (e.key === 'Enter') {
            e.preventDefault();
            selectCycleCoin(sym, { openCard: true });
          } else if (e.key === ' ') {
            e.preventDefault();
          }
        });
        node.addEventListener('keyup', (e) => {
          if (e.key === ' ') {
            e.preventDefault();
            selectCycleCoin(sym, { openCard: true });
          }
        });
      });
    }

    renderCycleSpotlight(rows);
  }

  function renderCycleSpotlight(rows) {
    const box = $('cycle-coin-spotlight');
    if (!box) return;
    let r = rows.find((x) => x.asset.symbol === state.cycleSelectedCoin) || rows[0];
    if (!r) return;
    if (r.asset.symbol !== state.cycleSelectedCoin) state.cycleSelectedCoin = r.asset.symbol;

    const z = r.market.zoneEval;
    const scLabel = SCENARIO_LABELS[state.cycleScenario] || 'Cơ sở';
    const exName = baseConfig?.meta?.exchangeName || 'Binance';
    const budgetVnd = state.capitalVnd * (r.weight / 100);
    const personalHtml = r.holding.avgEntryUsd > 0 && r.activeTargetUsd
      ? `<div class="coin-card-personal">💼 <strong>Giá vốn TB của bạn:</strong> <span class="mono">${fmtUsd(r.holding.avgEntryUsd)}</span> → Kịch bản ${scLabel}: <strong class="mono">${fmtMult(calcMultiple(r.activeTargetUsd, r.holding.avgEntryUsd))}</strong></div>`
      : '';

    box.innerHTML = `
      <div style="display:flex;flex-direction:column;gap:10px;">
        <div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:flex-start;gap:8px;">
          <div>
            <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
              <span style="font-size:1.08rem;font-weight:700;">${r.asset.symbol} — ${escapeHtml(r.asset.name)}</span>
              <span class="tier-pill ${r.tierInfo.cls}"><span class="tier-glyph" aria-hidden="true">${r.tierInfo.glyph}</span> ${escapeHtml(r.tierInfo.labelVi)}</span>
            </div>
            <div class="muted" style="margin-top:2px;">${escapeHtml(r.coin.categoryVi || '')} • ${escapeHtml(r.coin.maturityVi || '')}</div>
          </div>
          <span class="signal-pill ${z.cls}">${z.badge}</span>
        </div>

        <div class="spotlight-metrics">
          <div class="spotlight-metric">
            <div class="muted">Giá hiện tại / Gom 5 Đợt</div>
            <div class="spotlight-metric-val mono">${fmtUsd(r.livePrice)} <span class="muted" style="font-weight:500;">/ ${fmtUsd(r.blendedPrice)}</span></div>
          </div>
          <div class="spotlight-metric">
            <div class="muted">Kịch bản ${scLabel} (${state.cycleEntryBasis === 'blended' ? '5 Đợt' : 'Spot'})</div>
            <div class="spotlight-metric-val mono text-success">${fmtMult(r.activeMult)} <span class="muted" style="font-weight:500;">(${fmtUsd(r.activeTargetUsd)})</span></div>
          </div>
          <div class="spotlight-metric">
            <div class="muted">Về Đỉnh cũ (${escapeHtml(r.coin.priorCyclePeakDate || '')})</div>
            <div class="spotlight-metric-val mono">${escapeHtml(r.recovery.label)}</div>
            <div class="muted" style="font-size:0.72rem;">${escapeHtml(r.recovery.subLabel)}</div>
          </div>
          <div class="spotlight-metric">
            <div class="muted">Mcap 28–29 &amp; Cung lưu hành</div>
            <div class="spotlight-metric-val mono">${fmtMcapB(r.activeMcapB)} <span class="muted" style="font-weight:500;">(${r.coin.circPctNow ?? '--'}%)</span></div>
            <div class="muted" style="font-size:0.72rem;">Tỷ trọng: ${r.weight}% (${fmtVndSmart(budgetVnd)})</div>
          </div>
        </div>

        ${personalHtml}
        ${r.coin.athNoteVi ? `<div class="muted" style="font-size:0.76rem;">ℹ️ ${escapeHtml(r.coin.athNoteVi)}</div>` : ''}

        <div>
          <div style="font-size:0.8rem;font-weight:700;">Vai trò &amp; Động lực chính:</div>
          <div class="muted" style="margin-top:2px;">${escapeHtml(r.coin.strategicRoleVi || '')}</div>
          <ul class="spotlight-list">
            ${(r.coin.catalystsVi || []).slice(0, 2).map((c) => `<li>${escapeHtml(c)}</li>`).join('')}
          </ul>
        </div>
        <div>
          <div style="font-size:0.8rem;font-weight:700;color:var(--danger);">Rủi ro cần kiểm soát (${r.coin.riskScore ?? '--'}/10):</div>
          <ul class="spotlight-list">
            ${(r.coin.risksVi || []).slice(0, 2).map((rk) => `<li>${escapeHtml(rk)}</li>`).join('')}
          </ul>
        </div>
      </div>

      <div class="btn-row" style="padding-top:8px;border-top:1px solid var(--border);">
        <button type="button" class="primary" data-qb-open="${r.asset.symbol}">🛒 Ghi lệnh</button>
        <a class="btn-link binance-btn ${z.cls}" href="${getExchangeUrl(r.asset.symbol)}" target="_blank" rel="noopener noreferrer" title="Mở ${r.asset.symbol}/USDT trên ${exName}">${z.light === 'green' ? '🟢' : (z.light === 'red' ? '🔴' : '🟡')} ${exName}</a>
        <button type="button" data-jump-tech="${r.asset.symbol}">📊 Kỹ thuật</button>
        <button type="button" data-jump-tp="${r.asset.symbol}">🎯 Chốt lời</button>
      </div>
    `;

    box.querySelector('[data-qb-open]')?.addEventListener('click', () => openQuickBuy(r.asset.symbol));
    box.querySelector('[data-jump-tech]')?.addEventListener('click', () => jumpToTechCoin(r.asset.symbol));
    box.querySelector('[data-jump-tp]')?.addEventListener('click', () => jumpToTpCoin(r.asset.symbol));
  }

  function renderRangeBarSvg(r, globalMax) {
    if (r.consMult === null || r.baseMult === null || r.bullMult === null) {
      return '<span class="muted">Thiếu giá</span>';
    }
    const maxScale = Math.max(8, globalMax * 1.08);
    const W = 216, padX = 10, usable = W - padX * 2;
    const xOf = (v) => padX + (Math.max(0, Math.min(maxScale, v)) / maxScale) * usable;
    const xC = xOf(r.consMult);
    const xB = xOf(r.baseMult);
    const xU = xOf(r.bullMult);
    const xAct = state.cycleScenario === 'conservative' ? xC : (state.cycleScenario === 'bull' ? xU : xB);
    const athTick = r.recovery.valid && !r.recovery.abovePeak && r.recovery.mult <= maxScale
      ? `<line x1="${xOf(r.recovery.mult).toFixed(1)}" y1="4" x2="${xOf(r.recovery.mult).toFixed(1)}" y2="22" stroke="var(--text)" stroke-width="1.5" stroke-dasharray="2 2" opacity="0.7" />`
      : '';
    return `
      <svg class="range-bar-svg" viewBox="0 0 ${W} 26" aria-hidden="true">
        <line x1="${padX}" y1="13" x2="${W - padX}" y2="13" stroke="var(--svg-grid)" stroke-width="3" stroke-linecap="round" opacity="0.45" />
        <line x1="${xC.toFixed(1)}" y1="13" x2="${xU.toFixed(1)}" y2="13" stroke="${r.tierInfo.color}" stroke-width="6" stroke-linecap="round" opacity="0.35" />
        <line x1="${xC.toFixed(1)}" y1="13" x2="${xU.toFixed(1)}" y2="13" stroke="${r.tierInfo.color}" stroke-width="2" />
        ${athTick}
        <circle cx="${xC.toFixed(1)}" cy="13" r="3.5" fill="${r.tierInfo.color}" />
        <circle cx="${xU.toFixed(1)}" cy="13" r="3.5" fill="${r.tierInfo.color}" />
        <polygon points="${xAct.toFixed(1)},6 ${(xAct + 6).toFixed(1)},13 ${xAct.toFixed(1)},20 ${(xAct - 6).toFixed(1)},13" fill="${r.tierInfo.color}" stroke="var(--surface)" stroke-width="1.4" />
      </svg>`;
  }

  function renderRiskMeter(riskScore) {
    const score = Number(riskScore) || 0;
    const filled = Math.max(1, Math.min(5, Math.round(score / 2)));
    const cls = score <= 4 ? 'filled-low' : (score <= 7 ? 'filled-mid' : 'filled-high');
    const pips = Array.from({ length: 5 }, (_, i) => `<span class="risk-pip ${i < filled ? cls : ''}"></span>`).join('');
    return `<span class="mono">${score.toFixed(1)}/10</span><span class="risk-meter" aria-hidden="true">${pips}</span>`;
  }

  function compareCycleSortValues(aVal, bVal, type, dir) {
    const factor = dir === 'asc' ? 1 : -1;
    if (type === 'number') {
      const na = Number(aVal);
      const nb = Number(bVal);
      return factor * ((Number.isFinite(na) ? na : -1) - (Number.isFinite(nb) ? nb : -1));
    }
    return factor * CYCLE_COLLATOR.compare(String(aVal ?? ''), String(bVal ?? ''));
  }

  function syncCycleTableSortHeaders() {
    const table = $('cycle-rebound-table');
    if (!table) return;
    table.querySelectorAll('thead th').forEach((th) => {
      const btn = th.querySelector('button[data-cycle-sort]');
      if (!btn) return;
      if (btn.getAttribute('data-cycle-sort') === state.cycleSortBy) {
        th.setAttribute('aria-sort', state.cycleSortDir === 'asc' ? 'ascending' : 'descending');
      } else {
        th.removeAttribute('aria-sort');
      }
    });
  }

  function sortCycleReboundTableInPlace(btn) {
    const table = $('cycle-rebound-table');
    const tbody = $('cycle-rebound-tbody');
    if (!table || !tbody || !btn) return;
    const th = btn.closest('th');
    const sortKey = btn.getAttribute('data-cycle-sort');
    if (!th || !sortKey) return;

    if (state.cycleSortBy === sortKey) {
      state.cycleSortDir = state.cycleSortDir === 'asc' ? 'desc' : 'asc';
    } else {
      state.cycleSortBy = sortKey;
      state.cycleSortDir = (sortKey === 'symbol' || sortKey === 'signal') ? 'asc' : 'desc';
    }
    saveState();
    syncCycleTableSortHeaders();

    const trs = Array.from(tbody.querySelectorAll('tr[data-coin-row]'));
    if (trs.length > 1) {
      const colIdx = th.cellIndex;
      const colType = th.dataset.type || 'string';
      trs.sort((rowA, rowB) => {
        const cellA = rowA.cells[colIdx];
        const cellB = rowB.cells[colIdx];
        const valA = cellA?.dataset.value ?? cellA?.textContent.trim() ?? '';
        const valB = cellB?.dataset.value ?? cellB?.textContent.trim() ?? '';
        return compareCycleSortValues(valA, valB, colType, state.cycleSortDir);
      });
      for (const tr of trs) {
        if (typeof tbody.moveBefore === 'function') tbody.moveBefore(tr, null);
        else tbody.appendChild(tr);
      }
    }

    const dirLabel = state.cycleSortDir === 'asc' ? 'tăng dần' : 'giảm dần';
    const colLabel = btn.textContent.replace(/[↕▲▼]/g, '').trim();
    announceCycleStatus(`Đã sắp xếp theo ${colLabel} ${dirLabel}, ${trs.length} mã.`);
  }

  function renderCycleReboundTable(rows) {
    const filter = state.cycleTierFilter || 'all';
    document.querySelectorAll('[data-cycle-tier-filter]').forEach((btn) => {
      btn.setAttribute('aria-pressed', String(btn.getAttribute('data-cycle-tier-filter') === filter));
    });
    syncCycleTableSortHeaders();

    const filtered = rows.filter((r) => {
      if (filter === 'core') return r.tierId === 'core';
      if (filter === 'large') return r.tierId === 'large';
      if (filter === 'beta') return r.tierId === 'beta';
      if (filter === 'watch') return r.tierId === 'watch';
      if (filter === 'alts') return r.asset.tier !== 'Core';
      if (filter === 'green') return r.market.zoneEval?.light === 'green';
      return true;
    });

    const tbody = $('cycle-rebound-tbody');
    if (!tbody) return;

    if (!filtered.length) {
      tbody.innerHTML = `
        <tr>
          <td colspan="8" class="center" style="padding:20px;">
            <div class="muted" style="margin-bottom:8px;">Không có đồng coin nào khớp bộ lọc hiện tại.</div>
            <button type="button" id="btn-cycle-reset-filter" class="primary">Xem tất cả 11 mã</button>
          </td>
        </tr>`;
      $('btn-cycle-reset-filter')?.addEventListener('click', () => {
        state.cycleTierFilter = 'all';
        saveState();
        renderCycleReboundTable(rows);
        announceCycleStatus('Đã đặt lại bộ lọc, hiển thị 11 mã.');
      });
      announceCycleStatus('0 mã khớp bộ lọc.');
      return;
    }

    const globalMaxBull = rows.reduce((mx, r) => Math.max(mx, r.bullMult || 0), 10);
    const sortKey = state.cycleSortBy;
    const sortDir = state.cycleSortDir;
    const sortType = sortKey === 'symbol' ? 'string' : 'number';
    const getSortRaw = (r) => {
      if (sortKey === 'symbol') return r.asset.symbol;
      if (sortKey === 'signal') return r.signalOrder;
      if (sortKey === 'athMult') return r.recovery.sortVal;
      if (sortKey === 'mcap') return r.activeMcapB ?? -1;
      if (sortKey === 'risk') return r.coin.riskScore ?? 0;
      if (sortKey === 'weight') return r.weight;
      return r.activeMult ?? -1;
    };
    const sorted = [...filtered].sort((a, b) => compareCycleSortValues(getSortRaw(a), getSortRaw(b), sortType, sortDir));
    const exName = baseConfig?.meta?.exchangeName || 'Binance';

    tbody.innerHTML = sorted.map((r) => {
      const z = r.market.zoneEval;
      const isSel = state.cycleSelectedCoin === r.asset.symbol;
      const rowCls = `${r.weight === 0 ? 'row-muted' : ''} ${isSel ? 'row-selected' : ''}`.trim();
      const budgetVnd = state.capitalVnd * (r.weight / 100);
      const cStr = state.cycleScenario === 'conservative' ? `<strong>TT ${fmtMult(r.consMult)}</strong>` : `TT ${fmtMult(r.consMult)}`;
      const bStr = state.cycleScenario === 'base' ? `<strong>CS ${fmtMult(r.baseMult)}</strong>` : `CS ${fmtMult(r.baseMult)}`;
      const uStr = state.cycleScenario === 'bull' ? `<strong>LQ ${fmtMult(r.bullMult)}</strong>` : `LQ ${fmtMult(r.bullMult)}`;

      return `
        <tr data-coin-row="${r.asset.symbol}" class="${rowCls}">
          <th scope="row" data-value="${r.asset.symbol}">
            <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
              <span>${r.asset.symbol}</span>
              <span class="tier-pill ${r.tierInfo.cls}"><span class="tier-glyph" aria-hidden="true">${r.tierInfo.glyph}</span> ${escapeHtml(r.tierInfo.labelVi)}</span>
            </div>
            <div class="muted" style="font-weight:400;font-size:0.74rem;margin-top:2px;">${escapeHtml(r.coin.maturityVi || '')}</div>
          </th>
          <td data-label="Giá & Đèn 1D" data-value="${r.signalOrder}">
            <div class="tech-stack">
              <div class="mono"><strong>${fmtUsd(r.livePrice)}</strong></div>
              <div><span class="signal-pill ${z.cls}">${z.badge}</span></div>
            </div>
          </td>
          <td data-label="Về Đỉnh cũ" data-value="${r.recovery.sortVal}" class="num">
            <div class="mono"><strong>${escapeHtml(r.recovery.label)}</strong></div>
            <div class="muted" style="font-size:0.72rem;">${escapeHtml(r.recovery.subLabel)}</div>
          </td>
          <td data-label="Dải bật tăng (x)" data-value="${r.activeMult ?? -1}" class="range-cell">
            ${renderRangeBarSvg(r, globalMaxBull)}
            <div class="mono" style="font-size:0.74rem;">${cStr} • ${bStr} • ${uStr}</div>
          </td>
          <td data-label="Mcap 28–29 & % Cung" data-value="${r.activeMcapB ?? -1}" class="num">
            <div class="mono"><strong>${fmtMcapB(r.activeMcapB)}</strong></div>
            <div class="muted mono" style="font-size:0.72rem;">${r.coin.circPctNow ?? '--'}% lưu hành</div>
          </td>
          <td data-label="Rủi ro" data-value="${r.coin.riskScore ?? 0}" class="num">
            ${renderRiskMeter(r.coin.riskScore)}
          </td>
          <td data-label="% DM" data-value="${r.weight}" class="num mono">
            <div><strong>${r.weight}%</strong></div>
            <div class="muted" style="font-size:0.72rem;">${fmtVndSmart(budgetVnd)}</div>
          </td>
          <td data-label="Hành động" class="center">
            <div class="btn-row" style="justify-content:center;gap:4px;">
              <button type="button" data-select-coin="${r.asset.symbol}" style="padding:4px 7px;">Chi tiết</button>
              <a class="btn-link binance-btn ${z.cls}" href="${getExchangeUrl(r.asset.symbol)}" target="_blank" rel="noopener noreferrer" style="padding:4px 7px;" title="Mở ${r.asset.symbol}/USDT trên ${exName}">${z.light === 'green' ? '🟢' : (z.light === 'red' ? '🔴' : '🟡')}</a>
              <button type="button" data-qb-open="${r.asset.symbol}" style="padding:4px 7px;">📝</button>
            </div>
          </td>
        </tr>`;
    }).join('');

    tbody.querySelectorAll('button[data-select-coin]').forEach((btn) => {
      btn.addEventListener('click', () => selectCycleCoin(btn.getAttribute('data-select-coin'), { openCard: true, scrollToCard: true }));
    });
    tbody.querySelectorAll('button[data-qb-open]').forEach((btn) => {
      btn.addEventListener('click', () => openQuickBuy(btn.getAttribute('data-qb-open')));
    });
  }

  function renderCycleRoadmap(rows) {
    const container = $('cycle-roadmap');
    if (!container) return;
    const phases = cycleResearch.rotationPhases || [];
    const btcRow = rows.find((r) => r.asset.symbol === 'BTC');
    const ath = baseConfig.meta.btcAthUsd || 126080;
    const liveDd = btcRow?.livePrice ? `${(((btcRow.livePrice - ath) / ath) * 100).toFixed(1)}%` : '--';

    container.innerHTML = phases.map((p) => {
      const isActive = p.status === 'active' || p.id === cycleResearch.meta?.currentPhaseId;
      const liveStrip = isActive
        ? `<div class="btn-row" style="gap:4px;margin-bottom:2px;"><span class="badge ok">★ ĐANG Ở PHA NÀY</span><span class="badge mono">BTC ${liveDd} • F&amp;G ${macro.fngValue ?? '--'} • BTC.D ${typeof macro.btcDominance === 'number' ? `${macro.btcDominance.toFixed(1)}%` : '--'}</span></div>`
        : `<div class="badge" style="margin-bottom:2px;">Sắp tới • ${escapeHtml(p.window)}</div>`;
      return `
        <article class="roadmap-card" data-roadmap-phase="${escapeHtml(p.id)}" ${isActive ? 'data-active="true"' : ''}>
          <div style="display:flex;flex-direction:column;gap:6px;">
            <div>${liveStrip}</div>
            <div style="font-weight:700;font-size:0.92rem;">${escapeHtml(p.titleVi)}</div>
            <div class="muted mono" style="font-size:0.75rem;">Khung thời gian: ${escapeHtml(p.window)}</div>
            <div class="muted" style="font-size:0.77rem;"><strong>Dấu hiệu:</strong> ${escapeHtml(p.indicatorsVi)}</div>
            <div class="muted" style="font-size:0.77rem;"><strong>Dòng tiền:</strong> ${escapeHtml(p.capitalFlowVi)}</div>
            <ul class="roadmap-rules">
              ${(p.rulesVi || []).map((rule) => `<li>${escapeHtml(rule)}</li>`).join('')}
            </ul>
            <div class="btn-row" style="gap:4px;">
              ${(p.focusSymbols || []).map((s) => `<span class="badge mono">${escapeHtml(s)}</span>`).join('')}
            </div>
          </div>
          <div style="padding-top:6px;">
            <button type="button" class="cycle-link-btn" data-roadmap-tab="${escapeHtml(p.actionTab)}" style="width:100%;justify-content:center;">${escapeHtml(p.actionLabelVi || 'Mở tab liên quan')} →</button>
          </div>
        </article>`;
    }).join('');

    container.querySelectorAll('button[data-roadmap-tab]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const tabId = btn.getAttribute('data-roadmap-tab');
        if (activateTabById && tabId) activateTabById(tabId);
      });
    });
  }

  function renderCycleCoinCards(rows) {
    const container = $('cycle-coin-cards');
    if (!container) return;

    const previouslyOpen = new Set(
      Array.from(container.querySelectorAll('details[data-cycle-coin-card][open]'))
        .map((d) => d.getAttribute('data-cycle-coin-card'))
    );
    const scLabel = SCENARIO_LABELS[state.cycleScenario] || 'Cơ sở';
    const exName = baseConfig?.meta?.exchangeName || 'Binance';

    container.innerHTML = rows.map((r) => {
      const sym = r.asset.symbol;
      const z = r.market.zoneEval;
      const isOpen = previouslyOpen.has(sym);
      const isSel = state.cycleSelectedCoin === sym;
      const sc = r.coin.scenarios || {};
      const personalBlock = r.holding.avgEntryUsd > 0 && r.activeTargetUsd
        ? `<div class="coin-card-personal">
             💼 <strong>Vị thế thực tế của bạn (localStorage):</strong> Giá vốn TB <strong class="mono">${fmtUsd(r.holding.avgEntryUsd)}</strong> (${r.holding.qty.toLocaleString('en-US', { maximumFractionDigits: 4 })} ${sym}) →
             Thận trọng <strong class="mono">${fmtMult(calcMultiple(sc.conservative?.targetUsd, r.holding.avgEntryUsd))}</strong> •
             Cơ sở <strong class="mono">${fmtMult(calcMultiple(sc.base?.targetUsd, r.holding.avgEntryUsd))}</strong> •
             Lạc quan <strong class="mono">${fmtMult(calcMultiple(sc.bull?.targetUsd, r.holding.avgEntryUsd))}</strong>
           </div>`
        : '';

      return `
        <details class="cycle-coin-card ${isSel ? 'is-selected' : ''} ${r.weight === 0 ? 'is-zero-weight' : ''}" data-cycle-coin-card="${sym}" ${isOpen ? 'open' : ''}>
          <summary>
            <span class="tier-glyph ${r.tierInfo.cls}" aria-hidden="true">${r.tierInfo.glyph}</span>
            <span><strong>${sym}</strong> — ${escapeHtml(r.asset.name)}</span>
            <span class="tier-pill ${r.tierInfo.cls}">${escapeHtml(r.tierInfo.labelVi)}</span>
            <span class="badge">${escapeHtml(r.coin.maturityVi || '')}</span>
            <span class="coin-summary-right">
              <span class="signal-pill ${z.cls}">${z.badge}</span>
              <span class="badge mono">${scLabel}: <strong>${fmtMult(r.activeMult)}</strong></span>
              <span class="badge mono">${r.weight}% DM</span>
            </span>
          </summary>
          <div class="coin-card-body">
            ${personalBlock}

            <div class="coin-card-metrics">
              <div class="spotlight-metric">
                <div class="muted">Giá hiện tại / Gom 5 Đợt</div>
                <div class="spotlight-metric-val mono">${fmtUsd(r.livePrice)} / ${fmtUsd(r.blendedPrice)}</div>
                <div class="muted" style="font-size:0.72rem;">Về Đỉnh cũ: ${escapeHtml(r.recovery.label)}</div>
              </div>
              <div class="spotlight-metric">
                <div class="muted">Thận trọng / Cơ sở / Lạc quan (USD)</div>
                <div class="spotlight-metric-val mono" style="font-size:0.86rem;">${fmtUsd(sc.conservative?.targetUsd)} • ${fmtUsd(sc.base?.targetUsd)} • ${fmtUsd(sc.bull?.targetUsd)}</div>
                <div class="muted mono" style="font-size:0.72rem;">Spot: ${fmtMult(calcMultiple(sc.conservative?.targetUsd, r.livePrice))} / ${fmtMult(calcMultiple(sc.base?.targetUsd, r.livePrice))} / ${fmtMult(calcMultiple(sc.bull?.targetUsd, r.livePrice))}</div>
              </div>
              <div class="spotlight-metric">
                <div class="muted">Nếu gom chuẩn 5 Đợt (Blended)</div>
                <div class="spotlight-metric-val mono text-success" style="font-size:0.88rem;">${fmtMult(calcMultiple(sc.conservative?.targetUsd, r.blendedPrice))} • ${fmtMult(calcMultiple(sc.base?.targetUsd, r.blendedPrice))} • ${fmtMult(calcMultiple(sc.bull?.targetUsd, r.blendedPrice))}</div>
                <div class="muted mono" style="font-size:0.72rem;">Điểm bật tăng: ${r.coin.reboundScore ?? '--'}/10 • Rủi ro: ${r.coin.riskScore ?? '--'}/10</div>
              </div>
              <div class="spotlight-metric">
                <div class="muted">Kiểm chứng Vốn hóa 28–29 &amp; Cung</div>
                <div class="spotlight-metric-val mono" style="font-size:0.86rem;">${fmtMcapB(sc.conservative?.estMcapB)} • ${fmtMcapB(sc.base?.estMcapB)} • ${fmtMcapB(sc.bull?.estMcapB)}</div>
                <div class="muted" style="font-size:0.72rem;">Lưu hành: ${r.coin.circPctNow ?? '--'}% • ${escapeHtml(r.coin.unlockRiskVi || '')}</div>
              </div>
            </div>

            <div class="muted" style="font-size:0.8rem;">
              <strong>Lịch sử chu kỳ trước:</strong> ${escapeHtml(r.coin.priorCycleHistoryVi || 'Đang cập nhật')}
              ${r.coin.athNoteVi ? `<br/><span>ℹ️ ${escapeHtml(r.coin.athNoteVi)}</span>` : ''}
            </div>

            <div class="coin-card-grid">
              <div>
                <div style="font-size:0.82rem;font-weight:700;">Động lực tăng trưởng (Catalysts)</div>
                <ul class="spotlight-list">
                  ${(r.coin.catalystsVi || []).map((c) => `<li>${escapeHtml(c)}</li>`).join('')}
                </ul>
              </div>
              <div>
                <div style="font-size:0.82rem;font-weight:700;color:var(--danger);">Rủi ro trọng yếu (Key Risks)</div>
                <ul class="spotlight-list">
                  ${(r.coin.risksVi || []).map((rk) => `<li>${escapeHtml(rk)}</li>`).join('')}
                </ul>
              </div>
            </div>

            <div class="alert-box" style="background:var(--surface-alt);">
              <div><strong>Vai trò chiến lược:</strong> ${escapeHtml(r.coin.strategicRoleVi || '')}</div>
              <div style="margin-top:4px;"><strong>Kỷ luật Vào / Ra:</strong> ${escapeHtml(r.coin.entryDisciplineVi || r.asset.watchNote || '')}</div>
              <div class="muted mono" style="margin-top:4px;">
                Vùng mua: Thăm dò <= ${fmtUsd(r.asset.buyZones?.probe)} • Chính <= ${fmtUsd(r.asset.buyZones?.main)} • Sâu <= ${fmtUsd(r.asset.buyZones?.deep)} |
                Thang chốt lời: ${(r.asset.tpMultiples || []).map((m) => `x${m}`).join(' → ')}
              </div>
            </div>

            <div class="btn-row">
              <button type="button" class="primary" data-qb-open="${sym}">🛒 Ghi lệnh mua ${sym}</button>
              <a class="btn-link binance-btn ${z.cls}" href="${getExchangeUrl(sym)}" target="_blank" rel="noopener noreferrer">${z.light === 'green' ? '🟢' : (z.light === 'red' ? '🔴' : '🟡')} ${exName} ${sym}/USDT</a>
              <button type="button" data-jump-tech="${sym}">📊 Xem Kỹ thuật</button>
              <button type="button" data-jump-tp="${sym}">🎯 Bậc chốt lời ${sym}</button>
            </div>
          </div>
        </details>`;
    }).join('');

    container.querySelectorAll('button[data-qb-open]').forEach((btn) => {
      btn.addEventListener('click', () => openQuickBuy(btn.getAttribute('data-qb-open')));
    });
    container.querySelectorAll('button[data-jump-tech]').forEach((btn) => {
      btn.addEventListener('click', () => jumpToTechCoin(btn.getAttribute('data-jump-tech')));
    });
    container.querySelectorAll('button[data-jump-tp]').forEach((btn) => {
      btn.addEventListener('click', () => jumpToTpCoin(btn.getAttribute('data-jump-tp')));
    });

    syncToggleAllButton();
  }

  function renderCycleHub(holdings) {
    const errBox = $('cycle-load-error');
    const contentBox = $('cycle-content');
    if (!cycleResearch || !cycleResearch.coins) {
      if (errBox) errBox.hidden = false;
      if (contentBox) contentBox.hidden = true;
      return;
    }
    if (errBox) errBox.hidden = true;
    if (contentBox) contentBox.hidden = false;

    const rows = buildCycleRows(holdings);
    renderCycleDisclaimer(rows);
    renderCycleSimulator(rows);
    renderCycleTimeline(rows);
    renderCycleScatterAndSpotlight(rows);
    renderCycleReboundTable(rows);
    renderCycleRoadmap(rows);
    renderCycleCoinCards(rows);
  }

  function renderAll() {
    if (!baseConfig) return;
    const holdings = computeHoldingsMap();
    renderHeader(holdings);
    renderTechTable();
    renderCycleHub(holdings);
    renderPortfolio(holdings);
    renderVA();
    renderLedger();
    renderSimAndTP(holdings);
    renderTelegramPreview(holdings);
  }

  function setupTabs() {
    const tabs = Array.from(document.querySelectorAll('[role="tab"]'));
    const panels = Array.from(document.querySelectorAll('[role="tabpanel"]'));
    function activate(tab, { fromUser = false } = {}) {
      if (!tab) return;
      const alreadyActive = tab.getAttribute('aria-selected') === 'true';
      tabs.forEach((t) => t.setAttribute('aria-selected', String(t === tab)));
      panels.forEach((p) => {
        const active = p.getAttribute('aria-labelledby') === tab.id;
        p.hidden = !active;
        if (active) p.setAttribute('tabindex', '0');
        else p.removeAttribute('tabindex');
      });
      if (fromUser && !alreadyActive) tgHapticImpact('light');
      try {
        tab.scrollIntoView({ block: 'nearest', inline: 'nearest', container: 'nearest' });
      } catch (_) {
        tab.scrollIntoView({ block: 'nearest', inline: 'nearest' });
      }
    }
    activateTabById = (tabId) => {
      const target = tabs.find((t) => t.id === tabId);
      if (target) activate(target);
    };
    tabs.forEach((tab, idx) => {
      tab.addEventListener('click', () => activate(tab, { fromUser: true }));
      tab.addEventListener('keydown', (e) => {
        let next = null;
        if (e.key === 'ArrowRight') next = tabs[(idx + 1) % tabs.length];
        else if (e.key === 'ArrowLeft') next = tabs[(idx - 1 + tabs.length) % tabs.length];
        else if (e.key === 'Home') next = tabs[0];
        else if (e.key === 'End') next = tabs[tabs.length - 1];
        if (next) { e.preventDefault(); next.focus(); activate(next, { fromUser: true }); }
      });
    });
  }

  function setupDialogFallback() {
    const dlg = $('quick-buy-dialog');
    dlg.addEventListener('close', () => {
      dlg.returnValue = '';
      clearQbCopyFeedback();
      syncTelegramBackButton(false);
    });
    if (!('closedBy' in HTMLDialogElement.prototype)) {
      const outside = (e) => {
        const r = dlg.getBoundingClientRect();
        return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
      };
      let downOut = false;
      dlg.addEventListener('pointerdown', (e) => { downOut = outside(e); });
      dlg.addEventListener('pointerup', (e) => { if (downOut && outside(e)) dlg.close(); });
    }
  }

  function updateLedgerFormPreview() {
    const sym = $('t-symbol').value;
    const cur = $('t-currency').value;
    const amt = Number($('t-amount').value) || 0;
    const px = Number($('t-price').value) || 0;
    if (amt > 0 && px > 0) {
      const usd = cur === 'VND' ? amt / state.fx : amt;
      const qty = usd / px;
      $('ledger-form-preview').textContent = `→ Quy đổi: ${qty.toLocaleString('en-US', { maximumFractionDigits: 6 })} ${sym} (${fmtUsd(usd)} ≈ ${fmtTrieu(usd * state.fx)} VND)`;
    } else {
      $('ledger-form-preview').textContent = '';
    }
  }

  async function init() {
    loadSavedState();
    applyTheme();
    initTelegramMiniApp();
    setupTabs();
    setupDialogFallback();

    const resp = await fetch('./config/portfolio.json');
    baseConfig = await resp.json();

    try {
      const crResp = await fetch('./config/cycle_research.json');
      if (crResp.ok) cycleResearch = await crResp.json();
    } catch (_) {
      cycleResearch = null;
    }

    if (!baseConfig.assets.some((a) => a.symbol === state.cycleSelectedCoin)) {
      state.cycleSelectedCoin = baseConfig.assets.some((a) => a.symbol === 'SOL') ? 'SOL' : (baseConfig.assets[0]?.symbol || 'BTC');
    }

    const symSel = $('t-symbol');
    const qbSel = $('qb-symbol');
    const tpSel = $('tp-target');
    for (const a of baseConfig.assets) {
      symSel.add(new Option(`${a.symbol} — ${a.name}`, a.symbol));
      qbSel.add(new Option(`${a.symbol} — ${a.name}`, a.symbol));
      tpSel.add(new Option(`Riêng ${a.symbol}`, a.symbol));
    }
    $('t-date').value = new Date().toISOString().slice(0, 10);
    if (baseConfig.meta.googleSheetsUrl) $('sheets-link').href = baseConfig.meta.googleSheetsUrl;

    // Top controls
    $('capital-input').addEventListener('input', (e) => { state.capitalVnd = Math.max(0, Number(e.target.value) || 0); saveState(); renderAll(); });
    $('fx-input').addEventListener('input', (e) => { state.fx = Math.max(1000, Number(e.target.value) || 25500); saveState(); renderAll(); });
    document.querySelectorAll('button[data-cap]').forEach((b) => b.addEventListener('click', () => { tgHapticImpact('light'); state.capitalVnd = Number(b.getAttribute('data-cap')); saveState(); renderAll(); }));
    $('btn-mode-4060').addEventListener('click', () => { tgHapticImpact('light'); state.mode = '4060'; state.weights = {}; saveState(); renderAll(); });
    $('btn-mode-9alt').addEventListener('click', () => { tgHapticImpact('light'); state.mode = '9alt'; state.weights = {}; saveState(); renderAll(); });
    $('btn-reset-weights').addEventListener('click', () => { tgHapticImpact('light'); state.weights = {}; saveState(); renderAll(); });
    $('btn-refresh-prices').addEventListener('click', async () => {
      tgHapticImpact('light');
      if (!cycleResearch) {
        try {
          const crResp = await fetch(`./config/cycle_research.json?t=${Date.now()}`);
          if (crResp.ok) cycleResearch = await crResp.json();
        } catch (_) {}
      }
      await loadSnapshotAndLive();
    });
    $('btn-theme-toggle').addEventListener('click', () => {
      tgHapticImpact('light');
      state.theme = getResolvedTheme() === 'dark' ? 'light' : 'dark';
      applyTheme();
      saveState();
    });
    $('btn-open-quickbuy').addEventListener('click', () => { tgHapticImpact('light'); openQuickBuy('SOL'); });

    if (!['all', 'green', 'yellow', 'red', 'alts'].includes(state.techFilter)) state.techFilter = 'all';
    document.querySelectorAll('button[data-tfilter]').forEach((btn) => {
      btn.addEventListener('click', () => {
        tgHapticImpact('light');
        state.techFilter = btn.getAttribute('data-tfilter');
        saveState();
        renderTechTable();
      });
    });

    // Cycle Hub controls
    document.querySelectorAll('button[data-cycle-scenario]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const sc = btn.getAttribute('data-cycle-scenario');
        if (!['conservative', 'base', 'bull'].includes(sc)) return;
        tgHapticImpact('light');
        state.cycleScenario = sc;
        saveState();
        renderCycleHub(computeHoldingsMap());
        announceCycleStatus(`Đã chuyển kịch bản chu kỳ sang ${SCENARIO_LABELS[sc]}.`);
      });
    });
    document.querySelectorAll('button[data-cycle-entry]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const basis = btn.getAttribute('data-cycle-entry');
        if (!['spot', 'blended'].includes(basis)) return;
        tgHapticImpact('light');
        state.cycleEntryBasis = basis;
        saveState();
        renderCycleHub(computeHoldingsMap());
        announceCycleStatus(basis === 'blended' ? 'Đã chuyển sang giá vốn gom kỷ luật 5 Đợt.' : 'Đã chuyển sang giá thị trường hiện tại (Spot).');
      });
    });
    $('btn-cycle-open-sim')?.addEventListener('click', () => {
      tgHapticImpact('light');
      if (activateTabById) activateTabById('tab-sim');
    });
    document.querySelectorAll('button[data-cycle-tier-filter]').forEach((btn) => {
      btn.addEventListener('click', () => {
        tgHapticImpact('light');
        const f = btn.getAttribute('data-cycle-tier-filter');
        state.cycleTierFilter = f;
        saveState();
        const rows = buildCycleRows(computeHoldingsMap());
        renderCycleReboundTable(rows);
        const visibleCnt = document.querySelectorAll('#cycle-rebound-tbody tr[data-coin-row]').length;
        if (visibleCnt > 0) announceCycleStatus(`Hiển thị ${visibleCnt} mã theo bộ lọc ${btn.textContent.trim()}.`);
      });
    });
    document.querySelectorAll('#cycle-rebound-table thead button[data-cycle-sort]').forEach((btn) => {
      btn.addEventListener('click', () => sortCycleReboundTableInPlace(btn));
    });
    $('btn-cycle-toggle-all')?.addEventListener('click', () => {
      const cards = Array.from(document.querySelectorAll('#cycle-coin-cards > details[data-cycle-coin-card]'));
      if (!cards.length) return;
      const shouldOpen = $('btn-cycle-toggle-all').getAttribute('aria-expanded') !== 'true';
      cards.forEach((d) => { d.open = shouldOpen; });
      syncToggleAllButton();
    });
    $('cycle-coin-cards')?.addEventListener('toggle', (e) => {
      if (e.target instanceof HTMLDetailsElement && e.target.hasAttribute('data-cycle-coin-card')) {
        syncToggleAllButton();
      }
    }, { capture: true });

    // Quick-buy dialog listeners
    $('fab-quickbuy')?.addEventListener('click', () => {
      tgHapticImpact('light');
      openQuickBuy(state.cycleSelectedCoin || 'SOL', undefined, { currency: 'USD' });
    });
    $('qb-close-btn').addEventListener('click', () => $('quick-buy-dialog').close());
    $('qb-cancel-btn').addEventListener('click', () => $('quick-buy-dialog').close());
    $('qb-symbol').addEventListener('change', () => {
      const a = baseConfig.assets.find((x) => x.symbol === $('qb-symbol').value);
      if (a) $('qb-price').value = Number(getAssetMarket(a).price.toPrecision(6));
      syncQbCurrencyUI();
      updateQuickBuyCalc();
      flashQbEntryBox();
      try { $('qb-amount').focus(); } catch (_) {}
    });
    document.querySelectorAll('button[data-qb-cur]').forEach((btn) => {
      btn.addEventListener('click', () => {
        tgHapticImpact('light');
        $('qb-currency').value = btn.getAttribute('data-qb-cur');
        syncQbCurrencyUI();
        updateQuickBuyCalc();
      });
    });
    $('qb-currency').addEventListener('input', () => { syncQbCurrencyUI(); updateQuickBuyCalc(); });
    ['qb-amount', 'qb-price'].forEach((id) => $(id).addEventListener('input', updateQuickBuyCalc));
    const fallbackTranchePcts = [15, 20, 25, 25, 15];
    document.querySelectorAll('button[data-qb-preset]').forEach((btn) => {
      btn.addEventListener('click', () => {
        tgHapticImpact('light');
        const p = btn.getAttribute('data-qb-preset');
        const cur = $('qb-currency').value;
        const asset = baseConfig.assets.find((x) => x.symbol === $('qb-symbol').value);
        const budgetVnd = asset ? state.capitalVnd * (getWeight(asset) / 100) : 0;
        const trancheMatch = /^tranche([1-5])$/.exec(p || '');
        if (trancheMatch) {
          const idx = Number(trancheMatch[1]) - 1;
          const pct = Number(baseConfig?.tranches?.[idx]?.pct) || fallbackTranchePcts[idx];
          const valVnd = budgetVnd * (pct / 100);
          $('qb-amount').value = cur === 'USD' ? (valVnd / state.fx).toFixed(2) : Math.round(valVnd);
          const noteEl = $('qb-note');
          if (noteEl && (!noteEl.value.trim() || /^Đợt [1-5]/.test(noteEl.value.trim()))) {
            noteEl.value = `Đợt ${idx + 1} (${pct}%)`;
          }
        } else if (p === '5m') $('qb-amount').value = cur === 'USD' ? 50 : 5000000;
        else if (p === '10m') $('qb-amount').value = cur === 'USD' ? 100 : 10000000;
        else if (p === '20m') $('qb-amount').value = cur === 'USD' ? 200 : 20000000;
        updateQuickBuyCalc();
      });
    });
    $('qb-copy-usdt')?.addEventListener('click', async (e) => {
      const btn = e.currentTarget;
      if (!(qbCalcState.usd > 0)) {
        reportQbCopy(btn, false, 'Nhập số tiền trước');
        return;
      }
      const val = qbCalcState.usd.toFixed(2);
      const ok = await copyTextWithFallback(val);
      reportQbCopy(btn, ok, ok ? `Đã copy! (${val} USDT)` : 'Copy thất bại');
    });
    $('qb-copy-qty')?.addEventListener('click', async (e) => {
      const btn = e.currentTarget;
      if (!(qbCalcState.qty > 0)) {
        reportQbCopy(btn, false, 'Nhập số tiền & giá trước');
        return;
      }
      const val = formatBinanceQty(qbCalcState.qty);
      const ok = await copyTextWithFallback(val);
      reportQbCopy(btn, ok, ok ? `Đã copy! (${val} ${qbCalcState.symbol})` : 'Copy thất bại');
    });

    $('qb-form').addEventListener('submit', (e) => {
      e.preventDefault();
      const sym = $('qb-symbol').value;
      const cur = $('qb-currency').value;
      const amt = Number($('qb-amount').value);
      const px = Number($('qb-price').value);
      if (!(amt > 0 && px > 0)) return;
      const usd = cur === 'VND' ? amt / state.fx : amt;
      const qty = usd / px;
      const trade = {
        date: $('qb-date').value,
        symbol: sym,
        side: 'BUY',
        price: px,
        qty,
        note: $('qb-note').value.trim() || 'Mua nhanh',
      };
      state.trades.unshift(trade);
      saveState();
      tgHapticNotify('success');
      $('quick-buy-dialog').close();
      renderAll();
      showBuyToast(trade);
    });

    // Toast actions
    $('btn-toast-close').addEventListener('click', () => { $('buy-toast').hidden = true; });
    $('btn-toast-copy-sheet').addEventListener('click', async () => {
      if (!lastSavedTrade) return;
      const asset = baseConfig.assets.find((a) => a.symbol === lastSavedTrade.symbol);
      const tsv = [
        lastSavedTrade.date,
        lastSavedTrade.symbol,
        asset?.tier || 'Mid-Cap',
        lastSavedTrade.side === 'BUY' ? 'MUA' : 'BÁN',
        lastSavedTrade.price,
        Number(lastSavedTrade.qty.toFixed(6)),
      ].join('\t');
      const ok = await copyTextWithFallback(tsv);
      if (ok) {
        tgHapticNotify('success');
        $('buy-toast-msg').textContent = '✅ Đã copy! Mở tab Nhat_Ky_Giao_Dich trên Google Sheets và bấm Ctrl+V vào ô cột A.';
      }
    });

    // Tab 4 ledger form (Amount + Price -> auto qty)
    $('t-symbol').addEventListener('change', () => {
      const a = baseConfig.assets.find((x) => x.symbol === $('t-symbol').value);
      if (a) $('t-price').value = Number(getAssetMarket(a).price.toPrecision(6));
      updateLedgerFormPreview();
    });
    ['t-currency', 't-amount', 't-price'].forEach((id) => $(id).addEventListener('input', updateLedgerFormPreview));
    $('trade-form').addEventListener('submit', (e) => {
      e.preventDefault();
      const cur = $('t-currency').value;
      const amt = Number($('t-amount').value);
      const px = Number($('t-price').value);
      if (!(amt > 0 && px > 0)) return;
      const usd = cur === 'VND' ? amt / state.fx : amt;
      const trade = {
        date: $('t-date').value,
        symbol: $('t-symbol').value,
        side: $('t-side').value,
        price: px,
        qty: usd / px,
        note: $('t-note').value.trim(),
      };
      state.trades.unshift(trade);
      $('t-amount').value = '';
      $('t-note').value = '';
      updateLedgerFormPreview();
      saveState();
      tgHapticNotify('success');
      renderAll();
      showBuyToast(trade);
    });

    $('btn-clear-trades').addEventListener('click', () => {
      if (state.trades.length && confirm('Xóa toàn bộ nhật ký giao dịch lưu trên trình duyệt này?')) {
        state.trades = [];
        saveState();
        renderAll();
      }
    });

    $('btn-export-csv').addEventListener('click', () => {
      const header = 'Ngay GD,Ma Coin,Nhom,Loai lenh,Gia USD,So luong,Thanh tien USD,Thanh tien VND,Ghi chu\n';
      const body = state.trades.map((t) => {
        const a = baseConfig.assets.find((x) => x.symbol === t.symbol);
        const usd = t.price * t.qty;
        return `${t.date},${t.symbol},${a?.tier || ''},${t.side === 'BUY' ? 'MUA' : 'BÁN'},${t.price},${t.qty},${usd.toFixed(2)},${Math.round(usd * state.fx)},"${(t.note || '').replaceAll('"', '""')}"`;
      }).join('\n');
      const a = document.createElement('a');
      a.href = URL.createObjectURL(new Blob([header + body], { type: 'text/csv;charset=utf-8;' }));
      a.download = `nhat-ky-crypto-${new Date().toISOString().slice(0, 10)}.csv`;
      a.click();
    });

    // Sim & TP
    ['sim-core', 'sim-large', 'sim-mid', 'sim-fail'].forEach((id) => $(id).addEventListener('input', () => renderSimAndTP(computeHoldingsMap())));
    $('tp-target').addEventListener('change', () => renderSimAndTP(computeHoldingsMap()));
    const presets = { bear: [0.6, 0.3, 0.2, 30], conservative: [2.5, 4.0, 5.5, 20], base: [3.5, 6.5, 10.0, 15], super: [4.5, 10.5, 16.0, 10] };
    document.querySelectorAll('button[data-preset]').forEach((b) => b.addEventListener('click', () => {
      tgHapticImpact('light');
      const [c, l, m, f] = presets[b.getAttribute('data-preset')];
      $('sim-core').value = c; $('sim-large').value = l; $('sim-mid').value = m; $('sim-fail').value = f;
      renderSimAndTP(computeHoldingsMap());
    }));

    // Telegram preview & backup
    document.querySelectorAll('button[data-preview]').forEach((b) => b.addEventListener('click', () => {
      tgHapticImpact('light');
      state.previewType = b.getAttribute('data-preview');
      document.querySelectorAll('button[data-preview]').forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
      const fb = $('telegram-copy-feedback');
      if (fb) fb.textContent = '';
      renderTelegramPreview(computeHoldingsMap());
    }));
    const copyPreviewBtn = $('btn-copy-telegram-preview');
    if (copyPreviewBtn) {
      copyPreviewBtn.addEventListener('click', async () => {
        const fb = $('telegram-copy-feedback');
        const ok = await copyTextWithFallback(lastTelegramCopyText);
        if (ok) {
          tgHapticNotify('success');
          if (fb) fb.textContent = '✅ Đã sao chép báo cáo Telegram!';
        } else if (fb) {
          fb.textContent = '⚠️ Trình duyệt chặn clipboard — hãy bôi đen sao chép trực tiếp.';
        }
      });
    }
    const tgPreviewEl = $('telegram-preview');
    if (tgPreviewEl) {
      tgPreviewEl.addEventListener('click', (e) => {
        const qbBtn = e.target.closest('[data-tg-qb]');
        if (qbBtn) {
          tgHapticImpact('light');
          openQuickBuy(qbBtn.getAttribute('data-tg-qb'));
          return;
        }
        if (e.target.closest('[data-tg-qb-default]')) {
          tgHapticImpact('light');
          openQuickBuy('SOL');
          return;
        }
        if (e.target.closest('[data-tg-open-cycle]')) {
          tgHapticImpact('light');
          const cycleTab = $('tab-cycle');
          if (cycleTab) cycleTab.click();
          else if (activateTabById) activateTabById('tab-cycle');
        }
      });
    }
    $('btn-copy-secret').addEventListener('click', async () => {
      const payload = JSON.stringify(buildPrivateOverrideJson(computeHoldingsMap()));
      const ok = await copyTextWithFallback(payload);
      if (ok) {
        tgHapticNotify('success');
        $('copy-feedback').textContent = '✅ Đã sao chép! Dán vào GitHub Repo -> Settings -> Secrets -> Actions -> PORTFOLIO_OVERRIDE_JSON.';
      } else {
        $('copy-feedback').textContent = payload;
      }
    });
    $('btn-export-backup').addEventListener('click', () => {
      const a = document.createElement('a');
      a.href = URL.createObjectURL(new Blob([JSON.stringify(state, null, 2)], { type: 'application/json' }));
      a.download = `crypto-tracker-backup-${new Date().toISOString().slice(0, 10)}.json`;
      a.click();
    });
    $('file-import-backup').addEventListener('change', async (e) => {
      const file = e.target.files?.[0];
      if (!file) return;
      try {
        const clean = sanitizeBackupPayload(JSON.parse(await file.text()));
        if (!clean) throw new Error('invalid backup');
        state = { ...state, ...clean };
        saveState(); applyTheme(); renderAll();
        $('copy-feedback').textContent = '✅ Khôi phục dữ liệu sao lưu thành công!';
      } catch (_) { $('copy-feedback').textContent = '❌ File sao lưu không hợp lệ.'; }
    });

    await loadSnapshotAndLive();
    if (await loadFromTelegramCloud()) {
      applyTheme();
      renderAll();
    }

    // Handle deep links (?tab=cycle&coin=HYPE and Telegram ?buy=NEAR&price=2.24&amount=117&cur=USD or ?action=buy)
    const params = new URLSearchParams(window.location.search);
    const tabParam = (params.get('tab') || '').toLowerCase();
    const validTabs = {
      tech: 'tab-tech',
      cycle: 'tab-cycle',
      portfolio: 'tab-portfolio',
      va: 'tab-va',
      tranches: 'tab-va',
      ledger: 'tab-ledger',
      sim: 'tab-sim',
      tp: 'tab-sim',
      telegram: 'tab-telegram',
    };
    if (tabParam && validTabs[tabParam] && activateTabById) {
      activateTabById(validTabs[tabParam]);
    }
    const coinParam = (params.get('coin') || '').toUpperCase();
    if (coinParam && baseConfig.assets.some((a) => a.symbol === coinParam)) {
      selectCycleCoin(coinParam, { openCard: true, scrollToCard: tabParam === 'cycle' });
    }

    const buySym = params.get('buy');
    const buyPrice = params.get('price');
    const usdParam = params.get('usd');
    const amtParam = params.get('amount') || usdParam;
    const curParam = (params.get('cur') || params.get('currency') || (usdParam ? 'USD' : '')).toUpperCase();
    const prefillOpts = {
      amount: amtParam ? Number(amtParam) : undefined,
      currency: curParam === 'USD' || curParam === 'VND' ? curParam : undefined,
      note: params.get('note') || undefined,
      date: params.get('date') || undefined,
    };
    if (buySym) {
      const parsedPx = buyPrice ? Number(buyPrice) : NaN;
      openQuickBuy(buySym.toUpperCase(), Number.isFinite(parsedPx) && parsedPx > 0 ? parsedPx : undefined, prefillOpts);
    } else if (params.get('action') === 'buy') {
      openQuickBuy('SOL', undefined, prefillOpts);
    }
  }

  init();
})();
