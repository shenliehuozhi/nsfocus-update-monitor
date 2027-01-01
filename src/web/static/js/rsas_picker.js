// RSAS / WVSS 漏洞库下载 · 产品路径选择弹层
// 层级路径列表：按产品 → 版本 / 系列分支逐级缩进展示，点击最末级路径即获取全部升级包。
// 依赖全局 icon / escHtml / api / vendorBase / _dataArgs，以及 tools.js 中的
// _RSAS_WHITELIST / _RSAS_PATH_LABEL_RE / _rsasProductPaths / rsasSelectPathByUrl
// （仅在用户点击事件后执行，跨文件引用无需关心加载先后；本文件在 tools.js 之前加载）。

// 路径链精简为可读上下文：去掉产品名与「xxx列表」壳层，只保留系列 / 版本分支
function _rsasPathCtx(chain, productName){
  const segs = (chain || []).map(s => String(s || '').trim()).filter(Boolean);
  const bare = s => String(s || '').replace(/[（(][^）)]*[）)]/g, '').replace(/列表$/, '').trim();
  const prod = bare(productName);
  const isProd = s => {
    const t = String(s || '').trim();
    return t === String(productName || '').trim() || bare(t) === prod;
  };
  const out = [];
  for (let i = 0; i < segs.length - 1; i++) {
    const raw = segs[i];
    const tag = raw.match(/^\[([^\]]+)\]/);
    if (tag) {
      // 「[信息技术应用创新系列] 远程安全评估系统（RSAS）列表」→ 只保留系列标签
      if (tag[1].trim()) out.push(tag[1].trim());
      continue;
    }
    if (isProd(raw)) continue;
    const s = raw.replace(/列表$/, '').trim();
    if (!s || isProd(s)) continue;
    out.push(s);
  }
  return out.join(' › ');
}

// 同一 URL 挂在多个版本分支下时合并上下文：公共前缀只保留一次
// 例：V6.0R04F05（RSASNX3-S） + V6.0R04F05（RSASNX3-A/E/HHA/S1000/VM）
//     → V6.0R04F05（RSASNX3-S / RSASNX3-A/E/HHA/S1000/VM）
function _rsasMergeCtx(list){
  const arr = (list || []).filter(Boolean);
  if (arr.length <= 1) return arr[0] || '';
  const parts = arr.map(s => s.split(' › '));
  const base = parts[0];
  const samePrefix = parts.every(p => p.length === base.length &&
    p.slice(0, -1).join(' › ') === base.slice(0, -1).join(' › '));
  if (!samePrefix) return arr.join(' ｜ ');
  const lasts = parts.map(p => p[p.length - 1]);
  const headOf = s => (s.indexOf('（') > 0 ? s.slice(0, s.indexOf('（')) : s);
  const head = headOf(lasts[0]);
  let merged = lasts.join(' / ');
  if (lasts.every(s => headOf(s) === head && s.indexOf('（') > 0 && /）$/.test(s))) {
    const inner = lasts.map(s => s.slice(s.indexOf('（') + 1, -1));
    merged = `${head}（${inner.join(' / ')}）`;
  }
  return base.slice(0, -1).concat([merged]).join(' › ');
}

// 路径图标：Web 插件用盾牌，系统插件用扳手，其余插件包用包裹
function _rsasLeafMeta(leaf){
  const s = String(leaf || '').toLowerCase();
  if (s.indexOf('web') >= 0) return {ico: 'shield', cls: 'web'};
  if (s.indexOf('系统插件') >= 0) return {ico: 'wrench', cls: ''};
  return {ico: 'box', cls: 'pkg'};
}

// 路径上下文拆成层级段：'RSAS 6.0 › 信息技术应用创新系列 › 飞腾系列' → ['RSAS 6.0', ...]
function _rsasCtxSegs(ctx){
  return String(ctx || '').split(' › ').map(s => s.trim()).filter(Boolean);
}

// 按上下文层级段构建路径树：产品 → 版本 / 系列分支 → … → 升级包类型（叶子）
function _rsasCtxTree(items){
  const root = {name: '', children: [], rows: []};
  (items || []).forEach(it => {
    let node = root;
    _rsasCtxSegs(it.ctx).forEach(seg => {
      let child = node.children.find(c => c.name === seg);
      if (!child) {
        child = {name: seg, children: [], rows: []};
        node.children.push(child);
      }
      node = child;
    });
    node.rows.push(it);
  });
  return root;
}

