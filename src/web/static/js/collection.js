// 经典脚本，无构建；按 index.html 中的顺序加载，跨文件共享全局作用域。
// ── Single-product collection banner (mirrors _showDiscBanner pattern) ──────
// Persistent purple banner at bottom showing phase + app.log tail lines for
// the running single-product collection. Polls every 2s; stays visible until
// user clicks × (does not auto-hide on completion).
let _singleCollTimer = null;
let _singleLogTailSince = null;  // ISO timestamp cursor for incremental log poll
let _singleIdleSince = null;     // ms timestamp when status first went inactive
let _singleBannerDismissed = false;
// 与后端 run_for_source._set_phase 的 phase_step 对齐，且与全局采集横幅一致
function _singlePhasePct(phase){
  const map={'starting':0,'collecting':25,'detecting':50,'notifying':75,
             'done':100,'error':100,'skipped':100,'idle':0};
  return map[phase] != null ? map[phase] : 0;
}
function showSingleCollectBanner(sid, name){
  _singleBannerDismissed = false;
  _hideCollectBanner();  // 单产品横幅与全局采集横幅互斥，避免两个 fixed 卡片重叠
  // Reset tail cursor when showing new banner
  _singleLogTailSince = null;
  _singleIdleSince = null;
  // Probe current status first; only show banner when active.
  api('/system/products/0/collect-status').then(r => {
    if(r && r.data && r.data.active){
      // Decorate active state with caller-provided name (in case state lost it)
      const s = Object.assign({}, r.data, {source_name: r.data.source_name || name, source_id: r.data.source_id || sid});
      _renderSingleBanner(s);
      _startSingleLogTail(sid);
    } else {
      // Not active yet — start polling; banner will appear once active=true arrives.
      _startSingleLogTail(sid);
    }
  });
}
function _renderSingleBanner(state){
  // Idempotent: if banner already exists (whether or not _initialized), update it
  // in-place. Only do a full innerHTML rebuild on the very first render.
  const existing=document.getElementById('single-collect-banner');
  if(existing){
    _updateSingleBannerInPlace(state);
    return;
  }
  // 与全局横幅/后端阶段步数统一：0/25/50/75/100，终态不回退
  const pct = _singlePhasePct(state.phase);
  const banner=document.createElement('div');
  banner.id='single-collect-banner';
  banner.className='single-collect-banner';
  const phaseIcon = {starting:'🚀',collecting:'📦',detecting:'🔍',notifying:'📤',done:'✅',error:'❌',skipped:'⏭️',idle:'⏳'}[state.phase]||'⏳';
  const phaseLabel = {starting:'启动中',collecting:'采集中',detecting:'检测中',notifying:'推送中',done:'采集完成',error:'失败',skipped:'已跳过',idle:'等待中'}[state.phase]||state.phase;
  // Latest log line: prefer scheduler summary (state.log_lines) over raw app.log tail.
  const tailLines = state._tail_lines || [];
  const logLines = state.log_lines || [];
  const src = logLines.length > 0 ? logLines[logLines.length - 1] : (tailLines.length > 0 ? tailLines[tailLines.length - 1] : '');
  const latestClean = src.replace(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} /, '');
  const latestShort = latestClean.length > 120 ? latestClean.slice(0, 120) + '…' : latestClean;
  banner.innerHTML=`
    <div class="flex-center-10">
      <div class="fs15" data-banner-role="phase-icon">${phaseIcon}</div>
      <div class="flex-1">
        <div class="fw600" data-banner-role="title">🔄 单产品采集 · ${escHtml(state.source_name||('sid='+state.source_id))}</div>
        <div class="opacity-90 fs12" data-banner-role="sub-title">${phaseLabel} · 耗时 ${state.duration_s||0}s</div>
      </div>
      <div class="banner-chip pointer" id="single-banner-log-btn">📋 日志</div>
      <div class="banner-close" id="single-banner-close" data-tip="关闭">×</div>
    </div>
    <div class="banner-bar">
      <div id="single-banner-bar" class="banner-bar-fill" data-pct="${pct}"></div>
    </div>
    <div id="single-banner-latest-wrap" class="single-banner-latest${latestShort?' ':' hidden'}" data-tip="${escHtml(latestClean)}">▶ ${escHtml(latestShort)}</div>
    <div id="single-banner-log" class="single-banner-log hidden"></div>
  `;
  _applyPctBars(banner);
  // Toggle log viewer
  banner.querySelector('#single-banner-log-btn').onclick=(ev)=>{
    ev.stopPropagation();
    const log=document.getElementById('single-banner-log');
    const opening = log.classList.contains('hidden');
    log.classList.toggle('hidden', !opening);
    if(opening){
      // Prefer scheduler summary (log_lines) — it's already populated by collect-status.
      // Fall back to a fresh app.log tail fetch if state.log_lines is empty.
      const logLines = state.log_lines || [];
      if(logLines.length > 0){
        _renderSingleLog(state);
        return;
      }
      log.innerHTML = '<div class="opacity-60">⏳ 加载日志...</div>';
      fetchLogTail({file:'app.log', lines:2000, sourceId: state.source_id||''}).then(fresh => {
        state._tail_lines = fresh.slice().reverse();
        _renderSingleLog(state);
      }).catch(()=>{
        _renderSingleLog(state);
      });
    }
  };
  banner.querySelector('#single-banner-close').onclick=(ev)=>{
    ev.stopPropagation();
    _hideSingleBanner();
  };
  banner.classList.toggle('error', state.phase==='error');
  document.body.appendChild(banner);
  banner._initialized = true;  // marker: prevent _renderSingleBanner from re-rendering this banner
}
function _renderSingleLog(state){
  const log=document.getElementById('single-banner-log');
  if(!log) return;
  // Prefer scheduler summary (state.log_lines) — clean structured milestones like
  // "✓ 采集完成: 144 个文件". Only fall back to raw app.log tail (state._tail_lines)
  // if no summary lines exist yet.
  const logLines = state.log_lines || [];
  const tailLines = state._tail_lines || [];
  const lines = logLines.length > 0 ? logLines : tailLines;
  log.innerHTML = lines.map(l=>`<div class="mb2 break-all">${escLogLine(l)}</div>`).join('');
  log.scrollTop = log.scrollHeight;
}

