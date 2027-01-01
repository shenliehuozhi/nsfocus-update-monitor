// 共享产品路径选择器：IDPS/WAF 规则库 Diff、CVE 漏洞搜索、RSAS/WVSS 升级包下载
// 统一复用同一套「产品 → 版本 / 系列分支 → 路径类型」层级选择弹层。
// 使用方传入 load（加载产品清单）/ pathsOf（路径过滤）/ onPick（选中回调）等配置，
// 由本文件负责弹层结构、层级树渲染、筛选、当前路径高亮与键盘操作。

// 规则库路径（规则升级包 / 规则库升级包 / 规则包 / 研判规则包 / 规则升级）
const _PP_RULE_RE = /规则(?:库)?(?:升级)?包|规则(?:库)?升级/;

// 产品包路径：优先用发现结果，老产品 / 手工维护的回退到 package_type.paths
function ppPathsOf(p){
  const parse = v => {
    if (typeof v === 'string') { try { return JSON.parse(v); } catch (e) { return {}; } }
    return v || {};
  };
  const disc = parse(p && p.package_type_discovered);
  if (disc && Array.isArray(disc.paths) && disc.paths.length) return disc.paths;
  const base = parse(p && p.package_type);
  return (base && Array.isArray(base.paths)) ? base.paths : [];
}

function ppIsRulePath(pth){
  return (pth && (pth.chain || [])).some(seg => _PP_RULE_RE.test(String(seg || '')));
}

// 路径链精简为层级段数组：去掉产品名与「xxx列表」壳层，只保留版本 / 系列分支
// 例：['WEB应用漏洞扫描系统(WVSS)','[信息技术应用创新系列] ...列表','海光系列','HHA系列','插件升级包V6']
//     → ['信息技术应用创新系列','海光系列','HHA系列']
function _ppPathCtx(chain, productName){
  const segs = (chain || []).map(s => String(s || '').trim()).filter(Boolean);
  const prod = String(productName || '').trim();
  const prodBare = prod.replace(/[（(][^）)]*[）)]/g, '').replace(/列表$/, '').trim();
  const trimEdges = s => String(s || '').replace(/^[\s\-—_/·:：]+|[\s\-—_/·:：]+$/g, '');
  const out = [];
  for (let i = 0; i < segs.length - 1; i++) {
    const raw = segs[i];
    const tag = raw.match(/\[([^\]]+)\]/);
    if (tag) {
      // 「[信息技术应用创新系列] xxx列表」→ 只保留系列标签
      const t = tag[1].trim();
      if (t && out.indexOf(t) < 0) out.push(t);
      continue;
    }
    if (prod && raw === prod) continue;
    let rest = raw;
    let stripped = false;
    if (prod && rest.indexOf(prod) >= 0) { rest = rest.replace(prod, ' '); stripped = true; }
    else if (prodBare && rest.indexOf(prodBare) >= 0) { rest = rest.replace(prodBare, ' '); stripped = true; }
    if (stripped) {
      rest = trimEdges(rest.replace(/(?:升级包)?列表$/, ''));
      if (/^[（(][^）)]*[）)]$/.test(rest)) {
        // 仅剩产品缩写括号（如「（RSAS）」）→ 整个段都是产品壳层
        rest = '';
      } else if (rest) {
        // 「(NIPS)标准系列」→ 去掉产品缩写括号，只保留分支名
        rest = trimEdges(rest.replace(/[（(][A-Za-z][A-Za-z0-9 _-]*[）)]/g, ' '));
      }
    }
    rest = trimEdges(rest.replace(/(?:升级包)?列表$/, ''));
    if (!rest) continue;
    if (prodBare && rest === prodBare) continue;
    // 「信息技术应用创新-WAF列表」去壳后与「信息技术应用创新系列」统一命名
    if (rest === '信息技术应用创新') rest = '信息技术应用创新系列';
    if (out.length && out[out.length - 1] === rest) continue;
    out.push(rest);
  }
  return out;
}

