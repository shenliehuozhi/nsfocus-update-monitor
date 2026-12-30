// 日志查看模块（独立于 collection.js）：文件分组、级别/关键字/排除筛选、
// 增量自动刷新、结构化表格（access/audit/heartbeat）、脱敏下载、[EVT:] 渲染，
// 以及单产品采集 banner 日志 tail 共用的请求/转义逻辑。
const LOG_FILE_INFO = {
  'app.log': { label: '业务日志', desc: 'monitor.* 业务 logger 输出' },
  'service.log': { label: '服务输出', desc: 'systemd 捕获的 stdout' },
  'service_error.log': { label: '错误输出', desc: 'systemd 捕获的 stderr' },
  'access.log': { label: '访问日志', desc: '每个 HTTP 请求一行（时间 IP 方法 路径 状态 耗时）' },
  'audit.log': { label: '审计日志', desc: '登录与配置变更' },
  'heartbeat.log': { label: '心跳日志', desc: 'Session 心跳状态' },
  'log_scanner.log': { label: '兜底扫描', desc: 'log_scanner 自身日志' },
};
const LOG_EVT_INFO = {
  session_expired: 'Session 过期结构化上报',
  session_failover: 'Full 采集 Session 切换/轮换',
  all_sessions_expired: '全部 Session 过期',
  diff_session_expired: 'DIFF 采集 Session 过期',
  session_expired_notified: 'Session 过期通知已发送',
  event_reporter: '日志异常事件上报器自身日志',
  bridge_net: '写入时捕获的网络错误',
  bridge_auth: '写入时捕获的认证错误',
  bridge_sys: '写入时捕获的系统错误',
  bridge_collect: '写入时捕获的采集错误',
};
let _logTimer = null;
let _logDebugTimer = null;
let _eventsPageTimer = null;
let _logDir = '';
let _logLines = [];
let _logFile = 'app.log';
let _logSig = '';
let _logLastTs = '';
let _logExpanded = new Set();
let _logViewMode = 'auto';
let _logPendingNew = 0;
let _logLoading = false;
let _logReqSeq = 0;
let _logFontSize = 12;
let _logNoWrap = false;
let _logDebug = { level: 'INFO', deadline: 0 };