// 层级路径树：分支标题逐级缩进（带引导线），最末级为可点击的升级包类型行
function _rsasTreeHtml(items, productName, curUrl){
  const root = _rsasCtxTree(items);
  const isCurOf = it => !!curUrl && _rsasFullUrl(it.url) === curUrl;
  const renderNode = (node, depth) => {
    const rows = node.rows.map(it => _rsasPathRowHtml(it, productName, isCurOf(it))).join('');
    const branches = node.children.map(child => {
      const inner = renderNode(child, depth + 1);
      if (!inner) return '';
      const lv = Math.min(depth + 1, 3);
      const lead = depth === 0 ? icon('folder') : '<span class="rsas-pk-bdot"></span>';
      return `<div class="rsas-pk-branch">
        <div class="rsas-pk-bhd lv${lv}">${lead}<span class="rsas-pk-bname">${escHtml(child.name)}</span></div>
        <div class="rsas-pk-sub">${inner}</div>
      </div>`;
    }).join('');
    return rows + branches;
  };
  return `<div class="rsas-pk-tree">${renderNode(root, 0)}</div>`;
}

// 叶子路径行：升级包类型 + URL + 选取（层级上下文由上方分支标题给出，搜索串仍包含完整路径）
function _rsasPathRowHtml(pth, productName, isCur){
  const chain = (pth && pth.chain) || [];
  const leaf = String((pth && pth.leaf) || chain[chain.length - 1] || '').trim();
  const ctx = pth && typeof pth.ctx === 'string' ? pth.ctx : _rsasPathCtx(chain, productName);
  const url = String((pth && pth.url) || '').trim();
  const meta = _rsasLeafMeta(leaf);
  const search = [productName, leaf, ctx, url].join(' ').toLowerCase();
  return `<div class="rsas-pk-row${isCur ? ' is-cur' : ''}" data-url="${escHtml(url)}" data-chain="${escHtml(JSON.stringify(chain))}" data-search="${escHtml(search)}" role="button" tabindex="0">
    <span class="rsas-pk-ico ${meta.cls}">${icon(meta.ico)}</span>
    <span class="rsas-pk-main">
      <span class="rsas-pk-name">${escHtml(leaf)}${isCur ? '<span class="rsas-pk-cur">当前</span>' : ''}</span>
      <span class="rsas-pk-url" data-tip="${escHtml(url)}">${escHtml(url)}</span>
    </span>
    <span class="rsas-pk-pick">${icon('check')} 选取</span>
  </div>`;
}

// 输入框 / 路径 URL 归一成完整地址，用于标出「当前」路径
function _rsasFullUrl(u){
  const s = String(u || '').trim();
  if (!s) return '';
  const full = s.startsWith('http') ? s : (vendorBase() + (s.startsWith('/') ? s : '/' + s));
  return full.replace(/\/+$/, '');
}