// In-place banner update — keeps DOM intact so expanded log viewer stays open.
// Updates phase icon+label, progress bar width, sub-title, latest log line.
// Does NOT touch #single-banner-log div (preserves user's open/close state).
function _updateSingleBannerInPlace(state){
  const banner = document.getElementById('single-collect-banner');
  if(!banner) return;
  banner.classList.toggle('error', state.phase==='error');
  const phaseIcon = {starting:'🚀',collecting:'📦',detecting:'🔍',notifying:'📤',done:'✅',error:'❌',skipped:'⏭️',idle:'⏳'}[state.phase]||'⏳';
  const phaseLabel = {starting:'启动中',collecting:'采集中',detecting:'检测中',notifying:'推送中',done:'采集完成',error:'失败',skipped:'已跳过',idle:'等待中'}[state.phase]||state.phase;
  // Find rows by data attribute (more robust than positional selectors)
  const iconEl = banner.querySelector('[data-banner-role="phase-icon"]');
  if(iconEl) iconEl.textContent = phaseIcon;
  const subTitleEl = banner.querySelector('[data-banner-role="sub-title"]');
  if(subTitleEl) subTitleEl.textContent = `${phaseLabel} · 耗时 ${state.duration_s||0}s`;
  const titleEl = banner.querySelector('[data-banner-role="title"]');
  if(titleEl) titleEl.textContent = `🔄 单产品采集 · ${state.source_name||('sid='+state.source_id)}`;
  // 进度条只增不减：error/skipped 不再把条打回 0%
  const bar = document.getElementById('single-banner-bar');
  if(bar){
    const prev = Number(bar.dataset.pct || 0);
    const pct = Math.max(prev, _singlePhasePct(state.phase));
    bar.dataset.pct = pct;
    bar.style.width = pct + '%';
  }
  // Update latest log line: prefer scheduler summary (log_lines) over raw app.log noise
  const logEl = document.getElementById('single-banner-log');
  const logOpen = logEl && !logEl.classList.contains('hidden');
  const latestWrap = document.getElementById('single-banner-latest-wrap');
  const logLines = state.log_lines || [];
  const tailLines = state._tail_lines || [];
  if(!logOpen){
    // Closed: show latest line (scheduler summary wins; fall back to app.log tail)
    const src = logLines.length > 0 ? logLines[logLines.length - 1] : (tailLines.length > 0 ? tailLines[tailLines.length - 1] : '');
    const latestClean = src.replace(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} /, '');
    const latestShort = latestClean.length > 120 ? latestClean.slice(0, 120) + '…' : latestClean;
    if(latestWrap){
      latestWrap.textContent = latestShort ? '▶ ' + latestShort : '';
      latestWrap.dataset.tip = latestClean;
      latestWrap.classList.toggle('hidden', !latestShort);
    }
  } else {
    // Open: hide latest line (avoid duplication with log viewer)
    if(latestWrap) latestWrap.classList.add('hidden');
  }
  // If log viewer is open, refresh its content
  if(logOpen){
    const wasScrollBottom = (logEl.scrollTop + logEl.clientHeight) >= logEl.scrollHeight - 5;
    // Prefer scheduler summary (log_lines); fall back to app.log tail
    const lines = logLines.length > 0 ? logLines : tailLines;
    logEl.innerHTML = lines.map(l=>`<div class="mb2 break-all">${escLogLine(l)}</div>`).join('');
    if(wasScrollBottom) logEl.scrollTop = logEl.scrollHeight;
  }
}
// Poll app.log for new lines related to this source_id
function _startSingleLogTail(sid){
  if(_singleCollTimer){clearInterval(_singleCollTimer);_singleCollTimer=null;}
  const tick = async () => {
    try {
      // 1) Update phase from collect-status
      const r = await api('/system/products/0/collect-status');
      if(!r || !r.data) return;
      const s = r.data;
      // 2) Get tail lines from app.log（共用 log_viewer 的请求封装）
      let tailLines = await fetchLogTail({file:'app.log', lines:2000, sourceId:sid, sinceTs:_singleLogTailSince||''});
      // Bump cursor to newest line's timestamp (we want future polls to fetch
      // strictly newer lines; backend tail returns newest-first so [0] is newest).
      if(tailLines.length > 0){
        const newestLine = tailLines[0];
        const m = newestLine.match(/^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})/);
        if(m) _singleLogTailSince = m[1];
      }
      // Reverse for display: banner wants oldest-first ordering.
      s._tail_lines = tailLines.slice().reverse();
      // Decorate with caller-provided sid if state lost it
      if(!s.source_name) s.source_name = `sid=${s.source_id||sid}`;
      if(!s.source_id) s.source_id = sid;
      // Only render/update banner if active OR banner already exists (so user can close it).
      // This prevents showing a "sid=null" idle banner before collection actually starts.
      const existing = document.getElementById('single-collect-banner');
      if(s.active || existing){
        // _renderSingleBanner is idempotent — first render builds DOM, subsequent
        // calls update in-place. Both paths preserve #single-banner-log open state.
        _renderSingleBanner(s);
      }
      // 终态：做完最后一次渲染后立即停轮询，保留横幅让用户看结果、点 × 关闭
      if(!s.active && (s.phase === 'done' || s.phase === 'error' || s.phase === 'skipped')){
        clearInterval(_singleCollTimer); _singleCollTimer = null;
        return;
      }
      // 任务根本没启动：30 秒后停止轮询，避免永久每 2 秒拉 2000 行日志
      if(s.active){ _singleIdleSince = null; }
      else if(!_singleIdleSince){ _singleIdleSince = Date.now(); }
      else if(Date.now() - _singleIdleSince > 30000){
        clearInterval(_singleCollTimer); _singleCollTimer = null;
      }
    } catch(e) { /* swallow transient errors */ }
  };
  // Initial fetch + every 2s
  tick();
  _singleCollTimer = setInterval(tick, 2000);
}
function _hideSingleBanner(){
  _singleBannerDismissed = true;
  if(_singleCollTimer){clearInterval(_singleCollTimer);_singleCollTimer=null;}
  const b=document.getElementById('single-collect-banner'); if(b) b.remove();
}