try {
  const savedFont = parseInt(localStorage.getItem('log_font_size') || '12', 10);
  if (savedFont >= 10 && savedFont <= 20) _logFontSize = savedFont;
} catch (_) { /* localStorage unavailable */ }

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
  // 去掉 NUL / 其它控制字符（历史日志崩溃残留），避免表格与文本视图出现空白乱码行
  // eslint-disable-next-line no-control-regex
  return String(line).replace(/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/g, '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}
function _logLineClass(line){
  if(line.includes('[ERROR]')) return 'log-lv-error';
  if(line.includes('[WARNING]')) return 'log-lv-warn';
  if(line.includes('[INFO]')) return 'log-lv-info';
  return 'log-lv-debug';
}
function _logHighlightEscaped(escaped, term){
  const t = String(term || '').trim();
  if (!t) return escaped;
  const needle = escLogLine(t).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  try {
    return escaped.replace(new RegExp(needle, 'gi'), m => `<mark class="log-hit">${m}</mark>`);
  } catch (_) {
    return escaped;
  }
}
function _logLineContentHtml(line, term){
  let out = '';
  let last = 0;
  const evtRe = /\[EVT:([a-z0-9_]+)\]/g;
  let m;
  while ((m = evtRe.exec(line))) {
    out += _logHighlightEscaped(escLogLine(line.slice(last, m.index)), term);
    const code = m[1];
    const desc = LOG_EVT_INFO[code] || '已结构化上报';
    out += `<span class="log-ev" data-tip="${escHtml(`已结构化上报（${code}）：${desc}；兜底扫描器会跳过此行`)}">EVT:${code}</span>`;
    last = evtRe.lastIndex;
  }
  out += _logHighlightEscaped(escLogLine(line.slice(last)), term);
  return out;
}
function logViewerLineHtml(line, idx, term){
  const expanded = _logExpanded.has(idx);
  const tooLong = line.length > 3000 && !expanded;
  const body = _logLineContentHtml(tooLong ? line.slice(0, 3000) : line, term);
  const more = tooLong
    ? `<span class="log-more" data-on-click="logExpandLine" data-stop data-args='${_dataArgs(idx)}'> … 展开完整行（共 ${line.length} 字符）</span>`
    : '';
  return `<div class="log-line" data-on-click="logCopyLine" data-args='${_dataArgs(idx)}' data-tip="点击复制该行"><span class="${_logLineClass(line)}">${body}${more}</span></div>`;
}
// ── Standard log line formatting (app.log / log_scanner.log) ──
const LOG_FMT_RE = /^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})(?:[.,]\d{1,6})?\s+\[(DEBUG|INFO|WARNING|ERROR|CRITICAL)\]\s+([A-Za-z0-9_.-]+):\s?([\s\S]*)$/;
function _logSupportsFormat(file){
  const base = logFileBase(file);
  return base === 'app.log' || base === 'log_scanner.log';
}
function _logUseFormattedView(){
  return _logSupportsFormat(_logFile) && _logViewMode !== 'text';
}
function _logLevelTone(level){
  if(level === 'ERROR' || level === 'CRITICAL') return 'err';
  if(level === 'WARNING') return 'warn';
  if(level === 'DEBUG') return 'debug';
  return 'info';
}
function _logFmtLineHtml(line, idx, term){
  const m = String(line).match(LOG_FMT_RE);
  if(!m){
    return `<div class="log-line log-fmt-raw" data-on-click="logCopyLine" data-args='${_dataArgs(idx)}' data-tip="点击复制该行"><span class="${_logLineClass(line)}">${_logLineContentHtml(line, term)}</span></div>`;
  }
  const date = m[1], time = m[2], level = m[3], mod = m[4], msg = m[5];
  const tone = _logLevelTone(level);
  const expanded = _logExpanded.has(idx);
  let msgShown = msg;
  let more = '';
  if(line.length > 3000 && !expanded){
    const remain = Math.max(200, 3000 - (line.length - msg.length));
    msgShown = msg.slice(0, remain);
    more = `<span class="log-more" data-on-click="logExpandLine" data-stop data-args='${_dataArgs(idx)}'> … 展开完整行（共 ${line.length} 字符）</span>`;
  }
  const dateHtml = _logHighlightEscaped(escLogLine(date), term);
  const timeHtml = _logHighlightEscaped(escLogLine(time), term);
  const modHtml = _logHighlightEscaped(escLogLine(mod), term);
  const msgHtml = _logLineContentHtml(msgShown, term) + more;
  return `<div class="log-line log-fmt log-fmt-${tone}" data-on-click="logCopyLine" data-args='${_dataArgs(idx)}' data-tip="点击复制该行">`
    + `<span class="log-fmt-ts"><span class="log-fmt-date">${dateHtml}</span> <span class="log-fmt-time">${timeHtml}</span></span>`
    + `<span class="log-fmt-lv log-fmt-lv-${tone}">${escHtml(level)}</span>`
    + `<span class="log-fmt-mod" data-tip="${escHtml(mod)}">${modHtml}</span>`
    + `<span class="log-fmt-msg">${msgHtml}</span>`
    + '</div>';
}
function _logLinesHtmlFromRaw(lines, start, term){
  return (lines || []).map((line, i) => logViewerLineHtml(line, start + i, term)).join('');
}
function _logLinesHtml(lines, start, term){
  if(_logUseFormattedView()){
    return (lines || []).map((line, i) => _logFmtLineHtml(line, start + i, term || '')).join('');
  }
  return _logLinesHtmlFromRaw(lines, start, term);
}
function logViewerLinesHtml(lines, term){
  return (lines || []).map((line, i) => logViewerLineHtml(line, i, term || '')).join('');
}