// 同一 URL 挂在多个分支下时整理上下文：同一父分支下只有机型括号不同则合并，
// 不同父分支（如标准系列 / 信创系列）则各自成节点，避免拼成一长串无法读的路径
function _ppCtxPaths(ctxs){
  const groups = new Map();
  const out = [];
  let hasRoot = false;
  (ctxs || []).forEach(segs => {
    if (!segs.length) { hasRoot = true; return; }
    const parent = segs.slice(0, -1);
    const key = parent.join(' › ');
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(segs);
  });
  if (hasRoot) out.push([]);
  groups.forEach((arr, key) => {
    const parentSegs = key ? key.split(' › ') : [];
    const lasts = [];
    arr.forEach(segs => {
      const last = segs[segs.length - 1];
      if (last && lasts.indexOf(last) < 0) lasts.push(last);
    });
    const headOf = s => {
      const i = s.indexOf('（');
      return i > 0 && /）$/.test(s) ? s.slice(0, i) : '';
    };
    const heads = lasts.map(headOf);
    const canMerge = lasts.length > 1 && !!heads[0] && heads.every(h => h === heads[0]);
    if (canMerge) {
      const inner = lasts.map(s => s.slice(s.indexOf('（') + 1, -1)).join(' / ');
      out.push(parentSegs.concat([`${heads[0]}（${inner}）`]));
    } else {
      lasts.forEach(last => out.push(parentSegs.concat([last])));
    }
  });
  return out;
}

// 路径图标：规则库 / Web 插件 / 系统插件 / 其他升级包
function _ppLeafMeta(leaf){
  const s = String(leaf || '');
  if (/规则/.test(s)) return {ico: 'list', cls: 'rule'};
  if (/web/i.test(s)) return {ico: 'shield', cls: 'web'};
  if (s.indexOf('系统插件') >= 0) return {ico: 'wrench', cls: ''};
  if (s.indexOf('插件') >= 0) return {ico: 'box', cls: 'pkg'};
  return {ico: 'file', cls: ''};
}

// 输入框 / 路径 URL 归一成完整地址，用于标出「当前」路径
function _ppFullUrl(u){
  const s = String(u || '').trim();
  if (!s) return '';
  const full = s.startsWith('http') ? s : (vendorBase() + (s.startsWith('/') ? s : '/' + s));
  return full.replace(/\/+$/, '');
}

// 单个产品：过滤路径、按 URL 合并叶子并计算各自的层级上下文
function _ppPrepareProduct(p, opts){
  const name = String((p && p.name) || '');
  const allPaths = ppPathsOf(p);
  const rawPaths = typeof opts.pathsOf === 'function' ? (opts.pathsOf(p, name) || []) : allPaths;
  const byUrl = new Map();
  (rawPaths || []).forEach(pth => {
    const chain = (pth && pth.chain) || [];
    if (!chain.length) return;
    const url = String((pth && pth.url) || '').trim();
    if (!url) return;
    const leaf = String(chain[chain.length - 1] || '').trim();
    if (!leaf) return;
    let item = byUrl.get(url);
    if (!item) { item = {url: url, leaf: leaf, chain: chain, ctxs: []}; byUrl.set(url, item); }
    item.ctxs.push(_ppPathCtx(chain, name));
  });
  const items = [];
  byUrl.forEach(item => {
    item.placements = _ppCtxPaths(item.ctxs);
    items.push(item);
  });
  return {name: name, product: p, items: items, shownCount: items.length, allCount: (allPaths || []).length};
}

// 按层级段构建路径树：根 → 版本 / 系列分支 → … → 路径叶子
function _ppBuildTree(items){
  const root = {name: '', children: [], rows: []};
  (items || []).forEach(it => {
    ((it.placements && it.placements.length) ? it.placements : [[]]).forEach(segs => {
      let node = root;
      segs.forEach(seg => {
        let child = node.children.find(c => c.name === seg);
        if (!child) { child = {name: seg, children: [], rows: []}; node.children.push(child); }
        node = child;
      });
      if (node.rows.indexOf(it) < 0) node.rows.push(it);
    });
  });
  return root;
}

