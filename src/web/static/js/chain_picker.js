// 订阅规则 / 客户资产 · 链路径选择器
// 复用共享产品路径选择器 path_picker.js 的弹层与 .pp-* 层级树视觉语言：
// 产品分组 → 版本 / 系列层级分支 → 叶子路径行，支持筛选、多选与精确 / 含子级匹配。
// 选择结果仍为完整原始 chain（含产品名与列表壳层），保证后端前缀匹配语义不变。

function _cpTrim(s){
  return String(s || '').replace(/^[\s\-—_/·:：]+|[\s\-—_/·:：]+$/g, '');
}

function _cpRawTag(raw){
  const m = String(raw || '').match(/[（(]([^（）()]+)[）)]/);
  if (!m) return '';
  const t = m[1].trim();
  return t.length <= 24 ? t : '';
}

// 原始 chain[1] 列表壳层 → 分组分隔标签，用于把「标准升级包列表」与「信息技术应用创新列表」明显分开
function _cpShellLabel(shell, productName){
  const s = String(shell || '').trim();
  if (!s) return '';
  if (s.indexOf('信息技术应用创新') >= 0) return '信息技术应用创新系列';
  let rest = s;
  const prod = String(productName || '').trim();
  const bare = prod.replace(/[（(][^）)]*[）)]/g, '').replace(/列表$/, '').trim();
  if (prod && rest.indexOf(prod) >= 0) rest = rest.replace(prod, ' ');
  else if (bare && rest.indexOf(bare) >= 0) rest = rest.replace(bare, ' ');
  rest = _cpTrim(rest.replace(/(?:升级包)?列表$/, ''));
  return rest || '标准升级包列表';
}

// 原始 chain → 可读层级标签：去掉产品名段与「xxx列表」壳层段，
// 同时记录 origLen（原 chain 前缀长度），选中时仍取原始 chain 前缀。
function _cpCleanSegs(chain, productName){
  const segs = (chain || []).map(s => String(s || '').trim()).filter(Boolean);
  const prod = String(productName || '').trim();
  const prodBare = prod.replace(/[（(][^）)]*[）)]/g, '').replace(/列表$/, '').trim();
  const out = [];
  let scopeTag = '';
  for (let i = 0; i < segs.length; i++) {
    const raw = segs[i];
    const isLast = i === segs.length - 1;
    const ownTag = _cpRawTag(raw);
    const tag = raw.match(/\[([^\]]+)\]/);
    if (tag) {
      const t = tag[1].trim();
      if (t) out.push({origLen: i + 1, raw: raw, label: t, tag: ownTag || scopeTag});
      continue;
    }
    if (prod && raw === prod) {
      if (!scopeTag && ownTag) scopeTag = ownTag;
      continue;
    }
    let rest = raw;
    let stripped = false;
    if (prod && rest.indexOf(prod) >= 0) { rest = rest.replace(prod, ' '); stripped = true; }
    else if (prodBare && rest.indexOf(prodBare) >= 0) { rest = rest.replace(prodBare, ' '); stripped = true; }
    if (stripped) {
      rest = _cpTrim(rest.replace(/(?:升级包)?列表$/, ''));
      if (/^[（(][^）)]*[）)]$/.test(rest)) rest = '';
      else if (rest) rest = _cpTrim(rest.replace(/[（(][A-Za-z][A-Za-z0-9 _-]*[）)]/g, ' '));
    }
    rest = _cpTrim(rest.replace(/(?:升级包)?列表$/, ''));
    if (prodBare && rest === prodBare) rest = '';
    if (!rest) {
      if (!isLast) {
        if (ownTag) scopeTag = ownTag;
        continue;
      }
      rest = _cpTrim(raw);
      if (!rest) continue;
    }
    if (rest === '信息技术应用创新') rest = '信息技术应用创新系列';
    out.push({origLen: i + 1, raw: raw, label: rest, tag: ownTag || scopeTag});
  }
  return out;
}

function _cpPrettyChain(chain){
  const arr = (chain || []).map(s => String(s || '').trim()).filter(Boolean);
  if (!arr.length) return {prod: '', tail: ''};
  const prod = arr[0];
  if (arr.length === 1) return {prod: prod, tail: '全部路径（含子级）'};
  const labels = _cpCleanSegs(arr, prod).map(s => s.label);
  return {prod: prod, tail: labels.length ? labels.join(' › ') : arr.slice(1).join(' › ')};
}

