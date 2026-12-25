(() => {
  const STORAGE_KEY = 'crypto_cycle_tracker_v2';
  const LEGACY_KEY = 'crypto_cycle_tracker_v1';

  let baseConfig = null;
  let marketSnapshot = null;
  let lastSavedTrade = null;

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
  };

  let liveData = {};
  let macro = { btcDominance: null, totalMcapUsd: null, fngValue: null, fngClass: null };

  const $ = (id) => document.getElementById(id);
  const fmtTrieu = (vnd) => `${(vnd / 1e6).toLocaleString('vi-VN', { maximumFractionDigits: 1 })} tr`;
  const fmtUsd = (p) => {
    if (p === null || p === undefined || !Number.isFinite(p)) return '--';
    if (p >= 1000) return `$${Math.round(p).toLocaleString('en-US')}`;
    if (p >= 10) return `$${p.toFixed(2)}`;
    if (p >= 0.5) return `$${p.toFixed(3)}`;
    return `$${p.toFixed(4)}`;
  };
  const fmtCompactUsd = (val) => {
    if (!val || val <= 0) return '--';
    if (val >= 1e9) return `$${(val / 1e9).toFixed(2)}B`;
    if (val >= 1e6) return `$${(val / 1e6).toFixed(1)}M`;
    return `$${(val / 1e3).toFixed(0)}K`;
  };
  const fmtPct = (v) => `${v >= 0 ? '+' : ''}${v.toFixed(1)}%`;

  function saveState() {
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify(state)); } catch (_) {}
  }

  function loadSavedState() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY) || localStorage.getItem(LEGACY_KEY);
      if (raw) state = { ...state, ...JSON.parse(raw) };
    } catch (_) {}
  }

  function applyTheme() {
    const root = document.documentElement;
    if (state.theme === 'light' || state.theme === 'dark') root.setAttribute('data-theme', state.theme);
    else root.removeAttribute('data-theme');
  }

  function getWeight(asset) {
    if (state.weights && typeof state.weights[asset.symbol] === 'number') return state.weights[asset.symbol];
    return state.mode === '4060' ? asset.weight4060 : asset.weight9Alt;
  }

  function evaluateZones(price, z, rsi14 = null) {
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
    const price = live.price || snap.price || asset.refPriceUsd;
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
    const ath = baseConfig.meta.btcAthUsd || 126080;
    const dd = (1 - btcM.price / ath) * 100;
    $('btc-cycle-banner').textContent = `BTC: ${fmtUsd(btcM.price)} • Cách ATH $126,080: -${dd.toFixed(1)}%`;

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

      return `
        <tr>
          <th>
            <div style="display:flex;align-items:center;gap:6px;">
              <span>${a.symbol}</span>
              <span class="badge">${a.tier}</span>
            </div>
            <div class="mono" style="margin-top:2px;">${fmtUsd(m.price)} <span class="${m.change24h >= 0 ? 'text-success' : 'text-danger'}">${m.change24h >= 0 ? '▲' : '▼'}${fmtPct(m.change24h)}</span></div>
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
              <button type="button" class="primary" data-qb-open="${a.symbol}" style="justify-content:center;padding:5px 8px;">📝 Ghi lệnh</button>
            </div>
          </td>
        </tr>`;
    }).join('');

    $('tech-tbody').querySelectorAll('button[data-qb-open]').forEach((btn) => {
      btn.addEventListener('click', () => openQuickBuy(btn.getAttribute('data-qb-open')));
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
          <th><div>${a.symbol}</div><div class="muted" style="font-weight:400;font-size:0.74rem;">${a.name}</div></th>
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
              <button type="button" data-qb-open="${a.symbol}" style="padding:4px 7px;">+ Ghi</button>
            </div>
          </td>
        </tr>`;
    }).join('');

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

  function renderTelegramPreview(holdings) {
    const type = state.previewType;
    const nowStr = new Date().toLocaleString('vi-VN', { timeZone: 'Asia/Ho_Chi_Minh' });
    const lines = [
      type === 'daily'
        ? '📊 BÁO CÁO KỸ THUẬT & DÒNG TIỀN CRYPTO HẰNG NGÀY'
        : type === 'weekly'
          ? '📈 BÁO CÁO PHÂN TÍCH CRYPTO TUẦN (EMA • VOL • OB • OI)'
          : '🗓️ BÁO CÁO CHU KỲ, KỸ THUẬT & PHÁP LÝ THÁNG',
      `🕒 ${nowStr} | Chế độ: ${state.mode === '4060' ? '40/60 Chuẩn' : '100% 9 Altcoin'}`,
      '',
    ];
    for (const a of baseConfig.assets) {
      const m = getAssetMarket(a);
      const obTxt = m.ob ? `OB Mua ${m.ob.bidPct.toFixed(0)}% / Bán ${m.ob.askPct.toFixed(0)}%` : 'OB --';
      const zIcon = m.zoneEval.light === 'green' ? '🟢' : (m.zoneEval.light === 'red' ? '🔴' : '🟡');
      lines.push(
        `${zIcon} ${a.symbol}: ${fmtUsd(m.price)} (${fmtPct(m.change24h)}) | 1D EMA20 ${fmtUsd(m.ema20)} / 50 ${fmtUsd(m.ema50)} / 200 ${fmtUsd(m.ema200)}`,
        `   • 4H EMA20 ${fmtUsd(m.ema20_4h)} / 50 ${fmtUsd(m.ema50_4h)} → ${m.trend4h?.label || '--'}`,
        `   • Vol: ${fmtCompactUsd(m.vol24hUsd)} | OI: ${fmtCompactUsd(m.oiUsd)} | ${obTxt}`,
        `   • ${m.trend?.label || '--'} | ${m.zoneEval.badge} → ${m.entryTrigger?.label || ''}`
      );
    }
    const held = baseConfig.assets.filter((a) => holdings[a.symbol].qty > 0);
    if (held.length) {
      let cost = 0, val = 0;
      held.forEach((a) => {
        cost += holdings[a.symbol].qty * holdings[a.symbol].avgEntryUsd * state.fx;
        val += holdings[a.symbol].qty * getAssetMarket(a).price * state.fx;
      });
      lines.push('', `💼 Danh mục thật: Vốn ${fmtTrieu(cost)} → Hiện tại ${fmtTrieu(val)} (${fmtPct(cost > 0 ? (val - cost) / cost * 100 : 0)})`);
    }
    $('telegram-preview').textContent = lines.join('\n');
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

  function openQuickBuy(symbol, overridePrice) {
    const dlg = $('quick-buy-dialog');
    const sym = symbol || 'SOL';
    const asset = baseConfig.assets.find((a) => a.symbol === sym) || baseConfig.assets[0];
    $('qb-symbol').value = asset.symbol;
    $('qb-date').value = new Date().toISOString().slice(0, 10);
    $('qb-price').value = overridePrice || Number(getAssetMarket(asset).price.toPrecision(6));
    $('qb-amount').value = '';
    $('qb-note').value = '';
    updateQuickBuyCalc();
    if (!dlg.open) dlg.showModal();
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

  function renderAll() {
    if (!baseConfig) return;
    const holdings = computeHoldingsMap();
    renderHeader(holdings);
    renderTechTable();
    renderPortfolio(holdings);
    renderVA();
    renderLedger();
    renderSimAndTP(holdings);
    renderTelegramPreview(holdings);
  }

  function setupTabs() {
    const tabs = Array.from(document.querySelectorAll('[role="tab"]'));
    const panels = Array.from(document.querySelectorAll('[role="tabpanel"]'));
    function activate(tab) {
      tabs.forEach((t) => t.setAttribute('aria-selected', String(t === tab)));
      panels.forEach((p) => {
        const active = p.getAttribute('aria-labelledby') === tab.id;
        p.hidden = !active;
        if (active) p.setAttribute('tabindex', '0');
        else p.removeAttribute('tabindex');
      });
      tab.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    }
    tabs.forEach((tab, idx) => {
      tab.addEventListener('click', () => activate(tab));
      tab.addEventListener('keydown', (e) => {
        let next = null;
        if (e.key === 'ArrowRight') next = tabs[(idx + 1) % tabs.length];
        else if (e.key === 'ArrowLeft') next = tabs[(idx - 1 + tabs.length) % tabs.length];
        else if (e.key === 'Home') next = tabs[0];
        else if (e.key === 'End') next = tabs[tabs.length - 1];
        if (next) { e.preventDefault(); next.focus(); activate(next); }
      });
    });
  }

  function setupDialogFallback() {
    const dlg = $('quick-buy-dialog');
    dlg.addEventListener('close', () => { dlg.returnValue = ''; });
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
    setupTabs();
    setupDialogFallback();

    const resp = await fetch('./config/portfolio.json');
    baseConfig = await resp.json();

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
    document.querySelectorAll('button[data-cap]').forEach((b) => b.addEventListener('click', () => { state.capitalVnd = Number(b.getAttribute('data-cap')); saveState(); renderAll(); }));
    $('btn-mode-4060').addEventListener('click', () => { state.mode = '4060'; state.weights = {}; saveState(); renderAll(); });
    $('btn-mode-9alt').addEventListener('click', () => { state.mode = '9alt'; state.weights = {}; saveState(); renderAll(); });
    $('btn-reset-weights').addEventListener('click', () => { state.weights = {}; saveState(); renderAll(); });
    $('btn-refresh-prices').addEventListener('click', loadSnapshotAndLive);
    $('btn-theme-toggle').addEventListener('click', () => { state.theme = state.theme === 'dark' ? 'light' : 'dark'; applyTheme(); saveState(); });
    $('btn-open-quickbuy').addEventListener('click', () => openQuickBuy('SOL'));

    if (!['all', 'green', 'yellow', 'red', 'alts'].includes(state.techFilter)) state.techFilter = 'all';
    document.querySelectorAll('button[data-tfilter]').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.techFilter = btn.getAttribute('data-tfilter');
        saveState();
        renderTechTable();
      });
    });

    // Quick-buy dialog listeners
    $('qb-close-btn').addEventListener('click', () => $('quick-buy-dialog').close());
    $('qb-cancel-btn').addEventListener('click', () => $('quick-buy-dialog').close());
    $('qb-symbol').addEventListener('change', () => {
      const a = baseConfig.assets.find((x) => x.symbol === $('qb-symbol').value);
      if (a) $('qb-price').value = Number(getAssetMarket(a).price.toPrecision(6));
      updateQuickBuyCalc();
    });
    ['qb-currency', 'qb-amount', 'qb-price'].forEach((id) => $(id).addEventListener('input', updateQuickBuyCalc));
    document.querySelectorAll('button[data-qb-preset]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const p = btn.getAttribute('data-qb-preset');
        const asset = baseConfig.assets.find((x) => x.symbol === $('qb-symbol').value);
        const budget = state.capitalVnd * (getWeight(asset) / 100);
        $('qb-currency').value = 'VND';
        if (p === 'tranche1') $('qb-amount').value = Math.round(budget * 0.15);
        else if (p === 'tranche2') $('qb-amount').value = Math.round(budget * 0.20);
        else if (p === '5m') $('qb-amount').value = 5000000;
        else if (p === '10m') $('qb-amount').value = 10000000;
        else if (p === '20m') $('qb-amount').value = 20000000;
        updateQuickBuyCalc();
      });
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
      try {
        await navigator.clipboard.writeText(tsv);
        $('buy-toast-msg').textContent = '✅ Đã copy! Mở tab Nhat_Ky_Giao_Dich trên Google Sheets và bấm Ctrl+V vào ô cột A.';
      } catch (_) {}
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
      const [c, l, m, f] = presets[b.getAttribute('data-preset')];
      $('sim-core').value = c; $('sim-large').value = l; $('sim-mid').value = m; $('sim-fail').value = f;
      renderSimAndTP(computeHoldingsMap());
    }));

    // Telegram preview & backup
    document.querySelectorAll('button[data-preview]').forEach((b) => b.addEventListener('click', () => {
      state.previewType = b.getAttribute('data-preview');
      document.querySelectorAll('button[data-preview]').forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
      renderTelegramPreview(computeHoldingsMap());
    }));
    $('btn-copy-secret').addEventListener('click', async () => {
      const payload = JSON.stringify(buildPrivateOverrideJson(computeHoldingsMap()));
      try {
        await navigator.clipboard.writeText(payload);
        $('copy-feedback').textContent = '✅ Đã sao chép! Dán vào GitHub Repo -> Settings -> Secrets -> Actions -> PORTFOLIO_OVERRIDE_JSON.';
      } catch (_) { $('copy-feedback').textContent = payload; }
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
        state = { ...state, ...JSON.parse(await file.text()) };
        saveState(); applyTheme(); renderAll();
        $('copy-feedback').textContent = '✅ Khôi phục dữ liệu sao lưu thành công!';
      } catch (_) { $('copy-feedback').textContent = '❌ File sao lưu không hợp lệ.'; }
    });

    await loadSnapshotAndLive();

    // Handle deep links from Telegram buttons (?buy=SOL&price=61.47 or ?action=buy)
    const params = new URLSearchParams(window.location.search);
    const buySym = params.get('buy');
    const buyPrice = params.get('price');
    if (buySym) {
      openQuickBuy(buySym.toUpperCase(), buyPrice ? Number(buyPrice) : undefined);
    } else if (params.get('action') === 'buy') {
      openQuickBuy('SOL');
    }
  }

  init();
})();
