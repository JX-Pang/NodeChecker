const state = {
  airports: [],
  selectedIds: new Set(),
  results: [],
  running: false,
  pollTimer: null,
  filter: 'all',
  sortKey: 'score',
  sortAsc: false,
  viewingHistory: false,
  historyMeta: null,
};

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

function toast(msg, ms = 2800) {
  const el = $('toast');
  el.textContent = msg;
  el.classList.remove('hidden');
  clearTimeout(el._t);
  el._t = setTimeout(() => el.classList.add('hidden'), ms);
}

function apiReady() {
  return new Promise((resolve) => {
    if (window.pywebview && window.pywebview.api) return resolve(window.pywebview.api);
    window.addEventListener('pywebviewready', () => resolve(window.pywebview.api), { once: true });
  });
}

function badgeHtml(obj) {
  if (!obj || !obj.status) return '<span class="badge b-skip">-</span>';
  const region = obj.region ? ` ${esc(obj.region)}` : '';
  return `<span class="badge b-${esc(obj.status)}" title="${esc(obj.detail || '')}">${esc(obj.label)}${region}</span>`;
}

function renderAirports() {
  const grid = $('airportsGrid');
  if (!state.airports.length) {
    grid.innerHTML = '<div class="panel muted" style="grid-column:1/-1;text-align:center;">未检测到机场配置，可点击右上角“导入 YAML”或“导入订阅链接”</div>';
    $('selectedNodeHint').textContent = '已选 0 个节点';
    return;
  }
  let totalNodes = 0;
  grid.innerHTML = state.airports.map((ap) => {
    const sel = state.selectedIds.has(ap.id);
    if (sel) totalNodes += ap.node_count;
    const types = Object.entries(ap.type_counts || {}).map(([k, v]) => `${k}:${v}`).join(' · ');
    const traffic = ap.traffic ? `剩余 ${ap.traffic.remain_gb} / ${ap.traffic.total_gb} GiB` : '';
    const isCustom = !ap.id.startsWith('flclash_');
    return `
      <div class="ap-card ${sel ? 'selected' : ''}" data-id="${esc(ap.id)}">
        <div class="ap-top">
          <input type="checkbox" ${sel ? 'checked' : ''} style="accent-color:var(--accent);margin:0;pointer-events:none"/>
          <div class="ap-name" title="${esc(ap.label)}">${esc(ap.label)}</div>
          <span class="ap-kind">${esc(ap.source_kind)}</span>
          ${isCustom ? `<button class="ap-del" data-del="${esc(ap.id)}" title="移除">×</button>` : ''}
        </div>
        <div class="ap-meta">
          <span><strong>${ap.node_count}</strong> 个有效节点</span>
          ${types ? `<span>${esc(types)}</span>` : ''}
          ${traffic ? `<span>${esc(traffic)}</span>` : ''}
        </div>
      </div>`;
  }).join('');
  $('selectedNodeHint').textContent = `已选 ${state.selectedIds.size} 个机场 / ${totalNodes} 个节点`;

  grid.querySelectorAll('.ap-card').forEach((card) => {
    card.onclick = (e) => {
      if (e.target.dataset.del) return;
      const id = card.dataset.id;
      if (state.selectedIds.has(id)) state.selectedIds.delete(id);
      else state.selectedIds.add(id);
      renderAirports();
    };
  });
  grid.querySelectorAll('[data-del]').forEach((btn) => {
    btn.onclick = async (e) => {
      e.stopPropagation();
      const api = await apiReady();
      const res = await api.remove_airport(btn.dataset.del);
      state.selectedIds.delete(btn.dataset.del);
      state.airports = res.airports || [];
      renderAirports();
    };
  });
}

function isOk(row, k) {
  return Boolean(row.ai && row.ai[k] && row.ai[k].status === 'ok');
}