function _cpBuildProductTree(paths, prodName){
  const root = {children: new Map(), label: '', raw: '', chain: [], pathCount: 0, isPath: false, url: ''};
  (paths || []).forEach(pth => {
    const chain = (pth && pth.chain) || [];
    if (!Array.isArray(chain) || chain.length < 2) return;
    const segs = _cpCleanSegs(chain, prodName);
    if (!segs.length) return;
    let node = root;
    root.pathCount++;
    segs.forEach((seg, idx) => {
      const origPrefix = chain.slice(0, seg.origLen);
      const key = JSON.stringify(origPrefix);
      let child = node.children.get(key);
      if (!child) {
        child = {
          key: key, label: seg.label, raw: seg.raw, tag: seg.tag || '',
          chain: origPrefix, children: new Map(), isPath: false, pathCount: 0, url: '',
          shell: String(chain[1] || ''),
        };
        node.children.set(key, child);
      }
      child.pathCount++;
      node = child;
      if (idx === segs.length - 1) {
        child.isPath = true;
        if (!child.url) child.url = String(pth.url || '');
      }
    });
  });
  _cpNameChildren(root);
  return root;
}

// 清洗后同一父级下出现同名分支时，用原始括号/壳层标签区分（如「标准版本（UTS）」）
function _cpNameChildren(node){
  const kids = [...node.children.values()];
  const counts = {};
  kids.forEach(c => { counts[c.label] = (counts[c.label] || 0) + 1; });
  kids.forEach(c => {
    c.disp = c.label;
    if (counts[c.label] > 1) {
      const tag = c.tag || _cpRawTag(c.raw);
      c.disp = tag ? `${c.label}（${tag}）` : (c.raw || c.label);
    }
    _cpNameChildren(c);
  });
}

function _cpBadgeText(total, selected){
  return selected ? `已选 ${selected} · ${total} 条路径` : `${total} 条路径`;
}

function _cpOptSearch(productName, labels, chain){
  return [productName].concat(labels).concat(chain).join(' ').toLowerCase();
}

function _cpNodeHtml(node, depth, productName, selectedSet, plain, parentLabels){
  const chainKey = JSON.stringify(node.chain);
  const sel = selectedSet.has(chainKey);
  const label = node.disp || node.label;
  const labels = parentLabels.concat([label]);
  const search = _cpOptSearch(productName, labels, node.chain) + (node.url ? ' ' + String(node.url).toLowerCase() : '');
  const pickText = plain ? '选取' : '精确';
  const hasChildren = node.children.size > 0;
  if (!hasChildren) {
    const meta = _ppLeafMeta(label);
    const urlHtml = node.url
      ? `<span class="pp-url" data-tip="${escHtml(node.url)}">${escHtml(node.url)}</span>`
      : '';
    return `<div class="pp-row cp-opt cp-depth${depth}${sel ? ' is-sel' : ''}" role="button" tabindex="0" data-cp-depth="${depth}" data-cp-chain="${escHtml(chainKey)}" data-cp-kind="leaf" data-cp-search="${escHtml(search)}">
      <span class="pp-ico ${meta.cls}">${icon(meta.ico)}</span>
      <span class="pp-main">
        <span class="pp-name">${escHtml(label)}</span>
        ${urlHtml}
      </span>
      <span class="cp-pick">${icon('check')} <span class="cp-pick-on">${pickText}</span><span class="cp-pick-sel">已选</span></span>
    </div>`;
  }
  const lv = Math.min(depth + 1, 3);
  const lvText = depth === 0 ? '一级' : depth === 1 ? '二级' : '三级';
  const lead = depth === 0 ? icon('folder') : '<span class="pp-bdot"></span>';
  const subText = plain ? '选取' : '含子级';
  const childHtml = [...node.children.values()]
    .map(c => _cpNodeHtml(c, depth + 1, productName, selectedSet, plain, labels))
    .join('');
  return `<div class="pp-branch cp-depth${depth}" data-cp-bkey="${escHtml(chainKey)}" data-cp-depth="${depth}">
    <div class="pp-branch-hd lv${lv} cp-opt${sel ? ' is-sel' : ''}" role="button" tabindex="0" aria-expanded="false" data-cp-depth="${depth}" data-cp-chain="${escHtml(chainKey)}" data-cp-kind="subtree" data-cp-search="${escHtml(search)}">
      <span class="cp-branch-arrow">▶</span>
      <span class="cp-branch-lead">${lead}</span>
      <span class="cp-lvl">${lvText}</span>
      <span class="pp-bname">${escHtml(label)}</span>
      <span class="cp-branch-n">${node.pathCount} 条</span>
      <span class="cp-pick" role="button" tabindex="0" aria-label="选中整个分支">${icon('check')} <span class="cp-pick-on">${subText}</span><span class="cp-pick-sel">已选</span></span>
    </div>
    <div class="pp-bsub hidden">${childHtml}</div>
  </div>`;
}