async function handleSchedulerToggle(cb){
  if(!cb.checked){
    // 关闭调度器，先检查是否正在采集
    const sr=await api('/settings/scheduler');
    if(sr.data?.scheduler?.is_running){
      const ok=confirm('调度器正在采集中，现在关闭将中断本次采集。\n\n确定要关闭吗？');
      if(!ok){cb.checked=true;return;}
    }
  }
  // 保存并实时生效
  const d={scheduler_enabled:cb.checked?'1':'0'};
  const r=await api('/settings/config',{method:'PUT',body:JSON.stringify(d)});
  if(r.code===0){
    toast(cb.checked?'调度器已启用':'调度器已关闭', cb.checked?'success':'warn');
  }else{
    toast('保存失败','error');
    cb.checked=!cb.checked; // 还原
  }
}

function _validateAttachLimitInput(){
  const el=document.getElementById('cfg-attach');
  if(!el)return true;
  const v=parseInt(el.value,10);
  if(isNaN(v)||v<1||v>100){
    toast('附件上限需为 1–100 MB（超过 100 MB 的包禁止附加附件）','error');
    el.focus();
    return false;
  }
  return true;
}

async function forceStopAndSave(){
  if(!confirm('采集将被迫停止，是否继续？')) return;
  if(!_validateAttachLimitInput()) return;
  const d={scheduler_enabled:document.getElementById('cfg-scheduler-enabled').checked?'1':'0',collect_interval:document.getElementById('cfg-interval').value,collect_delay_min:document.getElementById('cfg-delay-min').value,collect_delay_max:document.getElementById('cfg-delay-max').value,attachment_max_mb:document.getElementById('cfg-attach').value,attachment_cache_enabled:document.getElementById('cfg-attach-cache-enabled').checked?'1':'0',attachment_cache_ttl_hours:document.getElementById('cfg-attach-cache-ttl').value,attachment_cache_max_mb:document.getElementById('cfg-attach-cache-max').value,quiet_hours_enabled:document.getElementById('cfg-quiet-enabled').checked?'1':'0',quiet_hours_start:document.getElementById('cfg-quiet-start').value,quiet_hours_end:document.getElementById('cfg-quiet-end').value,heartbeat_enabled:document.getElementById('cfg-heartbeat-enabled').checked?'1':'0',heartbeat_interval:document.getElementById('cfg-heartbeat').value,heartbeat_url:document.getElementById('cfg-heartbeat-url').value.trim()||'/update/listBvsV6/v/bvssys',channel_health_enabled:document.getElementById('cfg-channel-health').checked?'1':'0',release_watch_enabled:document.getElementById('cfg-release-watch').checked?'1':'0',
    pkg_track_limit:document.getElementById('cfg-pkg-track').value,
    snapshots_per_group:document.getElementById('cfg-snapshots-per-group').value,
    backup_interval_days:document.getElementById('cfg-backup-days').value,
    backup_keep_count:document.getElementById('cfg-backup-keep').value,
    email_global_hourly_limit:document.getElementById('cfg-email-global-h').value,
    email_global_daily_limit:document.getElementById('cfg-email-global-d').value,
    email_customer_hourly_limit:document.getElementById('cfg-email-cust-h').value,
    email_customer_daily_limit:document.getElementById('cfg-email-cust-d').value,
    ops_contact_name:document.getElementById('cfg-ops-name').value.trim(),
    ops_contact_email:document.getElementById('cfg-ops-email').value.trim(),
    ops_contact_phone:document.getElementById('cfg-ops-phone').value.trim(),
    vendor_base_url:document.getElementById('cfg-vendor-base').value.trim()};
  const hbFailEl=document.getElementById('cfg-hb-notify-failure'), hbOkEl=document.getElementById('cfg-hb-notify-success');
  if(hbFailEl) d.heartbeat_log_notify_on_failure=hbFailEl.checked?'1':'0';
  if(hbOkEl) d.heartbeat_log_notify_on_success=hbOkEl.checked?'1':'0';
  const r=await api('/settings/force-stop',{method:'POST',body:JSON.stringify(d)});
  await saveEventConfig();
  toast(r.code===0?'采集已停止，配置已保存':(r.message||'保存失败'),r.code===0?'success':'error');
  if(r.code===0) settings();
}