function renderStats() {
  const rows = state.results;
  const alive = rows.filter((r) => r.alive);
  $('stTotal').textContent = rows.length;
  $('stAlive').textContent = alive.length;
  $('stGemini').textContent = rows.filter((r) => isOk(r, 'gemini')).length;
  $('stOpenai').textContent = rows.filter((r) => isOk(r, 'openai')).length;
  $('stClaude').textContent = rows.filter((r) => isOk(r, 'claude')).length;
  $('stCopilot').textContent = rows.filter((r) => isOk(r, 'ms_copilot') && isOk(r, 'gh_copilot')).length;
  const best = rows.reduce((m, r) => (r.speed_tested && (r.down_mbs || 0) > m ? r.down_mbs : m), 0);
  $('stBestSpeed').textContent = best > 0 ? `${best.toFixed(2)} MB/s` : '-';

  const hasRows = rows.length > 0;
  $('btnExpHtml').disabled = !hasRows;
  $('btnExpCsv').disabled = !hasRows;
  $('btnExpYaml').disabled = !hasRows;
}

function renderTable() {
  renderStats();
  const q = $('searchBox').value.trim().toLowerCase();
  let rows = state.results.filter((r) => {
    if (q && !`${r.airport} ${r.name} ${r.cf_loc || ''} ${r.type}`.toLowerCase().includes(q)) return false;
    switch (state.filter) {
      case 'allai': return ['gemini', 'openai', 'claude', 'ms_copilot', 'gh_copilot'].every((k) => isOk(r, k));
      case 'gemini': return isOk(r, 'gemini');
      case 'openai': return isOk(r, 'openai');
      case 'claude': return isOk(r, 'claude');
      case 'copilot': return isOk(r, 'ms_copilot') && isOk(r, 'gh_copilot');
      case 'noloss': return r.alive && r.loss_pct === 0;
      case 'lowmul': return r.multiplier != null && r.multiplier <= 0.2;
      default: return true;
    }
  });

  rows.sort((a, b) => {
    let va = a[state.sortKey];
    let vb = b[state.sortKey];
    if (va == null) va = state.sortAsc ? 1e9 : -1e9;
    if (vb == null) vb = state.sortAsc ? 1e9 : -1e9;
    if (typeof va === 'string') return state.sortAsc ? va.localeCompare(vb) : vb.localeCompare(va);
    return state.sortAsc ? va - vb : vb - va;
  });

  const tb = $('resultBody');
  if (!rows.length) {
    tb.innerHTML = '<tr><td colspan="16" class="empty-cell">当前筛选条件下没有节点</td></tr>';
    return;
  }
  tb.innerHTML = rows.map((r, i) => `
    <tr data-row-idx="${i}">
      <td class="score-pill mono">${(r.score ?? 0).toFixed(1)}</td>
      <td>${esc(r.airport)}</td>
      <td title="${esc(r.note || r.name)}">${esc(r.name)}</td>
      <td class="muted">${esc(r.type)}/${esc(r.network)}</td>
      <td class="mono">${r.multiplier ?? 1}x</td>
      <td>${esc(r.cf_loc || '-')} <span class="muted">${esc(r.cf_colo || '')}</span></td>
      <td>${badgeHtml(r.ai?.gemini)}</td>
      <td>${badgeHtml(r.ai?.openai)}</td>
      <td>${badgeHtml(r.ai?.claude)}</td>
      <td>${badgeHtml(r.ai?.ms_copilot)}</td>
      <td>${badgeHtml(r.ai?.gh_copilot)}</td>
      <td class="mono">${r.p50_ms != null ? `${r.p50_ms} ms` : (r.init_rtt_ms != null ? `${r.init_rtt_ms}*` : '-')}</td>
      <td class="mono">${r.p95_ms != null ? `${r.p95_ms} ms` : '-'}</td>
      <td class="mono">${r.loss_pct != null ? `${r.loss_pct}%` : '-'}</td>
      <td class="mono">${r.speed_tested ? ((r.down_mbs || 0) > 0 ? `${r.down_mbs.toFixed(2)} MB/s` : '<span class="muted">失败/跳过</span>') : (r.alive ? '<span class="muted">未测</span>' : '-')}</td>
      <td class="mono">${r.up_mbs != null ? `${r.up_mbs.toFixed(2)} MB/s` : '-'}</td>
    </tr>`).join('');

  tb.querySelectorAll('tr[data-row-idx]').forEach((tr) => {
    tr.onclick = () => showDetail(rows[Number(tr.dataset.rowIdx)]);
  });
}