function _cpGroupHtml(sid, src, chains, plain, selectedSet){
  const paths = (src && src.package_type && src.package_type.paths) || [];
  const valid = paths.filter(p => Array.isArray(p.chain) && p.chain.length >= 2);
  if (!valid.length) return '';
  const prodName = String(src.name || src.display_name || sid);
  const rootName = String(valid[0].chain[0] || prodName);
  const tree = _cpBuildProductTree(valid, prodName);
  const total = tree.pathCount;
  const selectedCount = chains.filter(c => c && c.chain && String(c.chain[0] || '') === rootName).length;
  const open = !!(window._cpExpanded && window._cpExpanded.has(prodName));
  const rootChainKey = JSON.stringify([rootName]);
  const rootSel = selectedSet.has(rootChainKey);
  const allSearch = [prodName, '整个产品', '全部路径'].join(' ').toLowerCase();
  const kids = [...tree.children.values()];
  const treeHtml = [];
  let lastShell = null;
  kids.forEach(c => {
    const shell = c.shell || '';
    if (shell !== lastShell) {
      lastShell = shell;
      const shellLabel = _cpShellLabel(shell, prodName);
      if (shellLabel) treeHtml.push(`<div class="cp-shell-tag" data-cp-shell="${escHtml(shell)}">${escHtml(shellLabel)}</div>`);
    }
    treeHtml.push(_cpNodeHtml(c, 0, prodName, selectedSet, plain, []));
  });
  const allRow = `<div class="cp-all-row cp-opt${rootSel ? ' is-sel' : ''}" role="button" tabindex="0" data-cp-chain="${escHtml(rootChainKey)}" data-cp-kind="subtree" data-cp-search="${escHtml(allSearch)}">
    <span class="cp-all-ico">${icon('box')}</span>
    <span class="cp-all-txt">整个产品 · 全部路径</span>
    <span class="cp-all-n">${total} 条</span>
    <span class="cp-pick">${icon('check')} <span class="cp-pick-on">${plain ? '选取' : '含子级'}</span><span class="cp-pick-sel">已选</span></span>
  </div>`;
  return `<div class="pp-group" data-cp-product="${escHtml(prodName)}" data-cp-total="${total}">
    <div class="pp-group-hd is-toggle" role="button" tabindex="0" aria-expanded="${open ? 'true' : 'false'}">
      <span class="pp-prod-arrow${open ? ' open' : ''}">▶</span>
      ${icon('database')}
      <span class="pp-gname">${escHtml(prodName)}</span>
      <span class="pp-group-n">${_cpBadgeText(total, selectedCount)}</span>
    </div>
    <div class="pp-gbody${open ? '' : ' hidden'}">
      ${allRow}
      <div class="pp-tree cp-tree">${treeHtml.join('')}</div>
    </div>
  </div>`;
}

function _cpRightHtml(chains){
  const count = (chains || []).length;
  return `<div class="pp-chain-right-hd"><span>已选路径（${count}）</span><span class="muted-11">点击左侧路径行或按钮添加 / 取消</span></div>
    <div class="pp-chain-sel" id="chainSelList">${renderChainSelList(chains, window._chainSelPlain)}</div>`;
}