// ── Structured table views (access.log / audit.log / heartbeat.log) ──
function _logIsStructuredFile(file){
  const base = logFileBase(file);
  return base === 'access.log' || base === 'audit.log' || base === 'heartbeat.log';
}
function _logTd(value, term, cls){
  const html = _logHighlightEscaped(escLogLine(value === undefined || value === null || value === '' ? '—' : String(value)), term);
  return `<td${cls ? ` class="${cls}"` : ''}>${html}</td>`;
}
function _logRawRow(line, cols, term){
  const html = escLogLine(line).trim()
    ? _logLineContentHtml(line, term)
    : '<span class="log-more">（含不可见控制字符的损坏行）</span>';
  return `<tr><td colspan="${cols}" class="log-raw-cell">${html}</td></tr>`;
}
function _logAccessTable(lines, term){
  const re = /^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\s+(\S+)\s+(\S+)\s+(\S+)\s+(\d{3})\s+(\d+)ms\s*$/;
  const rows = lines.map(line => {
    const m = line.match(re);
    if (!m) return _logRawRow(line, 6, term);
    const st = parseInt(m[5], 10);
    const tone = st >= 500 ? 'err' : (st >= 400 ? 'warn' : (st >= 300 ? 'info' : 'ok'));
    return `<tr>
      ${_logTd(m[1], term, 'log-nowrap-cell')}
      ${_logTd(m[2], term)}
      ${_logTd(m[3], term)}
      ${_logTd(m[4], term, 'log-path-cell')}
      <td><span class="log-st log-st-${tone}">${escHtml(m[5])}</span></td>
      ${_logTd(m[6] + ' ms', term, 'log-num-cell')}
    </tr>`;
  }).join('');
  return `<table class="log-table"><thead><tr>
    <th>时间</th><th>IP</th><th>方法</th><th>路径</th><th>状态码</th><th>耗时</th>
  </tr></thead><tbody>${rows}</tbody></table>`;
}
function _logHeartbeatTable(lines, term){
  // 新格式：2026-12-27 18:16:28 [INFO] heartbeat: sid=21 | collect | standard | 正常 | 381ms | ...
  // 旧格式：2026-06-11 23:14:52 UTC | sid=14 | collect | standard | 正常 | 0ms | pre-flight OK
  const reNew = /^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\s+\[[^\]]+\]\s+heartbeat:\s*(.*)$/;
  const reOld = /^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})(?:\s+UTC)?\s+\|\s*(.*)$/;
  const toneMap = { '正常': 'ok', '过期': 'warn', '污染': 'err', '错误': 'err' };
  const rows = lines.map(line => {
    const m = line.match(reNew) || line.match(reOld);
    if (!m) return _logRawRow(line, 7, term);
    const parts = m[2].split('|').map(s => s.trim());
    if (parts.length < 5) return _logRawRow(line, 7, term);
    const sid = parts[0].replace(/^sid=/, '');
    const state = parts[3];
    const tone = toneMap[state] || 'info';
    const detail = parts.slice(5).join(' | ');
    return `<tr>
      ${_logTd(m[1], term, 'log-nowrap-cell')}
      ${_logTd(sid, term, 'log-num-cell')}
      ${_logTd(parts[1], term)}
      ${_logTd(parts[2], term)}
      <td><span class="log-st log-st-${tone}">${escLogLine(state)}</span></td>
      ${_logTd(parts[4], term, 'log-num-cell')}
      ${_logTd(detail, term)}
    </tr>`;
  }).join('');
  return `<table class="log-table"><thead><tr>
    <th>时间</th><th>sid</th><th>用途</th><th>模式</th><th>状态</th><th>耗时</th><th>详情</th>
  </tr></thead><tbody>${rows}</tbody></table>`;
}
function _logAuditTable(lines, term){
  // 新格式：2026-12-27 22:55:37 [INFO] audit: [login] user_id=1 ip=127.0.0.1 details={...}
  // 旧格式：2026-05-29T11:40:24 - [LOGIN] username=admin / user_id=1 ip=... details=...
  const reNew = /^(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})\s+\[[^\]]+\]\s+audit:\s*(.*)$/;
  const reOld = /^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})\s+-\s+\[([^\]]+)\]\s*(.*)$/;
  const rows = lines.map(line => {
    let ts, action, rest;
    const mn = line.match(reNew);
    if (mn) {
      ts = `${mn[1]} ${mn[2]}`;
      rest = mn[3];
      action = '—';
      const am = rest.match(/^\[([^\]]+)\]\s*(.*)$/);
      if (am) { action = am[1]; rest = am[2]; }
    } else {
      const mo = line.match(reOld);
      if (!mo) return _logRawRow(line, 5, term);
      ts = `${mo[1]} ${mo[2]}`;
      action = mo[3];
      rest = mo[4];
    }
    const uid = (rest.match(/user_id=(\S+)/) || [])[1] || '';
    const ip = (rest.match(/\bip=(\S+)/) || [])[1] || '';
    const di = rest.indexOf('details=');
    const details = di >= 0 ? rest.slice(di + 8) : rest;
    return `<tr>
      ${_logTd(ts, term, 'log-nowrap-cell')}
      <td><span class="log-action">${escLogLine(action)}</span></td>
      ${_logTd(uid, term, 'log-num-cell')}
      ${_logTd(ip, term, 'log-nowrap-cell')}
      ${_logTd(details, term, 'log-path-cell')}
    </tr>`;
  }).join('');
  return `<table class="log-table"><thead><tr>
    <th>时间</th><th>动作</th><th>user_id</th><th>IP</th><th>详情</th>
  </tr></thead><tbody>${rows}</tbody></table>`;
}
function _logRenderTable(lines, file, term){
  const base = logFileBase(file);
  if (base === 'access.log') return _logAccessTable(lines, term);
  if (base === 'heartbeat.log') return _logHeartbeatTable(lines, term);
  if (base === 'audit.log') return _logAuditTable(lines, term);
  return '';
}

// ── Request helpers ──
async function fetchLogTailData({ file = 'app.log', lines = 200, level = '', sourceId = '', sinceTs = '', sinceInclusive = false, q = '', exclude = '', order = '', mask = true } = {}){
  const params = new URLSearchParams({ file, lines: String(lines) });
  if(level) params.set('level', level);
  if(sourceId) params.set('source_id', String(sourceId));
  if(sinceTs){
    params.set('since_ts', sinceTs);
    if(sinceInclusive) params.set('since_inclusive', '1');
  }
  if(q) params.set('q', q);
  if(exclude) params.set('exclude', exclude);
  if(order) params.set('order', order);
  if(mask === false) params.set('mask', '0');
  const r = await api('/system/logs?' + params.toString());
  if(r && r.code !== 0) throw new Error(r.message || '加载失败');
  return (r && r.data) || { lines: [] };
}
async function fetchLogTail(opts = {}){
  const d = await fetchLogTailData(opts);
  return d.lines || [];
}

