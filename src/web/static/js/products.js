// 经典脚本，无构建；按 index.html 中的顺序加载，跨文件共享全局作用域。
// 产品发现/刷新/确认三处轮询的取消入口；登出时由 core._clearAllTimers 调用
let _productsPollCleanup=null;
function stopProductsPolls(){
  if(!_productsPollCleanup)return;
  try{_productsPollCleanup();}catch(e){}
  _productsPollCleanup=null;
}
// ── 缩写→中文映射（同时支持 raw key 和完整中文名）────────────────────────────
const PKGMAP = {
  // 缩写 key
  sys:'系统', rule:'规则', nti:'威胁情报', av:'病毒库', apprule:'应用规则',
  url:'URL库', wcs:'恶意站点', judge:'研判', geo:'地理库', interface:'接口',
  special:'特殊', other:'其他', merge:'合并', client:'客户端',
  av_stream:'流式病毒库', test:'测试', engine:'引擎',
  // 完整中文名（WAF 等产品的 chain[-1] 格式）
  '系统升级包':'系统', '规则升级包':'规则', '威胁情报升级包':'威胁情报',
  '病毒库升级包':'病毒库', '应用规则库升级包':'应用规则', 'URL分类库升级包':'URL库',
  '恶意站点库升级包':'恶意站点', '研判规则库升级包':'研判', '地理库升级包':'地理库',
  '接口升级包':'接口', '特殊升级包':'特殊', '其他升级包':'其他',
  '合并升级包':'合并', '客户端':'客户端', '流式病毒库升级包':'流式病毒库',
  '测试升级包':'测试', '引擎升级包':'引擎',
};

function _mapType(t) {
  // 先精确匹配
  if (t in PKGMAP) return PKGMAP[t];
  // 后缀匹配（处理 WAF V6.0.9系统升级包 → 系统）
  for (const [suffix, label] of Object.entries(PKGMAP)) {
    if (t.endsWith(suffix)) return label;
  }
  // 前缀+关键词归约（处理 WAF规则包、海光系列 V6.0.9系统升级等）
  if (t.includes('规则')) return '规则';
  if (t.includes('系统升级') || t.endsWith('系统')) return '系统';
  if (t.includes('引擎升级') || t.includes('引擎')) return '引擎';
  if (t.includes('威胁情报')) return '威胁情报';
  if (t.includes('合并升级') || t.includes('合并')) return '合并';
  // 纯版本号类（如 WAF V6.0.3）归为其他
  if (/V?\d+\.\d+/.test(t) && !t.includes('升级')) return '其他';
  return t;
}

// 旧格式 raw key 列表
const _rawKeys = new Set(['sys','rule','nti','av','apprule','url','wcs','judge','geo','interface','special','other','merge','client','av_stream','test','engine']);

// 从 typesObj.paths 归约统计
// 核心：直接从 paths.types 计数，用 PKGMAP 归约分组
function _groupPkgTypes(typesObj) {
  const {types, paths} = typesObj;
  if (!paths || !paths.length) return types ? types.map(_mapType).join(', ') : '';

  // 统计 paths.types 中每个 type 的出现次数
  const cnt = {};
  paths.forEach(p => { (p.types || []).forEach(t => { cnt[t] = (cnt[t]||0) + 1; }); });

  // 判断是 raw key 模式还是完整中文名模式
  const rawKeysInCnt = Object.keys(cnt).filter(k => _rawKeys.has(k));
  if (rawKeysInCnt.length > 0) {
    // raw key 模式（如 sys/rule/nti）
    const sorted = rawKeysInCnt.sort((a,b) => (cnt[b]||0) - (cnt[a]||0));
    return sorted.map(k => `${_mapType(k)}(${cnt[k]})`).join(', ');
  }

  // 完整中文名模式：用 PKGMAP 归约分组
  const merged = {};
  Object.keys(cnt).forEach(t => {
    const base = _mapType(t); // "WAF V6.0.9系统升级包" → "系统"
    merged[base] = (merged[base]||0) + cnt[t];
  });

  const sorted = Object.keys(merged).sort((a,b) => merged[b]-merged[a]);
  return sorted.map(k => `${k}(${merged[k]})`).join(', ');
}

function _fmtOldTypes(arr) {
  return arr.map(t => _mapType(t)).join(', ');
}

const PKG_TYPE_OPTIONS=[
  {code:'sys',     label:'系统升级包'},
  {code:'rule',    label:'规则升级包'},
  {code:'nti',     label:'威胁情报升级包'},
  {code:'av',      label:'病毒特征库升级包'},
  {code:'apprule', label:'应用规则库升级包'},
  {code:'url',     label:'URL分类库升级包'},
  {code:'wcs',     label:'恶意站点库升级包'},
  {code:'judge',   label:'研判规则库升级包'},
  {code:'geo',     label:'地理库升级包'},
  {code:'interface',label:'接口升级包'},
  {code:'special', label:'特殊升级包'},
  {code:'other',   label:'其他升级包'},
  {code:'merge',   label:'合并升级包'},
  {code:'client',  label:'客户端'},
  {code:'av_stream',label:'流式病毒库升级包'},
  {code:'test',    label:'测试包'},
];


// ── 统一路径层级清洗：复用 chain_picker.js 的 _cpCleanSegs（去产品名/列表壳层、[标签]归一）──
function _prodCleanSegs(chain, prodName){
  const arr = (chain || []).map(s => String(s || '').trim()).filter(Boolean);
  if (typeof _cpCleanSegs === 'function') {
    const segs = _cpCleanSegs(arr, prodName) || [];
    if (segs.length) return segs;
  }
  return arr.map((s, i) => ({origLen: i + 1, raw: s, label: s, tag: ''}));
}

// 按原始 chain 前缀建清洗后的路径树（保留原始前缀，供点击筛选按 chain 前缀匹配）
function _prodCleanChainTree(paths, prodName){
  const root = {__children: {}, __pathCount: 0, __label: '', __raw: '', __tag: '', __disp: '',
    __chain: [], __isPkg: false, __pathIdx: -1, __pathObj: null, __pathId: '', __backendPathId: '',
    __hint: null, __snapshots: []};
  let prod = String(prodName || '').trim();
  (paths || []).forEach((p, idx) => {
    const chain = (p && p.chain) || [];
    if (!Array.isArray(chain) || !chain.length) return;
    if (!prod) prod = String(chain[0] || '').trim();
    const segs = _prodCleanSegs(chain, prod);
    if (!segs.length) return;
    let node = root;
    root.__pathCount++;
    segs.forEach((seg, i) => {
      const prefix = chain.slice(0, seg.origLen);
      const key = prefix.join('\u0001');
      if (!node.__children[key]) {
        node.__children[key] = {__children: {}, __pathCount: 0, __label: seg.label, __raw: seg.raw,
          __tag: seg.tag || '', __disp: seg.label, __chain: prefix, __isPkg: false, __pathIdx: idx,
          __pathObj: null, __pathId: '', __backendPathId: '', __hint: null, __snapshots: []};
      }
      node = node.__children[key];
      node.__pathCount++;
      if (i === segs.length - 1) {
        node.__isPkg = true;
        node.__pathIdx = idx;
        node.__pathObj = p;
        node.__pathId = p.url || '';
        node.__backendPathId = p.path_id || '';
        node.__hint = p.hint || null;
      }
    });
  });
  _prodNameCleanChildren(root);
  return root;
}

// 清洗后同父同名分支用原始括号标签/原段区分（如「标准版本（UTS）」）
function _prodNameCleanChildren(node){
  const kids = Object.values(node.__children || {});
  const counts = {};
  kids.forEach(c => { counts[c.__label] = (counts[c.__label] || 0) + 1; });
  kids.forEach(c => {
    c.__disp = c.__label;
    if (counts[c.__label] > 1) {
      const tag = c.__tag || (typeof _cpRawTag === 'function' ? _cpRawTag(c.__raw) : '');
      c.__disp = tag ? `${c.__label}（${tag}）` : (c.__raw || c.__label);
    }
    _prodNameCleanChildren(c);
  });
}

// 从 paths 数组构建可折叠目录树 HTML（包类型设置 / 变更确认弹窗）
// 与共享路径选择器一致的清洗层级 + .pp-* 折叠分支视觉；叶子行保留包类型标签与采集模式下拉。
function buildTreeHtml(pt, MAP) {
  const paths = pt.paths || [];
  if (paths.length === 0) return '<span class="text-disabled">无路径数据</span>';
  const first = paths.find(p => p && Array.isArray(p.chain) && p.chain[0]);
  const prodName = first ? first.chain[0] : '';
  const root = _prodCleanChainTree(paths, prodName);
  const modes = pt.modes || {};

  function renderNode(node, depth) {
    const children = Object.values(node.__children || {});
    const hasChildren = children.length > 0;
    const isPkg = node.__isPkg;
    const label = node.__disp || node.__label;
    const rawTypes = (node.__pathObj && node.__pathObj.types) || [];
    const typeTags = rawTypes.length
      ? `<span class="pt-tags">${rawTypes.map(t => `<span class="pkg-type-tag">${escHtml(MAP[t] || t)}</span>`).join('')}</span>`
      : '';
    let modeSel = '';
    if (isPkg && rawTypes.length) {
      const modeKey = rawTypes[0];
      const mode = modes[modeKey] || 'auto';
      modeSel = `<select class="sel-sm dd pt-mode" data-type="${escHtml(modeKey)}" data-on-change="_setPtMode" data-args='${_dataArgs(modeKey, '$value')}' aria-label="采集模式">
        <option value="auto" ${mode==='auto'?'selected':''}>自动</option>
        <option value="full" ${mode==='full'?'selected':''}>全量</option>
        <option value="incremental" ${mode==='incremental'?'selected':''}>增量</option>
      </select>`;
    }
    if (hasChildren) {
      const lv = Math.min(depth + 1, 3);
      const lead = depth === 0 ? icon('folder') : '<span class="pp-bdot"></span>';
      const childHtml = children.map(c => renderNode(c, depth + 1)).join('');
      return `<div class="pp-branch">
        <div class="pp-branch-hd lv${lv} pt-br-hd" role="button" tabindex="0" aria-expanded="false" data-on-click="ptTreeToggle" data-on-keydown="ptTreeToggle" data-args='${_dataArgs('$el', '$event')}'>
          <span class="cp-branch-arrow">▶</span>
          <span class="cp-branch-lead">${lead}</span>
          <span class="pp-bname">${escHtml(label)}</span>
          <span class="cp-branch-n">${node.__pathCount} 条</span>
          ${isPkg ? typeTags + modeSel : ''}
        </div>
        <div class="pp-bsub hidden">${childHtml}</div>
      </div>`;
    }
    const meta = typeof _ppLeafMeta === 'function' ? _ppLeafMeta(label) : {ico: 'file', cls: ''};
    return `<div class="pp-row pt-row">
      <span class="pp-ico ${meta.cls}">${icon(meta.ico)}</span>
      <span class="pp-main">
        <span class="pp-name" data-tip="${escHtml(label)}">${escHtml(label)}</span>
        ${typeTags}
        ${node.__pathId ? `<span class="pp-url" data-tip="${escHtml(node.__pathId)}">${escHtml(node.__pathId)}</span>` : ''}
      </span>
      ${modeSel}
    </div>`;
  }

  const kids = Object.values(root.__children || {});
  return `<div class="pp-tree pt-tree">${kids.map(c => renderNode(c, 0)).join('')}</div>`;
}

// 包类型设置树：点击分支标题/Enter/Space 展开收起
function ptTreeToggle(el, ev){
  if (ev && ev.type === 'keydown') {
    if (ev.key !== 'Enter' && ev.key !== ' ') return;
    if (ev.preventDefault) ev.preventDefault();
  }
  const br = el && el.closest ? el.closest('.pp-branch') : null;
  if (!br) return;
  const sub = br.querySelector(':scope > .pp-bsub');
  if (!sub) return;
  const open = sub.classList.contains('hidden');
  sub.classList.toggle('hidden', !open);
  const arrow = el.querySelector('.cp-branch-arrow');
  if (arrow) arrow.classList.toggle('open', open);
  el.setAttribute('aria-expanded', open ? 'true' : 'false');
}