function showDetail(r) {
  if (!r) return;
  $('detailTitle').textContent = r.name;
  const ai = r.ai || {};
  const lines = [
    ['所属机场', r.airport],
    ['协议 / 网络', `${r.type} / ${r.network}`],
    ['计费倍率', `${r.multiplier ?? 1}x`],
    ['综合评分', `${r.score ?? 0}`],
    ['存活状态', r.alive ? '存活' : `不可达（${r.note || '超时'}）`],
    ['Cloudflare 出口', `${r.cf_loc || '-'} ${r.cf_colo || ''} ${r.cf_ip_masked ? `(${r.cf_ip_masked})` : ''}`],
    ['延迟 P50 / P95 / 抖动', r.p50_ms != null ? `${r.p50_ms} ms / ${r.p95_ms} ms / ${r.jitter_ms} ms` : '-'],
    ['丢包率（失败率）', r.loss_pct != null ? `${r.loss_pct}%` : '-'],
    ['下行速度', r.speed_tested ? ((r.down_mbs || 0) > 0 ? `${r.down_mbs} MB/s (${r.down_mbps} Mbps)${r.down_partial ? ' · 部分完成' : ''}` : `0 MB/s（${r.note || '测速超时/失败'}）`) : (r.alive ? '未测速（当前设置跳过）' : '节点不可达')],
    ['上行速度', r.up_mbs != null ? `${r.up_mbs} MB/s (${r.up_mbps} Mbps)` : '未测速'],
    ['Gemini', `${ai.gemini ? `${ai.gemini.label} [${ai.gemini.region || '-'}] · ${ai.gemini.detail}` : '未测'}`],
    ['OpenAI', `${ai.openai ? `${ai.openai.label} [${ai.openai.region || '-'}] · ${ai.openai.detail}` : '未测'}`],
    ['Claude', `${ai.claude ? `${ai.claude.label} [${ai.claude.region || '-'}] · ${ai.claude.detail}` : '未测'}`],
    ['MS Copilot', `${ai.ms_copilot ? `${ai.ms_copilot.label} · ${ai.ms_copilot.detail}` : '未测'}`],
    ['GH Copilot', `${ai.gh_copilot ? `${ai.gh_copilot.label} · ${ai.gh_copilot.detail}` : '未测'}`],
  ];
  $('detailBody').innerHTML = lines.map(([k, v]) => `<div class="detail-row"><span class="k">${esc(k)}</span><span class="v">${esc(v)}</span></div>`).join('');
  $('detailModal').classList.remove('hidden');
}

function renderHistory(list) {
  const tb = $('historyBody');
  if (!list || !list.length) {
    tb.innerHTML = '<tr><td colspan="9" class="empty-cell">暂无历史报告</td></tr>';
    return;
  }
  tb.innerHTML = list.map((h) => `
    <tr>
      <td class="mono">${esc(h.generated_at)}</td>
      <td>${esc((h.meta?.airports || []).join('、') || '-')}</td>
      <td class="mono">${h.total}</td>
      <td class="mono">${h.alive}</td>
      <td class="mono">${h.gemini_ok}</td>
      <td class="mono">${h.openai_ok}</td>
      <td class="mono">${h.claude_ok}</td>
      <td>${esc(h.meta?.mode || '-')}</td>
      <td><button class="btn secondary sm" data-load-hist="${esc(h.filename)}">查看</button></td>
    </tr>`).join('');

  tb.querySelectorAll('[data-load-hist]').forEach((btn) => {
    btn.onclick = async () => {
      const api = await apiReady();
      const res = await api.load_history(btn.dataset.loadHist);
      if (!res.ok) return toast(res.error || '加载失败');
      state.results = res.data.results || [];
      state.viewingHistory = true;
      state.historyMeta = res.data.meta || {};
      $('stageText').textContent = `正在查看历史报告：${res.data.generated_at}`;
      $('progFill').style.width = '100%';
      $('progMeta').textContent = '历史快照';
      switchView('dashboard');
      renderTable();
      toast('已加载历史报告');
    };
  });
}

