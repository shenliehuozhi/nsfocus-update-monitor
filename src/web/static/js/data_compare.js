// 采集数据页「并排对比」功能（v43b 自 data.js 拆出，控制单文件行数）：
// 上下文条「对比」按钮进入/退出对比模式（与「在线读取」同门槛：仅最末级节点可点），
// 勾选 2-4 个升级包并排对比描述信息。
// 在线读取项直接渲染；本地快照的描述/MD5/大小由 /snapshot/{id} 懒加载补全。
// 经典脚本，无构建；依赖 data.js / core.js 的全局函数（dataRenderRight/_dataFmtSize/escHtml 等）。
let _dataCmpMode = false; // 对比模式：点工具栏「对比」按钮后才显示勾选框（在线读取 / 本地数据两个视图通用）
let _dataCmpSel = new Map(); // 已勾选集合：在线视图 key=行下标(value=null)；本地视图 key=snapId(value=sid)
const DATA_CMP_MAX = 8; // 最多 8 个；列装不下时网格自动换行，不做横向滚动
function _dataOnlineKey(sid, chain) {
  return String(sid) + '|' + (chain || []).join('>');
}
// 对比条：仅对比模式下且有勾选时显示（dataCmpRefresh 原地刷新，不重绘列表避免滚动跳动）
function _dataCmpBarHtml() {
  const n = _dataCmpSel.size;
  if (!_dataCmpMode || !n) return '<div class="online-cmp-bar hidden" id="dataCmpBar"></div>';
  return `<div class="online-cmp-bar" id="dataCmpBar"><span>${icon('expand')}已选 ${n}/${DATA_CMP_MAX} 个升级包${n < 2 ? '（再勾选 1 个即可对比）' : ''}</span><span class="online-cmp-bar-acts"><button class="btn btn-xs btn-primary" data-on-click="dataCmpOpen" ${n < 2 ? 'disabled' : ''} data-tip="并排展示所选升级包的描述信息，方便逐项对照">并排对比</button><button class="btn btn-xs btn-outline" data-on-click="dataCmpClear">清空</button><button class="btn btn-xs btn-outline" data-on-click="dataCmpModeToggle" data-tip="退出对比模式，隐藏勾选框">退出对比</button></span></div>`;
}
function dataCmpModeToggle() {
  // 与「在线读取」同款门槛：只有最末级节点（或已在在线读取视图）才能进入对比模式
  if (!_dataSelectedIsLeaf && !_dataOnline) {
    toast('对比只支持最末级节点（升级包列表），请在左侧选择具体的升级包节点', 'warn');
    return;
  }
  _dataCmpMode = !_dataCmpMode;
  _dataCmpReset();
  dataCmpClose();
  // 上下文条「对比」按钮高亮随模式同步（上下文条不在 dataRenderRight 重绘范围内）
  const btn = document.getElementById('dataCmpModeBtn');
  if (btn) btn.classList.toggle('cmp-mode-on', _dataCmpMode);
  dataRenderRight(); // 按当前视图（在线/本地）重绘，勾选列随模式出现/消失
}
function dataCmpToggle(k, sid) {
  k = Number(k);
  if (_dataCmpSel.has(k)) {
    _dataCmpSel.delete(k);
  } else {
    if (_dataCmpSel.size >= DATA_CMP_MAX) {
      toast(`最多同时对比 ${DATA_CMP_MAX} 个升级包：描述都是长文本，列数太多反而看不清`, 'warn');
      dataCmpRefresh(); // 把浏览器已自动勾上的复选框同步回真实集合
      return;
    }
    _dataCmpSel.set(k, sid != null && sid !== '' ? Number(sid) : null);
  }
  dataCmpRefresh();
}
function dataCmpClear() {
  _dataCmpReset();
  dataCmpRefresh();
}
// 表头全选：把当前列表前 N 个（对比上限）加入/移出对比集（在线=行下标，本地=snapId+sid）
function dataCmpAll(checked) {
  const cbs = [...document.querySelectorAll('.online-cmp-cb[data-cmp-idx]')]
    .filter(cb => Number(cb.dataset.cmpIdx) >= 0)
    .slice(0, DATA_CMP_MAX);
  _dataCmpSel.clear();
  if (checked) {
    cbs.forEach(cb => {
      const k = Number(cb.dataset.cmpIdx);
      _dataCmpSel.set(k, cb.dataset.cmpSid != null && cb.dataset.cmpSid !== '' ? Number(cb.dataset.cmpSid) : null);
    });
    if (cbs.length >= DATA_CMP_MAX && document.querySelectorAll('.online-cmp-cb[data-cmp-idx]').length > DATA_CMP_MAX + 1) {
      toast(`对比上限 ${DATA_CMP_MAX} 个，已选前 ${DATA_CMP_MAX} 个`, 'warn');
    }
  }
  dataCmpRefresh();
}
// 原地刷新对比条与各行勾选框状态
function dataCmpRefresh() {
  const bar = document.getElementById('dataCmpBar');
  if (bar) bar.outerHTML = _dataCmpBarHtml();
  document.querySelectorAll('.online-cmp-cb[data-cmp-idx]').forEach(cb => {
    cb.checked = Number(cb.dataset.cmpIdx) >= 0 && _dataCmpSel.has(Number(cb.dataset.cmpIdx));
  });
}
// 勾选集只属于当前这份列表：换结果（重读/换节点/返回本地/清除选择）必须清空，
// 否则 key 会指向新列表里完全不同的升级包
function _dataCmpReset() {
  _dataCmpSel.clear();
}