function renderChainSelList(chains, plain){
  if (!chains || chains.length === 0) {
    return '<div class="pp-chain-empty">未选择路径<br><span class="muted-11">展开左侧产品与分支，点击路径行或右侧按钮即可添加</span></div>';
  }
  return chains.map((c, i) => {
    const info = _cpPrettyChain(c.chain);
    const isLeaf = c.match !== 'subtree';
    const stale = !plain && isChainStale(c.chain, c.match);
    const matchHtml = plain ? '' : (isLeaf
      ? '<span class="match-badge match-leaf">精确</span>'
      : '<span class="match-badge match-sub">含子级</span>');
    const staleHtml = stale ? chainWarnBadge(c.chain, c.match) : '';
    const staleLine = stale ? '<div class="cp-sel-warn">路径已失效，建议移除后重新选择</div>' : '';
    return `<div class="cp-sel-item">
      <div class="cp-sel-top">
        <span class="cp-sel-prod" data-tip="${escHtml(info.prod)}">${escHtml(info.prod || '（未知产品）')}</span>
        ${matchHtml}${staleHtml}
        <button type="button" class="btn-x-plain-14" data-on-click="removeChainCond" data-args='${_dataArgs(i)}' aria-label="移除已选路径">×</button>
      </div>
      <div class="cp-sel-path">${escHtml(info.tail)}</div>
      ${staleLine}
    </div>`;
  }).join('');
}

function _cpSyncSelection(){
  const modal = document.getElementById('chainSelModal');
  if (!modal) return;
  const chains = window._chainSelChains || [];
  const selectedSet = new Set(chains.map(c => JSON.stringify(c.chain)));
  modal.querySelectorAll('.cp-opt').forEach(el => {
    let chain;
    try { chain = JSON.parse(el.getAttribute('data-cp-chain') || '[]'); } catch (e) { chain = null; }
    const sel = !!(chain && selectedSet.has(JSON.stringify(chain)));
    el.classList.toggle('is-sel', sel);
  });
  modal.querySelectorAll('.pp-group').forEach(grp => {
    const name = grp.getAttribute('data-cp-product') || '';
    const total = Number(grp.getAttribute('data-cp-total') || 0);
    const selected = chains.filter(c => c && c.chain && String(c.chain[0] || '') === name).length;
    const badge = grp.querySelector(':scope > .pp-group-hd .pp-group-n');
    if (badge) badge.textContent = _cpBadgeText(total, selected);
  });
  const right = modal.querySelector('#chainSelRight');
  if (right) right.innerHTML = _cpRightHtml(chains);
}

function _cpConflict(el){
  el.setAttribute('data-conflict', '1');
  setTimeout(() => { if (el && el.removeAttribute) el.removeAttribute('data-conflict'); }, 1800);
  if (typeof toast === 'function') toast('已选路径与当前节点存在父子包含关系，请先取消重叠项', 'warn');
}

function _cpPick(el){
  if (!el) return;
  let chain;
  try { chain = JSON.parse(el.getAttribute('data-cp-chain') || '[]') || []; } catch (e) { chain = []; }
  if (!chain.length) return;
  const match = el.getAttribute('data-cp-kind') === 'leaf' ? 'leaf' : 'subtree';
  const chainKey = JSON.stringify(chain);
  const list = window._chainSelChains || [];
  for (const existing of list) {
    const existKey = JSON.stringify(existing.chain);
    if (existKey === chainKey) continue;
    if (chain.length > existing.chain.length &&
        JSON.stringify(chain.slice(0, existing.chain.length)) === existKey) {
      _cpConflict(el);
      return;
    }
    if (existing.chain.length > chain.length &&
        JSON.stringify(existing.chain.slice(0, chain.length)) === chainKey) {
      _cpConflict(el);
      return;
    }
  }
  const idx = list.findIndex(c => JSON.stringify(c.chain) === chainKey);
  if (idx >= 0) list.splice(idx, 1);
  else list.push({chain: chain, match: match});
  _cpSyncSelection();
}

function _cpApplyExpand(){
  const modal = document.getElementById('chainSelModal');
  if (!modal) return;
  const expanded = window._cpExpanded || new Set();
  modal.querySelectorAll('#chainTreeBody .pp-group').forEach(grp => {
    const name = grp.getAttribute('data-cp-product') || '';
    const open = expanded.has(name);
    const bodyEl = grp.querySelector(':scope > .pp-gbody');
    const arrow = grp.querySelector(':scope > .pp-group-hd .pp-prod-arrow');
    const hd = grp.querySelector(':scope > .pp-group-hd');
    if (bodyEl) bodyEl.classList.toggle('hidden', !open);
    if (arrow) arrow.classList.toggle('open', open);
    if (hd) hd.setAttribute('aria-expanded', open ? 'true' : 'false');
  });
}