function applyEngineState(st) {
  state.running = Boolean(st.running);
  state.results = st.results || [];
  $('stageText').textContent = st.stage_text || '等待开始检测';
  $('progFill').style.width = `${st.percent || 0}%`;
  $('progMeta').textContent = `${st.percent || 0}% · ${(st.elapsed_sec || 0).toFixed(1)} s`;
  $('btnStart').classList.toggle('hidden', state.running);
  $('btnStop').classList.toggle('hidden', !state.running);
  $('btnStop').disabled = Boolean(st.stopping);
  renderTable();
}

function startPolling() {
  stopPolling();
  state.pollTimer = setInterval(async () => {
    const api = await apiReady();
    const st = await api.get_state();
    applyEngineState(st);
    if (!st.running) {
      stopPolling();
      const hist = await api.list_history();
      renderHistory(hist);
      if (st.stage === 'done') toast('检测完成！历史报告已自动保存');
      else if (st.stage === 'error') toast(`检测失败：${st.error || ''}`, 4500);
    }
  }, 300);
}

function stopPolling() {
  if (state.pollTimer) {
    clearInterval(state.pollTimer);
    state.pollTimer = null;
  }
}

function switchView(view) {
  document.querySelectorAll('.nav-item').forEach((b) => b.classList.toggle('active', b.dataset.view === view));
  document.querySelectorAll('.view').forEach((v) => v.classList.toggle('active', v.id === `view-${view}`));
}

async function init() {
  const api = await apiReady();
  const info = await api.init_app();
  $('appVer').textContent = `v${info.version}`;
  $('coreStatus').textContent = info.mihomo_ok ? `内置内核就绪 · ${info.mihomo_version.split(' ')[2] || 'OK'}` : '⚠️ 未找到内置 mihomo.exe';
  if (info.note) {
    $('bannerNote').textContent = info.note;
    $('bannerNote').classList.remove('hidden');
  }
  state.airports = info.airports || [];
  state.airports.forEach((a) => state.selectedIds.add(a.id));
  renderAirports();
  renderHistory(info.history || []);
  syncSpeedControls();
  applyEngineState(info.state || {});
  if (info.state && info.state.running) startPolling();
}

// Wire events
document.querySelectorAll('.nav-item').forEach((btn) => {
  btn.onclick = () => switchView(btn.dataset.view);
});

$('themeToggle').onclick = () => {
  const dark = document.body.dataset.theme === 'dark';
  document.body.dataset.theme = dark ? 'light' : 'dark';
  $('themeToggle').textContent = dark ? '切换深色模式' : '切换浅色模式';
};

function syncSpeedControls() {
  const mode = $('selMode').value;
  const scope = $('selSpeedScope').value;
  $('speedScopeField').classList.toggle('hidden', mode === 'quick');
  $('topNField').classList.toggle('hidden', mode === 'quick' || (scope !== 'latency_top' && scope !== 'ai_top'));
}

$('selMode').onchange = () => {
  if ($('selMode').value === 'quick') {
    $('selSpeedScope').value = 'none';
  } else if ($('selSpeedScope').value === 'none') {
    $('selSpeedScope').value = 'all';
  }
  syncSpeedControls();
};
$('selSpeedScope').onchange = syncSpeedControls;

$('btnRefresh').onclick = async () => {
  const api = await apiReady();
  const res = await api.refresh_airports();
  state.airports = res.airports || [];
  renderAirports();
  toast('已重新扫描本地 FlClash 配置');
};

$('btnImportYaml').onclick = async () => {
  const api = await apiReady();
  const res = await api.import_yaml_dialog();
  if (res.cancelled) return;
  if (res.ok) {
    const oldIds = new Set(state.airports.map((a) => a.id));
    state.airports = res.airports || [];
    state.airports.forEach((a) => { if (!oldIds.has(a.id)) state.selectedIds.add(a.id); });
    renderAirports();
    toast(`已导入：${res.added.join('、')}`);
  } else {
    toast(res.error || '导入失败', 4000);
  }
};