async function saveEventConfig(){
  // 共享事件配置保存逻辑(force-stop 和正常 saveSettings 都用)
  const eventEnabled=document.getElementById('cfg-event-enabled').checked;
  const eventChannel=document.getElementById('cfg-event-channel').value;
  const eventTypes=Array.from(document.querySelectorAll('.cfg-event-type:checked')).map(cb=>cb.value);
  await api('/settings/event-config',{method:'PUT',body:JSON.stringify({
    enabled:eventEnabled,
    channel_id:eventChannel?parseInt(eventChannel):null,
    event_types:eventTypes
  })});
}

function editHeartbeatUrl(){
  const inp=document.getElementById('cfg-heartbeat-url');
  const btn=document.getElementById('cfg-heartbeat-url-edit');
  if(!inp){console.warn('[editHeartbeatUrl] input#cfg-heartbeat-url not found');return;}
  if(!btn){console.warn('[editHeartbeatUrl] button#cfg-heartbeat-url-edit not found');return;}
  if(!inp.readOnly){return;} // 已在编辑模式,无操作
  confirmAct(
    '修改预检 URL 会影响 Session 状态判断\n\n该 URL 用于采集前/主动心跳快速探测 Session 状态:\n• 错配会导致"过期/污染"漏报或误报\n• 默认值 /update/listBvsV6/v/bvssys 是 NSFOCUS 设备验证过的端点\n• 必须是返回 v2 升级包列表的轻量 GET 接口\n\n确认要编辑吗?',
    async()=>{
      inp.readOnly=false;
      inp.classList.remove('bg-subtle');
      inp.focus();inp.select();
      btn.textContent='🔒 锁定';
      btn.onclick=lockHeartbeatUrl;
      toast('已进入编辑模式,改完点"保存配置"提交','info');
    },
    'edit',
    '确认编辑',
    true,
    '',
    'warn'
  );
}
function lockHeartbeatUrl(){
  const inp=document.getElementById('cfg-heartbeat-url');
  const btn=document.getElementById('cfg-heartbeat-url-edit');
  inp.readOnly=true;
  inp.value=inp.defaultValue; // 还原成进入编辑前的值,避免误存
  inp.classList.add('bg-subtle');
  btn.textContent='✏️ 编辑';
  btn.onclick=editHeartbeatUrl;
  toast('已锁定,改动已撤销','info');
}