// Build data tree: renders snapshots using paths chain as directory structure.
// snapshotsMap: { "version_branch|short_type": [snapshot, ...], ... }
// MAP: type code -> Chinese label map
// verTypeMap: { "ver|shortType": dispType } for snapshot type display
// alias: product alias to strip from version (e.g., "WAF")
// sid: source id for click delegation
function buildDataTreeHtml(pt, snapshotsMap, MAP, verTypeMap, alias, sid) {
  const paths = pt.paths || [];
  if (paths.length === 0) return '<span class="text-disabled">无路径数据</span>';

  // 按统一清洗后的层级建树（去产品名 / xxx列表壳层 / [标签]归一；
  // 节点 __chain 仍保留原始 chain 前缀，点击筛选照旧按原始前缀匹配）
  const validPaths = paths.filter(p => p && Array.isArray(p.chain) && p.chain.length >= 2);
  const root = _prodCleanChainTree(validPaths, alias || '');

  // Attach snapshots to matching leaf nodes
  // snapshotsMap key = source_url (relative path, stripped of BASE_URL)
  // tree node __pathId = p.url (relative path from product management)
  // Direct URL comparison — no version/type matching needed
  Object.entries(snapshotsMap || {}).forEach(([urlKey, snaps]) => {
    function attach(node) {
      if (node.__isPkg && node.__pathId) {
        // Normalize both URLs: strip protocol/host, ensure single leading /
        // node.__pathId may or may not have leading /, urlKey may or may not
        // Normalize to: no leading /, no trailing /
        const stripSlashes = s => s.replace(/^\/+|\/+$/g, '');
        const normNode = '/' + stripSlashes(node.__pathId);
        const normKey  = '/' + stripSlashes(urlKey);
        if (normNode === normKey) {
          // Several chains share this URL (NSFocus real structure). Don't
          // `return true` — keep walking so every chain's leaf gets a chance
          // to match. Only attach snaps to the leaf whose __backendPathId is
          // in the snap array; other leaves leave __snapshots as [].
          // Note: with one URL key, attach is called once and walks the tree.
          // Match ALL snap rows for this leaf's path_id (cross-status: active+superseded+withdrawn),
          // not just the first one. Vendor URLs list all historical packages on the same page;
          // the tree-leaf "1包" badge must reflect total count, not the latest.
          const leafPid = node.__backendPathId;
          const matchedSnaps = leafPid ? snaps.filter(s => s.path_id === leafPid) : [];
          if (matchedSnaps.length > 0) {
            // Keep stable order: latest published first
            node.__snapshots = matchedSnaps.slice().sort((a, b) => (b.published_at || '').localeCompare(a.published_at || ''));
          } else if (!leafPid) {
            // No path_id on the leaf (legacy) — fall back to first matching
            // (ver, pkg) snap in the array.
            const matchedByVer = snaps.find(s => {
              const last2 = (node.__chain || []).slice(-2);
              return last2[0] === s.version_branch && last2[1] === s.package_type;
            });
            node.__snapshots = matchedByVer ? [matchedByVer] : [];
          } else {
            // path_id exists but no snap matches — leave empty (the right
            // panel dataBuildFeed uses snap.path_id to display correctly).
            node.__snapshots = [];
          }
          // Do NOT return — keep walking so sibling leaves can try.
        }
      }
      if (node.__children) {
        for (const [, child] of Object.entries(node.__children)) {
          attach(child);  // no early return — every leaf gets a chance
        }
      }
    }
    attach(root);
  });

  // Phase 2: Propagate version_branch, package_type hints and freshness from leaves up.
  function propagateHints(node) {
    const nodeChain = node.__chain || [];
    const nodeDepth = nodeChain.length;

    if (node.__isPkg) {
      // 2026-08-08: leaf 的 hint 用 node.__chain 派生,不读 snaps[0].version_branch
      // / package_type(URL 去重后 snap 行被互相覆盖,数据脏)。
      // node.__chain 在 buildDataTreeHtml 阶段从 paths[].chain 取,稳定。
      const verHint = (nodeChain.length >= 2) ? nodeChain[nodeChain.length - 2] : '';
      const pkgHint = nodeChain.length > 0 ? nodeChain[nodeChain.length - 1] : '';
      const now = Date.now();
      const latestPublished = (node.__snapshots || []).reduce((max, s) => {
        if (!s.published_at) return max;
        const t = new Date(s.published_at).getTime();
        return t > max ? t : max;
      }, 0);
      let freshness = 'idle';
      if (latestPublished > 0) {
        const days = (now - latestPublished) / 86400000;
        if (days <= 30) freshness = 'new';
        else if (days <= 365) freshness = 'lowfreq';
      }
      node.__freshness = freshness;
      return { ver: verHint, pkg: pkgHint, freshness };
    }
    if (!node.__children) return null;

    // 2026-07-29: 重写 hint 推导逻辑
    // 之前从 children snap 取 ver/pkg → 但 children 是子节点名 (e.g. "5.6.8 升级包列表"),
    //   snap.version_branch 又是基础字段 ("网络入侵检测系统 5.6.3") → 跟节点层级名不对应,
    //   导致 chain 2 层以上时 verHint 经常是错的值。
    // 新规则 (用节点名 = chain[nodeDepth-1] 作 hint):
    //   - 中间节点 verHint = chain 末段(节点自己的名字)
    //     原因: snap.version_branch 字段常包含节点名 substring
    //           (例如 5.6.8 节点的子叶子会有 ver="网络入侵检测系统 5.6.8" 包含 "5.6.8")。
    //           节点级过滤 = "本节点 + 本节点所有 descendants" 收敛。
    //   - pkgHint = children 第一个 pkg 子节点名 (e.g. "URL分类升级包"),
    //     仅在所有 children pkg 一致时设,否则空(避免错过滤)
    //   - 仍收集 children freshness
    const verHint = nodeDepth >= 1 ? nodeChain[nodeDepth - 1] : '';

    // pkgHint: 仅当 children 子节点 pkg 名全一致时设（用原始 chain 末段，对齐 snap.package_type）
    const childPkgNames = Object.values(node.__children || {})
      .filter(c => c.__isPkg)
      .map(c => (c.__chain || []).slice(-1)[0] || '');
    const uniquePkgName = childPkgNames.length > 0 && childPkgNames.every(n => n === childPkgNames[0])
      ? childPkgNames[0] : '';
    const pkgHint = uniquePkgName;

    let childFreshness = 'idle';
    for (const [, child] of Object.entries(node.__children || {})) {
      const childHints = propagateHints(child);
      // Don't recurse through children's snap-derived verHint, but USE its freshness
      if (!childHints) continue;
      if (childHints.freshness === 'new') childFreshness = 'new';
      else if (childHints.freshness === 'lowfreq' && childFreshness !== 'new') childFreshness = 'lowfreq';
    }
    node.__verHint = verHint;
    node.__pkgHint = pkgHint;
    node.__freshness = childFreshness;
    return { ver: verHint, pkg: pkgHint, freshness: childFreshness };
  }
  propagateHints(root);

  // Render the tree
  // 子节点容器 id 用递增序号，不能用 name.replace(/\W/g,'_')：中文名会被压成
  // 一串下划线，同层不同分支（如“系统升级包”/“规则升级包”）直接撞 id，
  // 点箭头会展开到别的分支。
  let childUid = 0;
  function renderNode(node, depth) {
    const children = Object.values(node.__children || {});
    const hasChildren = children.length > 0;
    const isPkg = node.__isPkg;
    const snaps = node.__snapshots || [];

    // Clicking any node: filter right panel to that product/sub-category/version
    // Clicking a leaf node: also expand the corresponding row in the right panel
    // data attributes for event delegation
    const chainJson = JSON.stringify(node.__chain || []).replace(/"/g, '&quot;');
    const nodeUrl = node.__pathId || '';
    const isLeaf = isPkg ? '1' : '0';
    // For leaf nodes, collect snapshot IDs for right-panel expansion
    const leafSnapIds = isPkg ? (snaps.map(s => s.id).join(',')) : '';
    // Hints for filtering: version_branch and package_type shared by all descendants
    const verHint = node.__verHint || '';
    const pkgHint = node.__pkgHint || '';
    // Backend-computed path_id (MD5(BASE_URL+url+chain)[:12]) — preferred over
    // verHint/pkgHint when the URL is shared by multiple chains (NSFocus
    // NSFocus chains can map to the same URL with different ver segments).
    // Empty when this is an intermediate (non-leaf) node or the path has no
    // backend path_id yet.
    const nodePathId = node.__backendPathId || '';
    const label = node.__disp || node.__label || '';
    const childCount = hasChildren ? ` <span class="tree-count">${children.length}</span>` : '';
    const snapCount = isPkg ? (
      snaps.length > 0
        ? ` <span class="tree-count">${snaps.length}包</span>`
        : ` <span class="tree-count tree-count-empty">空</span>`
    ) : '';
    const freshTip = node.__freshness === 'new' ? '活跃：近 30 天内有发布' : (node.__freshness === 'lowfreq' ? '低频：30 天～1 年内有发布' : '沉寂：超过 1 年未发布');
    const freshBadge = node.__freshness ? ` <span class="tree-dot tree-dot-${node.__freshness}" data-tip="${freshTip}"></span>` : '';
    // Leaf-only release-hint icon (超期/疑似停更/未采到数据). Backend supplies it
    // per path; never shown on intermediate nodes and keeps 活跃/低频/沉寂 as-is.
    let hintBadge = '';
    if (isPkg && node.__hint) {
      const h = node.__hint;
      const days = Math.round(h.days || 0);
      const expect = Math.round(h.expected_days || 0);
      if (h.state === 'suspected_eol') {
        hintBadge = ` <span class="leaf-hint leaf-hint-eol" data-tip="疑似停更：已 ${days} 天未发布（预期约 ${expect} 天）">&#9940;</span>`;
      } else if (h.state === 'overdue') {
        hintBadge = ` <span class="leaf-hint leaf-hint-overdue" data-tip="超期：已 ${days} 天未发布（预期约 ${expect} 天）">&#8987;</span>`;
      } else if (h.state === 'never_collected') {
        hintBadge = ` <span class="leaf-hint leaf-hint-empty" data-tip="未采到数据：已观察 ${days} 天">&#10067;</span>`;
      }
    }
    // Arrow: toggle children visibility via data-action="treeToggle" (handled by event delegation)
    // Uses a generated children ID stored in data-target on the arrow
    const childDivId = hasChildren ? ('tcd_' + sid + '_' + (childUid++)) : null;
    const arrow = hasChildren
      ? `<span class="tree-toggle" data-on-click="treeToggleById" data-stop data-args='${_dataArgs(childDivId, '$el')}'>&#9658;</span>`
      : '';
    let innerIcon;
    if (hasChildren) {
      innerIcon = `<span class="cp-branch-lead">${depth === 0 ? icon('folder') : '<span class="pp-bdot"></span>'}</span>`;
    } else {
      const meta = typeof _ppLeafMeta === 'function' ? _ppLeafMeta(label) : {ico: 'file', cls: ''};
      innerIcon = `<span class="pp-ico ${meta.cls}">${icon(meta.ico)}</span>`;
    }
    const cls = 'tree-node tree-row tree-row-click ' + (hasChildren ? ('pp-dt-branch lv' + Math.min(depth + 1, 3)) : 'pp-dt-leaf');
    let html = `<div class="${cls}" data-action="treeNode" data-sid="${sid}" data-chain="${chainJson}" data-url="${nodeUrl}" data-isleaf="${isLeaf}" data-snapids="${leafSnapIds}" data-verhint="${escHtml(verHint)}" data-pkghint="${escHtml(pkgHint)}" data-pathid="${escHtml(nodePathId)}">`;
    html += arrow;
    html += innerIcon;
    html += `<span class="tree-name" data-tip="${escHtml(label)}">${escHtml(label)}</span>`;
    html += `<span class="tree-meta">${childCount}${snapCount}${freshBadge}${hintBadge}</span>`;
    html += `</div>`;

    if (hasChildren) {
      html += `<div id="${childDivId}" class="tree-children hidden" data-target="${childDivId}">`;
      children.forEach(childNode => { html += renderNode(childNode, depth + 1); });
      html += `</div>`;
    }

    // Snapshot table for leaf nodes — NO LONGER rendered here.
    // Clicking a leaf node now filters the right panel to that URL and expands the row there.
    // Empty leaves still show the placeholder div so tree height is consistent.
    if (isPkg && snaps.length === 0) {
      html += `<div class="tree-children hidden mb8">
        <div class="muted-box">
          暂无采集数据<div class="fs11 mt2">页面可能返回登录页或无数据包</div>
        </div></div>`;
    }

    return html;
  }

  let treeHtml = '<div class="font-system">';
  const rootChildren = Object.values(root.__children || {});
  rootChildren.forEach(node => { treeHtml += renderNode(node, 0); });
  treeHtml += '</div>';
  return treeHtml;
}

function pkgTableToggle(el) {
  var targetId = el.getAttribute('data-target');
  if (!targetId) return;
  var target = document.getElementById(targetId);
  if (!target) return;
  var isOpen = !target.classList.contains('hidden');
  target.classList.toggle('hidden', isOpen);
  el.innerHTML = isOpen ? '&#9658;' : '&#9660;';
}

function pkgTableToggleById(targetId) {
  if (!targetId) return;
  var target = document.getElementById(targetId);
  if (!target) return;
  var isOpen = !target.classList.contains('hidden');
  target.classList.toggle('hidden', isOpen);
  // Also toggle the arrow in the parent tree-node
  var node = target.previousElementSibling;
  if (node && node.classList.contains('tree-node')) {
    var arrow = node.querySelector('.tree-arrow');
    if (arrow) arrow.innerHTML = isOpen ? '&#9658;' : '&#9660;';
  }
}

function treeToggle(el, extraTargetId) {
  var node = el.closest ? el.closest('.tree-node') : el;
  // .tree-children is the next sibling of .tree-node
  var ch = node.nextElementSibling;
  if (!ch || !ch.classList.contains('tree-children')) return;
  var isOpen = !ch.classList.contains('hidden');
  ch.classList.toggle('hidden', isOpen);
  // Toggle extra target (snapshot table) if provided
  if (extraTargetId) {
    var extra = document.getElementById(extraTargetId);
    if (extra) extra.classList.toggle('hidden', isOpen);
  }
  // Update arrow inside this node
  var arrow = node.querySelector('.tree-arrow');
  if (arrow) arrow.innerHTML = isOpen ? '&#9658;' : '&#9660;';
}

function editPkgType(id){
  const prods=window._allProducts||[];
  const p=prods.find(x=>x.id===id);
  if(!p){toast('产品不存在','error');return;}

  const MAP={sys:'系统',rule:'规则',nti:'威胁情报',av:'病毒库',apprule:'应用规则',url:'URL库',wcs:'恶意站点',judge:'研判',geo:'地理库',interface:'接口',special:'特殊',other:'其他',merge:'合并',client:'客户端',av_stream:'流式病毒库',test:'测试',engine:'引擎'};

  // 解析 package_type（新格式 {types:[], paths:[], modes:{}} 或旧格式 [...]）
  let pt={types:[], paths:[], modes:{}};
  try{
    if(typeof p.package_type==='string'){
      const parsed=JSON.parse(p.package_type);
      if(parsed.types){pt=parsed;}
      else if(Array.isArray(parsed)){pt.types=parsed; pt.paths=[]; pt.modes={};} // 旧格式
    }
  }catch{}

  // 如果有未确认的包类型变化 → 显示 diff 确认弹窗
  if(p.package_type_changed==1 && p.package_type_discovered){
    let disc={types:[], paths:[], modes:{}};
    try{
      // API 里 package_type_discovered 已解析为对象；兼容字符串形式
      const raw=p.package_type_discovered;
      const r=typeof raw==='string'?JSON.parse(raw):raw;
      if(r&&r.types){disc=r;}
      disc.modes=disc.modes||{};
      disc.paths=disc.paths||[];
      disc.types=disc.types||[];
    }catch{}
    const currentSet=new Set(pt.types);
    const discSet=new Set(disc.types);
    const added=[...discSet].filter(x=>!currentSet.has(x));
    const removed=[...currentSet].filter(x=>!discSet.has(x));

    // 路径级差异：后端在「包类型集合未变、但目录路径 URL/文件/类型分布变化」时也会标记待确认，
    // 旧文案只写「包类型集合无变化，但采集时检测到差异」，用户看不出差异在哪 — 这里直接列出明细。
    const _pkgKey=x=>Array.isArray(x.chain)&&x.chain.length?'c:'+x.chain.join('\u0001'):'u:'+(x.url||'');
    const _pkgName=x=>{const ch=Array.isArray(x.chain)?x.chain:[];return ch.length?ch[ch.length-1]:(x.url||'未命名路径');};
    const curPaths=Array.isArray(pt.paths)?pt.paths:[];
    const newPaths=Array.isArray(disc.paths)?disc.paths:[];
    const curPathMap=new Map(curPaths.map(x=>[_pkgKey(x),x]));
    const newPathMap=new Map(newPaths.map(x=>[_pkgKey(x),x]));
    const pathAdded=newPaths.filter(x=>!curPathMap.has(_pkgKey(x)));
    const pathRemoved=curPaths.filter(x=>!newPathMap.has(_pkgKey(x)));
    const pathModified=newPaths.filter(x=>{
      const o=curPathMap.get(_pkgKey(x));
      if(!o)return false;
      return (o.url||'')!==(x.url||'')||JSON.stringify(o.types||[])!==JSON.stringify(x.types||[]);
    });
    const typeModeDiff=disc.types.filter(t=>(disc.modes[t]||'auto')!==((pt.modes||{})[t]||'auto'));
    const _typeName=t=>escHtml(MAP[t]||t);

    let typeVal;
    if(added.length||removed.length){
      typeVal=[...added.map(t=>`<span class="pkg-pill is-add">+${_typeName(t)}</span>`),...removed.map(t=>`<span class="pkg-pill is-del">-${_typeName(t)}</span>`)].join('');
    }else{
      typeVal='<span class="disabled-13">包类型种类未变</span>';
    }

    const hasPathDiff=pathAdded.length||pathRemoved.length||pathModified.length;
    let pathVal;
    if(hasPathDiff){
      const pills=[];
      if(pathAdded.length)pills.push(`<span class="pkg-pill is-add">新增 ${pathAdded.length} 条</span>`);
      if(pathRemoved.length)pills.push(`<span class="pkg-pill is-del">移除 ${pathRemoved.length} 条</span>`);
      if(pathModified.length)pills.push(`<span class="pkg-pill is-mod">更新 ${pathModified.length} 条</span>`);
      const lines=[];
      const fmtPathP=x=>`<b>${escHtml(_pkgName(x))}</b>${x.url?` <span>${escHtml(x.url)}</span>`:''}`;
      pathModified.slice(0,3).forEach(x=>{
        const o=curPathMap.get(_pkgKey(x));
        lines.push(`<div>更新 ${fmtPathP(x)}${o&&o.url&&o.url!==x.url?`（原 ${escHtml(o.url)}）`:''}</div>`);
      });
      pathAdded.slice(0,3).forEach(x=>lines.push(`<div>新增 ${fmtPathP(x)}</div>`));
      pathRemoved.slice(0,3).forEach(x=>lines.push(`<div>移除 ${fmtPathP(x)}</div>`));
      const rest=Math.max(0,pathModified.length-3)+Math.max(0,pathAdded.length-3)+Math.max(0,pathRemoved.length-3);
      if(rest)lines.push(`<div>… 等共 ${rest} 条</div>`);
      pathVal=pills.join('')+`<div class="pkg-diff-list">${lines.join('')}</div>`;
    }else{
      pathVal='<span class="disabled-13">目录路径未变</span>';
    }

    let modeVal='';
    if(typeModeDiff.length){
      modeVal=`<div class="pkg-diff-row"><div class="pkg-diff-label">采集模式</div><div class="pkg-diff-val">${typeModeDiff.map(t=>`<span class="pkg-pill is-mod">${_typeName(t)} → ${escHtml(disc.modes[t]||'auto')}</span>`).join('')}</div></div>`;
    }

    const nothingChanged=!(added.length||removed.length||hasPathDiff||typeModeDiff.length);
    const typeChanged=!!(added.length||removed.length);
    let titleTxt;
    if(nothingChanged)titleTxt='采集结果与当前配置一致';
    else if(typeChanged&&hasPathDiff)titleTxt='包类型与目录检测到变化';
    else if(typeChanged)titleTxt='包类型检测到变化';
    else if(hasPathDiff)titleTxt='目录路径检测到变化';
    else titleTxt='采集模式检测到变化';

    // 目录树展示 disc.paths（复用新的树形渲染）
    let pathTreeHtml = '';
    if (disc.paths && disc.paths.length) {
      // 用 disc 的 modes 渲染树
      const discPt = { types: disc.types, paths: disc.paths, modes: disc.modes || {} };
      const discTreeHtml = buildTreeHtml(discPt, MAP);
      pathTreeHtml = `<div class="mt12 fs11 text-gray-muted mb6">${icon('folder')} 采集到的目录结构</div><div class="pt-list pt-list-sm" id="pt-type-list">${discTreeHtml}</div>`;
    }

    // 智能警告
    let rulesWarning='';
    if(removed.length && disc.affected_rules && disc.affected_rules.length){
      const ruleItems=disc.affected_rules.map(r=>
        `<div class="mt4">
          <span class="text-purple fw600">${escHtml(r.name)}</span>
          <span class="danger-text-12 ml6">
            ${(r.removed_types||[]).map(t=>MAP[t]||t).join(', ')}
          </span>
        </div>`
      ).join('');
      rulesWarning=`<div class="diff-danger-box">
        <div class="danger-text-12 fw600 mb6">${icon('alert')} 以下订阅规则引用了将被删除的包类型，采纳后这些规则对此产品将不再推送：</div>
        ${ruleItems}
      </div>`;
    }

    const hintHtml=nothingChanged
      ? `<div class="pkg-diff-hint">本次采集结果与当前确认配置一致，只是「待确认」标记尚未清除；点 <b>采纳变化</b> 或 <b>保留原样</b> 都会消除该提示。</div>`
      : `<div class="pkg-diff-hint"><b>采纳变化</b>：把本次采集结果设为新的确认配置并清除待确认；<b>保留原样</b>：沿用当前配置，同时清除待确认标记。</div>`;
    const diffBox=`<div class="pkg-diff-box">
      <div class="pkg-diff-row"><div class="pkg-diff-label">包类型</div><div class="pkg-diff-val">${typeVal}</div></div>
      <div class="pkg-diff-row"><div class="pkg-diff-label">目录路径</div><div class="pkg-diff-val">${pathVal}</div></div>
      ${modeVal}
    </div>`;

    _showModal('pkgtype');
    modalBody('pkgtype',`<div class="modal-body">
      <div class="title-15">${icon('alert')} ${titleTxt} <span class="gray-muted-12-400">「${escHtml(p.name)}」</span></div>
      ${diffBox}
      ${rulesWarning}
      ${pathTreeHtml}
      ${hintHtml}
      <div class="modal-form-actions">
        <button type="button" class="btn btn-primary" data-on-click="confirmPkgTypeChange" data-args='${_dataArgs(id, 'apply')}'>${icon('check')} 采纳变化</button>
        <button type="button" class="btn" data-on-click="confirmPkgTypeChange" data-args='${_dataArgs(id, 'keep')}'>保留原样</button>
        <button type="button" class="btn btn-outline ml-auto" data-on-click="closeModal" data-args='${_dataArgs('pkgtype')}'>取消</button>
      </div>
    </div>`);
    window._ptModes={};
    disc.types.forEach(t=>{ window._ptModes[t]=disc.modes[t]||'auto'; });
    window._ptDiscovered=disc;
    return;
  }

  // ── 正常编辑模式 ────────────────────────────────────────────
  if(pt.types.length===0){
    _showModal('pkgtype');
    modalBody('pkgtype',`<div class="p24">
      <div class="title-15">${icon('box')} 包类型设置 <span class="gray-muted-12-400">「${escHtml(p.name)}」</span></div>
      <div class="disabled-13 ta-center p12">
        尚未发现包类型，请先对该产品进行<span class="text-purple pointer" data-on-click="_applyAndRefreshPkgType" data-args='${_dataArgs(id)}'>全量采集</span>
      </div>
      <div class="flex gap8 mt20">
        <button class="btn" data-on-click="closeModal" data-args='${_dataArgs('pkgtype')}'>关闭</button>
      </div>
    </div>`);
    return;
  }

  // 构建目录树（使用独立函数）
  const treeHtml = buildTreeHtml(pt, MAP);

  // 弹窗内容：清洗后的可折叠路径树 + 每包采集模式 + 保存/取消
  _showModal('pkgtype');
  modalBody('pkgtype',`<div class="modal-body">
    <div class="title-15">${icon('box')} 包类型设置 <span class="gray-muted-12-400">「${escHtml(p.name)}」</span></div>
    <div class="pp-chain-tip pt-summary">共 ${pt.types.length} 种包类型，${(pt.paths||[]).length} 条路径 · 点击分支标题展开/收起</div>
    <div class="pt-list">
      ${treeHtml}
    </div>
    <div class="modal-form-actions">
      <button class="btn btn-outline" data-on-click="closeModal" data-args='${_dataArgs('pkgtype')}'>取消</button>
      <button class="btn btn-primary" data-on-click="savePkgType" data-args='${_dataArgs(id)}'>保存</button>
    </div>
  </div>`);

  // 初始化 modes
  window._ptModes = {};
  window._ptPaths = pt.paths || [];
  pt.types.forEach(t => { window._ptModes[t] = pt.modes && pt.modes[t] || 'auto'; });
}

async function savePkgType(id){
  const modes = window._ptModes || {};
  // types 来自 modes 的 key（由树形控件的 mode selector 更新）
  const types = Object.keys(modes);

  // 构建新格式: {types:[...], paths:[...], modes:{...}}
  const finalModes = {};
  types.forEach(t => {
    const m = modes[t] || 'auto';
    if (m !== 'auto') finalModes[t] = m;
  });
  const pkg_type = { types, paths: window._ptPaths || [], modes: finalModes };

  const r = await api(`/system/products/${id}`,{method:'PUT',body:JSON.stringify({package_type:JSON.stringify(pkg_type)})});
  if(r.code===0){
    toast('包类型已保存','success');
    closeModal('pkgtype');
    await products(true);
  }else{
    toast(r.message||'保存失败','error');
  }
}

async function confirmPkgTypeChange(id, action){
  if(action==='apply'){
    const selEls=document.querySelectorAll('#pt-type-list select[data-type]');
    const disc=window._ptDiscovered||{types:[],paths:[],modes:{}};
    const updatedModes={};
    selEls.forEach(sel=>{ updatedModes[sel.dataset.type]=sel.value; });
    const finalPkg={types:disc.types, paths:disc.paths||[], modes:updatedModes};
    await api(`/system/products/${id}`,{method:'PUT',body:JSON.stringify({
      package_type:JSON.stringify(finalPkg),
      package_type_discovered:'',
      package_type_changed:0
    })});
    toast('已采纳新包类型','success');
  }else if(action==='keep'){
    await api(`/system/products/${id}`,{method:'PUT',body:JSON.stringify({
      package_type_discovered:'',
      package_type_changed:0
    })});
    toast('已保留原包类型','success');
  }
  closeModal('pkgtype');
  await products(true);
}

function _setPtMode(key,val){window._ptModes[key]=val;}
function _applyAndRefreshPkgType(id){closeModal('pkgtype');refreshPkgType(id);}

async function refreshPkgType(id){
  // 触发刷新 → POST → SSE 轮询 → 圆形进度环 + 日志浮动窗口
  const row=document.getElementById('pr-'+id);
  const slot=row?row.querySelector('.prod-refresh-slot'):null;

  // 触发后台任务
  const r=await api(`/system/products/${id}/refresh-pkg-type`,{method:'POST'});
  if(r.code!==0){
    toast(r.message||'启动失败','error');
    return;
  }
  if(!slot) toast('已启动包类型刷新，完成后列表将自动更新','success');

  // 行内状态列显示进度环（点环可看日志）；产品不在当前页时只跑任务不显示进度环
  let ring=null;
  const progId=`rprog-${id}`;
  if(slot){
    slot.querySelectorAll('.refresh-ring').forEach(x=>x.remove());
    ring=document.createElement('span');
    ring.id=progId;
    ring.className='refresh-ring';
    ring.innerHTML=`<svg width="28" height="28" viewBox="0 0 28 28" data-on-click="showRefreshLog" data-args='${_dataArgs(id)}'><circle cx="14" cy="14" r="11" fill="none" stroke="var(--gray-border)" stroke-width="2.5"/><circle id="${progId}-arc" cx="14" cy="14" r="11" fill="none" stroke="#7c3aed" stroke-width="2.5" stroke-dasharray="69.1" stroke-dashoffset="69.1" stroke-linecap="round" transform="rotate(-90 14 14)"/><text id="${progId}-txt" x="14" y="19" text-anchor="middle" font-size="9" fill="#7c3aed" font-weight="700">·</text></svg>`;
    slot.appendChild(ring);
  }
  const busyBtns=row?Array.from(row.querySelectorAll('.prod-retry, .prod-act-refresh')):[];
  busyBtns.forEach(b=>{b.disabled=true;});

  // 预建立日志窗口（隐藏）
  const logId=`rlog-${id}`;
  if(!document.getElementById(logId)){
    const logDiv=_createFloatLog(logId, '📋 包类型刷新日志', {bodyClass: 'log-body'});
    document.body.appendChild(logDiv);
  }

  // 轮询方式获取进度（每 2 秒一次，兼容长任务）
  let done=false;
  let pollTimer=null;
  _productsPollCleanup=()=>{done=true;if(pollTimer){clearInterval(pollTimer);pollTimer=null;}};
  function updateRing(state){
    if(!state) return;
    const arc=document.getElementById(`${progId}-arc`);
    const txt=document.getElementById(`${progId}-txt`);
    if(arc&&txt){
      // Phase format: 'fetching_home' | 'fetching_ver (3/7)' | 'done' | 'error'
      const rawPhase = state.phase || '';
      let pct = 0;
      const verMatch = rawPhase.match(/fetching_ver \((\d+)\/(\d+)\)/);
      if (verMatch) {
        const cur = parseInt(verMatch[1]);
        const tot = parseInt(verMatch[2]);
        pct = 25 + Math.round((cur / tot) * 70);
      } else if (rawPhase === 'fetching_home') {
        pct = 10;
      } else if (rawPhase === 'done') {
        pct = 100;
      } else if (rawPhase === 'error') {
        pct = 100;
      }
      arc.setAttribute('stroke-dashoffset', 69.1*(1-pct/100));
      txt.textContent = pct === 100 ? (rawPhase === 'error' ? '✗' : '✓') : `${pct}`;
    }
    if(state.log_lines&&state.log_lines.length){
      const win=document.getElementById(logId);
      if(win){
        win.classList.remove('hidden');
        win.querySelector('.log-body').innerHTML=state.log_lines.map(l=>`<div class="rd-ver-line">${escHtml(l)}</div>`).join('');
        win.querySelector('.log-body').scrollTop=win.querySelector('.log-body').scrollHeight;
      }
    }
    if(state.phase==='done'||state.phase==='error'||!state.active){
      done=true;
      if(pollTimer){clearInterval(pollTimer);pollTimer=null;}
      const isError = state.phase==='error';
      // 终态视觉:成功保留绿色 ✓,失败切红色 ✗ + 添加 tooltip
      if(isError && arc && txt){
        arc.setAttribute('stroke', 'var(--danger)');
        txt.setAttribute('fill', 'var(--danger)');
      }
      // 提取最后一条错误日志做 tooltip(失败时);成功时用路径数
      const lastLog = (state.log_lines && state.log_lines.length)
        ? state.log_lines[state.log_lines.length-1] : '';
      if(ring){
        ring.dataset.tip = isError
          ? `✗ 刷新失败:${lastLog||'未知错误'}`
          : `✓ 刷新成功,点击查看日志`;
      }
      // 失败时显示 toast(单行简短提示)；无行内进度环时终态也给提示
      if(isError){
        toast('包类型刷新失败:'+(lastLog||'未知错误'),'error');
      }else if(!ring){
        toast('包类型刷新完成','success');
      }
      // 保留 3s 让用户看到结果,然后移除 + 刷新产品表（保留筛选/排序/页码）
      setTimeout(async()=>{
        if(ring)ring.remove();
        busyBtns.forEach(b=>{b.disabled=false;});
        await products(true);
      },3000);
    }
  }

  // 触发后立即查询一次初始状态，然后每 2 秒轮询
  async function poll(){
    if(done) return;
    const r=await api(`/system/products/${id}/refresh-pkg-status`);
    if(r.code===0){
      updateRing(r.data);
    }
  }

  poll(); // 立即查一次
  pollTimer=setInterval(poll, 2000); // 每 2 秒轮询一次
  // 最多轮询 120 秒（60次 × 2s），防止无限等待
  setTimeout(()=>{if(!done){done=true;if(pollTimer){clearInterval(pollTimer);}if(ring)ring.remove();busyBtns.forEach(b=>{b.disabled=false;});}},120000);
}

function showRefreshLog(id){
  const w=document.getElementById(`rlog-${id}`);
  if(w){ w.classList.toggle('hidden'); }
}

// 产品列表：状态分段筛选 + 搜索 + 排序 + 分页（2026-12-29 产品管理页 UI 改版）
window._prodPage = 1;
window._prodPageSize = window.innerWidth <= 768 ? 10 : 20;
window._prodFilter = 'all';
window._prodSort = 'default';
window._prodQuery = '';

const PROD_TABS=[['all','全部'],['enabled','启用'],['disabled','禁用'],['pending','待确认'],['error','采集异常']];

function _prodCounts(list){
  const c={all:0,enabled:0,disabled:0,pending:0,error:0};
  (list||[]).forEach(p=>{
    c.all++;
    if(p.is_active)c.enabled++; else c.disabled++;
    if(p.package_type_changed)c.pending++;
    if(p.is_active&&p.health_status==='error')c.error++;
  });
  return c;
}

function _renderProdTabs(){
  const el=document.getElementById('prod-tabs');
  if(!el)return;
  const c=_prodCounts(window._allProducts||[]);
  const cur=window._prodFilter||'all';
  el.innerHTML=PROD_TABS.map(([k,label])=>{
    const on=cur===k;
    const cnt=c[k]|0;
    const danger=k==='error'&&cnt>0?' is-danger':'';
    return `<button type="button" role="tab" aria-selected="${on}" class="prod-tab${on?' is-active':''}" data-on-click="prodSetFilter" data-args='${_dataArgs(k)}'>${label}<span class="prod-tab-cnt${danger}">${cnt}</span></button>`;
  }).join('');
}

function prodSetFilter(key){
  if(!PROD_TABS.some(([k])=>k===key))return;
  window._prodFilter=key;
  window._prodPage=1;
  _renderProdTabs();
  filterProducts(false);
}

function prodClearSearch(){
  const el=document.getElementById('prod-search');
  if(el){el.value='';el.focus();}
  window._prodQuery='';
  filterProducts();
}

function prodResetFilters(){
  window._prodFilter='all';
  window._prodSort='default';
  window._prodQuery='';
  window._prodPage=1;
  const s=document.getElementById('prod-search'); if(s)s.value='';
  const so=document.getElementById('prod-sort'); if(so)so.value='default';
  _renderProdTabs();
  filterProducts(false);
}

function _prodMatchesFilter(p){
  const f=window._prodFilter||'all';
  if(f==='enabled')return !!p.is_active;
  if(f==='disabled')return !p.is_active;
  if(f==='pending')return !!p.package_type_changed;
  if(f==='error')return !!p.is_active&&p.health_status==='error';
  return true;
}

function _prodMatchesQuery(p,q){
  if(!q)return true;
  const hay=[p.name,p.display_name,p.entry_url,p.category||'',String(p.id)].filter(Boolean).join(' ').toLowerCase();
  return q.split(/\s+/).every(t=>hay.indexOf(t)>=0);
}

function _prodSortList(list,sort){
  const byName=(a,b)=>String(a.name||'').localeCompare(String(b.name||''),'zh-Hans-CN')||a.id-b.id;
  const ts=v=>_parseServerMs(v)||0;
  if(sort==='name_asc')list.sort(byName);
  else if(sort==='name_desc')list.sort((a,b)=>byName(b,a));
  else if(sort==='recent_desc')list.sort((a,b)=>ts(b.last_collected_at)-ts(a.last_collected_at)||a.id-b.id);
  else if(sort==='recent_asc')list.sort((a,b)=>ts(a.last_collected_at)-ts(b.last_collected_at)||a.id-b.id);
  return list;
}

function _prodRelTime(t){
  const ms=_parseServerMs(t);
  if(ms===null)return '—';
  const diff=Date.now()-ms;
  if(diff<60*1000)return '刚刚';
  const m=Math.floor(diff/60000);
  if(m<60)return m+' 分钟前';
  const h=Math.floor(m/60);
  if(h<24)return h+' 小时前';
  const d=Math.floor(h/24);
  if(d<30)return d+' 天前';
  return fmtTZ(t,false);
}

// 产品列表「监控包类型」列：复用路径选择的清洗层级，按顶层路径分组汇总（如「信息技术应用创新系列 9」）；
// 没有可用 chain 时回退旧的包类型汇总，保持历史数据兼容。
function _prodPkgPathSummary(p){
  if (!p || typeof _cpBuildProductTree !== 'function') return null;
  let pt = p.package_type;
  if (typeof pt === 'string') {
    try { pt = JSON.parse(pt); } catch(e) { return null; }
  }
  if (!pt || !Array.isArray(pt.paths) || !pt.paths.length) return null;
  const valid = pt.paths.filter(x => x && Array.isArray(x.chain) && x.chain.length >= 2);
  if (!valid.length) return null;
  const prodName = String(p.name || p.display_name || valid[0].chain[0] || '');
  const tree = _cpBuildProductTree(valid, prodName);
  if (!tree || !tree.pathCount) return null;
  const kids = [...tree.children.values()].map(c => ({
    label: c.disp || c.label || '',
    count: c.pathCount || 0,
    hasChildren: !!(c.children && c.children.size),
  }));
  if (!kids.length) return null;
  return {total: tree.pathCount, kids};
}

function _prodPkgChips(p){
  const full=fmtPkgTypes(p.package_type);
  const parts=full?full.split(/,\s*/).filter(Boolean):[];
  const summary=_prodPkgPathSummary(p);
  let h='';
  if(summary && summary.kids.length){
    const max=2;
    const kids=summary.kids.slice().sort((a,b)=>b.count-a.count);
    kids.slice(0,max).forEach(k=>{
      const meta=k.hasChildren ? {ico:'folder', cls:''} : (typeof _ppLeafMeta==='function' ? _ppLeafMeta(k.label) : {ico:'file', cls:''});
      h+=`<span class="prod-pkg-chip"><span class="prod-pkg-ico">${icon(meta.ico)}</span><span class="prod-pkg-lbl">${escHtml(k.label)}</span><b>${escHtml(String(k.count))}</b></span>`;
    });
    if(kids.length>max)h+=`<span class="prod-pkg-chip is-more">+${kids.length-max}</span>`;
  }else if(!parts.length){
    h='<span class="prod-pkg-chip is-empty">未设置</span>';
  }else{
    const max=2;
    parts.slice(0,max).forEach(part=>{
      const m=part.match(/^(.*?)\((\d+)\)$/);
      if(m)h+=`<span class="prod-pkg-chip">${escHtml(m[1].trim())}<b>${escHtml(m[2])}</b></span>`;
      else h+=`<span class="prod-pkg-chip">${escHtml(part.trim())}</span>`;
    });
    if(parts.length>max)h+=`<span class="prod-pkg-chip is-more">+${parts.length-max}</span>`;
  }
  if(p.package_type_changed)h+='<span class="prod-pkg-chip is-warn">待确认</span>';
  return h;
}

function _prodPkgCell(p){
  const full=fmtPkgTypes(p.package_type)||'未设置';
  const summary=_prodPkgPathSummary(p);
  const tip=summary ? ('点击设置包类型与路径（共 '+summary.total+' 条路径）：'+full) : ('点击设置包类型：'+full);
  return `<button type="button" class="prod-pkg-btn" data-on-click="editPkgType" data-args='${_dataArgs(p.id)}' data-tip="${escHtml(tip)}" aria-label="设置 ${escHtml(p.name)} 的包类型">${_prodPkgChips(p)}</button>`;
}

function _renderProductPager(total){
  const el=document.getElementById('prodPager');
  if(!el) return;
  const size=window._prodPageSize||20;
  const pages=Math.max(1,Math.ceil(total/size));
  if(window._prodPage>pages) window._prodPage=pages;
  const page=window._prodPage;
  const from=total?(page-1)*size+1:0;
  const to=Math.min(total,page*size);
  const btn=(dis,label,n)=>`<button type="button" class="btn btn-xs btn-outline px2-10${dis?' pager-btn-disabled':''}" ${dis?'disabled':''} data-on-click="prodSetPage" data-args='${_dataArgs(n)}'>${label}</button>`;
  el.innerHTML=`<span>显示 <b class="text-body">${from}–${to}</b> / 共 <b class="text-body">${total}</b> 个产品 · 第 ${page}/${pages} 页</span>
    <span class="ml-auto flex items-center gap6">
      <span class="muted-11">每页</span>
      <select class="sel-sm dd" id="prodPageSize" data-on-change="prodPageSizeChange" aria-label="每页显示产品数">
        <option value="10" ${size===10?'selected':''}>10</option>
        <option value="20" ${size===20?'selected':''}>20</option>
        <option value="50" ${size===50?'selected':''}>50</option>
      </select>
      ${btn(page<=1,'← 上一页',page-1)}${btn(page>=pages,'下一页 →',page+1)}
    </span>`;
}

function prodSetPage(n){
  window._prodPage=Math.max(1,n|0);
  filterProducts(false);
}

function prodPageSizeChange(){
  const v=document.getElementById('prodPageSize')?.value;
  window._prodPageSizeUserSet=true;
  window._prodPageSize=parseInt(v,10)||20;
  window._prodPage=1;
  filterProducts();
}

function _renderProductRows(prods){
  if(prods.length && window.innerWidth<=768 && !window._prodPageSizeUserSet && window._prodPageSize!==10) window._prodPageSize=10;
  const size=window._prodPageSize||20;
  const pages=Math.max(1,Math.ceil(prods.length/size));
  if(window._prodPage>pages) window._prodPage=pages;
  if(window._prodPage<1) window._prodPage=1;
  const slice=prods.slice((window._prodPage-1)*size, window._prodPage*size);
  _renderProductPager(prods.length);
  if(!prods.length){
    const hasAny=(window._allProducts||[]).length>0;
    if(!hasAny){
      return `<tr><td class="empty" colspan="6">${emptyStateHtml('box','暂无产品','点击右上角「自动发现」扫描绿盟更新站点，或「手动添加」录入产品','')}</td></tr>`;
    }
    return `<tr><td class="empty" colspan="6">${emptyStateHtml('search','没有匹配的产品','试试调整状态筛选或搜索关键词','<button type="button" class="btn btn-xs btn-primary" data-on-click="prodResetFilters">清除筛选</button>')}</td></tr>`;
  }
  let h='';
  for(const p of slice){
    const active=!!p.is_active;
    const manual=!!p.is_manual;
    const hlth=p.health_status||'unknown';
    const last=fmtTZ(p.last_collected_at,true);
    const rel=p.last_collected_at?_prodRelTime(p.last_collected_at):'—';
    const rowCls='prod-row'+(active?'':' prod-row-off')+(active&&hlth==='error'?' prod-row-err':'');
    const nameTip=p.name.length>16?` data-tip="${escHtml(p.name)}"`:'';
    let statusHtml;
    if(!active){
      statusHtml=`<span class="prod-hlth prod-hlth-off" data-tip="${escHtml('最近采集：'+(last||'—'))}"><span class="prod-hlth-dot"></span>已禁用</span>`;
    }else if(hlth==='error'){
      statusHtml=`<span class="prod-hlth prod-hlth-err" data-tip="${escHtml('最近采集失败：'+(last||'—'))}"><span class="prod-hlth-dot"></span>异常<span class="prod-hlth-time">${escHtml(rel)}</span><button type="button" class="prod-retry" data-on-click="refreshPkgType" data-args='${_dataArgs(p.id)}' data-tip="重新采集该产品的包类型">重试</button></span>`;
    }else if(hlth==='ok'){
      statusHtml=`<span class="prod-hlth prod-hlth-ok" data-tip="${escHtml('最近采集：'+(last||'—'))}"><span class="prod-hlth-dot"></span>正常<span class="prod-hlth-time">${escHtml(rel)}</span></span>`;
    }else{
      statusHtml=`<span class="prod-hlth prod-hlth-unk"><span class="prod-hlth-dot"></span>未采集</span>`;
    }
    statusHtml+=`<span class="prod-refresh-slot" data-refresh-slot="${p.id}"></span>`;
    h+=`<tr id="pr-${p.id}" class="${rowCls}">
      <td class="prod-check-cell" data-label="选择"><input type="checkbox" class="prod-cb pointer" value="${p.id}" aria-label="选择产品 ${escHtml(p.name)}"></td>
      <td class="prod-switch-cell" data-label="启用">
        <button type="button" class="prod-switch" role="switch" aria-checked="${active}" aria-label="${active?'禁用':'启用'}产品 ${escHtml(p.name)}" data-on-click="confirmToggleActive" data-args='${_dataArgs(p.id, !active)}' data-tip="${active?'点击禁用':'点击启用'}"></button>
      </td>
      <td class="prod-prod-cell" data-label="产品">
        <div class="prod-name"${nameTip}>${escHtml(p.name)}</div>
        <div class="prod-url" data-tip="${escHtml(p.entry_url||'')}">${escHtml(p.entry_url||'—')}</div>
      </td>
      <td class="prod-pkg-cell" data-label="监控包类型">${_prodPkgCell(p)}</td>
      <td class="prod-hlth-cell" data-label="采集状态">${statusHtml}</td>
      <td class="prod-ops-cell" data-label="操作">
        <div class="prod-ops">
          <button type="button" class="prod-act-btn" data-on-click="editProduct" data-args='${_dataArgs(p.id)}' aria-label="${manual?'编辑产品':'查看产品详情'}：${escHtml(p.name)}" data-tip="${manual?'编辑产品':'查看详情'}">${icon(manual?'edit':'info')}</button>
          <button type="button" class="prod-act-btn prod-act-refresh" data-on-click="refreshPkgType" data-args='${_dataArgs(p.id)}' aria-label="刷新包类型：${escHtml(p.name)}" data-tip="${active?'刷新包类型':'启用后可刷新包类型'}"${active?'':' disabled'}>${icon('refresh')}</button>
          <button type="button" class="prod-act-btn" data-on-click="prodCopyEntry" data-args='${_dataArgs(p.id)}' aria-label="复制入口地址：${escHtml(p.name)}" data-tip="${p.entry_url?'复制入口地址':'未设置入口地址'}"${p.entry_url?'':' disabled'}>${icon('copy')}</button>
          <button type="button" class="prod-act-btn is-danger" data-on-click="delProduct" data-args='${_dataArgs(p.id, p.name)}' aria-label="删除产品：${escHtml(p.name)}" data-tip="删除产品">${icon('trash')}</button>
        </div>
      </td>
    </tr>`;
  }
  return h;
}

function filterProducts(resetPage=true){
  const qEl=document.getElementById('prod-search');
  if(qEl) window._prodQuery=qEl.value||'';
  const sortEl=document.getElementById('prod-sort');
  if(sortEl) window._prodSort=sortEl.value||'default';
  if(resetPage!==false) window._prodPage=1;
  const q=(window._prodQuery||'').trim().toLowerCase();
  const all=window._allProducts||[];
  let list=all.filter(p=>_prodMatchesFilter(p)&&_prodMatchesQuery(p,q));
  list=_prodSortList(list.slice(), window._prodSort);
  const tbody=document.getElementById('prod-tbody');
  if(!tbody)return;
  tbody.innerHTML=_renderProductRows(list);
  if(typeof _updateBatchUI==='function') _updateBatchUI();
}

function _prodFind(id){
  return (window._allProducts||[]).find(x=>String(x.id)===String(id));
}

function prodCopyEntry(id){
  const p=_prodFind(id);
  if(p)_prodCopyUrl(p);
}

function _prodCopyFallback(url){
  const ta=document.createElement('textarea');
  ta.className='prod-copy-tmp';
  ta.value=url;
  document.body.appendChild(ta);
  ta.select();
  let ok=false;
  try{ok=document.execCommand('copy');}catch(e){}
  ta.remove();
  return ok;
}

function _prodCopyUrl(p){
  const url=(typeof vendorBase==='function'?vendorBase():'')+(p.entry_url||'');
  const done=ok=>toast(ok?'已复制入口地址':'复制失败，请手动复制',ok?'success':'error');
  if(typeof navigator!=='undefined'&&navigator.clipboard&&navigator.clipboard.writeText){
    navigator.clipboard.writeText(url).then(()=>done(true)).catch(()=>done(_prodCopyFallback(url)));
  }else{
    done(_prodCopyFallback(url));
  }
}

async function _handleDiscBtn(){
  if(window._pendingDiscResult){
    showDiscoverResult(window._pendingDiscResult, !!window._pendingDiscStale);
    return;
  }
  // 内存没有,实时查API(stale 恢复场景)
  try {
    const s=await api('/system/products/discover/status');
    if(s.code===0 && s.data?.phase==='done' && s.data?.result && !s.data?.active){
      window._pendingDiscResult=s.data.result;
      window._pendingDiscStale=!!s.data.is_stale;
      updateNavPendingBadge();
      showDiscoverResult(window._pendingDiscResult, window._pendingDiscStale);
      return;
    }
  } catch(e){}
  // 二次确认文案:用 .info-bar(跟手动添加表单一致)+ 简短下方说明,
  // 视觉统一两个流程的提示风格。弹窗用 discConfirmAct (580px 紫边框),
  // 跟手动添加弹窗宽度一致。
  discConfirmAct(
    '即将开始自动发现',
    async ()=>{ discoverProductsBanner(); },
    'search',
    '启动发现',
    `<div class="info-bar">
       <div class="flex items-start gap8">
         <span class="fs16 lh1">🔍</span>
         <div class="flex-1">
           <div class="fw600-mb4">什么时候用自动发现?</div>
           <div class="lh17">
             • <b>用途:</b>扫描绿盟更新站点,自动发现新增/下线产品 + 重新发现每个产品的包类型路径<br>
             • <b>场景:</b><br>
               &nbsp;&nbsp;◦ 首次接入系统初始化产品库<br>
               &nbsp;&nbsp;◦ 绿盟上线新产品,要纳入订阅<br>
               &nbsp;&nbsp;◦ <b>没找到自己想要关注的产品 / 包类型时</b> — 用「<span class="text-purple">🔍 自动发现</span>」全量扫描
                 或在产品列表点 <span class="text-purple">🔄 刷新</span> 重采单个产品<br>
             • <b>耗时:</b>长任务,后台跑,可中途停止<br>
             <small class="text-disabled d-block mt6">
               💡 后台每 4 小时自动轮询已发现产品(quick cycle,见「系统配置」可调)。<br>
               全量目录重爬(full scan)目前不自动跑 — 需要时手动点「🔍 自动发现」
             </small>
           </div>
         </div>
       </div>
     </div>`
  );
}

// discoverProductsBanner() — 不弹模态,直接走 banner 浮动条路径
// (banner 在产品页右上显示,mini-btn 在右下隐藏 banner 时出现)。
// 旧 discoverProducts() 弹模态(spinner + 进度条),但 banner 已经显示同样信息,
// 模态冗余砍掉。
async function discoverProductsBanner(){
  // 复用原 discoverProducts() 的启动逻辑(POST + 轮询),但砍掉模态
  const r=await api('/system/products/discover',{method:'POST'});
  if(r.code===409){
    // 已经在运行中(tab B 重复点 tab A 启动的)— 直接显示当前状态
    let active=false;
    for(let i=0;i<3 && !active;i++){
      const s=await api('/system/products/discover/status');
      if(s.code===0 && s.data?.active){active=true;break;}
      if(i<2) await new Promise(r=>setTimeout(r,200));
    }
    if(active){
      // 已经有任务 → 显示 banner,不重复启动
      _checkDiscBanner();
    } else {
      toast('没有正在运行的自动发现任务,请刷新页面','warn');
    }
    return;
  } else if(r.code!==0){
    toast(r.message||'启动失败','error');
    return;
  }
  // 任务已启动 → 切到产品页显示 banner 或检查 banner 是否已起
  // (用户点按钮时通常已在产品页;若不在,主动 showPage 让 banner 显示)
  if(!document.getElementById('disc-area')){
    showPage('products');
  }
  // 立即拉一次 status,触发 banner 显示（新任务强制恢复已隐藏的 banner）
  _checkDiscBanner(true);
  toast('自动发现已启动,底部 banner 显示进度','success');
}

// ── 渲染带颜色的日志行(全局,discover 和 confirm 共用)────────────
// 兼容 2 种格式:旧 string(confirm 流程用)+ 新 entry{ts,level,product,msg}(discover 流程用)。
// 按 entry.level 着色,product 标记小角标。fallback 走 emoji 前缀推断(向后兼容 confirm)。
const _LOG_LEVEL_CLASS = {
  info: 'text-gray-muted',
  success: 'text-success-text',
  warn: 'text-warn',
  error: 'text-danger',
};
function renderLogLine(l){
  // 兼容 entry 对象(后端结构化日志)
  if(l && typeof l === 'object' && 'msg' in l){
    const lv = _LOG_LEVEL_CLASS[l.level] || 'text-gray-muted';
    const strong = (l.level==='error'||l.level==='success') ? ' fw600' : '';
    const productBadge = l.product
      ? `<span class="badge-purple-inline">${escHtml(l.product)}</span>`
      : '';
    const ts = l.ts ? `<span class="disabled-10 mr4">${escHtml(l.ts.split('T')[1]?.slice(0,8)||'')}</span>` : '';
    return `<div class="disc-log-line ${lv}${strong}">${ts}${escHtml(l.msg)}${productBadge}</div>`;
  }
  // 兼容旧 string(confirm 流程暂未结构化)
  const txt = escHtml(String(l));
  if(txt.startsWith('🔍')) return `<div class="rd-ver-line text-primary">${txt}</div>`;
  if(txt.startsWith('📦')&&txt.includes('发现包类型')) return `<div class="rd-ver-line text-purple fw600">${txt}</div>`;
  if(txt.startsWith('  →')) return `<div class="rd-ver-line text-cyan">${txt}</div>`;
  if(txt.startsWith('✅')||txt.startsWith('✔')) return `<div class="rd-ver-line text-success-text fw600">${txt}</div>`;
  if(txt.startsWith('❌')||txt.startsWith('⚠️')) return `<div class="rd-ver-line text-danger">${txt}</div>`;
  if(txt.startsWith('[')) return `<div class="rd-ver-line text-disabled">${txt}</div>`;
  return `<div class="rd-ver-line text-gray-muted">${txt}</div>`;
}

async function discoverProducts(){
  // 清除隐藏状态，新任务开始
  window._discBannerHidden=false;
  // 跨 tab 同步:监听 storage 事件,其他 tab 状态变化时刷新本 tab 的 UI
  // 单 tab 不会触发 storage 事件,所以不会有重复刷新
  if(!window._discStorageListener){
    window._discStorageListener = true;
    window.addEventListener('storage', e=>{
      if(e.key === 'nsm_disc_status_update' && e.newValue){
        // 其他 tab 状态变化(phase/result),强制刷一次 _checkDiscBanner
        _checkDiscBanner();
      }
    });
  }
  // 记录模态框启动时间(用于 ETA 估算)
  window._discModalStartTs = Date.now();
  // 预建立日志窗口（隐藏，点击按钮显示）
  const discLogId='disc-float-log';
  if(!document.getElementById(discLogId)){
    const logDiv=_createFloatLog(discLogId, '📋 自动发现日志');
    document.body.appendChild(logDiv);
    window.__discLogId=discLogId; // expose globally for confirmDiscoverResult
  }

  _showModal('disc');
  modalBody('disc',`<div class="p24 ta-center">
    <div class="spin"></div>
    <div class="mt12 gray-muted-14" id="disc-phase">正在启动自动发现…</div>
    <div class="progress-80">
      <div class="progress-fill-purple" id="disc-modal-bar"></div>
    </div>
    <div class="mt10 flex gap8 justify-center wrap">
      <button class="btn-purple-outline" data-on-click="_showById" data-args='${_dataArgs(discLogId)}'>📋 查看日志</button>
      <button class="btn-danger-outline" data-on-click="_cancelDisc">⏹ 停止</button>
    </div>
  </div>`);

  const r=await api('/system/products/discover',{method:'POST'});
  if(r.code===409){
    // 已经在运行中——直接拉起进度 UI，不重复启动
    // tab B 重复点按钮时可能 tab A 刚启动后端 _auto_discover_state 还没完全初始化(竞态),
    // 短暂查 status 拿到 active=false → 走"似乎已结束"分支,体验差。最多重试 3 次 200ms 间隔。
    let active=false;
    for(let i=0;i<3 && !active;i++){
      const s=await api('/system/products/discover/status');
      if(s.code===0 && s.data?.active){active=true;break;}
      if(i<2) await new Promise(r=>setTimeout(r,200));
    }
    if(active){
      // 直接进入轮询渲染
    } else {
      modalBody('disc',`<div class="p24 ta-center">
        <div class="text-amber fs14 mb8">⚠️ 上次任务似乎已结束</div>
        <div class="gray-muted-13">请关闭后重新点击自动发现</div>
        <div class="mt16"><button class="btn" data-on-click="closeModal" data-args='${_dataArgs('disc')}'>关闭</button></div>
      </div>`);
      return;
    }
  } else if(r.code!==0){
    modalBody('disc',`<div class="p24"><div class="danger-600 mb8">启动失败</div><div class="gray-muted-13">${escHtml(r.message||'')}</div><div class="mt16"><button class="btn" data-on-click="closeModal" data-args='${_dataArgs('disc')}'>关闭</button></div></div>`);
    return;
  }

  // 2. 轮询进度
  let done=false;
  let pollTimer=null;
  _productsPollCleanup=()=>{done=true;if(pollTimer){clearInterval(pollTimer);pollTimer=null;}};
  function renderProgress(state){
    const phaseEl=document.getElementById('disc-phase');
    // Phase text + ETA suffix (modal 进度条与 banner 一致)
    let phaseText = formatDiscPhase(state);
    if(state.phase==='discovering_pkg_types' && state.total && state.progress){
      const elapsedSec = (Date.now() - (window._discModalStartTs||Date.now())) / 1000;
      const ratio = state.progress / state.total;
      if(elapsedSec > 5 && ratio > 0.05){
        const remainSec = Math.round(elapsedSec * (1 - ratio) / ratio);
        if(remainSec > 0 && remainSec < 3600){
          phaseText += ` · 约剩 ${remainSec<60?remainSec+'秒':Math.round(remainSec/60)+'分钟'}`;
        }
      }
    }
    if(phaseEl) phaseEl.textContent=phaseText;
    // Progress bar (跟 banner 用同一公式)
    const barEl=document.getElementById('disc-modal-bar');
    if(barEl){
      const p=state.phase==='done'?100:
        state.phase==='scanning_products'?5:
        state.phase==='discovering_pkg_types' && state.total?
          5+Math.round((state.progress/state.total)*90):0;
      barEl.style.width=p+'%';
    }
    // Feed floating log window
    const logBody=document.getElementById(discLogId+'-body');
    if(logBody && state.log_lines?.length){
      logBody.innerHTML=state.log_lines.map(renderLogLine).join('');
      logBody.scrollTop=logBody.scrollHeight;
    }
    return state.phase==='done'||state.phase==='error'||state.phase==='cancelled'||!state.active;
  }

  async function poll(){
    if(done) return;
    const s=await api('/system/products/discover/status');
    if(s.code===0){
      done=renderProgress(s.data);
      if(done){
        clearInterval(pollTimer);
        if(s.data.phase==='done') showDiscoverResult(s.data.result);
        else if(s.data.phase==='cancelled'){toast('自动发现已取消','warn');closeModal('disc');}
        else if(s.data.phase==='error'){toast('自动发现失败: '+(s.data.result?.error_message||s.data.result?.error||''),'error');closeModal('disc');}
      }
    }
  }
  poll();
  pollTimer=setInterval(poll,2000);
  setTimeout(()=>{if(!done){done=true;clearInterval(pollTimer);modalBody('disc',`<div class="p24 ta-center text-danger">发现超时，请重试</div><div class="p8"><button class="btn" data-on-click="closeModal" data-args='${_dataArgs('disc')}'>关闭</button></div>`);}},600000);
}

function showDiscoverResult(result, isStale){
  // 渲染两阶段变更确认
  const prod=result?.products||{};
  const pkgChanges=result?.pkg_changes||{};
  const added=prod.added||[];
  const removed=prod.removed||[];
  const unchanged=prod.unchanged||[];
  const pkgChangedProducts=Object.values(pkgChanges);
  const totalPkgChanges=pkgChangedProducts.reduce((n,c)=>n+(c.added_paths?.length||0)+(c.deleted_paths?.length||0)+(c.modified_paths?.length||0),0);

  const staleWarning=isStale?'<div class="warn-banner"><span class="fs16">⚠️</span><div><b>发现结果已从临时文件恢复</b>（服务重启前未执行确认），请检查以下变更后点击「确认应用变更」。</div></div>':'';

  let summaryHtml=`<div class="flex gap16 mb14 fs13">
    <span class="text-success-text">🆕 新增产品 <b>${added.length}</b></span>
    <span class="text-danger">⛔ 下线产品 <b>${removed.length}</b></span>
    <span class="text-disabled">✔️ 未变 <b>${unchanged.length}</b></span>
    ${totalPkgChanges>0?`<span class="text-purple">📦 包类型变更 <b>${totalPkgChanges}</b> 项 (<b>${pkgChangedProducts.length}</b> 个产品)</span>`:''}
  </div>`;

  let sectionsHtml='';
  // 产品新增
  if(added.length){
    const rows=added.map(p=>`<tr><td>${escHtml(p.name)}</td><td><span class="mono gray-muted-12">${escHtml(p.entry_url||'—')}</span></td></tr>`).join('');
    sectionsHtml+=`<div class="mb10">
      <div class="diff-sec text-success-text" data-on-click="toggleSection" data-args='${_dataArgs('add-prod')}'>
        <span id="sec-icon-add-prod">▾</span>🆕 新增产品 <span class="cnt-success">${added.length}</span>
      </div>
      <div class="tree-box" id="sec-body-add-prod">
        <table class="table m0 fs13"><thead><tr><th>产品名称</th><th>入口URL</th></tr></thead><tbody>${rows}</tbody></table>
      </div>
    </div>`;
  }
  // 产品删除
  if(removed.length){
    const rows=removed.map(p=>`<tr><td>${escHtml(p.name)}</td><td><span class="mono gray-muted-12">${escHtml(p.entry_url||'—')}</span></td></tr>`).join('');
    sectionsHtml+=`<div class="mb10">
      <div class="diff-sec text-danger" data-on-click="toggleSection" data-args='${_dataArgs('rem-prod')}'>
        <span id="sec-icon-rem-prod">▾</span>⛔ 下线产品 <span class="cnt-danger">${removed.length}</span>
      </div>
      <div class="tree-box" id="sec-body-rem-prod">
        <table class="table m0 fs13"><thead><tr><th>产品名称</th><th>入口URL</th></tr></thead><tbody>${rows}</tbody></table>
      </div>
    </div>`;
  }
  // 包类型变更
  if(pkgChangedProducts.length){
    let pkgRows='';
    for(const change of pkgChangedProducts){
      const addedCount=change.added_paths?.length||0;
      const delCount=change.deleted_paths?.length||0;
      const modCount=change.modified_paths?.length||0;
      const segs=[];
      if(addedCount) segs.push(`<span class="text-success-text">+${addedCount} 新增</span>`);
      if(delCount) segs.push(`<span class="text-danger">-${delCount} 删除</span>`);
      if(modCount) segs.push(`<span class="text-amber">±${modCount} 修改</span>`);
      pkgRows+=`<tr>
        <td class="fw600">${escHtml(change.product_name||'')}</td>
        <td class="gray-muted-12">${segs.join(' | ')}</td>
        <td class="ta-right"><button class="btn btn-xs btn-outline" data-on-click="togglePkgDetail" data-args='${_dataArgs(change.entry_url||'')}'>详情</button></td>
      </tr>`;
      // Hidden detail rows
      pkgRows+=`<tr id="pkgdetail-${escHtml(change.entry_url||'')}" class="hidden detail-row">
        <td class="p8x12 fs12" colspan="3">
          ${addedCount?`<div class="mb4"><span class="success-text-600">+ 新增路径</span><ul class="list-indent">${change.added_paths.map(p=>`<li class="break-all"><span class="mono gray-muted-11">${escHtml(p.chain?.join(' → ')||'')}</span></li>`).join('')}</ul></div>`:''}
          ${delCount?`<div class="mb4"><span class="danger-600">- 删除路径</span><ul class="list-indent">${change.deleted_paths.map(p=>`<li class="break-all"><span class="mono gray-muted-11">${escHtml(p.chain?.join(' → ')||'')}</span></li>`).join('')}</ul></div>`:''}
          ${modCount?`<div><span class="text-amber fw600">± 修改类型</span><ul class="list-indent">${change.modified_paths.map(p=>{
            // 多字段 diff:chain / url / types(后端目前只对比 types,所以 chain/url 通常不变)
            // 前端从 entry 自身推老值(chain 从 chain 数组隐含,url 从当前 entry)
            const urlChanged = p.url && p.old_url && p.url !== p.old_url;
            const typesChanged = JSON.stringify(p.old_types||[]) !== JSON.stringify(p.new_types||[]);
            const diffs = [];
            if(urlChanged) diffs.push(`URL: <span class="text-danger">${escHtml(p.old_url||'—')}</span> → <span class="text-success-text">${escHtml(p.url)}</span>`);
            if(typesChanged) diffs.push(`类型: <span class="text-danger">${escHtml((p.old_types||[]).join(','))}</span> → <span class="text-success-text">${escHtml((p.new_types||[]).join(','))}</span>`);
            // chain 长度变化(commit 8c41709 砍 sec 段后常见)
            const oldChainLen = p.old_chain_len;
            const chainLenChanged = oldChainLen != null && oldChainLen !== (p.chain?.length||0);
            if(chainLenChanged) diffs.push(`chain 长度: <span class="text-danger">${oldChainLen}</span> → <span class="text-success-text">${p.chain?.length||0}</span>`);
            if(diffs.length === 0) diffs.push(`类型: ${escHtml((p.old_types||[]).join(','))} → ${escHtml((p.new_types||[]).join(','))}`);
            const warn = urlChanged ? '<span class="text-danger fw700" data-tip="URL 变化属于重大变更,确认前请核对">⚠️</span> ' : '';
            return `<li class="break-all">${warn}<span class="mono gray-muted-11">${escHtml(p.chain?.join(' → ')||'')}</span> — ${diffs.join('; ')}</li>`;
          }).join('')}</ul></div>`:''}
        </td>
      </tr>`;
    }
    sectionsHtml+=`<div class="mb10">
      <div class="diff-sec text-purple" data-on-click="toggleSection" data-args='${_dataArgs('pkg-chg')}'>
        <span id="sec-icon-pkg-chg">▾</span>📦 包类型变更 <span class="cnt-purple">${pkgChangedProducts.length} 个产品</span>
      </div>
      <div class="tree-box" id="sec-body-pkg-chg">
        <table class="table m0 fs13"><thead><tr><th>产品</th><th>变更</th><th></th></tr></thead><tbody>${pkgRows}</tbody></table>
      </div>
    </div>`;
  }

  // 未变化产品
  if(unchanged.length){
    const visCount=Math.min(unchanged.length,5);
    const shown=unchanged.slice(0,visCount);
    const hidden=unchanged.slice(visCount);
    let rows=shown.map(p=>`<tr><td>${escHtml(p.name)}</td><td><span class="mono gray-muted-12">${escHtml(p.entry_url||'—')}</span></td></tr>`).join('');
    if(hidden.length){
      rows+=`<tr id="disc-unchanged-extra" class="hidden">${hidden.map(p=>`<tr><td>${escHtml(p.name)}</td><td><span class="mono gray-muted-12">${escHtml(p.entry_url||'—')}</span></td></tr>`).join('')}</tr>`;
    }
    sectionsHtml+=`<div class="mb10">
      <div class="diff-sec text-disabled" data-on-click="toggleSection" data-args='${_dataArgs('unchanged')}'>
        <span id="sec-icon-unchanged">▸</span>✔️ 未变化产品 <span class="cnt-disabled">${unchanged.length}</span>
      </div>
      <div id="sec-body-unchanged" class="tree-box hidden">
        <table class="table m0 fs13"><thead><tr><th>产品名称</th><th>入口URL</th></tr></thead><tbody>${rows}</tbody></table>
      </div>
    </div>`;
  }

  let html=`<div class="p20">
    <div class="title-15">🔍 自动发现结果</div>
    ${staleWarning}
    ${summaryHtml}
    <div class="diff-list-box">
      ${sectionsHtml}
    </div>
    <div id="disc-confirm-phase" class="disc-confirm-phase hidden"></div>
    <div class="diff-actions">
      <button class="btn btn-primary" id="disc-confirm-btn" data-on-click="confirmDiscoverResult">💾 确认应用变更</button>
      <button class="btn danger-outline-text" data-on-click="discardDiscoverResult">丢弃</button>
      <span class="disabled-12">新增产品默认禁用，包类型变更将触发告警</span>
      <button class="btn ml-auto" data-on-click="closeModal" data-args='${_dataArgs('disc')}'>关闭</button>
    </div>
  </div>`;
  _showModal('disc');
  modalBody('disc',html);
  window._discoverResult=result;
}

function togglePkgDetail(entryUrl){
  const el=document.getElementById('pkgdetail-'+entryUrl);
  if(el) el.classList.toggle('hidden');
}

async function confirmDiscoverResult(){
  const result=window._discoverResult;
  if(!result) return;
  const btn=document.getElementById('disc-confirm-btn');
  const phaseEl=document.getElementById('disc-confirm-phase');
  if(btn){btn.disabled=true;btn.textContent='处理中…';}
  if(phaseEl){phaseEl.classList.remove('hidden');phaseEl.textContent='💾 正在启动…';}

  const r=await api('/system/products/discover/confirm',{method:'POST',body:JSON.stringify(result)});
  if(r.code===0){
    // Reuse or create floating log window
    let logId=window.__discLogId||'disc-float-log';
    let logBody=document.getElementById(logId+'-body');
    if(!logBody){
      const logDiv=_createFloatLog(logId, '📋 应用日志');
      document.body.appendChild(logDiv);
      logBody=document.getElementById(logId+'-body');
      window.__discLogId=logId;
    }
    logBody.innerHTML='';
    document.getElementById(logId).classList.remove('hidden');

    let done=false;
    let pollTimer=null;
    let pollSSEAbort=null;  // SSE AbortController,失败兜底时主动关 SSE 流
    _productsPollCleanup=()=>{done=true;if(pollTimer){clearInterval(pollTimer);pollTimer=null;}if(pollSSEAbort){pollSSEAbort.abort();pollSSEAbort=null;}};

    // 终态收尾(单一收口) — 任何渠道发现 done/error 都走这里,确保按钮文字恢复一致
    function finalize(state){
      done=true;
      if(pollTimer)clearInterval(pollTimer);
      if(pollSSEAbort)pollSSEAbort.abort();
      if(state.phase==='done'){
        const d=state.result||{};
        // 成功 toast 含受影响订阅数(后端 confirm 已算好 affected_subscriptions),
        // 数字本身即告知用户"哪些订阅可能需要复查",不直接跳页避免越界改动订阅管理页。
        const aff=d.affected_subscriptions||[];
        const totalAffCount=aff.reduce((n,x)=>n+(x.count||0),0);
        const affMsg = totalAffCount>0
          ? `,${totalAffCount} 个订阅规则引用了被变更的产品(可能需要复查)`
          : '';
        showRichToast(`已应用:产品新增 ${d.saved?.length||0} 删除 ${d.deleted?.length||0},包类型更新 ${d.pkg_updated?.length||0}${affMsg}`, 'success');
        window._discoverResult=null;
        window._pendingDiscResult=null;
        window._pendingDiscStale=null;
        updateNavPendingBadge();
        closeModal('disc');
        products();
      }else if(state.phase==='error'){
        // 三重提示:toast(短暂) + modal 顶部错误卡(本次新增,持久) + 按钮恢复
        const errMsg=(state.error_message && state.error_category!=='session')
          ? state.error_message : (state.error||'未知错误');
        showRichToast(`应用失败: ${errMsg}`, 'error');
        toast(`应用失败: ${errMsg}`, 'error');
        if(btn){btn.disabled=false;btn.textContent='💾 重试应用变更';}
        // 打开浮动日志窗,让用户能看完整 log_lines(可能含 traceback)
        const logWin=document.getElementById(window.__discLogId||'disc-float-log');
        if(logWin)logWin.classList.remove('hidden');
      }else{
        // 非 done/error(超时/异常),按钮恢复 + 提示
        toast('应用未完成，请刷新页面查看状态','warn');
        if(btn){btn.disabled=false;btn.textContent='💾 确认应用变更';}
      }
    }

    function renderConfirmProgress(state){
      const phaseNames={
        'applying':'💾 正在应用变更…',
        'updating_pkg':`📦 更新包类型…`,
        'done':'✅ 应用完成',
        'error':'❌ 应用出错',
      };
      const m=/^updating_pkg \((\d+)\/(\d+)\)$/.exec(String(state.phase||''));
      const msg=(m?`📦 更新包类型 (${m[1]}/${m[2]})`:null)||phaseNames[state.phase]||state.phase||'';
      if(phaseEl) phaseEl.textContent=msg;
      // 阶段色块:running 紫色,error 红色 + icon,让用户一眼区分
      if(phaseEl){
        phaseEl.classList.toggle('err', state.phase==='error');
      }
      // error 状态:在 modal 顶部加显眼红色错误卡(用户可能漏看 toast,模态内必须显眼)
      const modalBox=document.getElementById('disc-box');
      if(modalBox && state.phase==='error'){
        if(!document.getElementById('disc-confirm-error')){
          const errCard=document.createElement('div');
          errCard.id='disc-confirm-error';
          errCard.className='disc-err-card';
          const errMsg=state.error_message||state.error||'未知错误,请查看日志';
          errCard.innerHTML=`<div class="fw700 fs14 mb4">❌ 应用失败</div><div>${escHtml(errMsg)}</div>`;
          const titleEl=modalBox.querySelector('div');
          if(titleEl)titleEl.after(errCard);
        }
      }
      if(logBody && state.log_lines?.length){
        logBody.innerHTML=state.log_lines.map(renderLogLine).join('');
        logBody.scrollTop=logBody.scrollHeight;
      }
      return state.phase==='done'||state.phase==='error'||!state.active;
    }

    // HTTP 轮询(主,SSE 是加速器) — fetch 加 timeout,超时即视为本轮失败
    async function pollConfirm(){
      if(done) return;
      try{
        const controller=new AbortController();
        const tid=setTimeout(()=>controller.abort(),8000);
        const s=await api('/system/products/discover/confirm/status',{signal:controller.signal});
        clearTimeout(tid);
        if(s.code===0){
          const isFinal=renderConfirmProgress(s.data);
          if(isFinal)finalize(s.data);
        }
      }catch(e){}
    }
    pollConfirm();  // first poll immediately
    pollTimer=setInterval(pollConfirm, 2000);

    // SSE 流(加速器,失败/超时主动 abort)
    async function pollSSE(){
      if(done) return;
      try{
        pollSSEAbort=new AbortController();
        // 会话走 HttpOnly Cookie，同源 fetch 自动携带，不再手工拼 Authorization
        const h={'Accept':'text/event-stream'};
        const r=await fetch(API+'/system/products/discover/confirm/status',{headers:h,cache:'no-store',signal:pollSSEAbort.signal});
        if(!r.ok){return;}  // fallback HTTP 轮询继续
        const reader=r.body.getReader();
        const dec=new TextDecoder();
        let buf='';
        while(!done){
          const {value, done: eos}=await reader.read();
          if(eos) break;
          buf+=dec.decode(value,{stream:true});
          const lines=buf.split('\n');
          buf=lines.pop()||'';
          for(const line of lines){
            const colonIdx=line.indexOf(':');
            if(colonIdx>=0){
              try{
                const s=JSON.parse(line.slice(colonIdx+1));
                renderConfirmProgress(s);
                if(s.phase==='done'||s.phase==='error'||!s.active){finalize(s);return;}
              }catch(e){}
            }
          }
        }
      }catch(e){}
      // SSE 正常关闭或失败 → 立刻 HTTP 兜底查一次状态,确保不漏掉终态
      if(!done){pollConfirm();}
    }
    setTimeout(pollSSE, 500);

    // 统一 watchdog:5min 后强制兜底查一次 + finalize,避免任一渠道卡住导致按钮永久 disabled
    setTimeout(async ()=>{
      if(done)return;
      try{
        const controller=new AbortController();
        const tid=setTimeout(()=>controller.abort(),5000);
        const s=await api('/system/products/discover/confirm/status',{signal:controller.signal});
        clearTimeout(tid);
        if(s.code===0 && (s.data.phase==='done'||s.data.phase==='error'||!s.data.active)){
          finalize(s.data);
        }else{
          finalize({phase:'unknown'});  // 触发 finalize 的"非 done/error"分支,按钮恢复
        }
      }catch(e){
        finalize({phase:'unknown'});
      }
    },300000);
  }else{
    toast('启动失败: '+r.message,'error');
    if(btn){btn.disabled=false;btn.textContent='💾 确认应用变更';}
    if(phaseEl){phaseEl.classList.add('hidden');}
  }
}

async function discardDiscoverResult(){
  await confirmAct('确定丢弃当前发现结果？', async ()=>{window._pendingDiscResult=null;window._pendingDiscStale=null;window._discoverResult=null;updateNavPendingBadge();try{await api('/system/products/discover/confirm',{method:'DELETE'});}catch(e){}toast('已丢弃');}, 'trash', '确认丢弃', true, '', 'danger');
}

// 旧函数保留兼容（不再调用）
async function saveDiscoveredProducts(){ await confirmDiscoverResult(); }

function showProductForm(p){
  // p is optional: if provided, we're editing/viewing; otherwise creating
  const isEdit=!!p;
  const id=p?.id||'';
  const name=p?.name||'';
  const url=p?.entry_url||'';
  const ro=isEdit&&!p.is_manual; // 自动发现的产品：名称/URL 由发现流程维护，只读查看
  const last=isEdit&&p.last_collected_at?fmtTZ(p.last_collected_at,true):'—';

  _showModal('pform');
  modalBody('pform',`<div class="p24">
    <div class="fs15 fw600 mb20">${isEdit?(ro?icon('info')+' 产品详情':icon('edit')+' 编辑产品'):icon('box')+' 手动添加产品'}</div>
    ${ro?`<div class="info-bar">
      <div class="flex items-start gap8">
        <span class="fs16 lh1">${icon('info')}</span>
        <div class="flex-1 lh17">
          该产品由「自动发现」维护，名称和入口 URL 不可手动修改；监控哪些包类型可在「设置包类型」中调整。
        </div>
      </div>
    </div>`:`<div class="info-bar">
      <div class="flex items-start gap8">
        <span class="fs16 lh1">💡</span>
        <div class="flex-1">
          <div class="fw600-mb4">什么时候用手动添加?</div>
          <div class="lh17">
            • <b>用途:</b>自动发现没扫到的产品(自定义 / 灰度 / 私有 / 内部测试)<br>
            • <b>建议:</b>绿盟标准产品 — 用「自动发现」批量加<br>
            • <b>不推荐:</b>已有同名产品(去重检查会失败)<br>
            • <b>下一步:</b>保存后弹窗问是否立即刷新包类型
          </div>
        </div>
      </div>
    </div>`}
    <div class="form-group mt16"><label>产品名称 ${ro?'':'<span class="text-danger">*</span>'}</label>
      <input class="input-lg" id="pf-name" value="${escHtml(name)}" placeholder="如: WEB应用防护系统(WAF)"${ro?' disabled':''}>
    </div>
    <div class="form-group mt14"><label>入口URL ${ro?'':'<span class="text-danger">*</span>'}</label>
      <input class="input-lg" id="pf-url" value="${escHtml(url)}" placeholder="/update/wafIndex"${ro?' disabled':''}>
      <div class="disabled-11 mt4">绿盟升级站点相对路径，如 /update/wafIndex</div>
    </div>
    ${ro?`<div class="disabled-12 mt8">产品 ID：${id} · 最近采集：${escHtml(last)}</div>`:''}
    <div class="modal-form-actions">
      <button type="button" class="btn btn-outline" data-on-click="closeModal" data-args='${_dataArgs('pform')}'>${ro?'关闭':'取消'}</button>
      ${ro?`<button type="button" class="btn btn-soft-primary" data-on-click="closePformEditPkg" data-args='${_dataArgs(id)}'>设置包类型</button>`:`<button type="button" class="btn btn-primary" data-on-click="saveProductForm" data-args='${_dataArgs(id)}'>保存</button>`}
    </div>
  </div>`);
}

function closePformEditPkg(id){
  closeModal('pform');
  editPkgType(id);
}

async function saveProductForm(id){
  const name=document.getElementById('pf-name')?.value?.trim()||'';
  const entry_url=document.getElementById('pf-url')?.value?.trim()||'';
  if(!name||!entry_url){toast('名称和URL不能为空','error');return;}
  if(!entry_url.startsWith('/')){toast('URL必须以 / 开头','error');return;}
  const body={name,entry_url,strategy:'standard',display_name:name};
  const method=id?'PUT':'POST';
  const path=id?`/system/products/${id}`:'/system/products';
  const r=await api(path,{method,body:JSON.stringify(body)});
  if(r.code===0){
    toast(id?'已更新':'已添加','success');
    closeModal('pform');
    await products(!!id);
    if(!id && r.data?.id){
      await confirmAct('产品已添加，是否立即刷新包类型？', async ()=>{refreshPkgType(r.data.id);}, 'refresh', '刷新包类型');
    }
  }else{
    toast(r.message||'保存失败','error');
  }
}

function cancelProductForm(){ closeModal('pform'); }

// ── 编辑 / 查看产品（弹窗）───────────────────────────────────────
function editProduct(id){
  const p=(window._allProducts||[]).find(x=>String(x.id)===String(id));
  if(!p){toast('产品不存在','error');return;}
  showProductForm(p);
}

// ── Settings ────────────────────────────────────────────────────────────────

async function delProduct(id,name){
  await confirmAct(`确定删除产品「${escHtml(name)}」？\n该操作将同时删除所有快照数据，且无法恢复。`, async ()=>{const r=await api(`/system/products/${id}`,{method:'DELETE'});if(r.code===0){toast('已删除');products(true);}else toast(r.message,'error');}, 'trash', '确认删除', true, '', 'danger');
}

async function collectProduct(id,mode){
  const r=await api(`/system/products/${id}/collect`,{method:'POST',body:JSON.stringify({mode})});
  toast(r.message||'已触发','success');
}

// Card-level trigger (data page): single product quick collection
async function dataCollectProduct(sid, name){
  // 2026-08-24: 触发前先查状态,避免无效请求 + 给用户明确反馈"已有任务在跑"
  const s = await api('/system/products/0/collect-status');
  if(s && s.code === 0 && s.data && s.data.active){
    toast('已有产品采集中,请稍后操作','warn');
    showSingleCollectBanner(s.data.source_id, s.data.source_name || name);
    return;
  }
  const r=await api(`/system/products/${sid}/collect`,{method:'POST',body:JSON.stringify({mode:'quick'})});
  if(r.code===0){toast(`「${name}」采集已触发`,'success');showSingleCollectBanner(sid, name);}
  else if(r.code===409){toast(r.message||'已有单产品采集中,请稍后操作','warn');}
  else{toast(r.message||'触发失败','error');}
}