// ── Debug Toggle + countdown ──
function _stopDebugTimer(){
  if(_logDebugTimer){ clearInterval(_logDebugTimer); _logDebugTimer = null; }
}
function _fmtCountdown(sec){
  const s = Math.max(0, Math.floor(sec));
  const m = Math.floor(s / 60);
  return String(m).padStart(2, '0') + ':' + String(s % 60).padStart(2, '0');
}
function _updateDebugCountdown(){
  const info = document.getElementById('logDebugInfo');
  if(!info) return;
  if(_logDebug.level !== 'DEBUG'){ info.textContent = ''; return; }
  if(!_logDebug.deadline){ info.textContent = 'DEBUG 已开启'; return; }
  const remain = Math.max(0, Math.round((_logDebug.deadline - Date.now()) / 1000));
  info.textContent = `DEBUG 已开启 · 剩余 ${_fmtCountdown(remain)} 自动恢复`;
  if(remain <= 0){
    _stopDebugTimer();
    _logDebug.level = 'INFO';
    _logDebug.deadline = 0;
    _applyLogLevelState({ level: 'INFO' });
  }
}
function _startDebugTimer(){
  _stopDebugTimer();
  _updateDebugCountdown();
  if(_logDebug.level === 'DEBUG' && _logDebug.deadline){
    _logDebugTimer = setInterval(_updateDebugCountdown, 1000);
  }
}
function _applyLogLevelState(data){
  const level = (data && data.level) || 'INFO';
  const secs = Number(data && data.seconds_remaining) || 0;
  _logDebug.level = level;
  let deadline = 0;
  if(level === 'DEBUG'){
    if(secs > 0) deadline = Date.now() + secs * 1000;
    else if(data && data.auto_restore_at){
      const ms = Date.parse(data.auto_restore_at);
      if(isFinite(ms)) deadline = ms;
    }
  }
  _logDebug.deadline = deadline;
  const badge = document.getElementById('logLevelBadge');
  if(badge){
    badge.textContent = level;
    badge.className = 'badge ' + (level === 'DEBUG' ? 'badge-warn' : 'badge-ok');
  }
  const btn = document.getElementById('logDebugBtn');
  if(btn){
    btn.textContent = level === 'DEBUG' ? '关闭调试' : '开启调试';
    btn.className = 'btn btn-xs ml4 ' + (level === 'DEBUG' ? 'btn-danger' : 'btn-outline');
  }
  _startDebugTimer();
}
async function toggleDebug(){
  const lr = await api('/system/log-level');
  const cur = lr.data?.level || 'INFO';
  const next = cur === 'DEBUG' ? 'INFO' : 'DEBUG';
  const r = await api('/system/log-level', { method: 'POST', body: JSON.stringify({ level: next, auto_restore_minutes: 30 }) });
  if(r.code === 0){
    _applyLogLevelState(r.data || { level: next });
    toast(r.message, 'success');
  }else{
    toast(r.message, 'error');
  }
}