// 分支层级展开状态：默认全部收起，点击分支标题展开/收起；筛选时临时展开命中分支
function _cpApplyBranches(){
  const modal = document.getElementById('chainSelModal');
  if (!modal) return;
  const openSet = window._cpBranchOpen || new Set();
  modal.querySelectorAll('#chainTreeBody .pp-branch').forEach(branch => {
    const key = branch.getAttribute('data-cp-bkey') || '';
    const open = openSet.has(key);
    const hd = branch.querySelector(':scope > .pp-branch-hd');
    const sub = branch.querySelector(':scope > .pp-bsub');
    const arrow = hd ? hd.querySelector('.cp-branch-arrow') : null;
    if (sub) sub.classList.toggle('hidden', !open);
    if (arrow) arrow.classList.toggle('open', open);
    if (hd) hd.setAttribute('aria-expanded', open ? 'true' : 'false');
  });
}

// 打开弹层时自动展开已选路径所在的所有祖先分支，保证选中节点可见
function _cpRevealSelected(){
  const modal = document.getElementById('chainSelModal');
  if (!modal) return;
  if (!window._cpBranchOpen) window._cpBranchOpen = new Set();
  modal.querySelectorAll('#chainTreeBody .cp-opt.is-sel').forEach(el => {
    let p = el.parentElement;
    if (el.classList.contains('pp-branch-hd') && p) p = p.parentElement;
    while (p && p.id !== 'chainTreeBody') {
      if (p.classList && p.classList.contains('pp-branch')) {
        const key = p.getAttribute('data-cp-bkey');
        if (key) window._cpBranchOpen.add(key);
      }
      p = p.parentElement;
    }
  });
  _cpApplyBranches();
}

function _cpToggleBranch(hd){
  if (!hd) return;
  const branch = hd.closest('.pp-branch');
  if (!branch) return;
  const inputEl = document.getElementById('chainSelFilter');
  const kw = inputEl ? inputEl.value.trim() : '';
  const sub = branch.querySelector(':scope > .pp-bsub');
  const arrow = hd.querySelector('.cp-branch-arrow');
  // 筛选时只临时切换当前分支的显示，不改写手动展开状态
  if (kw) {
    const open = sub ? sub.classList.contains('hidden') : false;
    if (sub) sub.classList.toggle('hidden', !open);
    if (arrow) arrow.classList.toggle('open', open);
    hd.setAttribute('aria-expanded', open ? 'true' : 'false');
    return;
  }
  const key = branch.getAttribute('data-cp-bkey') || '';
  if (!window._cpBranchOpen) window._cpBranchOpen = new Set();
  if (window._cpBranchOpen.has(key)) window._cpBranchOpen.delete(key);
  else window._cpBranchOpen.add(key);
  _cpApplyBranches();
}

