(() => {
  const STORAGE_KEY = 'crypto_cycle_tracker_v1';
  let baseConfig = null;
  let state = {
    mode: '4060',
    capitalVnd: 500000000,
    fx: 25500,
    weights: {},
    trades: [],
    tranchesActive: [true, true, true, false, false],
    theme: 'auto',
    previewType: 'daily',
  };
  let livePrices = {};
  let macro = { btcDominance: null, totalMcapUsd: null, fngValue: null, fngClass: null };

  const $ = (id) => document.getElementById(id);
  const fmtTrieu = (vnd) => `${(vnd / 1e6).toLocaleString('vi-VN', { maximumFractionDigits: 1 })} tr`;
  const fmtVnd = (vnd) => `${Math.round(vnd).toLocaleString('vi-VN')} VND`;
  const fmtUsd = (p) => {
    if (!Number.isFinite(p)) return '$0';
    if (p >= 1000) return `$${Math.round(p).toLocaleString('en-US')}`;
    if (p >= 10) return `$${p.toFixed(2)}`;
    if (p >= 0.5) return `$${p.toFixed(3)}`;
    return `$${p.toFixed(4)}`;
  };
  const fmtPct = (v) => `${v >= 0 ? '+' : ''}${v.toFixed(1)}%`;

  function saveState() {
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify(state)); } catch (_) {}
  }

  function loadSavedState() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (raw) {
        const parsed = JSON.parse(raw);
        state = { ...state, ...parsed };
      }
    } catch (_) {}
  }

  function applyTheme() {
    const root = document.documentElement;
    if (state.theme === 'light' || state.theme === 'dark') {
      root.setAttribute('data-theme', state.theme);
    } else {
      root.removeAttribute('data-theme');
    }
  }

  function getWeight(asset) {
    if (state.weights && typeof state.weights[asset.symbol] === 'number') {
      return state.weights[asset.symbol];
    }
    return state.mode === '4060' ? asset.weight4060 : asset.weight9Alt;
  }

  function getPriceObj(asset) {
    return livePrices[asset.symbol] || {
      price: asset.refPriceUsd,
      change24h: 0,
      change7d: 0,
      change30d: 0,
      source: 'Ref 24/12/2026',
    };
  }

  function computeHoldingsMap() {
    const map = {};
    for (const a of baseConfig.assets) {
      map[a.symbol] = { qty: 0, buyCostUsd: 0, buyQty: 0, netCostUsd: 0 };
    }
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
      const h = map[sym];
      h.avgEntryUsd = h.buyQty > 0 ? h.buyCostUsd / h.buyQty : 0;
    }
    return map;
  }

  function classifyZone(price, z) {
    if (price <= z.deep) return { cls: 'err', text: 'Vùng 3: Chiết khấu sâu' };
    if (price <= z.main) return { cls: 'warn', text: 'Vùng 2: Tích lũy chính' };
    if (price <= z.probe) return { cls: 'ok', text: 'Vùng 1: Thăm dò' };
    return { cls: '', text: 'Ngoài vùng mua' };
  }

  async function fetchLiveMarket() {
    const badge = $('price-status-badge');
    badge.textContent = 'Đang cập nhật giá...';
    badge.className = 'badge';
    const ids = baseConfig.assets.map((a) => a.coingeckoId).join(',');
    const idMap = Object.fromEntries(baseConfig.assets.map((a) => [a.coingeckoId, a.symbol]));

    try {
      const url = `https://api.coingecko.com/api/v3/coins/markets?vs_currency=usd&ids=${encodeURIComponent(ids)}&price_change_percentage=24h,7d,30d`;
      const resp = await fetch(url);
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const rows = await resp.json();
      for (const r of rows) {
        const sym = idMap[r.id];
        if (!sym) continue;
        livePrices[sym] = {
          price: Number(r.current_price) || 0,
          change24h: Number(r.price_change_percentage_24h_in_currency ?? r.price_change_percentage_24h ?? 0),
          change7d: Number(r.price_change_percentage_7d_in_currency ?? 0),
          change30d: Number(r.price_change_percentage_30d_in_currency ?? 0),
          source: 'Live CoinGecko',
        };
      }
      const nowStr = new Date().toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit' });
      badge.textContent = `Giá trực tiếp • ${nowStr}`;
      badge.className = 'badge ok';
    } catch (_) {
      badge.textContent = 'Giá tham chiếu (24/12/2026)';
      badge.className = 'badge warn';
    }

    try {
      const [gResp, fResp] = await Promise.allSettled([
        fetch('https://api.coingecko.com/api/v3/global').then((r) => (r.ok ? r.json() : null)),
        fetch('https://api.alternative.me/fng/?limit=1').then((r) => (r.ok ? r.json() : null)),
      ]);
      if (gResp.status === 'fulfilled' && gResp.value?.data) {
        macro.btcDominance = gResp.value.data.market_cap_percentage?.btc ?? null;
        macro.totalMcapUsd = gResp.value.data.total_market_cap?.usd ?? null;
      }
      if (fResp.status === 'fulfilled' && fResp.value?.data?.[0]) {
        macro.fngValue = Number(fResp.value.data[0].value);
        macro.fngClass = fResp.value.data[0].value_classification;
        $('fng-badge').textContent = `Fear & Greed: ${macro.fngValue}/100 (${macro.fngClass})`;
      }
    } catch (_) {}

    renderAll();
  }

  function renderHeader(holdings) {
    $('capital-input').value = state.capitalVnd;
    $('fx-input').value = state.fx;
    $('capital-usd-label').textContent = `≈ ${fmtUsd(state.capitalVnd / state.fx)}`;

    $('btn-mode-4060').setAttribute('aria-pressed', String(state.mode === '4060'));
    $('btn-mode-9alt').setAttribute('aria-pressed', String(state.mode === '9alt'));

    const btcP = getPriceObj(baseConfig.assets[0]).price;
    const ath = baseConfig.meta.btcAthUsd || 126080;
    const dd = (1 - btcP / ath) * 100;
    $('btc-cycle-banner').textContent = `BTC hiện tại: ${fmtUsd(btcP)} • Cách ATH $126,080: -${dd.toFixed(1)}%`;

    let totalCostVnd = 0;
    let totalValVnd = 0;
    for (const a of baseConfig.assets) {
      const h = holdings[a.symbol];
      if (h.qty > 0 && h.avgEntryUsd > 0) {
        totalCostVnd += h.qty * h.avgEntryUsd * state.fx;
        totalValVnd += h.qty * getPriceObj(a).price * state.fx;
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

  function renderPortfolio(holdings) {
    const sumW = baseConfig.assets.reduce((s, a) => s + getWeight(a), 0);
    const sumBadge = $('weight-sum-badge');
    sumBadge.textContent = `Tổng: ${sumW}%`;
    sumBadge.className = sumW === 100 ? 'badge ok mono' : 'badge err mono';

    // Risk Alerts
    const alerts = [];
    const wMap = Object.fromEntries(baseConfig.assets.map((a) => [a.symbol, getWeight(a)]));
    if (sumW !== 100) alerts.push({ cls: 'err', text: `Tổng tỷ trọng đang là ${sumW}% — hãy điều chỉnh về đúng 100%.` });
    if ((wMap.BTC || 0) + (wMap.ETH || 0) === 0) {
      alerts.push({ cls: 'warn', text: 'Chế độ 100% 9 Altcoin (0% BTC/ETH): biên độ lãi tiềm năng cao hơn nhưng mức sụt giảm tối đa có thể đạt -70% đến -85%.' });
    }
    if ((wMap.SOL || 0) + (wMap.RAY || 0) > 20) {
      alerts.push({ cls: 'warn', text: `Phơi nhiễm hệ Solana (SOL + RAY = ${(wMap.SOL || 0) + (wMap.RAY || 0)}%) vượt 20% — chú ý rủi ro tương quan.` });
    }
    if ((wMap.ZEC || 0) > 5) {
      alerts.push({ cls: 'err', text: `ZEC chiếm ${wMap.ZEC}% (> 5% trần khuyến nghị). ZEC thuộc nhóm Privacy Coin có rủi ro hạn chế niêm yết tại VN và định giá cao.` });
    }
    $('risk-alerts').innerHTML = alerts.map((al) => `<div class="alert-box ${al.cls}">${al.text}</div>`).join('');

    // Donut SVG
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

    // Table
    $('portfolio-tbody').innerHTML = baseConfig.assets.map((a) => {
      const w = getWeight(a);
      const po = getPriceObj(a);
      const budgetVnd = state.capitalVnd * (w / 100);
      const h = holdings[a.symbol];
      const zone = classifyZone(po.price, a.buyZones);
      let holdStr = '<span class="muted">0</span>';
      if (h.qty > 0 && h.avgEntryUsd > 0) {
        const pnlPct = ((po.price - h.avgEntryUsd) / h.avgEntryUsd) * 100;
        holdStr = `<div class="mono">${h.qty.toLocaleString('en-US', { maximumFractionDigits: 4 })}</div><div class="${pnlPct >= 0 ? 'text-success' : 'text-danger'} mono">${fmtPct(pnlPct)}</div>`;
      }
      return `
        <tr class="${w === 0 ? 'row-muted' : ''}">
          <th>
            <div>${a.symbol}</div>
            <div class="muted" style="font-weight:400;font-size:0.74rem;">${a.name}</div>
          </th>
          <td data-label="Tầng"><span class="badge">${a.tier}</span></td>
          <td data-label="Giá trực tiếp" class="num mono">${fmtUsd(po.price)}</td>
          <td data-label="24h" class="num mono ${po.change24h >= 0 ? 'text-success' : 'text-danger'}">${fmtPct(po.change24h)}</td>
          <td data-label="% Mục tiêu" class="center">
            <input type="number" min="0" max="100" step="1" value="${w}" data-weight-sym="${a.symbol}" class="mono" style="width:64px;text-align:center;" aria-label="Tỷ trọng ${a.symbol}" />
          </td>
          <td data-label="Ngân sách (VND)" class="num mono">${fmtTrieu(budgetVnd)}</td>
          <td data-label="Đang giữ / PnL" class="num">${holdStr}</td>
          <td data-label="Tín hiệu vùng giá"><span class="badge ${zone.cls}">${zone.text}</span></td>
        </tr>`;
    }).join('');

    $('portfolio-tbody').querySelectorAll('input[data-weight-sym]').forEach((inp) => {
      inp.addEventListener('change', (e) => {
        const sym = e.target.getAttribute('data-weight-sym');
        state.weights[sym] = Math.max(0, Math.min(100, Number(e.target.value) || 0));
        saveState();
        renderAll();
      });
    });
  }

  function renderVA() {
    const btcP = getPriceObj(baseConfig.assets[0]).price;
    const samplePrices = [46500, 40000, 34000, 28000, 45000];
    let activeZoneText = 'Ngoài vùng mua 2027 (> $48k)';
    for (const t of baseConfig.tranches) {
      if (t.btcMin !== null && t.btcMax !== null && btcP >= t.btcMin && btcP <= t.btcMax) {
        activeZoneText = `${t.name} (${t.pct}% vốn)`;
      }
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
    const dry = Math.max(0, state.capitalVnd - disbursed);
    $('va-disbursed-vnd').textContent = `${fmtTrieu(disbursed)} VND (${actPct}%)`;
    $('va-dry-vnd').textContent = `${fmtTrieu(dry)} VND (${Math.max(0, 100 - actPct)}%)`;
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
        const i = Number(e.target.getAttribute('data-va-idx'));
        state.tranchesActive[i] = e.target.checked;
        saveState();
        renderVA();
      });
    });
  }

  function renderLedger() {
    const tbody = $('ledger-tbody');
    if (!state.trades.length) {
      tbody.innerHTML = '<tr><td colspan="9" class="center muted" style="padding:20px;">Chưa có lệnh giao dịch nào. Hãy nhập lệnh mua đầu tiên ở biểu mẫu phía trên.</td></tr>';
      return;
    }
    tbody.innerHTML = state.trades.map((t, idx) => {
      const usd = t.price * t.qty;
      const vnd = usd * state.fx;
      return `
        <tr>
          <th class="mono">${t.date}</th>
          <td data-label="Mã"><strong>${t.symbol}</strong></td>
          <td data-label="Loại"><span class="badge ${t.side === 'BUY' ? 'ok' : 'warn'}">${t.side === 'BUY' ? 'MUA' : 'BÁN'}</span></td>
          <td data-label="Giá (USD)" class="num mono">${fmtUsd(t.price)}</td>
          <td data-label="Số lượng" class="num mono">${t.qty.toLocaleString('en-US', { maximumFractionDigits: 6 })}</td>
          <td data-label="USD" class="num mono">${fmtUsd(usd)}</td>
          <td data-label="VND" class="num mono">${fmtTrieu(vnd)}</td>
          <td data-label="Ghi chú" class="muted">${t.note || '—'}</td>
          <td data-label="Xóa" class="center"><button type="button" class="danger-btn" data-del-trade="${idx}" style="padding:3px 8px;">✕</button></td>
        </tr>`;
    }).join('');

    tbody.querySelectorAll('button[data-del-trade]').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        const i = Number(e.target.getAttribute('data-del-trade'));
        state.trades.splice(i, 1);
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
    const cVal = state.capitalVnd * wCore * coreM;
    const lVal = state.capitalVnd * wLarge * ((1 - f * 0.5) * largeM + (f * 0.5) * 0.15);
    const mVal = state.capitalVnd * wMid * ((1 - f) * midM + f * 0.15);
    return cVal + lVal + mVal;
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

    // Take-profit ladder
    const target = $('tp-target').value;
    const isCore = target === 'CORE_ALL' || target === 'BTC' || target === 'ETH';
    let basisVnd = 0;
    let basePriceUsd = null;
    if (target === 'ALT_ALL') {
      basisVnd = state.capitalVnd * (baseConfig.assets.filter((a) => a.tier !== 'Core').reduce((s, a) => s + getWeight(a), 0) / 100);
    } else if (target === 'CORE_ALL') {
      basisVnd = state.capitalVnd * (baseConfig.assets.filter((a) => a.tier === 'Core').reduce((s, a) => s + getWeight(a), 0) / 100);
    } else {
      const asset = baseConfig.assets.find((a) => a.symbol === target);
      if (asset) {
        basisVnd = state.capitalVnd * (getWeight(asset) / 100);
        const h = holdings[asset.symbol];
        basePriceUsd = h.avgEntryUsd > 0 ? h.avgEntryUsd : getPriceObj(asset).price;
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
    const btc = getPriceObj(baseConfig.assets[0]);
    const eth = getPriceObj(baseConfig.assets[1]);
    const dd = (1 - btc.price / (baseConfig.meta.btcAthUsd || 126080)) * 100;
    const title = type === 'daily'
      ? '📊 BÁO CÁO CRYPTO HẰNG NGÀY (08:00 ICT)'
      : type === 'weekly'
        ? '📈 BÁO CÁO TỔNG KẾT CRYPTO TUẦN (08:30 CN)'
        : '🗓️ BÁO CÁO CHU KỲ & PHÁP LÝ THÁNG (09:00 MÙNG 1)';

    const lines = [
      title,
      `🕒 ${nowStr} | Chế độ: ${state.mode === '4060' ? '40/60 Chuẩn' : '100% 9 Altcoin'}`,
      '',
      '1. TỔNG QUAN THỊ TRƯỜNG',
      `• BTC: ${fmtUsd(btc.price)} (${fmtPct(btc.change24h)} 24h) | Cách ATH: -${dd.toFixed(1)}%`,
      `• ETH: ${fmtUsd(eth.price)} (${fmtPct(eth.change24h)} 24h | ETH/BTC: ${(eth.price / Math.max(1, btc.price)).toFixed(5)})`,
    ];
    if (macro.fngValue !== null) lines.push(`• Fear & Greed: ${macro.fngValue}/100 (${macro.fngClass})`);

    lines.push('', '2. BẢNG GIÁ 9 ALTCOIN TRỌNG TÂM');
    const zonesHit = [];
    for (const a of baseConfig.assets) {
      const po = getPriceObj(a);
      const z = classifyZone(po.price, a.buyZones);
      if (getWeight(a) > 0 && z.cls) zonesHit.push(`• ${a.symbol} (${fmtUsd(po.price)}): ${z.text}`);
      if (a.tier !== 'Core') {
        const ch = type === 'monthly' ? po.change30d : type === 'weekly' ? po.change7d : po.change24h;
        lines.push(`${ch >= 0 ? '🟢' : '🔻'} ${a.symbol.padEnd(4)} : ${fmtUsd(po.price)} (${fmtPct(ch)})`);
      }
    }

    lines.push('', '3. TÍN HIỆU VÙNG GIẢI NGÂN');
    lines.push(...(zonesHit.length ? zonesHit : ['• Chưa có mã nào trong vùng mua chiết khấu.']));

    const heldSyms = baseConfig.assets.filter((a) => holdings[a.symbol].qty > 0);
    if (heldSyms.length) {
      let cost = 0, val = 0;
      heldSyms.forEach((a) => {
        cost += holdings[a.symbol].qty * holdings[a.symbol].avgEntryUsd * state.fx;
        val += holdings[a.symbol].qty * getPriceObj(a).price * state.fx;
      });
      lines.push('', '4. DANH MỤC THỰC TẾ CỦA BẠN');
      lines.push(`• Vốn mua: ${fmtTrieu(cost)} → Hiện tại: ${fmtTrieu(val)} (${fmtPct(cost > 0 ? (val - cost) / cost * 100 : 0)})`);
    }

    if (type === 'monthly') {
      lines.push('', '🏛️ RÀ SOÁT PHÁP LÝ VN: Kiểm tra mốc cấp phép sàn nội địa đầu tiên (hạn 6 tháng theo NQ 05/2025 & NĐ 284/2026) và hạn Time-Fallback 30/09/2027.');
    }

    $('telegram-preview').textContent = lines.join('\n');
  }

  function buildPrivateOverrideJson(holdings) {
    return {
      meta: {
        mode: state.mode,
        defaultCapitalVnd: state.capitalVnd,
        fxVndPerUsd: state.fx,
      },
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
        if (next) {
          e.preventDefault();
          next.focus();
          activate(next);
        }
      });
    });
  }

  async function init() {
    loadSavedState();
    applyTheme();
    setupTabs();

    const resp = await fetch('./config/portfolio.json');
    baseConfig = await resp.json();

    // Populate dropdowns
    const symSel = $('t-symbol');
    const tpSel = $('tp-target');
    for (const a of baseConfig.assets) {
      symSel.add(new Option(`${a.symbol} — ${a.name}`, a.symbol));
      tpSel.add(new Option(`Riêng ${a.symbol}`, a.symbol));
    }
    $('t-date').value = new Date().toISOString().slice(0, 10);
    if (baseConfig.meta.googleSheetsUrl) $('sheets-link').href = baseConfig.meta.googleSheetsUrl;

    // Bind controls
    $('capital-input').addEventListener('input', (e) => {
      state.capitalVnd = Math.max(0, Number(e.target.value) || 0);
      saveState();
      renderAll();
    });
    $('fx-input').addEventListener('input', (e) => {
      state.fx = Math.max(1000, Number(e.target.value) || 25500);
      saveState();
      renderAll();
    });
    document.querySelectorAll('button[data-cap]').forEach((b) => {
      b.addEventListener('click', () => {
        state.capitalVnd = Number(b.getAttribute('data-cap'));
        saveState();
        renderAll();
      });
    });
    $('btn-mode-4060').addEventListener('click', () => {
      state.mode = '4060';
      state.weights = {};
      saveState();
      renderAll();
    });
    $('btn-mode-9alt').addEventListener('click', () => {
      state.mode = '9alt';
      state.weights = {};
      saveState();
      renderAll();
    });
    $('btn-reset-weights').addEventListener('click', () => {
      state.weights = {};
      saveState();
      renderAll();
    });
    $('btn-refresh-prices').addEventListener('click', fetchLiveMarket);
    $('btn-theme-toggle').addEventListener('click', () => {
      state.theme = state.theme === 'dark' ? 'light' : 'dark';
      applyTheme();
      saveState();
    });

    // Trade form
    $('trade-form').addEventListener('submit', (e) => {
      e.preventDefault();
      state.trades.unshift({
        date: $('t-date').value,
        symbol: $('t-symbol').value,
        side: $('t-side').value,
        price: Number($('t-price').value),
        qty: Number($('t-qty').value),
        note: $('t-note').value.trim(),
      });
      $('t-price').value = '';
      $('t-qty').value = '';
      $('t-note').value = '';
      saveState();
      renderAll();
    });

    $('btn-clear-trades').addEventListener('click', () => {
      if (state.trades.length && confirm('Bạn chắc chắn muốn xóa toàn bộ nhật ký giao dịch lưu trên trình duyệt này?')) {
        state.trades = [];
        saveState();
        renderAll();
      }
    });

    $('btn-export-csv').addEventListener('click', () => {
      const header = 'Ngay GD,Ma Coin,Loai lenh,Gia USD,So luong,Thanh tien USD,Thanh tien VND,Ghi chu\n';
      const body = state.trades.map((t) => {
        const usd = t.price * t.qty;
        return `${t.date},${t.symbol},${t.side === 'BUY' ? 'MUA' : 'BÁN'},${t.price},${t.qty},${usd.toFixed(2)},${Math.round(usd * state.fx)},"${(t.note || '').replaceAll('"', '""')}"`;
      }).join('\n');
      const blob = new Blob([header + body], { type: 'text/csv;charset=utf-8;' });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = `nhat-ky-crypto-${new Date().toISOString().slice(0, 10)}.csv`;
      a.click();
    });

    // Sim controls
    ['sim-core', 'sim-large', 'sim-mid', 'sim-fail'].forEach((id) => {
      $(id).addEventListener('input', () => renderSimAndTP(computeHoldingsMap()));
    });
    $('tp-target').addEventListener('change', () => renderSimAndTP(computeHoldingsMap()));
    const presets = {
      bear: [0.6, 0.3, 0.2, 30],
      conservative: [2.5, 4.0, 5.5, 20],
      base: [3.5, 6.5, 10.0, 15],
      super: [4.5, 10.5, 16.0, 10],
    };
    document.querySelectorAll('button[data-preset]').forEach((b) => {
      b.addEventListener('click', () => {
        const [c, l, m, f] = presets[b.getAttribute('data-preset')];
        $('sim-core').value = c;
        $('sim-large').value = l;
        $('sim-mid').value = m;
        $('sim-fail').value = f;
        renderSimAndTP(computeHoldingsMap());
      });
    });

    // Telegram preview & backup controls
    document.querySelectorAll('button[data-preview]').forEach((b) => {
      b.addEventListener('click', () => {
        state.previewType = b.getAttribute('data-preview');
        document.querySelectorAll('button[data-preview]').forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
        renderTelegramPreview(computeHoldingsMap());
      });
    });

    $('btn-copy-secret').addEventListener('click', async () => {
      const payload = JSON.stringify(buildPrivateOverrideJson(computeHoldingsMap()));
      try {
        await navigator.clipboard.writeText(payload);
        $('copy-feedback').textContent = '✅ Đã sao chép! Dán vào GitHub Repo -> Settings -> Secrets -> Actions -> PORTFOLIO_OVERRIDE_JSON.';
      } catch (_) {
        $('copy-feedback').textContent = payload;
      }
    });

    $('btn-export-backup').addEventListener('click', () => {
      const blob = new Blob([JSON.stringify(state, null, 2)], { type: 'application/json' });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = `crypto-tracker-backup-${new Date().toISOString().slice(0, 10)}.json`;
      a.click();
    });

    $('file-import-backup').addEventListener('change', async (e) => {
      const file = e.target.files?.[0];
      if (!file) return;
      try {
        const parsed = JSON.parse(await file.text());
        state = { ...state, ...parsed };
        saveState();
        applyTheme();
        renderAll();
        $('copy-feedback').textContent = '✅ Đã khôi phục dữ liệu sao lưu thành công!';
      } catch (_) {
        $('copy-feedback').textContent = '❌ File JSON sao lưu không hợp lệ.';
      }
    });

    renderAll();
    fetchLiveMarket();
  }

  init();
})();