// ── Copy / download / display controls ──
function _copyLogText(text){
  const fallback = () => {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand('copy'); } catch (_) {}
    ta.remove();
  };
  if(navigator.clipboard && navigator.clipboard.writeText){
    navigator.clipboard.writeText(text).then(() => toast('已复制', 'success')).catch(() => { fallback(); toast('已复制', 'success'); });
  }else{
    fallback();
    toast('已复制', 'success');
  }
}
function logCopyLine(idx){
  const line = _logLines[Number(idx)];
  if(line === undefined) return;
  _copyLogText(line);
}
function logCopyView(){
  if(!_logLines.length){ toast('当前没有可复制的日志', 'error'); return; }
  _copyLogText(_logLines.join('\n'));
}
function logExpandLine(idx){
  _logExpanded.add(Number(idx));
  const box = document.getElementById('logContent');
  const top = box ? box.scrollTop : 0;
  _renderLogContent();
  if(box) box.scrollTop = top;
}
function _logFilters(){
  return {
    file: document.getElementById('logFile')?.value || 'app.log',
    level: document.getElementById('logLevel')?.value || '',
    lines: document.getElementById('logLines')?.value || '200',
    q: (document.getElementById('logSearch')?.value || '').trim(),
    exclude: (document.getElementById('logExclude')?.value || '').trim(),
  };
}
function logDownload(view){
  const f = _logFilters();
  const p = new URLSearchParams({ file: f.file, lines: String(f.lines), order: 'asc' });
  if(f.level) p.set('level', f.level);
  if(f.q) p.set('q', f.q);
  if(f.exclude) p.set('exclude', f.exclude);
  const isView = Number(view) !== 0;
  if(isView) p.set('view', '1');
  const a = document.createElement('a');
  a.href = '/api/system/logs/download?' + p.toString();
  a.download = '';
  document.body.appendChild(a);
  a.click();
  a.remove();
  toast(isView ? '已开始下载当前筛选视图（脱敏）' : '已开始下载完整日志（脱敏）');
}
function logToggleView(){
  if(!_logIsStructuredFile(_logFile) && !_logSupportsFormat(_logFile)) return;
  _logViewMode = _logViewMode === 'text' ? 'auto' : 'text';
  const box = document.getElementById('logContent');
  const top = box ? box.scrollTop : 0;
  _syncLogToolbar();
  _renderLogContent();
  if(box) box.scrollTop = top;
}
function logToggleWrap(){
  _logNoWrap = !_logNoWrap;
  const box = document.getElementById('logContent');
  if(box) box.classList.toggle('log-nowrap', _logNoWrap);
  _syncLogToolbar();
}
function logFont(delta){
  _logFontSize = Math.max(10, Math.min(20, _logFontSize + Number(delta || 0)));
  try { localStorage.setItem('log_font_size', String(_logFontSize)); } catch (_) {}
  const box = document.getElementById('logContent');
  if(box) box.style.fontSize = _logFontSize + 'px';
}
function logToggleFullscreen(){
  const panel = document.getElementById('logsSysPanel');
  if(!panel) return;
  const on = panel.classList.toggle('log-fullscreen');
  const btn = document.getElementById('logFsBtn');
  if(btn) btn.textContent = on ? '✕ 退出全屏' : '⛶ 全屏';
  const box = document.getElementById('logContent');
  if(box && on) box.scrollTop = box.scrollHeight;
}
function logJumpBottom(){
  const box = document.getElementById('logContent');
  if(box) box.scrollTop = box.scrollHeight;
  _logPendingNew = 0;
  _setNewHint(false);
}
function _setNewHint(show){
  const el = document.getElementById('logNewHint');
  if(!el) return;
  if(show && _logPendingNew > 0){
    el.textContent = `↓ 有 ${_logPendingNew} 条新日志（点击回到底部）`;
    el.classList.remove('hidden');
  }else{
    el.classList.add('hidden');
  }
}
function _logIsAtBottom(box){
  return (box.scrollHeight - box.scrollTop - box.clientHeight) < 24;
}

// ── Rendering & metadata ──
function _logEmptyText(data){
  const f = _logFilters();
  if(f.q || f.exclude || f.level){
    const scanned = data && data.scanned !== undefined ? data.scanned : null;
    let msg = '无匹配日志';
    if(scanned !== null) msg = `最近扫描 ${scanned} 行未匹配到日志`;
    if(data && data.scan_limited) msg += '（已达扫描上限，请缩小关键字或增大行数）';
    return msg;
  }
  return '(暂无日志)';
}
function _logApplyDisplayClasses(){
  const box = document.getElementById('logContent');
  if(!box) return;
  box.classList.toggle('log-nowrap', _logNoWrap);
  box.style.fontSize = _logFontSize + 'px';
}
function _renderLogContent(data){
  const box = document.getElementById('logContent');
  if(!box) return;
  const f = _logFilters();
  if(!_logLines.length){
    box.className = 'log-dark';
    box.textContent = _logEmptyText(data);
    _logApplyDisplayClasses();
    return;
  }
  const useTable = _logIsStructuredFile(_logFile) && _logViewMode !== 'text';
  if(useTable){
    box.className = 'log-dark log-table-wrap';
    box.innerHTML = _logRenderTable(_logLines, _logFile, f.q);
  }else if(_logUseFormattedView()){
    box.className = 'log-dark log-fmt-wrap';
    box.innerHTML = _logLinesHtml(_logLines, 0, f.q);
  }else{
    box.className = 'log-dark';
    box.innerHTML = logViewerLinesHtml(_logLines, f.q);
  }
  _logApplyDisplayClasses();
}
function _updateLogMeta(data, incremental, added){
  const meta = document.getElementById('logMeta');
  if(!meta) return;
  const f = _logFilters();
  const info = logFileInfo(_logFile);
  const rotated = logFileBase(_logFile) !== _logFile ? ' · 轮转备份' : '';
  const parts = [
    `日志目录：<code>${escHtml(_logDir || '-')}</code>`,
    `${escHtml(_logFile)}（${escHtml(info.label)}${rotated}）`,
  ];
  if(f.level) parts.push(`级别 ${escHtml(f.level)}`);
  if(f.q) parts.push(`搜索「${escHtml(f.q)}」`);
  if(f.exclude) parts.push(`排除「${escHtml(f.exclude)}」`);
  if(data && !incremental && (f.q || f.exclude || f.level)){
    parts.push(`扫描 ${data.scanned || 0} 行 · 匹配 ${data.matched || 0} 行` + (data.scan_limited ? (data.matched ? '（已扫描到上限，更早日志可能还有匹配）' : '（已达扫描上限，可缩小关键字或增大行数）') : ''));
  }
  if(!_logLines.length){
    parts.push('无匹配');
  }else{
    parts.push(`已加载 ${_logLines.length} 行` + (incremental && added ? ` · 新增 ${added} 行` : ''));
  }
  meta.title = info.desc || '';
  meta.innerHTML = parts.join(' · ');
}
function _syncLogToolbar(){
  const viewBtn = document.getElementById('logViewBtn');
  if(viewBtn){
    const structured = _logIsStructuredFile(_logFile);
    const formattable = _logSupportsFormat(_logFile);
    viewBtn.classList.toggle('hidden', !(structured || formattable));
    if(structured){
      viewBtn.innerHTML = icon(_logViewMode === 'text' ? 'file' : 'list') + (_logViewMode === 'text' ? ' 文本视图' : ' 表格视图');
      viewBtn.title = '点击切换 文本 / 表格 视图';
    }else{
      viewBtn.textContent = _logViewMode === 'text' ? '📄 原文视图' : '✨ 格式化视图';
      viewBtn.title = '点击切换 原文 / 格式化 视图';
    }
  }
  const wrapBtn = document.getElementById('logWrapBtn');
  if(wrapBtn) wrapBtn.innerHTML = icon('refresh') + (_logNoWrap ? ' 自动换行：关' : ' 自动换行：开');
}
function _logLastTsOf(lines){
  for(let i = (lines || []).length - 1; i >= 0; i--){
    const m = String(lines[i]).match(/^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})/);
    if(m) return m[1];
  }
  return '';
}
function _logOverlap(oldLines, newLines){
  const maxK = Math.min(oldLines.length, newLines.length, 500);
  for(let k = maxK; k > 0; k--){
    if(oldLines[oldLines.length - k] !== newLines[0]) continue;
    let ok = true;
    for(let j = 1; j < k; j++){
      if(oldLines[oldLines.length - k + j] !== newLines[j]){ ok = false; break; }
    }
    if(ok) return k;
  }
  return 0;
}