// 叶子路径行：路径类型 + URL + 选取（层级上下文由上方分支标题给出，搜索串含完整路径）
function _ppRowHtml(item, productName, curUrl, opts){
  const meta = _ppLeafMeta(item.leaf);
  const isCur = !!curUrl && _ppFullUrl(item.url) === curUrl;
  const ctxText = (item.placements || []).map(p => p.join(' › ')).join(' ');
  const search = [productName, item.leaf, ctxText, item.url].join(' ').toLowerCase();
  return `<div class="pp-row${isCur ? ' is-cur' : ''}" data-url="${escHtml(item.url)}" data-chain="${escHtml(JSON.stringify(item.chain))}" data-search="${escHtml(search)}" role="button" tabindex="0">
    <span class="pp-ico ${meta.cls}">${icon(meta.ico)}</span>
    <span class="pp-main">
      <span class="pp-name">${escHtml(item.leaf)}${isCur ? '<span class="pp-cur">当前</span>' : ''}</span>
      <span class="pp-url" data-tip="${escHtml(item.url)}">${escHtml(item.url)}</span>
    </span>
    <span class="pp-pick">${icon('check')} 选取</span>
  </div>`;
}

// 层级路径树：分支标题逐级缩进（带引导线），最末级为可点击的路径类型行
function _ppTreeHtml(items, productName, curUrl, opts){
  const root = _ppBuildTree(items);
  const renderNode = (node, depth) => {
    const rows = node.rows.map(it => _ppRowHtml(it, productName, curUrl, opts)).join('');
    const branches = node.children.map(child => {
      const inner = renderNode(child, depth + 1);
      if (!inner) return '';
      const lv = Math.min(depth + 1, 3);
      const lead = depth === 0 ? icon('folder') : '<span class="pp-bdot"></span>';
      return `<div class="pp-branch">
        <div class="pp-branch-hd lv${lv}">${lead}<span class="pp-bname">${escHtml(child.name)}</span></div>
        <div class="pp-bsub">${inner}</div>
      </div>`;
    }).join('');
    return rows + branches;
  };
  return `<div class="pp-tree">${renderNode(root, 0)}</div>`;
}