async function rsasOpenPicker(){
  const existing = document.getElementById('rsasPickerOverlay');
  if (existing) existing.remove();
  const overlay = document.createElement('div');
  overlay.id = 'rsasPickerOverlay';
  overlay.className = 'rd-picker-overlay';
  overlay.onclick = ev => { if (ev.target === overlay) overlay.remove(); };
  overlay.innerHTML = `
    <div class="rd-picker-modal rsas-pk-modal">
      <div class="rd-picker-hd">
        <span class="rd-picker-title">📂 选择产品路径 · RSAS / WVSS 漏洞库下载</span>
        <button class="btn btn-xs btn-outline" data-on-click="_removeById" data-args='${_dataArgs('rsasPickerOverlay')}'>✕ 关闭</button>
      </div>
      <div class="rsas-pk-top">
        <input type="text" id="rsasPickerFilter" class="rsas-pk-filter" placeholder="筛选产品或路径…">
        <div class="muted-11" id="rsasPickerHint">加载 RSAS / WVSS 产品目录…</div>
      </div>
      <div class="rd-picker-bd rsas-pk-bd" id="rsasPickerList"><div class="rd-picker-loading">加载产品目录中...</div></div>
      <div class="rd-picker-hd rsas-pk-ft">
        <span class="muted-12">展开到最末级路径后点击类型行，即获取该路径全部升级包及下载地址</span>
        <button class="btn btn-outline btn-sm ml-auto" data-on-click="_removeById" data-args='${_dataArgs('rsasPickerOverlay')}'>关闭</button>
      </div>
    </div>`;
  document.body.appendChild(overlay);

  let products;
  try {
    const r = await api('/system/products');
    if (r.code !== 0) throw new Error(r.message || '加载失败');
    const dataObj = r.data || {};
    const all = Array.isArray(dataObj) ? dataObj : (dataObj.products || []);
    products = all.filter(p => p.is_active && _RSAS_WHITELIST.has(p.name));
  } catch (e) {
    const listEl = overlay.querySelector('#rsasPickerList');
    if (listEl) listEl.innerHTML = `<div class="rd-picker-error">⚠️ 加载失败: ${escHtml(e.message || String(e))}<br><span class="muted-11">请手动输入 URL 或重试</span></div>`;
    return;
  }

  const list = overlay.querySelector('#rsasPickerList');
  const hint = overlay.querySelector('#rsasPickerHint');
  if (!list) return;
  if (!products.length) {
    if (hint) hint.innerHTML = `仅列出已启用的 <b>RSAS / WVSS</b> 产品（白名单：${escHtml([..._RSAS_WHITELIST].join(' / '))}）`;
    list.innerHTML = `<div class="rd-picker-error">⚠️ 当前没有可用的 RSAS / WVSS 产品<br><span class="muted-11">请先到「产品」页启用 RSAS 或 WVSS 产品并完成包路径发现</span></div>`;
    return;
  }
  if (hint) hint.innerHTML = `仅列出已启用的 <b>RSAS / WVSS</b> 产品插件升级包路径：RSAS 的系统插件 / Web 插件升级包，WVSS 的 V6.0 插件升级包与海光 HHA 插件升级包V6。`;

  // 只展示支持的插件升级包路径（系统升级包 / 特殊升级包隐藏）；同一 URL 合并为一条卡片
  const filterPaths = (paths, productName) => {
    const byUrl = new Map();
    (paths || []).forEach(pth => {
      const chain = pth.chain || [];
      const leaf = String(chain[chain.length - 1] || '').trim();
      if (!_RSAS_PATH_LABEL_RE.test(leaf)) return;
      const u = String(pth.url || '').trim();
      if (!u) return;
      let item = byUrl.get(u);
      if (!item) {
        item = {url: u, leaf: leaf, chain: chain, ctxs: []};
        byUrl.set(u, item);
      }
      const ctx = _rsasPathCtx(chain, productName);
      if (ctx && item.ctxs.indexOf(ctx) < 0) item.ctxs.push(ctx);
    });
    return [...byUrl.values()].map(it => Object.assign(it, {ctx: _rsasMergeCtx(it.ctxs)}));
  };
  const curUrl = _rsasFullUrl((document.getElementById('rsasUrl') || {}).value);
  list.innerHTML = products.map(p => {
    const allPaths = filterPaths(_rsasProductPaths(p), p.name);
    const body = allPaths.length
      ? _rsasTreeHtml(allPaths, p.name, curUrl)
      : '<div class="rsas-pk-empty">该产品下没有可用的插件升级包路径</div>';
    return `<div class="rsas-pk-group" data-rsas-name="${escHtml(p.name)}">
      <div class="rsas-pk-group-hd">${icon('database')}<span>${escHtml(p.name)}</span>
        <span class="rsas-pk-group-n">${allPaths.length} 条路径</span></div>
      ${body}
    </div>`;
  }).join('');

  const filter = overlay.querySelector('#rsasPickerFilter');
  if (filter) filter.addEventListener('input', () => {
    const kw = filter.value.trim().toLowerCase();
    list.querySelectorAll('.rsas-pk-group').forEach(grp => {
      const pname = (grp.getAttribute('data-rsas-name') || '').toLowerCase();
      const pMatch = !!kw && pname.indexOf(kw) >= 0;
      let shown = 0;
      grp.querySelectorAll('.rsas-pk-row').forEach(row => {
        const hit = !kw || pMatch || (row.getAttribute('data-search') || '').indexOf(kw) >= 0;
        row.classList.toggle('hidden', !hit);
        if (hit) shown++;
      });
      // 由深到浅收起没有命中路径的分支
      [...grp.querySelectorAll('.rsas-pk-branch')].reverse().forEach(b => {
        const has = [...b.querySelectorAll('.rsas-pk-row')].some(r => !r.classList.contains('hidden'));
        b.classList.toggle('hidden', !has);
      });
      grp.classList.toggle('hidden', !!kw && shown === 0);
    });
  });

  const pick = row => {
    if (!row) return;
    const url = row.getAttribute('data-url') || '';
    let chain;
    try { chain = JSON.parse(row.getAttribute('data-chain') || '[]') || []; } catch (e) { chain = []; }
    rsasSelectPathByUrl(url, chain.join(' › '));
  };
  list.addEventListener('click', ev => {
    const row = ev.target.closest('.rsas-pk-row');
    if (!row) return;
    ev.preventDefault();
    pick(row);
  });
  list.addEventListener('keydown', ev => {
    if (ev.key !== 'Enter' && ev.key !== ' ') return;
    const row = ev.target.closest('.rsas-pk-row');
    if (!row) return;
    ev.preventDefault();
    pick(row);
  });
}