// ── Event/Logs page ──
async function logs(){
  const _seq=_navSeq;
  _stopLogTimer();
  _stopDebugTimer();
  _stopEventsPageTimer();

  const [fR, lR] = await Promise.all([
    api('/system/log-files').catch(() => ({ data: { files: [] } })),
    api('/system/log-level').catch(() => ({ data: { level: 'INFO' } })),
  ]);
  const files = fR.data?.files || [], curLevel = lR.data?.level || 'INFO';
  _logDir = fR.data?.log_dir || '';
  _logLines = [];
  _logSig = '';
  _logLastTs = '';
  _logExpanded = new Set();
  _logPendingNew = 0;
  _logViewMode = 'auto';
  _logFile = files.some(f => f.name === 'app.log') ? 'app.log' : ((files[0] && files[0].name) || 'app.log');

  const optHtml = f => `<option value="${escHtml(f.name)}">${escHtml(logFileOptionLabel(f.name, f.size_human || ''))}</option>`;
  const activeFiles = files.filter(f => (f.kind || (logFileBase(f.name) === f.name ? 'active' : 'rotated')) === 'active');
  const rotatedFiles = files.filter(f => (f.kind || (logFileBase(f.name) === f.name ? 'active' : 'rotated')) !== 'active');
  let fOpts = '';
  if(activeFiles.length) fOpts += `<optgroup label="活跃日志">${activeFiles.map(optHtml).join('')}</optgroup>`;
  if(rotatedFiles.length) fOpts += `<optgroup label="轮转备份">${rotatedFiles.map(optHtml).join('')}</optgroup>`;
  if(!fOpts) fOpts = '<option value="app.log">app.log · 业务日志</option><option value="access.log">access.log · 访问日志</option>';

  if(navStale(_seq)) return;
  _eventsState('eventsPage').offset = 0;
  document.getElementById('app').innerHTML = `
    <div class="card">
      <div class="card-hd">${icon('file')}事件与日志
        <span class="ml8 muted-11-400" id="eventsPageCount"></span>
        <span class="muted-12 fw400 evt-note" id="logsEventsNote" data-tip="未读指未确认且未解决的事件；CRITICAL / ERROR / WARNING 会显示左侧色条提醒">未读 = 未确认且未解决</span>
        <div class="seg ml-auto" role="tablist">
          <button class="seg-btn-active" id="logsTabEvents" data-on-click="logsSwitchTab" data-args='${_dataArgs("events")}'>事件与告警</button>
          <button class="tab-flat" id="logsTabSys" data-on-click="logsSwitchTab" data-args='${_dataArgs("syslog")}'>系统日志</button>
        </div>
      </div>
      <div id="logsPaneEvents">${eventsPageHtml()}</div>
      <div id="logsPaneSys" class="hidden">
        <div class="log-view-panel" id="logsSysPanel">
          <div class="evt-tools-bar log-toolbar-main">
            <select id="logFile" class="sel-sm dd" data-on-change="logFileChanged" data-tip="日志文件" aria-label="日志文件">${fOpts}</select>
            <select id="logLevel" class="sel-sm dd" data-on-change="logFilterChanged" data-tip="日志级别" aria-label="日志级别"><option value="" selected>全部级别</option><option value="DEBUG">DEBUG</option><option value="INFO">INFO</option><option value="WARNING">WARNING</option><option value="ERROR">ERROR</option></select>
            <select id="logLines" class="sel-sm dd" data-on-change="logFilterChanged" data-tip="显示行数" aria-label="显示行数"><option value="100">100 行</option><option value="200" selected>200 行</option><option value="500">500 行</option><option value="1000">1000 行</option><option value="2000">2000 行</option></select>
            <input id="logSearch" class="input-sm log-search-input" placeholder="搜索关键字..." data-on-keydown="logSearchNow" data-key="Enter">
            <input id="logExclude" class="input-sm log-search-input" placeholder="排除词..." data-on-keydown="logSearchNow" data-key="Enter">
            <button class="btn btn-xs btn-primary" data-on-click="logSearchNow">查询</button>
            <button class="btn btn-xs btn-outline" id="logAutoBtn" data-on-click="toggleAutoRefresh">自动刷新</button>
          </div>
          <div class="log-subbar">
            <button id="logViewBtn" class="btn btn-xs btn-outline" data-on-click="logToggleView">${icon('list')} 表格视图</button>
            <button class="btn btn-xs btn-outline" data-on-click="logDownload" data-args='[1]' data-tip="下载当前筛选条件下的日志（自动脱敏）">${icon('download')} 当前视图</button>
            <button class="btn btn-xs btn-outline" data-on-click="logDownload" data-args='[0]' data-tip="下载完整日志文件（自动脱敏）">${icon('download')} 完整文件</button>
            <button class="btn btn-xs btn-outline" data-on-click="logCopyView">${icon('copy')} 复制视图</button>
            <button id="logFsBtn" class="btn btn-xs btn-outline" data-on-click="logToggleFullscreen">${icon('expand')} 全屏</button>
            <button id="logWrapBtn" class="btn btn-xs btn-outline" data-on-click="logToggleWrap">${icon('refresh')} 自动换行：开</button>
            <button class="btn btn-xs btn-outline" data-on-click="logFont" data-args='[-1]' data-tip="减小字号">A-</button>
            <button class="btn btn-xs btn-outline" data-on-click="logFont" data-args='[1]' data-tip="增大字号">A+</button>
            <span class="ml-auto muted-12 fw400 log-debug-state">当前级别: <span class="badge badge-${curLevel === 'DEBUG' ? 'warn' : 'ok'}" id="logLevelBadge">${curLevel}</span>
              <button class="btn btn-xs ${curLevel === 'DEBUG' ? 'btn-danger' : 'btn-outline'} ml4" id="logDebugBtn" data-on-click="toggleDebug">${curLevel === 'DEBUG' ? '关闭调试' : '开启调试'}</button>
              <span id="logDebugInfo" class="muted-11"></span>
            </span>
          </div>
          <div class="card-bd">
            <div class="log-meta muted-12 fw400" id="logMeta">日志目录：<code>${escHtml(_logDir || '-')}</code></div>
            <button id="logNewHint" class="log-new-hint hidden" data-on-click="logJumpBottom">有 0 条新日志 ↓</button>
            <div class="log-dark" id="logContent">
              点击「查询」加载日志...
            </div>
          </div>
        </div>
      </div>
    </div>`;

  _applyLogLevelState(lR.data || { level: curLevel });
  _syncLogToolbar();
  loadEventsPage();
  _startEventsPageTimer();
}