// 打开产品路径选择弹层
// opts: overlayId / filterId / hintId / listId、title、filterPlaceholder、loadingHint、
//       footerHint | footerLeftHtml + footerButtonsHtml、errorExtra、noProductsHtml
//       load(): Promise<{products, hintHtml?, emptyHtml?}>
//       pathsOf(product, name)、emptyText(product, prep)、badgeHtml(product, prep)
//       checkbox: {checked(name)}、onProductCheck(name, checked, overlay)
//       collapsibleProducts + defaultExpanded(product, name, prep)
//       currentUrl(string | () => string)、productIcon、modalClass、initOverlay(overlay)
//       onPick(url, chainStr, productName, overlay)
async function ppOpen(opts){
  opts = opts || {};
  const overlayId = opts.overlayId || 'pathPickerOverlay';
  const old = document.getElementById(overlayId);
  if (old) old.remove();
  const filterId = opts.filterId || (overlayId + 'Filter');
  const hintId = opts.hintId || (overlayId + 'Hint');
  const listId = opts.listId || (overlayId + 'List');
  const footerLeft = opts.footerLeftHtml || `<span class="muted-12">${escHtml(opts.footerHint || '')}</span>`;
  const footerBtns = opts.footerButtonsHtml || `<button class="btn btn-outline btn-sm ml-auto" data-on-click="_removeById" data-args='${_dataArgs(overlayId)}'>关闭</button>`;
  const overlay = document.createElement('div');
  overlay.id = overlayId;
  overlay.className = 'rd-picker-overlay';
  overlay.onclick = ev => { if (ev.target === overlay) overlay.remove(); };
  overlay.innerHTML = `
    <div class="rd-picker-modal pp-modal${opts.modalClass ? ' ' + opts.modalClass : ''}">
      <div class="rd-picker-hd">
        <span class="rd-picker-title">${escHtml(opts.title || '选择产品路径')}</span>
        <button class="btn btn-xs btn-outline" data-on-click="_removeById" data-args='${_dataArgs(overlayId)}'>✕ 关闭</button>
      </div>
      <div class="pp-top">
        <input type="text" id="${escHtml(filterId)}" class="pp-filter" placeholder="${escHtml(opts.filterPlaceholder || '筛选产品或路径…')}">
        <div class="muted-11" id="${escHtml(hintId)}">${escHtml(opts.loadingHint || '加载产品目录…')}</div>
      </div>
      <div class="rd-picker-bd pp-bd" id="${escHtml(listId)}"><div class="rd-picker-loading">加载产品目录中...</div></div>
      <div class="rd-picker-hd pp-ft">${footerLeft}${footerBtns}</div>
    </div>`;
  document.body.appendChild(overlay);
  overlay.addEventListener('keydown', ev => { if (ev.key === 'Escape') overlay.remove(); });
  if (typeof opts.initOverlay === 'function') opts.initOverlay(overlay);

  let data;
  try {
    data = await opts.load();
  } catch (e) {
    if (!document.getElementById(overlayId)) return;
    const listEl = document.getElementById(listId);
    if (listEl) {
      listEl.innerHTML = `<div class="rd-picker-error">⚠️ 加载失败: ${escHtml((e && e.message) || String(e))}` +
        (opts.errorExtra ? `<br><span class="muted-11">${escHtml(opts.errorExtra)}</span>` : '') + '</div>';
    }
    return;
  }
  if (!document.getElementById(overlayId)) return;
  const products = (data && data.products) || [];
  const hint = document.getElementById(hintId);
  if (hint) hint.innerHTML = (data && data.hintHtml) || '';
  const list = document.getElementById(listId);
  if (!list) return;
  if (!products.length) {
    const emptyHtml = (data && data.emptyHtml) || opts.noProductsHtml || '当前没有可用的产品';
    list.innerHTML = `<div class="rd-picker-error">⚠️ ${emptyHtml}</div>`;
    return;
  }

  const curUrl = _ppFullUrl(typeof opts.currentUrl === 'function' ? opts.currentUrl() : opts.currentUrl);
  const collapsible = !!opts.collapsibleProducts;
  const prep = products.map(p => _ppPrepareProduct(p, opts));
  const state = {expanded: new Set()};
  prep.forEach(p => {
    let open = true;
    if (collapsible) {
      open = typeof opts.defaultExpanded === 'function'
        ? !!opts.defaultExpanded(p.product, p.name, p)
        : prep.length <= 3;
    }
    if (open) state.expanded.add(p.name);
  });

  list.innerHTML = prep.map(p => {
    const badge = typeof opts.badgeHtml === 'function'
      ? opts.badgeHtml(p.product, p)
      : `${p.shownCount} 条路径`;
    const cbOn = opts.checkbox && typeof opts.checkbox.checked === 'function' ? !!opts.checkbox.checked(p.name) : false;
    const cb = opts.checkbox
      ? `<input type="checkbox" class="pp-prod-cb" data-pp-product="${escHtml(p.name)}" aria-label="选择产品 ${escHtml(p.name)}"${cbOn ? ' checked' : ''}>`
      : '';
    const open = state.expanded.has(p.name);
    const arrow = collapsible ? `<span class="pp-prod-arrow${open ? ' open' : ''}">▶</span>` : '';
    let body;
    if (!p.items.length) {
      const txt = typeof opts.emptyText === 'function' ? opts.emptyText(p.product, p) : '该产品下没有可用的路径';
      body = `<div class="pp-empty" data-pp-empty="1">${escHtml(txt)}</div>`;
    } else {
      body = _ppTreeHtml(p.items, p.name, curUrl, opts);
    }
    return `<div class="pp-group" data-pp-name="${escHtml(p.name)}">
      <div class="pp-group-hd${collapsible ? ' is-toggle' : ''}">
        ${arrow}${cb}${icon(opts.productIcon || 'database')}<span class="pp-gname">${escHtml(p.name)}</span>
        <span class="pp-group-n">${badge}</span>
      </div>
      <div class="pp-gbody${open ? '' : ' hidden'}">${body}</div>
    </div>`;
  }).join('');

  const applyExpand = () => {
    list.querySelectorAll('.pp-group').forEach(grp => {
      const name = grp.getAttribute('data-pp-name') || '';
      const open = !collapsible || state.expanded.has(name);
      const body = grp.querySelector(':scope > .pp-gbody');
      const arrow = grp.querySelector(':scope > .pp-group-hd .pp-prod-arrow');
      if (body) body.classList.toggle('hidden', !open);
      if (arrow) arrow.classList.toggle('open', open);
    });
  };

  const filterEl = document.getElementById(filterId);
  const applyFilter = () => {
    const kw = filterEl ? filterEl.value.trim().toLowerCase() : '';
    list.querySelectorAll('.pp-group').forEach(grp => {
      const name = (grp.getAttribute('data-pp-name') || '').toLowerCase();
      const pMatch = !!kw && name.indexOf(kw) >= 0;
      let shown = 0;
      grp.querySelectorAll('.pp-row').forEach(row => {
        const hit = !kw || pMatch || (row.getAttribute('data-search') || '').indexOf(kw) >= 0;
        row.classList.toggle('hidden', !hit);
        if (hit) shown++;
      });
      // 由深到浅收起没有命中路径的分支
      [...grp.querySelectorAll('.pp-branch')].reverse().forEach(b => {
        const has = [...b.querySelectorAll('.pp-row')].some(r => !r.classList.contains('hidden'));
        b.classList.toggle('hidden', !has);
      });
      grp.querySelectorAll('[data-pp-empty]').forEach(el => el.classList.toggle('hidden', !!kw));
      grp.classList.toggle('hidden', !!kw && shown === 0);
      // 筛选命中时自动展开产品
      if (kw && shown > 0 && collapsible) {
        const body = grp.querySelector(':scope > .pp-gbody');
        if (body) body.classList.remove('hidden');
        const arrow = grp.querySelector(':scope > .pp-group-hd .pp-prod-arrow');
        if (arrow) arrow.classList.add('open');
      }
    });
    if (!kw) applyExpand();
  };
  if (filterEl) filterEl.addEventListener('input', applyFilter);

  const pick = row => {
    if (!row) return;
    const url = row.getAttribute('data-url') || '';
    let chain;
    try { chain = JSON.parse(row.getAttribute('data-chain') || '[]') || []; } catch (e) { chain = []; }
    const grp = row.closest('.pp-group');
    const productName = grp ? (grp.getAttribute('data-pp-name') || '') : '';
    if (typeof opts.onPick === 'function') opts.onPick(url, chain.join(' › '), productName, overlay);
  };
  list.addEventListener('click', ev => {
    const hd = ev.target.closest('.pp-group-hd.is-toggle');
    if (hd) {
      if (ev.target.closest('.pp-prod-cb')) return;
      const grp = hd.closest('.pp-group');
      const name = grp ? (grp.getAttribute('data-pp-name') || '') : '';
      if (state.expanded.has(name)) state.expanded.delete(name); else state.expanded.add(name);
      applyExpand();
      return;
    }
    const row = ev.target.closest('.pp-row');
    if (!row) return;
    ev.preventDefault();
    pick(row);
  });
  list.addEventListener('keydown', ev => {
    if (ev.key !== 'Enter' && ev.key !== ' ') return;
    const row = ev.target.closest('.pp-row');
    if (!row) return;
    ev.preventDefault();
    pick(row);
  });
  list.addEventListener('change', ev => {
    const cb = ev.target.closest('.pp-prod-cb');
    if (!cb || typeof opts.onProductCheck !== 'function') return;
    opts.onProductCheck(cb.getAttribute('data-pp-product') || '', cb.checked, overlay);
  });
}
