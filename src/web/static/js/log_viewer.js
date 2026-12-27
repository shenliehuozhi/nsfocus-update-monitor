// 日志查看模块（独立于 collection.js）：文件选择、级别过滤、自动刷新、
// [EVT:] 标记渲染，以及单产品采集 banner 的日志 tail 共用同一套请求/转义逻辑。
const LOG_FILE_INFO = {
  'app.log': { label: '业务日志', desc: 'monitor.* 业务 logger 输出' },
  'service.log': { label: '服务输出', desc: 'systemd 捕获的 stdout' },
  'service_error.log': { label: '错误输出', desc: 'systemd 捕获的 stderr' },
  'access.log': { label: '访问日志', desc: '每个 HTTP 请求一行' },
  'audit.log': { label: '审计日志', desc: '登录与配置变更' },
  'heartbeat.log': { label: '心跳日志', desc: 'Session 心跳状态' },
  'log_scanner.log': { label: '兜底扫描', desc: 'log_scanner 自身日志' },
};
let _logTimer = null;
let _logDir = '';

function logFileBase(name){
  return String(name || '').replace(/\.gz$/, '').replace(/\.\d+$/, '');
}
function logFileInfo(name){
  return LOG_FILE_INFO[logFileBase(name)] || { label: '日志', desc: '' };
}
function logFileOptionLabel(name, sizeHuman){
  const base = logFileBase(name);
  const info = LOG_FILE_INFO[base] || { label: '日志' };
  const suffix = name === base ? '' : (String(name).endsWith('.gz') ? '（轮转·压缩）' : '（轮转备份）');
  return `${name} · ${info.label}${suffix}${sizeHuman ? ` (${sizeHuman})` : ''}`;
}
function escLogLine(line){
  return String(line).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}
function _logLineClass(line){
  if(line.includes('[ERROR]')) return 'log-lv-error';
  if(line.includes('[WARNING]')) return 'log-lv-warn';
  if(line.includes('[INFO]')) return 'log-lv-info';
  return 'log-lv-debug';
}
function logViewerLineHtml(line){
  const html = escLogLine(line).replace(/\[EVT:([a-z0-9_]+)\]/g,
    (_, code) => `<span class="log-ev" data-tip="已结构化上报（${code}），兜底扫描器会跳过此行">EVT:${code}</span>`);
  return `<span class="${_logLineClass(line)}">${html}</span>`;
}
function logViewerLinesHtml(lines){
  return (lines || []).map(logViewerLineHtml).join('\n');
}
async function fetchLogTail({ file = 'app.log', lines = 200, level = '', sourceId = '', sinceTs = '' } = {}){
  const params = new URLSearchParams({ file, lines: String(lines) });
  if(level) params.set('level', level);
  if(sourceId) params.set('source_id', String(sourceId));
  if(sinceTs) params.set('since_ts', sinceTs);
  const r = await api('/system/logs?' + params.toString());
  if(r && r.code !== 0) throw new Error(r.message || '加载失败');
  return (r && r.data && r.data.lines) || [];
}

// ── Debug Toggle ──
async function toggleDebug(){
  const lr = await api('/system/log-level');
  const cur = lr.data?.level || 'INFO';
  const next = cur === 'DEBUG' ? 'INFO' : 'DEBUG';
  const r = await api('/system/log-level', { method: 'POST', body: JSON.stringify({ level: next, auto_restore_minutes: 30 }) });
  if(r.code === 0) toast(r.message, 'success'); else toast(r.message, 'error');
}

// ── 事件与日志（事件与告警 + 系统日志）──
async function logs(){
  const _seq=_navSeq;
  _stopLogTimer();

  const [fR, lR] = await Promise.all([
    api('/system/log-files').catch(() => ({ data: { files: [] } })),
    api('/system/log-level').catch(() => ({ data: { level: 'INFO' } })),
  ]);
  const files = fR.data?.files || [], curLevel = lR.data?.level || 'INFO';
  _logDir = fR.data?.log_dir || '';

  let fOpts = files.map(f => `<option value="${escHtml(f.name)}">${escHtml(logFileOptionLabel(f.name, f.size_human || ''))}</option>`).join('');
  if(!fOpts) fOpts = '<option value="app.log">app.log · 业务日志</option><option value="access.log">access.log · 访问日志</option>';

  if(navStale(_seq)) return;
  _eventsState('eventsPage').offset = 0;
  document.getElementById('app').innerHTML = `
    <div class="card">
      <div class="card-hd">🗂 事件与日志
        <span class="ml8 muted-11-400" id="eventsPageCount"></span>
        <span class="muted-12 fw400" id="logsEventsNote">未读口径：CRITICAL / ERROR / WARNING</span>
        <div class="seg ml-auto" role="tablist">
          <button class="seg-btn-active" id="logsTabEvents" data-on-click="logsSwitchTab" data-args='${_dataArgs("events")}'>🔔 事件与告警</button>
          <button class="tab-flat" id="logsTabSys" data-on-click="logsSwitchTab" data-args='${_dataArgs("syslog")}'>📋 系统日志</button>
        </div>
      </div>
      <div id="logsPaneEvents">${eventsPageHtml()}</div>
      <div id="logsPaneSys" class="hidden">
        <div class="evt-tools-bar">
          <span class="text-muted">文件</span>
          <select id="logFile" class="sel-sm dd">${fOpts}</select>
          <span class="text-muted">级别</span>
          <select id="logLevel" class="sel-sm dd"><option value="" selected>全部</option><option value="DEBUG">DEBUG</option><option value="INFO">INFO</option><option value="WARNING">WARNING</option><option value="ERROR">ERROR</option></select>
          <span class="text-muted">行数</span>
          <select id="logLines" class="sel-sm dd"><option value="100">100</option><option value="200" selected>200</option><option value="500">500</option><option value="1000">1000</option></select>
          <button class="btn btn-xs btn-primary" data-on-click="loadLogs">查询</button>
          <button class="btn btn-xs btn-outline" id="logAutoBtn" data-on-click="toggleAutoRefresh">自动刷新</button>
          <span class="ml-auto muted-12 fw400">当前级别: <span class="badge badge-${curLevel === 'DEBUG' ? 'warn' : 'ok'}">${curLevel}</span>
            <button class="btn btn-xs ${curLevel === 'DEBUG' ? 'btn-danger' : 'btn-outline'} ml4" data-on-click="toggleDebug">${curLevel === 'DEBUG' ? '关闭调试' : '开启调试'}</button>
          </span>
        </div>
        <div class="card-bd">
          <div class="log-meta muted-12 fw400" id="logMeta">日志目录：<code>${escHtml(_logDir || '-')}</code></div>
          <div class="log-dark" id="logContent">
            点击「查询」加载日志...
          </div>
        </div>
      </div>
    </div>`;

  loadEventsPage();
}