function _stopEventsPageTimer(){
  if(_eventsPageTimer){ clearInterval(_eventsPageTimer); _eventsPageTimer = null; }
}
function _startEventsPageTimer(){
  _stopEventsPageTimer();
  _eventsPageTimer = setInterval(() => {
    if(document.hidden) return;
    const pane = document.getElementById('logsPaneEvents');
    if(pane && !pane.classList.contains('hidden')) loadEventsPage();
  }, 30000);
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
  if(showEvents){ _stopLogTimer(); _stopDebugTimer(); _startEventsPageTimer(); loadEventsPage(); }
  else{ _stopEventsPageTimer(); _startDebugTimer(); loadLogs(); }
}

function _stopLogTimer(){
  if(_logTimer){ clearInterval(_logTimer); _logTimer = null; }
  const btn = document.getElementById('logAutoBtn');
  if(btn){ btn.textContent = '自动刷新'; btn.classList.remove('btn-success'); btn.classList.add('btn-outline'); }
}
function logFileChanged(){
  _logFile = document.getElementById('logFile')?.value || 'app.log';
  _logViewMode = 'auto';
  _syncLogToolbar();
  logSearchNow();
}
function logFilterChanged(){
  _syncLogToolbar();
  logSearchNow();
}
function logSearchNow(){
  _logSig = '';
  _logExpanded.clear();
  loadLogs();
}