function _cpApplyFilter(){
  const modal = document.getElementById('chainSelModal');
  if (!modal) return;
  const inputEl = document.getElementById('chainSelFilter');
  const kw = inputEl ? inputEl.value.trim().toLowerCase() : '';
  let visibleGroups = 0;
  modal.querySelectorAll('#chainTreeBody .pp-group').forEach(grp => {
    const name = (grp.getAttribute('data-cp-product') || '').toLowerCase();
    const pMatch = !!kw && name.indexOf(kw) >= 0;
    grp.querySelectorAll('.pp-row.cp-opt, .cp-all-row.cp-opt').forEach(el => {
      const hit = !kw || pMatch || (el.getAttribute('data-cp-search') || '').indexOf(kw) >= 0;
      el.classList.toggle('hidden', !hit);
    });
    [...grp.querySelectorAll('.pp-branch')].reverse().forEach(b => {
      const childVisible = !!(kw && b.querySelector(':scope > .pp-bsub > .cp-opt:not(.hidden), :scope > .pp-bsub > .pp-branch:not(.hidden)'));
      const show = !kw || pMatch || childVisible;
      b.classList.toggle('hidden', !show);
      if (show && kw) {
        const hd = b.querySelector(':scope > .pp-branch-hd');
        const sub = b.querySelector(':scope > .pp-bsub');
        const arrow = hd ? hd.querySelector('.cp-branch-arrow') : null;
        if (sub) sub.classList.remove('hidden');
        if (arrow) arrow.classList.add('open');
        if (hd) hd.setAttribute('aria-expanded', 'true');
      }
    });
    grp.querySelectorAll('.cp-shell-tag').forEach(tag => {
      if (!kw || pMatch) { tag.classList.remove('hidden'); return; }
      let sib = tag.nextElementSibling;
      let hit = false;
      while (sib && !sib.classList.contains('cp-shell-tag')) {
        if ((sib.classList.contains('cp-opt') || sib.classList.contains('pp-branch')) && !sib.classList.contains('hidden')) { hit = true; break; }
        sib = sib.nextElementSibling;
      }
      tag.classList.toggle('hidden', !hit);
    });
    if (kw) {
      const hasLeafHit = !!grp.querySelector('.pp-row.cp-opt:not(.hidden), .cp-all-row.cp-opt:not(.hidden)');
      const show = pMatch || hasLeafHit;
      grp.classList.toggle('hidden', !show);
      if (show) {
        visibleGroups++;
        const bodyEl = grp.querySelector(':scope > .pp-gbody');
        const arrow = grp.querySelector(':scope > .pp-group-hd .pp-prod-arrow');
        if (bodyEl) bodyEl.classList.remove('hidden');
        if (arrow) arrow.classList.add('open');
      }
    } else {
      grp.classList.remove('hidden');
    }
  });
  const emptyEl = document.getElementById('chainSelEmpty');
  if (emptyEl) emptyEl.classList.toggle('hidden', !kw || visibleGroups > 0);
  if (!kw) { _cpApplyExpand(); _cpApplyBranches(); }
}

function _cpToggleProduct(grp){
  if (!grp) return;
  const group = grp.closest('.pp-group');
  if (!group) return;
  const name = group.getAttribute('data-cp-product') || '';
  if (!window._cpExpanded) window._cpExpanded = new Set();
  const expanded = window._cpExpanded;
  if (expanded.has(name)) expanded.delete(name); else expanded.add(name);
  const inputEl = document.getElementById('chainSelFilter');
  if (inputEl && inputEl.value.trim()) _cpApplyFilter();
  else _cpApplyExpand();
}