function logsSwitchTab(tab){
  const evBtn = document.getElementById('logsTabEvents'), sysBtn = document.getElementById('logsTabSys');
  const evPane = document.getElementById('logsPaneEvents'), sysPane = document.getElementById('logsPaneSys');
  if(!evBtn || !sysBtn || !evPane || !sysPane) return;
  const showEvents = tab !== 'syslog';
  evBtn.className=showEvents?'seg-btn-active':'tab-flat';
  sysBtn.className=showEvents?'tab-flat':'seg-btn-active';
  const note = document.getElementById('logsEventsNote');
  if(note) note.classList.toggle('hidden', !showEvents);
  const count = document.getElementById('eventsPageCount');
  if(count) count.classList.toggle('hidden', !showEvents);
  evPane.classList.toggle('hidden', !showEvents);
  sysPane.classList.toggle('hidden', showEvents);
  if(showEvents){ _stopLogTimer(); loadEventsPage(); }
  else loadLogs();
}

function _stopLogTimer(){
  if(_logTimer){ clearInterval(_logTimer); _logTimer = null; }
  const btn = document.getElementById('logAutoBtn');
  if(btn){ btn.textContent = '自动刷新'; btn.classList.remove('btn-success'); btn.classList.add('btn-outline'); }
}

async function loadLogs(){
  const f = document.getElementById('logFile')?.value || 'app.log';
  const l = document.getElementById('logLevel')?.value || '';
  const n = document.getElementById('logLines')?.value || '200';
  const box = document.getElementById('logContent');
  if(!box) return;
  box.textContent = '加载中...';
  try{
    const lines = await fetchLogTail({ file: f, lines: n, level: l });
    if(lines.length) box.innerHTML = logViewerLinesHtml(lines);
    else box.textContent = '(无匹配日志)';
    const meta = document.getElementById('logMeta');
    if(meta){
      const info = logFileInfo(f);
      const rotated = logFileBase(f) !== f ? ' · 轮转备份' : '';
      meta.title = info.desc || '';
      meta.innerHTML = `日志目录：<code>${escHtml(_logDir || '-')}</code> · ${escHtml(f)}（${escHtml(info.label)}${rotated}）· 显示 ${lines.length} 行`;
    }
  }catch(e){
    box.textContent = '加载失败: ' + e.message;
  }
}

function toggleAutoRefresh(){
  const btn = document.getElementById('logAutoBtn');
  if(_logTimer){
    clearInterval(_logTimer); _logTimer = null;
    if(btn){ btn.textContent = '自动刷新'; btn.classList.remove('btn-success'); btn.classList.add('btn-outline'); }
  }else{
    _logTimer = setInterval(loadLogs, 5000);
    if(btn){ btn.textContent = '停止刷新'; btn.classList.remove('btn-outline'); btn.classList.add('btn-success'); }
  }
}

// 采集 banner 的「日志」入口调用：切到系统日志页并加载指定文件
async function openLogsPage(file){
  await logs();
  const sel = document.getElementById('logFile');
  if(sel && file && [...sel.options].some(o => o.value === file)) sel.value = file;
  // 先选中文件再切页签：logsSwitchTab 内部会按当前选择加载一次，避免先加载错文件再被覆盖
  logsSwitchTab('syslog');
  const box = document.getElementById('logContent');
  const t0 = Date.now();
  while(box && box.textContent.trim() === '加载中...' && Date.now() - t0 < 1500){
    await new Promise(r => setTimeout(r, 50));
  }
  if(box) box.scrollTop = box.scrollHeight;
}