async function loadLogs(opts){
  const incremental = !!(opts && opts.incremental === true);
  if(incremental && _logLoading) return;
  const f = _logFilters();
  const sig = [f.file, f.level, f.lines, f.q, f.exclude].join('\x1f');
  const box = document.getElementById('logContent');
  if(!box) return;
  const full = !incremental || sig !== _logSig || !_logLines.length || f.file !== _logFile;
  const seq = ++_logReqSeq;
  if(full){
    _logSig = sig;
    _logFile = f.file;
    _logLines = [];
    _logExpanded.clear();
    _logPendingNew = 0;
    _setNewHint(false);
    if(!incremental){
      box.className = 'log-dark';
      box.textContent = '加载中...';
    }
    try{
      const data = await fetchLogTailData({ file: f.file, lines: f.lines, level: f.level, q: f.q, exclude: f.exclude, order: 'asc' });
      if(seq !== _logReqSeq) return;
      _logLines = data.lines || [];
      _logLastTs = _logLastTsOf(_logLines);
      if(data.current_log_level){
        _applyLogLevelState({ level: data.current_log_level, seconds_remaining: data.seconds_remaining });
      }
      _renderLogContent(data);
      _updateLogMeta(data, false, 0);
      box.scrollTop = box.scrollHeight;
    }catch(e){
      if(seq === _logReqSeq){
        box.className = 'log-dark';
        box.textContent = '加载失败: ' + e.message;
      }
    }
    return;
  }

  // Incremental poll: append newly arrived lines without rebuilding the view.
  _logLoading = true;
  try{
    const data = await fetchLogTailData({
      file: f.file, lines: f.lines, level: f.level, q: f.q, exclude: f.exclude,
      order: 'asc', sinceTs: _logLastTs, sinceInclusive: true,
    });
    if(seq !== _logReqSeq) return;
    if(data.current_log_level && data.current_log_level !== _logDebug.level){
      _applyLogLevelState({ level: data.current_log_level, seconds_remaining: data.seconds_remaining });
    }
    const incoming = data.lines || [];
    if(!incoming.length){ _updateLogMeta(data, true, 0); return; }
    if((data.matched || 0) > incoming.length){
      _logLoading = false;
      return loadLogs();
    }
    const overlap = _logOverlap(_logLines, incoming);
    const fresh = incoming.slice(overlap);
    if(!fresh.length){ _updateLogMeta(data, true, 0); return; }
    if(_logLines.length + fresh.length > 5000){
      _logLoading = false;
      return loadLogs();
    }
    const wasBottom = _logIsAtBottom(box);
    const start = _logLines.length;
    _logLines = _logLines.concat(fresh);
    _logLastTs = _logLastTsOf(fresh) || _logLastTs;
    if(_logIsStructuredFile(_logFile) && _logViewMode !== 'text'){
      _renderLogContent(data);
    }else{
      box.insertAdjacentHTML('beforeend', _logLinesHtml(fresh, start, f.q));
    }
    if(wasBottom){
      box.scrollTop = box.scrollHeight;
      _logPendingNew = 0;
      _setNewHint(false);
    }else{
      _logPendingNew += fresh.length;
      _setNewHint(true);
    }
    _updateLogMeta(data, true, fresh.length);
  }catch(_){
    /* transient poll failures are ignored */
  }finally{
    if(seq === _logReqSeq) _logLoading = false;
  }
}

function toggleAutoRefresh(){
  const btn = document.getElementById('logAutoBtn');
  if(_logTimer){
    _stopLogTimer();
  }else{
    _logTimer = setInterval(() => {
      if(document.hidden) return;
      loadLogs({ incremental: true });
    }, 5000);
    if(btn){ btn.textContent = '停止刷新'; btn.classList.remove('btn-outline'); btn.classList.add('btn-success'); }
  }
}

// 采集 banner / 事件详情跳转调用：切到系统日志页并加载指定文件（可带搜索词）
async function openLogsPage(file, opts){
  opts = opts || {};
  await logs();
  const sel = document.getElementById('logFile');
  if(sel && file && [...sel.options].some(o => o.value === file)) sel.value = file;
  _logFile = (sel && sel.value) || file || 'app.log';
  if(opts.search){
    const inp = document.getElementById('logSearch');
    if(inp) inp.value = String(opts.search);
  }
  if(opts.exclude){
    const inp = document.getElementById('logExclude');
    if(inp) inp.value = String(opts.exclude);
  }
  _logViewMode = 'auto';
  _syncLogToolbar();
  // 先选中文件再切页签：logsSwitchTab 内部会按当前选择加载一次，避免先加载错文件再被覆盖
  logsSwitchTab('syslog');
  const box = document.getElementById('logContent');
  const t0 = Date.now();
  while(box && box.textContent.trim() === '加载中...' && Date.now() - t0 < 4000){
    await new Promise(r => setTimeout(r, 50));
  }
  await new Promise(r => setTimeout(r, 50));
  if(box) box.scrollTop = box.scrollHeight;
  if(opts.search && !_logLines.length){
    toast('未在该日志中匹配到对应内容，可切换文件或调整关键字');
  }
}