// 对比列模板：在线项直接有全部字段；本地项描述/MD5/大小由懒加载接口补全（loading 占位）
function _dataCmpColHtml(c, snapId) {
  const idAttr = snapId != null ? ` id="cmp-desc-${snapId}"` : '';
  const sizeInner = `<span${snapId != null ? ` id="cmp-size-${snapId}"` : ''}>${escHtml(c.sizeTxt) || (snapId != null ? '…' : '—')}</span>`;
  const md5Inner = `<span class="detail-text"${snapId != null ? ` id="cmp-md5-${snapId}"` : ''}>${escHtml(c.md5) || (snapId != null ? '…' : '—')}</span>${c.md5 ? _snapCopyBtn(c.md5, 'MD5', '复制MD5') : ''}`;
  return `<div class="cmp-col">
    <div class="cmp-col-hd">
      <div class="cmp-col-name" data-tip="${escHtml(c.name || '')}">${escHtml(c.name || '')}</div>
      <div class="cmp-col-ver">${escHtml(c.ver || '')}</div>
    </div>
    <div class="cmp-col-meta">
      <span><em>大小</em>${sizeInner}</span>
      <span><em>发布</em>${escHtml(c.time) || '—'}</span>
      ${c.dlUrl ? `<a href="${escHtml(c.dlUrl)}" target="_blank" rel="noopener" download data-tip="从绿盟站点下载">下载</a>` : ''}
      <span class="cmp-col-md5" data-tip="${escHtml(c.md5 || '')}"><em>MD5</em>${md5Inner}</span>
    </div>
    <div class="cmp-col-desc"><span class="data-detail-k">描述</span><div class="cmp-desc-box"${idAttr}>${c.loading ? '加载中…' : (escHtml(c.desc) || '（无描述）')}</div></div>
  </div>`;
}

// 并排对比弹窗（最多 8 列，cmp-grid-auto 放不下自动换行铺满，无横向滚动）：
// 在线读取项直接渲染；本地快照的描述/MD5/大小并发调 /snapshot/{id} 补全。
// 复用 .modal-overlay（点击遮罩/ESC 关闭均由全局委托处理）。
function dataCmpOpen() {
  const keys = [..._dataCmpSel.keys()].sort((a, b) => a - b);
  if (keys.length < 2) { toast('请先勾选至少 2 个升级包', 'warn'); return; }
  const localPending = [];
  let cols;
  if (_dataOnline) {
    const items = _dataOnline.items || [];
    cols = keys.map(k => {
      const it = items[k];
      if (!it) return '';
      return _dataCmpColHtml({
        name: it.file_name, ver: it.version,
        sizeTxt: it.size ? _dataFmtSize(it.size) : '',
        time: String(it.published_at || '').replace('T', ' ').slice(0, 16),
        md5: it.md5 || '',
        desc: String(it.description || '').trim(),
        dlUrl: it.download_id ? (vendorBase() + '/update/downloads/id/' + encodeURIComponent(String(it.download_id))) : '',
      });
    }).join('');
  } else {
    cols = keys.map(k => {
      const snapId = Number(k);
      const sid = _dataCmpSel.get(k);
      const src = sid != null ? _dataAll[sid] : null;
      const snap = src && (src.snapshots || []).find(s => s.id === snapId);
      if (!snap) return '';
      localPending.push(snapId);
      return _dataCmpColHtml({
        name: snap.file_name, ver: snap.package_version,
        sizeTxt: '', time: fmtTZ(snap.published_at, true),
        md5: '', desc: '', loading: true,
        dlUrl: snap.download_id ? (vendorBase() + '/update/downloads/id/' + encodeURIComponent(String(snap.download_id))) : '',
      }, snapId);
    }).join('');
  }
  const m = document.createElement('div');
  m.className = 'modal-overlay online-cmp-overlay';
  m.setAttribute('data-on-click', 'dataCmpClose');
  m.setAttribute('data-self', '');
  m.innerHTML = `<div class="modal-box online-cmp-box">
    <div class="card-hd">${icon('expand')}升级包描述并排对比 <span class="muted-11 fw400">${keys.length} 个 · ${_dataOnline ? '在线' : '本地'}</span><button class="icon-btn ml-auto" data-on-click="dataCmpClose" data-tip="关闭 (Esc)">${icon('close')}</button></div>
    <div class="card-bd online-cmp-body"><div class="cmp-grid cmp-grid-auto">${cols}</div></div>
  </div>`;
  document.body.appendChild(m);
  // 本地视图：描述/MD5/大小是懒加载字段，这里并发补全到对应列
  localPending.forEach(snapId => {
    api('/snapshot/' + snapId).then(r => {
      if (r.code !== 0 || !r.data) throw new Error(r.message || '加载失败');
      const d = r.data;
      const descEl = document.getElementById('cmp-desc-' + snapId);
      if (descEl) descEl.textContent = d.description_raw || '（无描述）';
      const md5El = document.getElementById('cmp-md5-' + snapId);
      if (md5El) md5El.textContent = d.md5_hash || '—';
      const sizeEl = document.getElementById('cmp-size-' + snapId);
      if (sizeEl) sizeEl.textContent = d.file_size ? _dataFmtSize(d.file_size) : '—';
    }).catch(() => {
      const box = document.getElementById('cmp-desc-' + snapId);
      if (box) box.innerHTML = '<span class="text-danger">描述加载失败</span>';
    });
  });
}
function dataCmpClose() {
  const o = document.querySelector('.online-cmp-overlay');
  if (o) o.remove();
}