async function saveSettings(){
  if(!_validateAttachLimitInput()) return;
  const d={scheduler_enabled:document.getElementById('cfg-scheduler-enabled').checked?'1':'0',collect_interval:document.getElementById('cfg-interval').value,collect_delay_min:document.getElementById('cfg-delay-min').value,collect_delay_max:document.getElementById('cfg-delay-max').value,attachment_max_mb:document.getElementById('cfg-attach').value,attachment_cache_enabled:document.getElementById('cfg-attach-cache-enabled').checked?'1':'0',attachment_cache_ttl_hours:document.getElementById('cfg-attach-cache-ttl').value,attachment_cache_max_mb:document.getElementById('cfg-attach-cache-max').value,quiet_hours_enabled:document.getElementById('cfg-quiet-enabled').checked?'1':'0',quiet_hours_start:document.getElementById('cfg-quiet-start').value,quiet_hours_end:document.getElementById('cfg-quiet-end').value,heartbeat_enabled:document.getElementById('cfg-heartbeat-enabled').checked?'1':'0',heartbeat_interval:document.getElementById('cfg-heartbeat').value,heartbeat_url:document.getElementById('cfg-heartbeat-url').value.trim()||'/update/listBvsV6/v/bvssys',channel_health_enabled:document.getElementById('cfg-channel-health').checked?'1':'0',release_watch_enabled:document.getElementById('cfg-release-watch').checked?'1':'0',
    pkg_track_limit:document.getElementById('cfg-pkg-track').value,
    snapshots_per_group:document.getElementById('cfg-snapshots-per-group').value,
    backup_interval_days:document.getElementById('cfg-backup-days').value,
    backup_keep_count:document.getElementById('cfg-backup-keep').value,
    email_global_hourly_limit:document.getElementById('cfg-email-global-h').value,
    email_global_daily_limit:document.getElementById('cfg-email-global-d').value,
    email_customer_hourly_limit:document.getElementById('cfg-email-cust-h').value,
    email_customer_daily_limit:document.getElementById('cfg-email-cust-d').value,
    ops_contact_name:document.getElementById('cfg-ops-name').value.trim(),
    ops_contact_email:document.getElementById('cfg-ops-email').value.trim(),
    ops_contact_phone:document.getElementById('cfg-ops-phone').value.trim(),
    vendor_base_url:document.getElementById('cfg-vendor-base').value.trim()};
  const r=await api('/settings/config',{method:'PUT',body:JSON.stringify(d)});

  await saveEventConfig();

  toast(r.code===0?'配置已保存':(r.message||'保存失败'),r.code===0?'success':'error');
  if(r.code===0)_settingsSaved();
}