async function openChainSelectorModal(existingChains, opts){
  const opt = opts || {};
  window._chainSelConfirm = opt.onConfirm || null;
  window._chainSelPlain = !!opt.plain;
  // 弹窗内用独立的 _chainSelChains 工作副本，取消时不影响订阅条件
  window._chainSelChains = existingChains || [];
  const chains = window._chainSelChains;
  const plain = window._chainSelPlain;

  // 确保 _dataAll 已加载（从 /latest/snapshots 拉取产品路径数据）
  if (Object.keys(_dataAll).length === 0) {
    try { await loadDataAll(); } catch (e) { /* 忽略，按空数据展示 */ }
  }
  const old = document.getElementById('chainSelModal');
  if (old) old.remove();

  const selectedSet = new Set(chains.map(c => JSON.stringify(c.chain)));
  window._cpExpanded = new Set();
  window._cpBranchOpen = new Set();
  chains.forEach(c => {
    if (c && c.chain && c.chain.length) window._cpExpanded.add(String(c.chain[0] || ''));
  });

  let groupsHtml = '';
  Object.entries(_dataAll).forEach(([sid, src]) => {
    if (!src || !src.is_active) return;
    groupsHtml += _cpGroupHtml(sid, src, chains, plain, selectedSet);
  });
  if (!groupsHtml) {
    groupsHtml = '<div class="pp-empty">无产品数据，请先完成产品发现与采集</div>';
  }
  const hintText = plain
    ? '可多选；点击分支标题展开/收起，点击叶子行或分支「选取」确定产品与当前版本，同一产品可添加多个版本'
    : '点击分支标题展开/收起；点击叶子行按「精确」匹配该包，点击分支「含子级」或「整个产品」匹配其下全部路径；再次点击取消';

  const modal = document.createElement('div');
  modal.id = 'chainSelModal';
  modal.className = 'rd-picker-overlay';
  modal.onclick = function(e) { if (e.target === modal) modal.remove(); };
  modal.innerHTML = `
    <div class="rd-picker-modal pp-modal pp-chain-modal">
      <div class="rd-picker-hd">
        <span class="rd-picker-title">${escHtml(opt.title || '选择订阅路径')}</span>
        <button type="button" class="btn btn-xs btn-outline" data-on-click="_removeById" data-args='${_dataArgs('chainSelModal')}'>✕ 关闭</button>
      </div>
      <div class="pp-top">
        <input type="text" id="chainSelFilter" class="pp-filter" placeholder="筛选产品或路径…" autocomplete="off">
        <div class="pp-chain-tip" id="chainSelHint">${hintText}</div>
      </div>
      <div class="pp-chain-body">
        <div class="pp-chain-left" id="chainSelTree">
          <div id="chainTreeBody">${groupsHtml}</div>
          <div class="pp-empty hidden" id="chainSelEmpty">没有匹配的产品或路径，请调整筛选关键词</div>
        </div>
        <div class="pp-chain-right" id="chainSelRight">${_cpRightHtml(chains)}</div>
      </div>
      <div class="pp-chain-ft">
        <span class="pp-chain-tip">${plain ? '选中后点「确定」生效' : '点击「确定」写回订阅条件的已选路径；取消不会修改当前条件'}</span>
        <div class="pp-chain-ft-btns">
          <button type="button" class="btn btn-outline btn-sm" data-on-click="_removeById" data-args='${_dataArgs('chainSelModal')}'>取消</button>
          <button type="button" class="btn btn-primary btn-sm" data-on-click="confirmChainSelection">确定</button>
        </div>
      </div>
    </div>`;
  document.body.appendChild(modal);

  const body = document.getElementById('chainTreeBody');
  const filterEl = document.getElementById('chainSelFilter');
  if (filterEl) filterEl.addEventListener('input', _cpApplyFilter);
  if (body) {
    body.addEventListener('click', ev => {
      const pickEl = ev.target.closest('.cp-pick');
      if (pickEl) {
        const pickOpt = pickEl.closest('.cp-opt');
        if (pickOpt) { ev.preventDefault(); _cpPick(pickOpt); }
        return;
      }
      const hd = ev.target.closest('.pp-group-hd.is-toggle');
      if (hd) { ev.preventDefault(); _cpToggleProduct(hd); return; }
      const brHd = ev.target.closest('.pp-branch-hd.cp-opt');
      if (brHd) { ev.preventDefault(); _cpToggleBranch(brHd); return; }
      const optEl = ev.target.closest('.cp-opt');
      if (optEl) { ev.preventDefault(); _cpPick(optEl); }
    });
    body.addEventListener('keydown', ev => {
      if (ev.key !== 'Enter' && ev.key !== ' ') return;
      const pickEl = ev.target.closest ? ev.target.closest('.cp-pick') : null;
      if (pickEl) {
        const pickOpt = pickEl.closest('.cp-opt');
        if (pickOpt) { ev.preventDefault(); _cpPick(pickOpt); }
        return;
      }
      const hd = ev.target.closest('.pp-group-hd.is-toggle');
      if (hd) { ev.preventDefault(); _cpToggleProduct(hd); return; }
      const brHd = ev.target.closest('.pp-branch-hd.cp-opt');
      if (brHd) { ev.preventDefault(); _cpToggleBranch(brHd); return; }
      const optEl = ev.target.closest('.cp-opt');
      if (optEl) { ev.preventDefault(); _cpPick(optEl); }
    });
  }
  modal.addEventListener('keydown', ev => { if (ev.key === 'Escape') modal.remove(); });
  _cpApplyExpand();
  _cpRevealSelected();
  if (filterEl) setTimeout(() => { try { filterEl.focus(); } catch (e) { /* noop */ } }, 30);
}

// 确认链选择：将选中节点转为条件条目；客户路径模式交给回调
function confirmChainSelection(){
  const chains = window._chainSelChains || [];
  window._chainSelChains = null;
  const cb = window._chainSelConfirm;
  window._chainSelConfirm = null;
  const modal = document.getElementById('chainSelModal');
  if (cb) cb(chains);
  else {
    window._condChains = chains;
    window._condChainsAuto = false;   // 用户确认过路径，不再跟随客户档案
    renderCondPills();
  }
  if (modal) modal.remove();
}

// 移除弹窗工作副本中的单个路径（确认后才写入订阅条件）
function removeChainCond(idx){
  const chains = window._chainSelChains || [];
  const removed = chains.splice(idx, 1);
  if (!removed.length) return;
  _cpSyncSelection();
}