$('btnImportUrl').onclick = () => {
  $('subErr').classList.add('hidden');
  $('subModal').classList.remove('hidden');
};
$('btnSubCancel').onclick = () => $('subModal').classList.add('hidden');
$('btnSubConfirm').onclick = async () => {
  const url = $('subUrl').value.trim();
  const label = $('subLabel').value.trim();
  if (!url) {
    $('subErr').textContent = '请输入订阅链接';
    $('subErr').classList.remove('hidden');
    return;
  }
  $('btnSubConfirm').disabled = true;
  $('btnSubConfirm').textContent = '拉取中...';
  try {
    const api = await apiReady();
    const res = await api.import_sub_url(url, label);
    if (res.ok) {
      const oldIds = new Set(state.airports.map((a) => a.id));
      state.airports = res.airports || [];
      state.airports.forEach((a) => { if (!oldIds.has(a.id)) state.selectedIds.add(a.id); });
      renderAirports();
      $('subUrl').value = '';
      $('subLabel').value = '';
      $('subModal').classList.add('hidden');
      toast(`已添加订阅：${res.added}`);
    } else {
      $('subErr').textContent = res.error || '导入失败';
      $('subErr').classList.remove('hidden');
    }
  } finally {
    $('btnSubConfirm').disabled = false;
    $('btnSubConfirm').textContent = '拉取并添加';
  }
};

$('btnStart').onclick = async () => {
  const mode = $('selMode').value;
  const speedScope = mode === 'quick' ? 'none' : $('selSpeedScope').value;
  const options = {
    mode,
    workers: Number($('inpWorkers').value) || 8,
    do_stability: true,
    speed_scope: speedScope,
    do_speed: speedScope !== 'none',
    speed_top_n: Number($('inpTopN').value) || 15,
    down_mb: mode === 'full' ? 5 : 2,
    test_upload: $('chkUpload').checked,
    checks: {
      gemini: $('chkGemini').checked,
      openai: $('chkOpenai').checked,
      claude: $('chkClaude').checked,
      ms_copilot: $('chkMsCopilot').checked,
      gh_copilot: $('chkGhCopilot').checked,
    },
  };
  const api = await apiReady();
  state.viewingHistory = false;
  const res = await api.start_check(Array.from(state.selectedIds), options);
  if (!res.ok) return toast(res.error || '启动失败', 3500);
  state.results = [];
  renderTable();
  startPolling();
};

$('btnStop').onclick = async () => {
  const api = await apiReady();
  await api.stop_check();
  $('btnStop').disabled = true;
  toast('正在停止检测并清理临时内核...');
};

$('searchBox').oninput = renderTable;
document.querySelectorAll('.chip').forEach((el) => {
  el.onclick = () => {
    document.querySelectorAll('.chip').forEach((c) => c.classList.remove('active'));
    el.classList.add('active');
    state.filter = el.dataset.filter;
    renderTable();
  };
});
document.querySelectorAll('th[data-sort]').forEach((th) => {
  th.onclick = () => {
    const k = th.dataset.sort;
    if (state.sortKey === k) state.sortAsc = !state.sortAsc;
    else {
      state.sortKey = k;
      state.sortAsc = (k === 'p50_ms' || k === 'p95_ms' || k === 'loss_pct' || k === 'multiplier');
    }
    renderTable();
  };
});

$('btnDetailClose').onclick = () => $('detailModal').classList.add('hidden');
$('detailModal').onclick = (e) => { if (e.target === $('detailModal')) $('detailModal').classList.add('hidden'); };

async function doExport(kind) {
  const api = await apiReady();
  const res = await api.export_file(kind, state.viewingHistory);
  if (res.cancelled) return;
  if (res.ok) toast(`已导出：${res.path}`, 3500);
  else toast(res.error || '导出失败', 3500);
}
$('btnExpHtml').onclick = () => doExport('html');
$('btnExpCsv').onclick = () => doExport('csv');
$('btnExpYaml').onclick = () => doExport('flclash_yaml');

$('btnReloadHistory').onclick = async () => {
  const api = await apiReady();
  renderHistory(await api.list_history());
  toast('已刷新历史列表');
};
$('btnOpenReports').onclick = async () => {
  const api = await apiReady();
  await api.open_reports_folder();
};

init();