// ── Manual Collect ──
let _collectPollTimer=null;
let _collectRunning=false;
async function triggerCollect(){
  if(_collectRunning){toast('⚠️ 采集正在进行中，请等待完成后再操作','warn');return;}
  try{
    const sR=await api('/settings/scheduler');
    if(sR.data?.is_running){_collectRunning=true;startCollectBannerPoll();toast('⚠️ 采集正在进行中，请等待完成后再操作','warn');return;}
  }catch(e){}
  confirmAct('确认立即触发一次增量采集？', startCollect, 'refresh', '确认采集', false);
}
async function triggerFullCollect(){
  if(_collectRunning){toast('⚠️ 采集正在进行中，请等待完成后再操作','warn');return;}
  try{
    const sR=await api('/settings/scheduler');
    if(sR.data?.is_running){_collectRunning=true;startCollectBannerPoll();toast('⚠️ 采集正在进行中，请等待完成后再操作','warn');return;}
  }catch(e){}
  confirmAct('确认立即触发一次全量采集？会重新抓取全部产品的全部升级包，耗时约 25 分钟，采集期间请勿重复触发。', ()=>startCollect('full'), 'search', '开始全量采集', false, '', 'warn');
}
async function startCollect(mode='quick'){
  // 2026-08-21: 改用底部悬浮 banner, 不用 dashRunningBar (已删除 DOM)
  // 立即显示 "launching" 状态, 后续由全局轮询持续更新
  _showCollectBanner({phase: 'init', products_done: 0, products_total: 0, started_at: new Date().toISOString().slice(0, 19)});
  const r=await api('/system/collect',{method:'POST',body:JSON.stringify({mode})});
  if(r.code===409){_collectRunning=true;startCollectBannerPoll();toast('采集正在进行中','warn');return;}
  if(r.code!==0){_collectRunning=false;_hideCollectBanner();toast(r.message,'error');return;}
  _collectRunning=true;
  // 全局独立轮询,不管用户切到哪个页面 banner 都持续更新；终态会自动解锁
  startCollectBannerPoll();
}
function showCollectProgress(){
  // Remove existing modal if any
  const old=document.getElementById('collectModal');if(old)old.remove();
  document.getElementById('app').insertAdjacentHTML('beforeend',`
    <div class="overlay-999" id="collectModal" data-on-click="closeCollectModal" data-self>
      <div class="card modal-card-420" >
        <div class="card-hd">🔄 采集进度 <button class="btn btn-xs btn-outline ml-auto" data-on-click="closeCollectModal">✕ 关闭</button></div>
        <div class="card-bd" id="collectModalBody">
          <div class="ta-center py12"><div class="fs32 mb8">⏳</div><p class="fs13">加载进度...</p></div>
        </div>
      </div>
    </div>
  `);
  // Trigger a poll immediately
  pollProgress();
  // Ensure timer is running
  if(!_collectPollTimer)_collectPollTimer=setInterval(pollProgress,2000);
}
function closeCollectModal(){
  const m=document.getElementById('collectModal');if(m)m.remove();
  document.body.classList.remove('warning-open');
  if(_collectPollTimer){clearInterval(_collectPollTimer);_collectPollTimer=null;}
}
function _closeCollectAndObserve(){closeCollectModal();showPage('observability');}
function pollProgress(){
  const body=document.getElementById('collectModalBody');
  if(!body)return; // Modal closed, stop polling
  // Guard: if no collection is running on backend, clear timer and skip request
  if(!_collectRunning){if(_collectPollTimer){clearInterval(_collectPollTimer);_collectPollTimer=null;}return;}
  api('/system/collect/progress').then(pr=>{
    if(!pr.data){if(body)body.innerHTML='<p class="ta-center text-muted">无法获取进度</p>';return;}
    const p=pr.data.progress||{};
    // 2026-08-21: 同时调 _showCollectBanner,让底部悬浮卡片在仪表盘也可见
    if(p.phase){_showCollectBanner(p);}
    if(!p.active&&!p.phase){
      body.innerHTML='<p class="ta-center text-muted">当前无采集任务</p><button class="btn btn-sm btn-outline w-full mt12" data-on-click="closeCollectModal">关闭</button>';
      _collectRunning=false;
      _hideCollectBanner();
      if(_collectPollTimer){clearInterval(_collectPollTimer);_collectPollTimer=null;}
      return;
    }
    if(p.phase==='done'){_collectRunning=false;_hideCollectBanner();if(_collectPollTimer){clearInterval(_collectPollTimer);_collectPollTimer=null;}}
    let html='';
    if(p.phase==='collecting'){
      const pct=p.products_total?Math.round(p.products_done/p.products_total*100):0;
      html+=`<div class="mb12"><div class="progress-8"><div class="progress-8-fill" data-pct="${pct}"></div></div><div class="muted-11 mt4 ta-center">${p.products_done}/${p.products_total} 产品 (${pct}%)</div></div>`;
      html+=`<div class="fs13 ta-center mb4"><strong>📦 ${p.current_product||'...'}</strong></div>`;
      if(p.current_version)html+=`<div class="muted-11 ta-center">${p.current_version}</div>`;
      html+=`<div class="muted-10 ta-center mt4">已采集 ${p.items_collected||0} 项</div>`;
      html+=`<button class="btn btn-xs btn-outline mt10 w-full" data-on-click="closeCollectModal">后台运行</button>`;
    }else if(p.phase==='detecting'){
      html+=`<div class="empty-icon">🔍</div><p class="empty-text">正在检测变化...</p>`;
    }else if(p.phase==='notifying'){
      html+=`<div class="empty-icon">📨</div><p class="empty-text">正在推送通知...</p>`;
    }else if(p.phase==='done'){
      const ok=p.errors&&p.errors.length>0?'warn':'ok';
      html+=`<div class="empty-icon">${ok==='ok'?'✅':'⚠️'}</div>`;
      html+=`<p class="ta-center fs14 fw600">采集完成</p>`;
      html+=`<div class="grid2 mt10"><div class="stat green"><div class="num">${p.total_new||0}</div><div class="label">新增</div></div><div class="stat red"><div class="num">${p.total_rollback||0}</div><div class="label">回退</div></div></div>`;
      html+=`<p class="muted-11 mt6 ta-center">耗时 ${p.duration_s||0}秒 · ${p.items_collected||0}项</p>`;
      if(p.errors&&p.errors.length)html+=`<div class="mt8 fs11 text-danger">${p.errors.map(e=>'⚠️ '+e).join('<br>')}</div>`;
      html+=`<button class="btn btn-sm btn-primary w-full mt12" data-on-click="_closeCollectAndObserve">刷新仪表盘</button>`;
      _collectRunning=false;
      if(_collectPollTimer){clearInterval(_collectPollTimer);_collectPollTimer=null;}
    }
    if(html){body.innerHTML=html;_applyPctBars(body);}
  }).catch(()=>{});
}
// ── 全局独立轮询 ──
// 不依赖任何页面 DOM:只更新底部 banner 浮动卡片。
// 启动一次后,无论用户切到哪个页面 banner 都持续更新;采集完成自动停止。
// 用于仪表盘"立即采集"按钮 (banner 是全站可见的浮动卡片,轮询也应该是全局的)。
let _collectBannerPollTimer = null;
let _collectBannerPollRunning = false;
let _collectBannerHideTimer = null;
function _finishCollectBannerPoll(){
  if (_collectBannerPollTimer) { clearInterval(_collectBannerPollTimer); _collectBannerPollTimer = null; }
  _collectRunning = false;
}
function _scheduleCollectBannerHide(){
  if (_collectBannerHideTimer) clearTimeout(_collectBannerHideTimer);
  _collectBannerHideTimer = setTimeout(() => {
    _collectBannerHideTimer = null;
    _hideCollectBanner();
  }, 8000);  // 8 秒让用户看清完成状态，只排一次
}
async function pollCollectBannerGlobal(){
  if (_collectBannerPollRunning) return; // 防重叠
  _collectBannerPollRunning = true;
  try{
    const pr = await api('/system/collect/progress');
    if (!pr.data) return;
    const p = pr.data.progress || {};
    if (typeof _updateDataProgress === 'function') _updateDataProgress(p);
    // 单产品采集会同步写入全局 _progress：避免与单产品横幅同时弹出两个 fixed 卡片
    if (p.is_single) {
      _hideCollectBanner();
      if (p.active && !document.getElementById('single-collect-banner') && !_singleBannerDismissed) {
        showSingleCollectBanner(p.source_id || 0, p.current_product || '');
      }
      if (!p.active) _finishCollectBannerPoll();
      return;
    }
    if (!p.phase) {
      _hideCollectBanner();
      _finishCollectBannerPoll();
      return;
    }
    // 终态：只渲染一次终态卡，立即停止轮询并解锁按钮，8 秒后隐藏
    if (!p.active && (p.phase === 'done' || p.phase === 'error' || p.phase === 'cancelled')) {
      _showCollectBanner(p);
      _finishCollectBannerPoll();
      _scheduleCollectBannerHide();
      if (typeof _currentPage !== 'undefined' && _currentPage === 'data') dataPage();
      return;
    }
    if (p.active && _collectBannerHideTimer) {
      clearTimeout(_collectBannerHideTimer); _collectBannerHideTimer = null;
    }
    _showCollectBanner(p);
  } catch(e) {}
  finally { _collectBannerPollRunning = false; }
}
function startCollectBannerPoll(){
  if (_collectBannerPollTimer) return;
  _collectBannerPollTimer = setInterval(pollCollectBannerGlobal, 2000);
  pollCollectBannerGlobal();
}
function stopCollectBannerPoll(){
  if (_collectBannerPollTimer) { clearInterval(_collectBannerPollTimer); _collectBannerPollTimer = null; }
  if (_collectBannerHideTimer) { clearTimeout(_collectBannerHideTimer); _collectBannerHideTimer = null; }
  _collectRunning = false;
  _hideCollectBanner();
}
