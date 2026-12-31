// 经典脚本，无构建；按 index.html 中的顺序加载，跨文件共享全局作用域。
// ── Tools page (顶级菜单「🛠️ 其他工具」的入口) ──
async function toolsPage(){
  const app=document.getElementById('app');
  app.innerHTML=`
    <div class="card">
      <div class="card-hd">${icon('wrench')}其他工具</div>
      <div class="card-bd">
        <div class="tools-grid">
          <div class="tool-card" data-on-click="toolDiffRuleOpen">
            <div class="tool-ico">${icon('search')}</div>
            <div class="tool-title">IDPS 规则库 Diff</div>
            <div class="tool-desc">输入绿盟升级站点规则库链接 (限 IPS / IDS 产品), 实时拉取所有升级包, 选择任意 2 个版本对比新增 / 修改 / 删除的规则, 支持 CSV / xlsx 导出。</div>
            <span class="tool-tag">IDPS · 规则库</span>
            <div class="tool-cta">进入工具 ${icon('arrow')}</div>
          </div>
          <div class="tool-card" data-on-click="toolDiffWafOpen">
            <div class="tool-ico">${icon('shield')}</div>
            <div class="tool-title">WAF 规则库 Diff</div>
            <div class="tool-desc">输入绿盟升级站点规则库链接 (限 WAF 产品), 实时拉取所有升级包, 选择任意 2 个版本对比新增 / 修改 / 删除的规则, 支持 CSV / xlsx 导出。</div>
            <span class="tool-tag">WAF · 规则库</span>
            <div class="tool-cta">进入工具 ${icon('arrow')}</div>
          </div>
          <div class="tool-card" data-on-click="toolCveSearchOpen">
            <div class="tool-ico">${icon('search')}</div>
            <div class="tool-title">CVE 漏洞搜索</div>
            <div class="tool-desc">输入 CVE / CNVD 编号或漏洞关键词, 默认从已有数据库查询对应的防护规则库匹配情况 (产品、规则包版本、匹配证据); 也可手动选择产品或规则库路径缩小范围。</div>
            <span class="tool-tag">CVE · 防护规则库</span>
            <div class="tool-cta">进入工具 ${icon('arrow')}</div>
          </div>
          <div class="tool-card" data-on-click="toolRsasDownloadOpen">
            <div class="tool-ico">${icon('download')}</div>
            <div class="tool-title">RSAS / WVSS 漏洞库下载</div>
            <div class="tool-desc">仅针对 RSAS、WVSS 的系统 / 插件升级包路径（含海光 HHA 系列）, 一次获取全部升级包的下载链接, 自动标明合集包与增量包, 按当前版本生成升级路线图, 支持复制路线链接用下载工具批量下载、导出 CSV 与生成下载指引。</div>
            <span class="tool-tag">RSAS · WVSS · 升级包下载</span>
            <div class="tool-cta">进入工具 ${icon('arrow')}</div>
          </div>
        </div>
      </div>
    </div>
  `;
}

// ── Rule Diff 子页 ──
// 共用 IDPS / WAF 两套入口;后端按 _rd.sourceKind 决定解析器
//   sourceKind='ips' → parse_rules (攻击[id]: 名称)
//   sourceKind='waf' → parse_rules_waf (一、新增规则 / 二、修改规则 / 三、删除规则)
// DIFF 工具前端白名单:跟后端 diff_routes._validate_diff_url 对齐
// IDPS 入口仅展示 IPS/IDS;WAF 入口仅展示 WAF (IDS-ICS/HWAF 仍被后端接受,仅前端不主动列出)
const _DIFF_WHITELIST = {
  ips: new Set(['网络入侵防护系统(IPS)','网络入侵检测系统(IDS)']),
  waf: new Set(['WEB应用防护系统(WAF)']),
};
// CVE 搜索: 基于历史数据(930 个 CVE / 6504 条规则包关联)筛出的支持产品, 接口不可用时的兜底白名单
const _CVE_WHITELIST = new Set([
  '绿盟综合威胁探针(UTS)','网络入侵检测系统(IDS)','工控安全审计系统(SAS-ICS)',
  '网络入侵防护系统(IPS)','工业防火墙(ISG)','公共互联网安全（TDC）',
  '防病毒网关(NAVG)','下一代防火墙(NF/SG)','绿盟网络攻击阻断系统(NABS)',
  '绿盟智能安全运营平台(ISOP-H)','绿盟智能安全运营平台(ISOP)','智能安全监管平台(ISOP-RA)',
  'VPN综合安全网关(VPN)','魔力防火墙(NF-SSE)','日志数据安全性分析系统(BSA)',
  '工控入侵检测系统(IDS-ICS)','安全网关(SG)','恶意代码检测方案(MDPS)',
]);
const _DIFF_KIND_LABEL = { ips: 'IDPS', waf: 'WAF' };
// picker 弹层缓存:{[expectedKind]: productsArray}
const _toolDiffProductsCache = {};
const _rd={
  packages: [],
  url: '',
  sourceKind: 'ips',   // 子页打开时由 toolDiffRuleOpen / toolDiffWafOpen 设定
  selected: [],        // package_version 数组, 最多 2 个
  diffResult: null,
  filterVersion: null, // 当前过滤的版本号 (null = 不过滤)
};

// 根据 URL 嗅探 sourceKind (rdUrlValidate / rdCompare 容错用)
// 后端 /api/diff/fetch 已返回 source_kind,优先用后端的
function _rdSniffKind(url){
  if (!url) return 'ips';
  if (url.indexOf('/listWafV') >= 0 && url.indexOf('Detail') >= 0) return 'waf';
  return 'ips';
}

const _rdKindLabel = { ips: 'IDPS', waf: 'WAF' };

// 2026-07-12 重构: 入口只决定预期 kind,不再设 _rd.sourceKind 初值
// 真实 kind 由后端 fetch 返 source_kind 决定 (line 6566 处 _rd.sourceKind = j.data.source_kind)
// 防止「IDPS 入口粘 WAF URL」,在 rdUrlValidate / rdFetch 里校验强制
async function toolDiffRuleOpen(){
  return _toolDiffOpenImpl('IDPS 规则库 Diff',
    `${vendorBase()}/update/listNewipsDetail/v/rule5.6.11_v2`,
    'ips');
}

async function toolDiffWafOpen(){
  return _toolDiffOpenImpl('WAF 规则库 Diff',
    `${vendorBase()}/update/listWafV69Detail/v/rule`,
    'waf');
}

async function _toolDiffOpenImpl(title, placeholder, expectedKind){
  // expectedKind: 'ips' | 'waf' — 入口的预期 kind
  // 实际 kind 还得看 URL sniff,前端双校验避免用户粘错
  _rd.expectedKind = expectedKind;
  const app=document.getElementById('app');
  app.innerHTML=`
    <div class="card">
      <div class="card-hd">
        ${icon(expectedKind==='waf'?'shield':'search')}${title}
        <button class="btn btn-outline btn-sm ml-auto" data-on-click="toolsPage">← 返回工具列表</button>
      </div>
      <div class="card-bd">
        <div class="rd-toolbar">
          <input type="text" id="rdUrl" placeholder="${placeholder}" data-tip="可手动编辑 URL,或点「选择产品路径」自动填充">
          <button class="btn btn-outline" id="rdPickerBtn" data-on-click="toolDiffOpenPicker" data-args='${_dataArgs(expectedKind)}' data-tip="从已有产品目录选择路径, 自动填 URL">${icon('folder')} 选择产品路径</button>
          <button class="btn btn-primary" id="rdFetchBtn" data-on-click="rdFetch" data-args='${_dataArgs(false)}'>${icon('zap')} 提取规则信息</button>
          <button class="btn btn-outline btn-sm" id="rdForceBtn" data-on-click="rdFetch" data-args='${_dataArgs(true)}' data-tip="跳过本地缓存, 重新从 vendor portal 拉取">${icon('refresh')} 强制刷新</button>
          <span class="rd-status" id="rdStatus"></span>
        </div>
        <div id="rdUrlHint" class="rd-url-hint hidden"></div>

        <div id="rdStep1">
          <div class="flex items-center justify-between mb8" id="rdStep1Header">
            <div class="fs13 fw600 text-body">
              ① 选择 2 个版本(只能选 2 个, 第 3 次勾选会自动取消最早选的)
            </div>
            <button class="btn btn-outline btn-sm rd-reselect-btn hidden" id="rdReselectBtn" data-on-click="rdReselect">${icon('edit')} 修改选择</button>
          </div>
          <div class="rd-table-container" id="rdPkgTableContainer">
            <table class="rd-table" id="rdPkgTable">
              <thead><tr>
                <th class="w36"></th><th class="w100">版本号</th><th class="w230">文件名</th><th class="w150">发布时间 (CST)</th><th class="w60">大小</th><th class="w260">MD5</th>
              </tr></thead>
              <tbody><tr><td class="ta-center p30 text-muted" colspan="6">尚未加载版本列表：点击上方「📂 选择产品路径」，或粘贴产品 URL 后点击「🚀 提取规则信息」</td></tr></tbody>
            </table>
          </div>
          <div id="rdSelectedBar" class="rd-selected-bar hidden">
            <span class="fs13 text-body flex-1" id="rdSelectedText"></span>
            <button class="btn btn-primary btn-sm" id="rdCompareBtn" data-on-click="rdCompare">${icon('zap')} 生成对比结果</button>
          </div>
        </div>

        <div id="rdStep2" class="hidden">
          <div class="fs13 fw600 mb8 text-body">
            ② 对比结果
          </div>
          <div id="rdSummary"></div>
          <div id="rdFilterBar" class="rd-filter-bar hidden">
            当前过滤: <code class="chip-primary-sm" id="rdFilterLabel"></code>
            <button class="btn btn-outline btn-xs ml8" data-on-click="rdClearFilter">清除过滤</button>
          </div>
          <div id="rdResultGroups"></div>
          <div class="flex items-center gap8 mt14">
            <button class="btn btn-primary" data-on-click="rdExport" data-args='${_dataArgs('xlsx')}'>${icon('download')} 导出 xlsx</button>
            <button class="btn btn-success" data-on-click="rdExport" data-args='${_dataArgs('csv')}'>${icon('download')} 导出 CSV</button>
            <button class="btn btn-outline" data-on-click="rdExport" data-args='${_dataArgs('csv', true)}'>📋 复制 CSV 到剪贴板</button>
            <span class="rd-status" id="rdExportStatus"></span>
          </div>
        </div>
      </div>
    </div>
  `;
  // 恢复上次输入的 URL + 实时校验
  // 按 kind 分 key (ips/waf 各自记忆,避免 IPS 选了 URL 后切到 WAF 还显示 IPS 的 URL)
  const lastKey = 'rd_last_url_' + expectedKind;
  const last = localStorage.getItem(lastKey);
  if (last) {
    document.getElementById('rdUrl').value = last;
    // 延迟一帧触发 input 事件以显示 hint
    setTimeout(() => document.getElementById('rdUrl').dispatchEvent(new Event('input')), 0);
  }
  document.getElementById('rdUrl').addEventListener('input', rdUrlValidate);
}

function rdToast(msg, type='info', timeout=4000){
  const t = document.getElementById('rdToast');
  if (!t) { alert(msg); return; }
  t.textContent = msg;
  t.className = 'rd-toast ' + type;
  clearTimeout(t._tm);
  t._tm = setTimeout(()=>{ t.classList.add('hidden'); }, timeout);
}

// ── DIFF 工具:产品路径 picker ───────────────────────────────
// 打开 picker 弹层:从 /api/products 拉 active 产品,按白名单过滤,按 chain 末项分组
async function toolDiffOpenPicker(expectedKind){
  // 已有弹层则先关掉
  const existing = document.getElementById('rdPickerOverlay');
  if (existing) existing.remove();
  const whitelist = _DIFF_WHITELIST[expectedKind];
  if (!whitelist) { rdToast('未知工具类型: ' + expectedKind, 'error'); return; }
  const kindLabel = _DIFF_KIND_LABEL[expectedKind] || expectedKind;

  const overlay = document.createElement('div');
  overlay.id = 'rdPickerOverlay';
  overlay.className = 'rd-picker-overlay';
  overlay.onclick = (ev) => { if (ev.target === overlay) overlay.remove(); };
  overlay.innerHTML = `
    <div class="rd-picker-modal" >
      <div class="rd-picker-hd">
        <span class="rd-picker-title">📂 选择产品或规则库路径 · ${kindLabel} 规则库 Diff</span>
        <button class="btn btn-xs btn-outline" data-on-click="_removeById" data-args='${_dataArgs('rdPickerOverlay')}'>✕ 关闭</button>
      </div>
      <div class="rd-picker-bd">
        <div class="muted-11 p8x18" id="rdPickerHint">加载 ${kindLabel} 产品目录…</div>
        <div class="p8x18"><input type="text" id="rdPickerFilter" class="input-sm w-full-center" placeholder="筛选产品名…"></div>
        <div id="rdPickerList"><div class="rd-picker-loading">加载产品目录中...</div></div>
      </div>
      <div class="rd-picker-hd flex items-center gap8">
        <span class="muted-12">展开产品并点击规则库路径右侧「✅ 选取」，自动填入 URL 并提取版本列表</span>
        <button class="btn btn-outline btn-sm ml-auto" data-on-click="_removeById" data-args='${_dataArgs('rdPickerOverlay')}'>关闭</button>
      </div>
    </div>
  `;
  document.body.appendChild(overlay);

  // 加载 (有缓存直接用)
  let products;
  try {
    if (_toolDiffProductsCache[expectedKind]) {
      products = _toolDiffProductsCache[expectedKind];
    } else {
      const r = await api('/system/products');
      if (r.code !== 0) throw new Error(r.message || '加载失败', { cause: e });
      // /api/system/products 返回 {code, data:{products:[], total, ...}}, data 是包装对象
      const dataObj = r.data || {};
      const all = Array.isArray(dataObj) ? dataObj : (dataObj.products || []);
      products = all.filter(p => p.is_active && whitelist.has(p.name));
      _toolDiffProductsCache[expectedKind] = products;
    }
  } catch (e) {
    const listEl = overlay.querySelector('#rdPickerList');
    if (listEl) {
      listEl.innerHTML = `<div class="rd-picker-error">⚠️ 加载失败: ${escHtml(e.message || String(e))}<br><span class="muted-11">请手动输入 URL 或重试</span></div>`;
    }
    // 保留弹层,用户可手动关闭或重试
    return;
  }

  const list = overlay.querySelector('#rdPickerList');
  const hint = overlay.querySelector('#rdPickerHint');
  if (!list) return;
  const bhint = hint;
  if (products.length === 0) {
    if (bhint) {
      bhint.innerHTML = `仅列出已启用的 <b>${kindLabel}</b> 产品（白名单：${escHtml([...whitelist].join(' / '))}）`;
    }
    list.innerHTML = `<div class="rd-picker-error">⚠️ 当前没有可用的 ${kindLabel} 产品<br><span class="muted-11">请先到「产品」页启用相应产品并完成包路径发现</span></div>`;
    return;
  }
  if (bhint) {
    bhint.innerHTML = `仅列出已启用的 <b>${kindLabel}</b> 产品 <b>${products.length}</b> 个；展开产品后点击规则库路径右侧「✅ 选取」即可自动填入 URL 并提取版本列表。`;
  }

  // 渲染:每个白名单产品一张卡片,卡片 body 用 buildDataTreeHtml 渲染规则库路径树
  // (跟采集数据左侧产品目录同款树形,只是过滤后只显示"规则升级包/规则库升级包"路径)
  const rdpKind = 'rdp_' + expectedKind;
  list.innerHTML = products.map((p, idx) => {
    let ptd = p.package_type_discovered;
    if (typeof ptd === 'string') { try { ptd = JSON.parse(ptd); } catch (e) { ptd = {}; } }
    const allPaths = (ptd && ptd.paths) || [];
    // DIFF 工具只关心规则库对比 → 过滤 chain 任一段含"规则升级/规则库升级/研判规则包/攻击识别规则包"
    // 兼容三种命名:规则升级包(标准) / 规则库升级包(IDPS) / 规则升级(信创海光,无"包"字)
    const ruleLibPaths = allPaths.filter(pth => {
      const chain = pth.chain || [];
      return chain.some(seg => /规则(?:库)?(?:升级)?包|规则(?:库)?升级/.test(seg));
    });
    const cardId = `${rdpKind}_card_${idx}`;
    const bodyId = cardId + '_body';
    let treeHtml;
    if (allPaths.length === 0) {
      treeHtml = `<div class="muted-12 p8x12">该产品尚未完成包路径发现,请先到「产品」页执行「发现」</div>`;
    } else if (ruleLibPaths.length === 0) {
      treeHtml = `<div class="muted-12 p8x12">该产品下没有规则库路径 (共 ${allPaths.length} 条 path, 无匹配)</div>`;
    } else {
      // 复用采集数据左侧目录的 buildDataTreeHtml 渲染树形结构
      // sid 用独立 namespace 避免跟正常采集数据页冲突; snapshotsMap 传空 (DIFF 不需要快照)
      treeHtml = buildDataTreeHtml({paths: ruleLibPaths}, {}, typeCN, {}, '', `${rdpKind}_${idx}`);
    }
    return `<div class="rd-picker-product" id="${cardId}" data-rd-name="${escHtml(p.name)}">
      <div class="rd-picker-prod-hd" data-on-click="toolDiffToggleProduct" data-args='${_dataArgs('$el')}'>
        <span class="rd-picker-arrow">▶</span>
        <span>${escHtml(p.name)}</span>
        <span class="rd-picker-count">${ruleLibPaths.length} / ${allPaths.length} paths</span>
      </div>
      <div class="rd-picker-paths-wrap hidden" id="${bodyId}">${treeHtml}</div>
    </div>`;
  }).join('');

  // 产品名筛选（与 CVE 漏洞搜索选择器交互一致）
  const filter = overlay.querySelector('#rdPickerFilter');
  if (filter) filter.addEventListener('input', () => {
    const kw = filter.value.trim().toLowerCase();
    list.querySelectorAll('.rd-picker-product').forEach(item => {
      item.classList.toggle('hidden', !!kw && (item.getAttribute('data-rd-name') || '').toLowerCase().indexOf(kw) < 0);
    });
  });

  // 给所有 tree leaf 节点追加一个明显的「✅ 选取」按钮(推到右侧)
  // buildDataTreeHtml 内置的 leaf 只有 span 文字,视觉上不可点;加按钮让选择行为明确
  list.querySelectorAll('.tree-node[data-isleaf="1"]').forEach(leaf => {
    // 防止重复注入 (再次打开弹层时)
    if (leaf.querySelector('.rd-picker-select-btn')) return;
    const url = leaf.getAttribute('data-url') || '';
    const chainJson = leaf.getAttribute('data-chain') || '[]';
    const btn = document.createElement('button');
    btn.className = 'rd-picker-select-btn btn btn-xs btn-primary';
    btn.textContent = '✅ 选取';
    btn.onclick = (ev) => {
      ev.stopPropagation();  // 阻止 leaf div 上的 click 委托
      let chainStr = '';
      try { chainStr = JSON.parse(chainJson).join(' › '); } catch (e) {}
      toolDiffSelectPathByUrl(expectedKind, url, chainStr);
    };
    leaf.appendChild(btn);
  });

  // 拦截 tree leaf 节点的 click (默认行为是弹右边面板/pktbl_*),改为"选这条路径"
  // 用事件委托绑到弹层容器 (点 leaf 文字部分触发,点按钮不会被触发因为 stopPropagation)
  overlay.addEventListener('click', function(ev){
    // 忽略按钮自身的 click (它已经 stopPropagation)
    if (ev.target.closest('.rd-picker-select-btn')) return;
    const leafNode = ev.target.closest('.tree-node[data-isleaf="1"]');
    if (!leafNode) return;
    ev.preventDefault();
    const url = leafNode.getAttribute('data-url') || '';
    const chainJson = leafNode.getAttribute('data-chain') || '[]';
    let chainStr = '';
    try { chainStr = JSON.parse(chainJson).join(' › '); } catch (e) {}
    toolDiffSelectPathByUrl(expectedKind, url, chainStr);
  });
}

// 选取路径后:写 URL + 触发 fetch (新版本从 tree-node data-url 直接拿)
function toolDiffSelectPathByUrl(expectedKind, url, chainStr){
  if (!url) { rdToast('该路径没有 URL,无法提取', 'error'); return; }
  const fullUrl = url.startsWith('http') ? url : (vendorBase() + (url.startsWith('/') ? url : '/' + url));
  // input 一直可见,直接写 URL 即可 (用户可继续手动编辑)
  document.getElementById('rdUrl').value = fullUrl;
  // 关弹层
  const overlay = document.getElementById('rdPickerOverlay');
  if (overlay) overlay.remove();
  // 触发 fetch (用户主动选择路径,直接进入提取流程)
  rdFetch(false);
  // 顺便刷新一下链路反查 hint (rdFetch 不显示链路,rdUrlValidate 会异步覆盖)
  setTimeout(() => { if (typeof rdUrlValidate === 'function') rdUrlValidate(); }, 50);
}

// 旧版 from cache:保留作兼容,新 picker 走 tree 事件委托不再调它
function toolDiffSelectPath(expectedKind, prodIdx, pathIdx){
  const products = _toolDiffProductsCache[expectedKind] || [];
  const p = products[prodIdx];
  if (!p) return;
  const paths = (p.package_type_discovered && p.package_type_discovered.paths) || [];
  const pth = paths[pathIdx];
  if (!pth) return;
  const url = pth.url || '';
  const fullUrl = url.startsWith('http') ? url : (vendorBase() + (url.startsWith('/') ? url : '/' + url));
  document.getElementById('rdUrl').value = fullUrl;
  // 关弹层 + 触发 fetch
  const overlay = document.getElementById('rdPickerOverlay');
  if (overlay) overlay.remove();
  rdFetch(false);
}

// 展开/折叠单个产品的 paths 列表
function toolDiffToggleProduct(hdEl){
  hdEl.classList.toggle('open');
  const product = hdEl.parentElement;
  const wrap = product && product.querySelector('.rd-picker-paths-wrap');
  if (wrap) wrap.classList.toggle('hidden');
}

async function rdFetch(force){
  force = !!force;
  const url = document.getElementById('rdUrl').value.trim();
  if (!url) { rdToast('请输入绿盟升级站点链接', 'error'); return; }
  // 2026-07-12 入口校验: 用户在 IDPS 入口粘 WAF URL (或反之) → 拒绝,引导切工具
  // 跟 rdUrlValidate 对称:嗅探 URL 路径决定 sniffKind
  const _isIpsPath = url.indexOf('/listNewipsDetail') >= 0;
  const _isWafPath = url.indexOf('/listWafV') >= 0 && url.indexOf('Detail') >= 0;
  const sniffKind = _isIpsPath ? 'ips' : _isWafPath ? 'waf' : '';
  if (sniffKind && sniffKind !== _rd.expectedKind) {
    rdToast('URL 是 ' + _rdKindLabel[sniffKind] + ' 链接, 当前是 ' + _rdKindLabel[_rd.expectedKind] + ' 工具,请切到对应入口或改正 URL', 'error', 6000);
    status.textContent = '';
    btn.disabled = false; fbtn.disabled = false;
    btn.textContent = '🚀 提取规则信息';
    return;
  }
  localStorage.setItem('rd_last_url_' + _rd.expectedKind, url);

  const btn = document.getElementById('rdFetchBtn');
  const fbtn = document.getElementById('rdForceBtn');
  const status = document.getElementById('rdStatus');
  btn.disabled = true; fbtn.disabled = true;
  btn.textContent = '⏳ 提取中...';
  status.textContent = '';
  _rd.packages = []; _rd.selected = []; _rd.diffResult = null; _rd.filterVersion = null;
  document.getElementById('rdStep1').classList.add('hidden');
  document.getElementById('rdStep2').classList.add('hidden');

  const t0 = Date.now();
  try {
    const qs = '?url=' + encodeURIComponent(url) + (force ? '&force=1' : '');
    const j = await api('/diff/fetch' + qs);
    if (j.code !== 0) {
      rdToast('提取失败: ' + (j.message || '网络错误'), 'error', 6000);
      status.textContent = '';
      return;
    }
    _rd.packages = j.data.packages || [];
    _rd.url = j.data.url;
    // 后端 source_kind 是权威值(基于 URL 白名单匹配);优先用它覆盖 _rd.sourceKind
    // 这样即使子页打开时设了 ips 但用户粘了 WAF 链接,后续 compare 也会走 waf parser
    if (j.data.source_kind === 'waf' || j.data.source_kind === 'ips') {
      _rd.sourceKind = j.data.source_kind;
    }
    const cacheTag = j.data.cache === 'hit'
      ? `<span class="success-500">📦 来自缓存</span> (${j.data.fetched_at || ''} CST, ${((Date.now()-t0)/1000).toFixed(1)}s)`
      : `<span class="primary-500">🌐 新拉取</span> (${((Date.now()-t0)/1000).toFixed(1)}s)`;
    status.innerHTML = `✓ 共 ${_rd.packages.length} 个升级包 ${cacheTag}`;
    rdRenderPkgTable();
    document.getElementById('rdStep1').classList.remove('hidden');
  } catch (e) {
    rdToast('提取失败: ' + e.message, 'error', 6000);
    status.textContent = '✗ ' + e.message;
  } finally {
    btn.disabled = false; fbtn.disabled = false;
    btn.textContent = '🚀 提取规则信息';
  }
}

// 实时校验 URL 是否在 IDPS / WAF 白名单,给用户友好提示(不阻塞输入)
// 子页打开时根据 _rd.sourceKind 决定默认接受哪种 URL:
//   ips → listNewipsDetail/(IPS/IDS/IDS-ICS)
//   waf → listWafV...Detail/(WAF/HWAF)
// 也接受用户切换 URL(混合嗅探):只要后端 _validate_diff_url 能识别就放行
async function rdUrlValidate(){
  const url = document.getElementById('rdUrl').value.trim();
  const hint = document.getElementById('rdUrlHint');
  if (!url) { hint.classList.add('hidden'); return; }

  // 后端只接受当前站点域名 + 两种已知 detail 路径
  const isVendorDomain = url.startsWith(vendorBase() + '/');
  const isIpsPath = url.indexOf('/listNewipsDetail') >= 0;
  const isWafPath = url.indexOf('/listWafV') >= 0 && url.indexOf('Detail') >= 0;

  if (!isVendorDomain || (!isIpsPath && !isWafPath)) {
    hint.classList.remove('hidden');
    hint.innerHTML = '<span class="text-danger">⚠️ 仅支持 ' + escHtml(vendorHost()) + ' 域名的 listNewipsDetail/ (IPS / IDS) 或 listWafV...Detail/ (WAF) 详情页</span>';
    return;
  }

  // 嗅探用户实际粘的 URL 类型 (跟入口 expectedKind 对比校验)
  const sniffKind = isWafPath ? 'waf' : 'ips';
  const expected = _rd.expectedKind;
  const mismatch = expected && sniffKind !== expected;
  const fetchBtn = document.getElementById('rdFetchBtn');
  const forceBtn = document.getElementById('rdForceBtn');
  if (mismatch) {
    // 入口跟 URL 不匹配:置灰按钮 + 红色警告
    if (fetchBtn) fetchBtn.disabled = true;
    if (forceBtn) forceBtn.disabled = true;
    hint.classList.remove('hidden');
    hint.innerHTML = `<span class="danger-600">🚫 入口跟 URL 不匹配</span> · 当前是 <b>${_rdKindLabel[expected]}</b> 工具,但 URL 是 <b>${_rdKindLabel[sniffKind]}</b> 链接。请点 ← 返回切到 <b>${_rdKindLabel[sniffKind]}</b> 工具,或改正 URL`;
    return;
  } else {
    if (fetchBtn) fetchBtn.disabled = false;
    if (forceBtn) forceBtn.disabled = false;
  }
  const mismatchTip = '';

  // 看缓存里有没有现成的 cache-status 可查
  hint.classList.remove('hidden');
  hint.innerHTML = '<span class="text-muted">🔍 校验中...</span>';

  // 2026-07-14: 反推 URL 对应的 chain 路径(从 _dataAll 里的 package_type.paths 查)
  // _dataAll 未加载时主动 loadDataAll() 一次(in flight 用 _rdChainLoading 防重复请求)
  const chainPromise = (async () => {
    if (!_dataAll || !Object.keys(_dataAll).length) {
      if (!_rd._chainLoading) {
        _rd._chainLoading = loadDataAll();
      }
      await _rd._chainLoading;
      _rd._chainLoading = null;
    }
    try {
      const u = new URL(url);
      // 2026-07-14: _srcUrlChainMap 同 path 会被后写覆盖(只能存 1 条 chain),
      // 但 vendor portal 经常把同一 URL 挂在多个子分类下(比如 IPS rule5.6.11_v2
      // 出现在 5 个子分类:标准/飞腾/海光/海光P/海光U)。所以这里**直接遍历 _dataAll**
      // 找全部 chain,绕过 map 覆盖问题。
      const stripped = (u.pathname || '').replace(/\/+$/, '').replace(/^\/+/, '') || '';
      const matches = [];
      const seenChain = new Set();
      const seenSid = new Set();
      for (const [sid, src] of Object.entries(_dataAll || {})) {
        if (seenSid.has(sid)) continue;
        seenSid.add(sid);
        const paths = (src.package_type && src.package_type.paths) || [];
        for (const p of paths) {
          if (!p || !p.url || !p.chain || !p.chain.length) continue;
          // 容错匹配:单/双/无前导斜杠都试
          const pu = String(p.url).replace(/\/+$/, '');
          if (pu !== stripped && '/' + pu !== stripped && pu.replace(/^\//, '') !== stripped) continue;
          const key = p.chain.join('||');
          if (seenChain.has(key)) continue;
          seenChain.add(key);
          matches.push({
            chain: p.chain,
            srcName: src.display_name || src.name || ''
          });
        }
      }
      return matches;
    } catch (_) { /* invalid URL — ignore */ }
    return [];
  })();

  try {
    const j = await api('/diff/cache-status?url=' + encodeURIComponent(url));
    let baseHint;
    if (j.code === 0 && j.data && j.data.exists) {
      const age = j.data.age_seconds || 0;
      const ageStr = age < 60 ? `${age}秒前` : age < 3600 ? `${Math.floor(age/60)}分钟前` : `${Math.floor(age/3600)}小时前`;
      baseHint = `<span class="text-success">📦 有 ${ageStr} 的本地缓存,点「提取」秒级返回;如需最新数据点「强制刷新」覆盖</span>`;
    } else {
      baseHint = `<span class="text-muted">${icon('refresh')} 无缓存，提取时将实时拉取绿盟升级站点（约 2-5 秒）</span>`;
    }
    // 链路径(可能有 0 条 = URL 不在已采集产品里,或多条 = 跨产品共用 URL)
    const matches = await chainPromise;
    let chainHtml = '';
    if (matches && matches.length) {
      // 纯文本格式(贴工单/微信友好),转 > 替换 ›
      const plainText = matches.map((m, i) =>
        `${i + 1}. ` + m.chain.join(' > ') + (m.srcName ? `  [${m.srcName}]` : '')
      ).join('\n');
      const headerText = `链路 (${matches.length} 条匹配):`;
      chainHtml = '<div class="mt8 pt8 border-top">';
      chainHtml += `<div class="flex items-center justify-between mb4">`;
      chainHtml += `<span class="muted-600">📍 ${headerText}</span>`;
      chainHtml += `<button class="btn btn-xs btn-outline" data-on-click="rdCopyChains" data-args='${_dataArgs(headerText + '\n' + plainText)}' data-tip="复制为纯文本(可贴工单/微信)">📋 复制链路</button>`;
      chainHtml += `</div>`;
      matches.forEach((m, i) => {
        const segments = m.chain.map(s => `<span class="text-primary">${escHtml(s)}</span>`).join(` <span class="text-muted">›</span> `);
        const srcLabel = m.srcName ? `<span class="muted-11"> [${escHtml(m.srcName)}]</span>` : '';
        chainHtml += `<div class="mt2 pl14">${i + 1}. ${segments}${srcLabel}</div>`;
      });
      chainHtml += '</div>';
    }
    hint.innerHTML = baseHint + mismatchTip + chainHtml;
  } catch (e) {
    hint.classList.add('hidden');
  }
}

// 复制链路到剪贴板(rdUrlValidate 「📋 复制链路」按钮调用)
// text = 转义后的字符串,JS 里 \\n 是换行,' \\' 是单引号,需要还原
function rdCopyChains(text){
  text = String(text == null ? '' : text);
  const done = () => rdToast('链路已复制到剪贴板 (' + text.split('\n').length + ' 行)', 'success', 2000);
  const fail = (e) => rdToast('复制失败: ' + e.message, 'error', 4000);
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(done).catch(fail);
  } else {
    // 旧浏览器 fallback:用临时 textarea + execCommand
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand('copy'); done(); }
    catch (e) { fail(e); }
    finally { document.body.removeChild(ta); }
  }
}

function rdRenderPkgTable(){
  const tbody = document.querySelector('#rdPkgTable tbody');
  if (!_rd.packages.length) {
    tbody.innerHTML = '<tr><td class="ta-center p30 text-muted" colspan="6">无数据</td></tr>';
    return;
  }
  // 升序展示(老的在上, 新的在下)
  tbody.innerHTML = _rd.packages.map(p => {
    const isSel = _rd.selected.includes(p.package_version);
    const pubCST = p.published_at ? p.published_at.replace(' ', ' ').slice(0, 19) : '—';
    return `<tr class="${isSel ? 'rd-pkg-selected' : ''}" data-ver="${escHtml(p.package_version)}">
      <td><input type="checkbox" class="rd-pkg-cb" data-ver="${escHtml(p.package_version)}" ${isSel ? 'checked' : ''} data-on-change="rdToggleSel" data-args='${_dataArgs(p.package_version)}'></td>
      <td class="font-mono">${escHtml(p.package_version)}</td>
      <td class="muted-12 max-w230 break-all lh14" data-tip="${escHtml(p.file_name)}">${escHtml(p.file_name)}</td>
      <td class="fs12">${pubCST}</td>
      <td class="fs12">${p.file_size_raw || '—'}</td>
      <td class="font-mono muted-11 break-all" data-tip="${escHtml(p.md5_hash||'')}">${p.md5_hash || '<span class="text-muted">—</span>'}</td>
    </tr>`;
  }).join('');
}

function rdToggleSel(ver){
  const i = _rd.selected.indexOf(ver);
  if (i >= 0) {
    _rd.selected.splice(i, 1);
  } else {
    if (_rd.selected.length >= 2) {
      // 自动取消最早选的 (决策 6a)
      _rd.selected.shift();
    }
    _rd.selected.push(ver);
  }
  // 2 个版本选满后,收起 Step1 表格 + 显示 selected bar
  const table = document.getElementById('rdPkgTableContainer');
  const bar = document.getElementById('rdSelectedBar');
  const reselectBtn = document.getElementById('rdReselectBtn');
  if (_rd.selected.length >= 2) {
    table.classList.add('hidden');
    bar.classList.remove('hidden');
    reselectBtn.classList.remove('hidden');
    document.getElementById('rdSelectedText').innerHTML =
      `已选: <b class="font-mono">${_rd.selected[0]}</b>  →  <b class="font-mono">${_rd.selected[1]}</b>`;
  } else {
    rdRenderPkgTable();  // 展开状态需要刷新表格来更新选中样式
    table.classList.remove('hidden');
    bar.classList.add('hidden');
    reselectBtn.classList.add('hidden');
    document.getElementById('rdSelectedText').textContent =
      _rd.selected.length === 0 ? '未选择' : `已选: ${_rd.selected[0]} (还需选 1 个)`;
  }
}

function rdReselect(){
  // 重新展开表格 + 清空已选 + 隐藏 Step2
  _rd.selected = [];
  _rd.diffResult = null;
  document.getElementById('rdStep2').classList.add('hidden');
  document.getElementById('rdPkgTableContainer').classList.remove('hidden');
  document.getElementById('rdSelectedBar').classList.add('hidden');
  document.getElementById('rdReselectBtn').classList.add('hidden');
  rdRenderPkgTable();
  rdClearFilter();
}

async function rdCompare(){
  if (_rd.selected.length !== 2) return;
  const btn = document.getElementById('rdCompareBtn');
  btn.disabled = true; btn.textContent = '⏳ 对比中...';
  document.getElementById('rdStep2').classList.add('hidden');
  try {
    const j = await api('/diff/compare', {
      method: 'POST',
      body: JSON.stringify({
        from_version: _rd.selected[0],
        to_version:   _rd.selected[1],
        packages:     _rd.packages,
        source_kind:  _rd.sourceKind,
      }),
    });
    if (j.code !== 0) { rdToast('对比失败: ' + (j.message || '网络错误'), 'error', 6000); return; }
    _rd.diffResult = j.data;
    rdRenderResult();
    document.getElementById('rdStep2').classList.remove('hidden');
  } catch (e) {
    rdToast('网络错误: ' + e.message, 'error', 6000);
  } finally {
    btn.disabled = false; btn.textContent = '🔄 生成对比结果';
  }
}

function rdRenderResult(){
  const r = _rd.diffResult;
  if (!r) return;
  const stats = r.stats || {};
  const intermediates = stats.intermediate_versions || [];
  const fromV = r.from_version, toV = r.to_version;
  const clickableVersions = [...intermediates, toV];

  // 摘要: 5 项 (FROM/TO/中间数/净新增/净更新/净删除) + 可点击版本区域
  document.getElementById('rdSummary').innerHTML = `
    <div class="rd-summary-bar">
      <div class="rd-summary-item"><span class="label">FROM 版本</span><span class="val">${fromV}</span></div>
      <div class="rd-summary-item"><span class="label">TO 版本</span><span class="val">${toV}</span></div>
      <div class="rd-summary-item"><span class="label">中间版本数</span><span class="val">${intermediates.length}</span></div>
      <div class="rd-summary-item text-success"><span class="label">新增</span><span class="val">${(r.pure_new||[]).length}</span></div>
      <div class="rd-summary-item text-primary"><span class="label">修改</span><span class="val">${(r.pure_updated||[]).length}</span></div>
      <div class="rd-summary-item text-danger"><span class="label">删除</span><span class="val">${(r.pure_deleted||[]).length}</span></div>
    </div>
    ${clickableVersions.length > 0
      ? `<div class="muted-12 mb14">
          📍 点击版本过滤结果:
          ${intermediates.map(v => `<a href="#" data-prevent class="rd-version-chip" data-ver="${escHtml(v)}" data-on-click="rdApplyFilter" data-args='${_dataArgs(v)}'><code>${v}</code></a>`).join(' ')}
          <a href="#" data-prevent class="rd-version-chip rd-version-latest" data-ver="${escHtml(toV)}" data-on-click="rdApplyFilter" data-args='${_dataArgs(toV)}'><code>最新 ${toV}</code></a>
        </div>`
      : ''}
    ${!stats.from_has_rule_blocks
      ? `<div class="info-bar warn-box">⚠️ FROM 版本 (${fromV}) 描述中未找到「新增规则/更新规则」清单, 可能是较老的版本格式. 净新增/修改/删除数字可能不准确.</div>`
      : ''}
    ${!stats.to_has_rule_blocks
      ? `<div class="info-bar warn-box">⚠️ TO 版本 (${toV}) 描述中未找到「新增规则/更新规则」清单, 较老的版本格式. 净新增/修改/删除数字可能不准确.</div>`
      : ''}
  `;
  rdRenderGroups();
}

// 辅助: 把 "2.0.0.45209" 拆成 [2, 0, 0, 45209] 用于排序
function _rdVerParts(v){ return (v||'').split('.').map(s => /^\d+$/.test(s) ? parseInt(s, 10) : s); }
function _rdVerCmp(a, b){
  const pa = _rdVerParts(a), pb = _rdVerParts(b);
  const n = Math.max(pa.length, pb.length);
  for (let i = 0; i < n; i++) {
    const x = pa[i] !== undefined ? pa[i] : 0;
    const y = pb[i] !== undefined ? pb[i] : 0;
    if (typeof x === 'number' && typeof y === 'number') { if (x !== y) return x - y; }
    else { const s = String(x).localeCompare(String(y)); if (s !== 0) return s; }
  }
  return 0;
}
// 降序
function _rdVerCmpDesc(a, b){ return _rdVerCmp(b, a); }

function rdRenderGroups(){
  const r = _rd.diffResult;
  if (!r) return;
  const filterVer = _rd.filterVersion;  // null 或 "2.0.0.45151" 之类
  const container = document.getElementById('rdResultGroups');
  const filterBar = document.getElementById('rdFilterBar');
  if (filterVer) {
    filterBar.classList.remove('hidden');
    document.getElementById('rdFilterLabel').textContent = filterVer;
  } else {
    filterBar.classList.add('hidden');
  }

  // 1) 建立所有出现过的版本号 → 全局 rank (用于排序 + 过滤)
  //    rank 按版本号升序: rank 越大 = 版本越新
  const allVersions = [...new Set([
    ...(r.pure_new || []).map(x => x.first_added_in),
    ...(r.pure_updated || []).flatMap(x => x.updated_in_versions || []),
    r.from_version, r.to_version,
  ].filter(Boolean))].sort(_rdVerCmp);
  const rankOf = v => allVersions.indexOf(v);

  // 2) 过滤 + 排序
  //    新增组: 按 first_added_in 降序 (最新版本在最上)
  const newItems = (r.pure_new || []).filter(x =>
    !filterVer || x.first_added_in === filterVer
  );
  newItems.sort((a, b) => rankOf(b.first_added_in) - rankOf(a.first_added_in));

  //    更新组: 组内按"该规则被更新的最高版本"降序,同版本按 id 升序
  const updItems = (r.pure_updated || []).filter(x =>
    !filterVer || (x.updated_in_versions || []).includes(filterVer)
  );
  updItems.sort((a, b) => {
    const aMax = Math.max(...(a.updated_in_versions || []).map(v => rankOf(v)));
    const bMax = Math.max(...(b.updated_in_versions || []).map(v => rankOf(v)));
    if (aMax !== bMax) return bMax - aMax;
    return a.id - b.id;
  });

  //    删除组: 不依赖版本号,过滤时如果选了具体版本 = 隐藏(因为"删除"是相对 from 的整体观察)
  //    按规则号升序展示
  const delItems = (filterVer ? [] : (r.pure_deleted || [])).slice();
  delItems.sort((a, b) => a.id - b.id);

  // 3) 渲染 3 个分组
  const renderGroup = (title, icon, count, items, typeKey) => {
    const emptyNote = filterVer ? `在 <code>${filterVer}</code> 中无${typeKey === 'new' ? '新增' : typeKey === 'updated' ? '更新' : '删除'}规则` : null;
    if (items.length === 0 && emptyNote) {
      return `<div class="rd-group mb12 muted-13">${icon} ${title}: ${emptyNote}</div>`;
    }
    if (items.length === 0) return '';  // 未过滤时该组 0 条,不渲染标题
    const headers = {
      new:     ['规则号', '规则名称', '首次新增于'],
      updated: ['规则号', '规则名称', '更新于'],
      deleted: ['规则号', '规则名称', 'FROM 中归属'],
    }[typeKey];
    return `
      <div class="rd-group mb18">
        <div class="rd-group-title rd-group-${typeKey}">
          ${icon} ${title}
          <span class="muted-11 fw-normal">(${items.length} 条${filterVer ? ` · 过滤自 ${count} 条` : ''})</span>
        </div>
        <div class="rd-table-container max-h-none">
          <table class="rd-table">
            <thead><tr>
              <th class="w90">${headers[0]}</th>
              <th>${headers[1]}</th>
              <th class="rd-col-${typeKey}">${headers[2]}</th>
            </tr></thead>
            <tbody>${items.map(x => {
              if (typeKey === 'new') {
                return `<tr>
                  <td><code class="rd-cve">[${x.id}]</code></td>
                  <td>${escHtml(x.name)}</td>
                  <td><a href="#" data-prevent class="rd-version-chip" data-on-click="rdApplyFilter" data-args='${_dataArgs(x.first_added_in)}'><code>${x.first_added_in || ''}</code></a></td>
                </tr>`;
              } else if (typeKey === 'updated') {
                const versions = (x.updated_in_versions || []).slice().sort(_rdVerCmpDesc);
                return `<tr>
                  <td><code class="rd-cve">[${x.id}]</code></td>
                  <td>${escHtml(x.name)}</td>
                  <td class="rd-versions">${versions.map(v => `<a href="#" data-prevent class="rd-version-chip rd-version-inline" data-on-click="rdApplyFilter" data-args='${_dataArgs(v)}'><code>${v}</code></a>`).join(' ')}</td>
                </tr>`;
              } else {
                // deleted
                return `<tr>
                  <td><code class="rd-cve">[${x.id}]</code></td>
                  <td>${escHtml(x.name)}</td>
                  <td class="muted-12">${fromVer || ''}</td>
                </tr>`;
              }
            }).join('')}</tbody>
          </table>
        </div>
      </div>
    `;
  };

  const fromVer = r.from_version;
  container.innerHTML =
    renderGroup('新增规则', '🟢', (r.pure_new || []).length, newItems, 'new') +
    renderGroup('修改规则', '🔵', (r.pure_updated || []).length, updItems, 'updated') +
    renderGroup('删除规则', '🔴', (r.pure_deleted || []).length, delItems, 'deleted') ||
    '<div class="ta-center p30 text-muted">无规则数据</div>';
}

function rdApplyFilter(ver){
  _rd.filterVersion = ver;
  rdRenderGroups();
  // 滚动到结果区域
  document.getElementById('rdStep2').scrollIntoView({behavior:'smooth', block:'start'});
}

function rdClearFilter(){
  _rd.filterVersion = null;
  rdRenderGroups();
}

async function rdExport(fmt, copy=false){
  if (!_rd.diffResult) return;
  const from = _rd.diffResult.from_version, to = _rd.diffResult.to_version;
  const filename = `rule_diff_${from}_to_${to}`.replace(/\./g, '_');
  if (copy) {
    // 直接生成 CSV 文本给剪贴板
    const r = await fetch(API + '/diff/export', {
      method: 'POST',
      headers: _authHeaders(),
      body: JSON.stringify({ diff_result: _rd.diffResult, format: 'csv', filename }),
    });
    const txt = await r.text();
    try {
      await navigator.clipboard.writeText(txt);
      rdToast('已复制 CSV 到剪贴板 (含 BOM, Excel 直接粘贴可识别)', 'success', 3000);
    } catch (e) {
      rdToast('复制失败: ' + e.message + ' — 请改用「导出 CSV」下载', 'error');
    }
    return;
  }
  // 走 download 流程
  const r = await fetch(API + '/diff/export', {
    method: 'POST',
    headers: _authHeaders(),
    body: JSON.stringify({ diff_result: _rd.diffResult, format: fmt, filename }),
  });
  if (!r.ok) { rdToast('导出失败: HTTP ' + r.status, 'error'); return; }
  const blob = await r.blob();
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = filename + '.' + fmt;
  document.body.appendChild(a); a.click(); a.remove();
  URL.revokeObjectURL(a.href);
  rdToast(`已下载 ${filename}.${fmt}`, 'success', 2500);
}

// ── CVE 漏洞搜索：默认查本地数据库防护规则库匹配，可手动选产品/路径 ──
const _tcs = {
  q: '', products: [], source_url: '', source_label: '',
  pkg_kind: 'rule', severity: '', page: 1, limit: 10,
  data: null, seq: 0, catalog: null, expanded: null, detailSnapId: null,
};

async function toolCveSearchOpen(){
  _tcs.expanded = null;
  _tcs.detailSnapId = null;
  const app = document.getElementById('app');
  app.innerHTML = `
    <div class="card">
      <div class="card-hd">
        ${icon('search')}CVE 漏洞搜索
        <button class="btn btn-outline btn-sm ml-auto" data-on-click="toolsPage">← 返回工具列表</button>
      </div>
      <div class="card-bd">
        <div class="rd-toolbar">
          <input type="text" id="tcsQ" class="flex-1" placeholder="输入 CVE 编号，如 CVE-2025-30208；也支持 CNVD / 漏洞名 / 关键词" data-on-keydown="tcsSearchEnter" data-key="Enter">
          <button class="btn btn-outline" data-on-click="tcsOpenPicker" data-tip="同 IDPS / WAF 的产品路径树：勾选产品，或点树叶「✅ 选取」指定规则库路径">${icon('folder')} 选择产品路径</button>
          <select id="tcsPkgKind" class="dd sel-sm" data-on-change="tcsFilterChange" data-args='${_dataArgs('pkg_kind', '$value')}'>
            <option value="rule">仅防护规则包</option>
            <option value="all">全部升级包</option>
            <option value="sys">仅系统包</option>
          </select>
          <select id="tcsSeverity" class="dd sel-sm" data-on-change="tcsFilterChange" data-args='${_dataArgs('severity', '$value')}'>
            <option value="">全部严重度</option>
            <option value="critical">严重</option>
            <option value="high">高危</option>
            <option value="medium">中危</option>
            <option value="low">低危</option>
            <option value="unknown">未评分</option>
          </select>
          <button class="btn btn-primary" data-on-click="tcsSearchEnter">🔍 搜索</button>
          <button class="btn btn-outline" data-on-click="tcsReset">重置</button>
        </div>
        <div class="info-bar mt12"><b>💡 实时在线查询 CVE 需先指定具体产品</b>：点「📂 选择产品路径」勾选目标产品（或点树叶选取规则库路径），勾选后即实时在线检索该产品的 CVE 与规则包匹配情况；未指定产品时仅查询本地已采集的全量数据。</div>
        <div id="tcsScopeBar" class="rd-url-hint"></div>
        <div id="tcsSummary" class="flex items-center gap8 mt12 mb8"></div>
        <div id="tcsResult"></div>
        <div class="flex items-center gap8 mt14">
          <button class="btn btn-success btn-sm" data-on-click="tcsExportCsv">${icon('download')} 导出 CSV</button>
          <span class="ml-auto muted-12" id="tcsPagerInfo"></span>
          <button class="btn btn-outline btn-sm" id="tcsPrevBtn" data-on-click="tcsGoPage" data-args='${_dataArgs(-1)}'>上一页</button>
          <button class="btn btn-outline btn-sm" id="tcsNextBtn" data-on-click="tcsGoPage" data-args='${_dataArgs(1)}'>下一页</button>
        </div>
        <div class="obs-foot mt14">数据来源：本地已采集升级包描述中关联的 CVE（含规则包历史防护覆盖），不等同于本次修复；评分由 NVD / CNA 补齐。默认仅统计防护规则包；结果默认全部收缩，点击 CVE 卡片展开匹配明细表格，点击任意一行展开规则描述详情（与采集数据详情一致）。实时在线查询 CVE 请先指定具体产品。</div>
      </div>
    </div>
  `;
  const q = document.getElementById('tcsQ');
  if (q) q.value = _tcs.q;
  document.getElementById('tcsPkgKind').value = _tcs.pkg_kind || 'rule';
  document.getElementById('tcsSeverity').value = _tcs.severity || '';
  _tcsRenderScope();
  return tcsDoSearch();
}

function _tcsRenderScope(){
  const bar = document.getElementById('tcsScopeBar');
  if (!bar) return;
  const chips = [];
  _tcs.products.forEach(p => chips.push(`<span class="chip-primary-sm">${escHtml(p)} <span class="pointer" data-on-click="tcsRemoveProduct" data-args='${_dataArgs(p)}'>×</span></span>`));
  if (_tcs.source_url) chips.push(`<span class="chip-primary-sm">路径: ${escHtml(_tcs.source_label || _tcs.source_url)} <span class="pointer" data-on-click="tcsClearPath">×</span></span>`);
  bar.innerHTML = chips.length
    ? `<span class="muted-12 mr8">已选范围：</span>${chips.join(' ')} <button class="btn btn-outline btn-xs ml8" data-on-click="tcsClearScope">清除范围</button>`
    : `<span class="muted-12">当前范围：全部支持 CVE 规则库的产品 · 仅本地已采集数据（未指定具体产品，不会触发实时在线查询；点「📂 选择产品路径」指定产品后立即实时在线搜索）</span>`;
  bar.classList.remove('hidden');
}

function tcsReadInputs(){
  const q = document.getElementById('tcsQ');
  if (q) _tcs.q = q.value.trim();
  const kind = document.getElementById('tcsPkgKind');
  if (kind) _tcs.pkg_kind = kind.value || 'rule';
  const sev = document.getElementById('tcsSeverity');
  if (sev) _tcs.severity = sev.value || '';
}

function tcsSearchEnter(){ tcsReadInputs(); _tcs.page = 1; return tcsDoSearch(); }
function tcsFilterChange(key, value){
  tcsReadInputs();
  _tcs[key] = value || (key === 'pkg_kind' ? 'rule' : '');
  _tcs.page = 1;
  return tcsDoSearch();
}
function tcsReset(){
  _tcs.q = ''; _tcs.products = []; _tcs.source_url = ''; _tcs.source_label = '';
  _tcs.pkg_kind = 'rule'; _tcs.severity = ''; _tcs.page = 1;
  const q = document.getElementById('tcsQ');
  if (q) q.value = '';
  document.getElementById('tcsPkgKind').value = 'rule';
  document.getElementById('tcsSeverity').value = '';
  _tcsRenderScope();
  return tcsDoSearch();
}
function tcsRemoveProduct(name){
  _tcs.products = _tcs.products.filter(p => p !== name);
  if (_tcs.source_url && !_tcs.products.length) { _tcs.source_url = ''; _tcs.source_label = ''; }
  _tcs.page = 1; _tcsRenderScope(); return tcsDoSearch();
}
function tcsClearPath(){ _tcs.source_url = ''; _tcs.source_label = ''; _tcs.page = 1; _tcsRenderScope(); return tcsDoSearch(); }
function tcsClearScope(){
  _tcs.products = []; _tcs.source_url = ''; _tcs.source_label = '';
  _tcs.page = 1; _tcsRenderScope(); return tcsDoSearch();
}
function tcsGoPage(delta){
  const target = _tcs.page + (Number(delta) || 0);
  if (target < 1) return;
  const btn = document.getElementById(delta < 0 ? 'tcsPrevBtn' : 'tcsNextBtn');
  if (btn && btn.disabled) return;
  _tcs.page = target;
  return tcsDoSearch();
}

async function tcsDoSearch(){
  tcsReadInputs();
  _tcs.expanded = null; // 每次重新查询默认全部收缩
  _tcs.detailSnapId = null;
  const seq = ++_tcs.seq;
  const params = new URLSearchParams();
  if (_tcs.q) params.set('q', _tcs.q);
  if (_tcs.products.length) params.set('products', _tcs.products.join(','));
  if (_tcs.source_url) params.set('source_url', _tcs.source_url);
  params.set('pkg_kind', _tcs.pkg_kind || 'rule');
  if (_tcs.severity) params.set('severity', _tcs.severity);
  params.set('page', String(_tcs.page));
  params.set('limit', String(_tcs.limit));
  const result = document.getElementById('tcsResult');
  const summary = document.getElementById('tcsSummary');
  if (result) result.innerHTML = '<div class="p40 ta-center muted-13">查询中…</div>';
  const r = await api('/cve/search?' + params.toString());
  if (seq !== _tcs.seq) return;
  if (r.code !== 0 || !r.data){
    if (result) result.innerHTML = `<div class="empty">查询失败：${escHtml(r.message || '未知错误')}</div>`;
    if (summary) summary.innerHTML = '';
    return;
  }
  _tcs.data = r.data;
  _tcsRenderSummary(r.data);
  _tcsRenderResult(r.data);
  _tcsUpdatePager(r.data);
}

function _tcsRenderSummary(d){
  const el = document.getElementById('tcsSummary');
  if (!el) return;
  const kindLabel = d.pkg_kind === 'rule' ? '防护规则包' : (d.pkg_kind === 'sys' ? '系统升级包' : '全部升级包');
  el.innerHTML = `<span class="chip-primary-sm">${kindLabel}</span>
    <span>命中 <b>${d.total_cves || 0}</b> 个 CVE · <b>${d.total_matches || 0}</b> 条规则包匹配 · <b>${d.total_products || 0}</b> 个产品</span>`;
}

function _tcsRenderResult(d){
  const el = document.getElementById('tcsResult');
  if (!el) return;
  const items = d.items || [];
  if (!items.length){
    const emptyHint = d.db_has_cves === false
      ? '当前实例数据库尚未采集任何 CVE 与规则包的关联记录（全新部署空库），因此查询为空。请切换到已采集的生产实例查询，或完成采集后再试。'
      : '可尝试更换 CVE 编号，或切换到「全部升级包」、清除产品/路径范围。';
    el.innerHTML = `<div class="empty">未在数据库中找到匹配记录。<div class="muted-12 mt8">${emptyHint}</div></div>`;
    return;
  }
  const cards = items.map(it => {
    const name = _cveName(it) || _cveDesc(it);
    const open = _tcs.expanded === it.cve_id;
    return `<div class="cve-search-card tcs-cve-card ${open ? 'open' : ''}" data-tcs-cve="${escHtml(it.cve_id)}">
      <div class="flex items-center gap8 flex-wrap tcs-cve-hd">
        <span class="tcs-cve-arrow">▶</span>
        <span class="cve-id">${escHtml(it.cve_id)}</span>
        ${_cveSevBadge(it.severity)}
        ${_cveScore(it.cvss_score)}
        ${_cveCnvdLink(it)}
        <span class="cve-name-inline">${escHtml(name || '名称待同步')}</span>
        <span class="ml-auto chip-primary-sm">匹配 ${it.match_count} 条规则包 · ${it.product_count} 个产品</span>
        <span class="muted-11 tcs-expand-hint">${open ? '点击收起' : '点击展开明细'}</span>
      </div>
      ${open ? `<div class="tcs-match-wrap">${_tcsMatchTableHtml(it)}</div>` : ''}
    </div>`;
  }).join('');
  el.innerHTML = `<div class="cve-search-cards">${cards}</div>`;
  el.querySelectorAll('.tcs-cve-card').forEach(card => {
    card.onclick = ev => {
      if (ev.target.closest('a') || ev.target.closest('.tcs-detail-row')) return; // 点详情/外链不收起卡片
      const id = card.getAttribute('data-tcs-cve');
      _tcs.expanded = (_tcs.expanded === id) ? null : id;
      _tcsRenderResult(_tcs.data);
    };
  });
  el.querySelectorAll('.tcs-match-row').forEach(tr => {
    tr.onclick = ev => {
      ev.stopPropagation();
      const sid = String(tr.getAttribute('data-tcs-snap') || '');
      _tcs.detailSnapId = (_tcs.detailSnapId === sid) ? null : sid;
      _tcsRenderResult(_tcs.data);
    };
  });
}

// 与采集数据同款的规则描述详情：复用 data.js 的元信息网格与 .data-desc-box 样式，
// 描述展示完整原文（可滚动），避免 800 字截断漏掉目标 CVE 对应的规则条目
function _tcsSnapDetailHtml(m, cveId){
  const raw = m.description_raw || '';
  const base = typeof dataSnapDetailHtml === 'function'
    ? dataSnapDetailHtml({...m, description_raw: '', source_url: (m.source_url || '').replace(/^https?:\/\/update\.nsfocus\.com/i, '')}, {})
    : '';
  const evidence = _cveClean(m.evidence);
  return `<div class="tcs-snap-detail">
    <div class="muted-12 mb8">规则描述详情 · 快照 #${escHtml(m.snapshot_id)}${cveId ? ' · ' + escHtml(cveId) : ''}（描述可滚动查看全文）</div>
    ${base}
    ${raw ? `<div class="data-desc-box">${escHtml(raw)}</div>` : ''}
    ${evidence ? `<div class="data-detail-grid"><span class="data-detail-k">匹配证据</span><span>${escHtml(evidence)}</span></div>` : ''}
  </div>`;
}

// 单个 CVE 的匹配明细表格：卡片头已展示 CVE/评分/名称，这里不再重复左侧列，避免大片空白
function _tcsMatchTableHtml(it){
  const rows = (it.matches || []).map(m => {
    const kind = m.pkg_kind === 'rule' ? '规则包' : '系统包';
    const confidence = Math.round((Number(m.confidence) || 0) * 100);
    const file = m.file_name ? escHtml(m.file_name) : '—';
    const version = escHtml(m.version_branch || m.package_version || '—');
    const evidence = _cveClean(m.evidence);
    const open = _tcs.detailSnapId != null && _tcs.detailSnapId === String(m.snapshot_id);
    const detailRow = open
      ? `<tr class="tcs-detail-row"><td colspan="6">${_tcsSnapDetailHtml(m, it.cve_id)}</td></tr>`
      : '';
    return `<tr class="tcs-match-row ${open ? 'open' : ''}" data-tcs-snap="${escHtml(m.snapshot_id)}" data-tip="点击整行展开/收起规则描述详情">
      <td>${escHtml(m.product_name || '—')}<div class="cve-cell-sub">${kind}</div></td>
      <td>${escHtml(m.package_type || '—')}</td>
      <td>${version}<div class="cve-cell-sub">${_obsTime(m.released_at)}</div></td>
      <td class="tcs-cell-file">${file}</td>
      <td>${evidence ? `<div class="cve-evidence" data-tip="${escHtml(evidence)}">${escHtml(evidence.length > 140 ? evidence.slice(0, 140) + '…' : evidence)}</div>` : '—'}</td>
      <td class="ta-right"><span class="cve-conf${confidence < 60 ? ' low' : ''}">${confidence}%</span><div class="cve-cell-sub tcs-row-detail-btn">${open ? '▲ 收起' : '▼ 详情'}</div></td>
    </tr>${detailRow}`;
  }).join('');
  return `<div class="tcs-match-tip muted-11 mb6">点击任意一行展开 / 收起该升级包的规则描述详情</div>
    <div class="obs-scroll"><table class="cve-table tcs-match-table">
    <thead><tr><th>产品 / 包分类</th><th>升级包类型</th><th>版本 / 发布</th><th>文件名</th><th>匹配证据</th><th class="ta-right">置信度</th></tr></thead>
    <tbody>${rows || `<tr><td colspan="6" class="empty">${emptyStateHtml('search','该 CVE 暂无明细记录','当前筛选条件下未找到对应的规则包明细，可调整关键词或清除筛选')}</td></tr>`}</tbody>
  </table></div>`;
}

function _tcsUpdatePager(d){
  const total = d.total_cves || 0;
  const limit = d.limit || 10;
  const pages = Math.max(1, Math.ceil(total / limit));
  _tcs.page = Math.min(Math.max(1, _tcs.page), pages);
  const info = document.getElementById('tcsPagerInfo');
  if (info) info.textContent = total ? `共 ${total} 个 CVE · 第 ${_tcs.page} / ${pages} 页` : '暂无匹配';
  const prev = document.getElementById('tcsPrevBtn');
  const next = document.getElementById('tcsNextBtn');
  if (prev) prev.disabled = _tcs.page <= 1;
  if (next) next.disabled = !total || _tcs.page >= pages;
}

function tcsFullUrl(url){
  if (!url) return '';
  return url.startsWith('http') ? url : (vendorBase() + (url.startsWith('/') ? url : '/' + url));
}

// 产品/路径 picker：与 IDPS / WAF 路径选择统一（同一套 rd-picker 卡片 + buildDataTreeHtml 路径树）
// 差异：CVE 搜索额外支持多产品勾选（卡片头部 checkbox + 底部「应用范围」）；点树叶「✅ 选取」立即按该路径查询
async function tcsOpenPicker(){
  const existing = document.getElementById('tcsPickerOverlay');
  if (existing) existing.remove();
  const overlay = document.createElement('div');
  overlay.id = 'tcsPickerOverlay';
  overlay.className = 'rd-picker-overlay';
  overlay.onclick = ev => { if (ev.target === overlay) overlay.remove(); };
  overlay.innerHTML = `
    <div class="rd-picker-modal">
      <div class="rd-picker-hd">
        <span class="rd-picker-title">📂 选择产品或规则库路径 · CVE 漏洞搜索</span>
        <button class="btn btn-xs btn-outline" data-on-click="_removeById" data-args='${_dataArgs('tcsPickerOverlay')}'>✕ 关闭</button>
      </div>
      <div class="rd-picker-bd">
        <div class="muted-11 p8x18" id="tcsPickerHint">按历史 CVE 规则包关联数据加载支持的产品…</div>
        <div class="p8x18"><input type="text" id="tcsPickerFilter" class="input-sm w-full-center" placeholder="筛选产品名…"></div>
        <div id="tcsPickerList"><div class="rd-picker-loading">加载支持 CVE 搜索的产品目录中...</div></div>
      </div>
      <div class="rd-picker-hd flex items-center gap8">
        <span class="muted-12" id="tcsPickerSelInfo">勾选产品后会立即实时在线搜索，无需再点「完成」</span>
        <button class="btn btn-outline btn-sm ml-auto" data-on-click="tcsPickerClear">清空</button>
        <button class="btn btn-primary btn-sm" data-on-click="tcsPickerApply">完成</button>
      </div>
    </div>`;
  document.body.appendChild(overlay);
  overlay._selProducts = _tcs.products.slice();
  overlay._selUrl = _tcs.source_url;
  overlay._selLabel = _tcs.source_label;

  let products = _tcs.catalog;
  let catalogMeta = null;
  if (!products){
    try {
      const r = await api('/cve/searchable-products');
      if (r.code !== 0) throw new Error(r.message || '加载失败', { cause: e });
      const d = r.data || {};
      catalogMeta = d;
      products = d.products || [];
      _tcs.catalog = products;
    } catch (e) {
      // 接口不可用时回退：只列历史白名单内的启用产品
      try {
        const r = await api('/system/products');
        if (r.code !== 0) throw new Error(r.message || '加载失败', { cause: e });
        const d = r.data || {};
        products = (Array.isArray(d) ? d : (d.products || []))
          .filter(p => p.is_active && _CVE_WHITELIST.has(p.name))
          .map(p => ({...p, cve_count: 0, rule_matches: 0}));
        _tcs.catalog = products;
      } catch (e2) {
        const list = document.getElementById('tcsPickerList');
        if (list) list.innerHTML = `<div class="rd-picker-error">⚠️ 加载失败: ${escHtml(e2.message || String(e2))}</div>`;
        return;
      }
    }
  }
  const list = document.getElementById('tcsPickerList');
  if (!list) return;
  const hint = document.getElementById('tcsPickerHint');
  if (hint) {
    const meta = catalogMeta || {};
    const totalSources = meta.total_sources || products.length;
    const dbLinks = meta.db_cve_links;
    hint.innerHTML = dbLinks === 0
      ? `<b>实时在线查询 CVE 需指定具体产品</b>：勾选目标产品后会立即实时在线搜索。仅列出历史上有 CVE 规则库关联的 <b>${products.length}</b> 个产品（共 ${totalSources} 个启用产品）；当前实例数据库尚未采集 CVE 关联记录，搜索结果为空属正常。`
      : `<b>实时在线查询 CVE 需指定具体产品</b>：勾选目标产品后会立即实时在线搜索，无需再点「完成」。仅列出有 CVE 规则包关联证据的 <b>${products.length}</b> 个产品（共 ${totalSources} 个启用产品）；数字为该产品在库中的规则包 CVE 命中数。`;
  }
  if (!products.length){
    list.innerHTML = '<div class="rd-picker-error">⚠️ 当前没有支持 CVE 规则库搜索的启用产品</div>';
    return;
  }

  // 与 IDPS / WAF picker 一致：每个产品一张卡片，展开后用 buildDataTreeHtml 渲染规则库路径树
  const rdpKind = 'tcs_p';
  list.innerHTML = products.map((p, idx) => {
    let ptd = p.package_type_discovered;
    if (typeof ptd === 'string') { try { ptd = JSON.parse(ptd); } catch (e) { ptd = {}; } }
    const allPaths = (ptd && ptd.paths) || [];
    // 兼容「规则升级包 / 规则库升级包 / 研判规则包 / 攻击识别规则包 / 规则升级」
    const ruleLibPaths = allPaths.filter(pth => (pth.chain || []).some(seg => /规则(?:库)?(?:升级)?包|规则(?:库)?升级/.test(seg)));
    const shown = (_tcs.pkg_kind === 'rule' && ruleLibPaths.length) ? ruleLibPaths : allPaths;
    const cardId = `${rdpKind}_card_${idx}`;
    const bodyId = cardId + '_body';
    let treeHtml;
    if (allPaths.length === 0) {
      treeHtml = `<div class="muted-12 p8x12">该产品尚未完成包路径发现,请先到「产品」页执行「发现」</div>`;
    } else if (shown.length === 0) {
      treeHtml = `<div class="muted-12 p8x12">该产品下没有规则库路径 (共 ${allPaths.length} 条 path, 无匹配)</div>`;
    } else {
      treeHtml = buildDataTreeHtml({paths: shown}, {}, typeCN, {}, '', `${rdpKind}_${idx}`);
    }
    const cveBadge = p.cve_count
      ? `<span class="rd-picker-count">${p.cve_count} CVE · ${shown.length} / ${allPaths.length} paths</span>`
      : `<span class="rd-picker-count">历史支持 · ${shown.length} / ${allPaths.length} paths</span>`;
    return `<div class="rd-picker-product tcs-prod-item" id="${cardId}" data-tcs-name="${escHtml(p.name)}">
      <div class="rd-picker-prod-hd">
        <span class="rd-picker-arrow">▶</span>
        <label class="flex items-center gap8 pointer">
          <input type="checkbox" class="tcs-picker-cb" data-tcs-name="${escHtml(p.name)}" ${overlay._selProducts.indexOf(p.name) !== -1 ? 'checked' : ''}>
          <span>${escHtml(p.name)}</span>
        </label>
        ${cveBadge}
      </div>
      <div class="rd-picker-paths-wrap hidden" id="${bodyId}">${treeHtml}</div>
    </div>`;
  }).join('');

  // 产品头点击展开/折叠（复用 IDPS / WAF 的 toolDiffToggleProduct）；勾选 checkbox 不触发折叠
  list.querySelectorAll('.rd-picker-prod-hd').forEach(hd => {
    hd.onclick = ev => { if (ev.target.closest('.tcs-picker-cb')) return; toolDiffToggleProduct(hd); };
  });

  // 同 IDPS / WAF picker：给每个树形叶节点加「✅ 选取」按钮
  list.querySelectorAll('.tree-node[data-isleaf="1"]').forEach(leaf => {
    if (leaf.querySelector('.rd-picker-select-btn')) return;
    const url = leaf.getAttribute('data-url') || '';
    const chainJson = leaf.getAttribute('data-chain') || '[]';
    const btn = document.createElement('button');
    btn.className = 'rd-picker-select-btn btn btn-xs btn-primary';
    btn.textContent = '✅ 选取';
    btn.onclick = ev => {
      ev.stopPropagation();
      let chainStr = '';
      try { chainStr = JSON.parse(chainJson).join(' › '); } catch (e) {}
      const item = leaf.closest('.tcs-prod-item');
      tcsPickerSelectPath(url, chainStr, item ? item.getAttribute('data-tcs-name') : '');
    };
    leaf.appendChild(btn);
  });
  // 点叶节点文字同样视为选该路径
  overlay.addEventListener('click', ev => {
    if (ev.target.closest('.rd-picker-select-btn')) return;
    const leafNode = ev.target.closest('.tree-node[data-isleaf="1"]');
    if (!leafNode) return;
    ev.preventDefault();
    const url = leafNode.getAttribute('data-url') || '';
    const chainJson = leafNode.getAttribute('data-chain') || '[]';
    let chainStr = '';
    try { chainStr = JSON.parse(chainJson).join(' › '); } catch (e) {}
    const item = leafNode.closest('.tcs-prod-item');
    tcsPickerSelectPath(url, chainStr, item ? item.getAttribute('data-tcs-name') : '');
  });

  const syncInfo = () => {
    const info = document.getElementById('tcsPickerSelInfo');
    if (info) info.textContent = overlay._liveText || `已选 ${overlay._selProducts.length} 个产品 · 勾选后立即实时在线搜索`;
    list.querySelectorAll('.tcs-picker-cb').forEach(cb => {
      cb.checked = overlay._selProducts.indexOf(cb.getAttribute('data-tcs-name')) >= 0;
    });
  };
  syncInfo();
  list.addEventListener('change', ev => {
    const cb = ev.target.closest('.tcs-picker-cb');
    if (!cb) return;
    const name = cb.getAttribute('data-tcs-name');
    if (cb.checked){ if (overlay._selProducts.indexOf(name) < 0) overlay._selProducts.push(name); }
    else { overlay._selProducts = overlay._selProducts.filter(p => p !== name); }
    // 勾选产品后即时同步范围并在线搜索（清除路径筛选，避免与产品范围冲突）
    _tcs.products = overlay._selProducts.slice();
    _tcs.source_url = '';
    _tcs.source_label = '';
    overlay._selUrl = '';
    overlay._selLabel = '';
    _tcs.page = 1;
    _tcsRenderScope();
    _tcsLiveSearch(overlay);
  });
  const filter = document.getElementById('tcsPickerFilter');
  if (filter) filter.addEventListener('input', () => {
    const kw = filter.value.trim().toLowerCase();
    list.querySelectorAll('.tcs-prod-item').forEach(item => {
      item.classList.toggle('hidden', !!kw && (item.getAttribute('data-tcs-name') || '').toLowerCase().indexOf(kw) < 0);
    });
  });
}

// 产品选择后实时在线搜索，并在弹层底部与右上角给出明确提示
async function _tcsLiveSearch(overlay){
  const info = document.getElementById('tcsPickerSelInfo');
  if (info) info.textContent = `已选 ${overlay._selProducts.length} 个产品 · 正在实时在线搜索…`;
  await tcsDoSearch();
  const d = _tcs.data || {};
  const text = `已实时搜索：${overlay._selProducts.length} 个产品 · 命中 ${d.total_cves || 0} 个 CVE / ${d.total_matches || 0} 条规则包${overlay._selUrl ? ' · 1 条路径' : ''}`;
  overlay._liveText = text;
  if (info) info.textContent = text;
  rdToast(text, 'success', 2600);
}

// 选取某条规则库路径：与 IDPS / WAF 的 toolDiffSelectPathByUrl 一致，选中即关闭弹层并实时查询
function tcsPickerSelectPath(url, chainStr, prodName){
  const full = tcsFullUrl(url);
  if (!full){ rdToast('该路径没有 URL,无法筛选', 'error'); return; }
  _tcs.source_url = full;
  _tcs.source_label = chainStr || full;
  if (prodName && _tcs.products.indexOf(prodName) < 0) _tcs.products.push(prodName);
  _tcs.page = 1;
  const overlay = document.getElementById('tcsPickerOverlay');
  if (overlay) overlay.remove();
  _tcsRenderScope();
  return tcsDoSearch().then(() => {
    const d = _tcs.data || {};
    rdToast(`已按所选路径实时搜索：命中 ${d.total_cves || 0} 个 CVE / ${d.total_matches || 0} 条规则包`, 'success', 2600);
  });
}

function tcsPickerClear(){
  const overlay = document.getElementById('tcsPickerOverlay');
  if (!overlay) return;
  overlay._selProducts = [];
  overlay._selUrl = '';
  overlay._selLabel = '';
  overlay._liveText = '';
  overlay.querySelectorAll('.tcs-picker-cb').forEach(cb => { cb.checked = false; });
  _tcs.products = [];
  _tcs.source_url = '';
  _tcs.source_label = '';
  _tcs.page = 1;
  _tcsRenderScope();
  return _tcsLiveSearch(overlay);
}

function tcsPickerApply(){
  const overlay = document.getElementById('tcsPickerOverlay');
  if (!overlay) return;
  _tcs.products = (overlay._selProducts || []).slice();
  _tcs.source_url = overlay._selUrl || '';
  _tcs.source_label = overlay._selLabel || '';
  _tcs.page = 1;
  overlay.remove();
  _tcsRenderScope();
  return tcsDoSearch().then(() => {
    const d = _tcs.data || {};
    rdToast(`已按所选范围在线搜索：命中 ${d.total_cves || 0} 个 CVE / ${d.total_matches || 0} 条规则包`, 'success', 2600);
  });
}

function tcsExportCsv(){
  const d = _tcs.data;
  if (!d || !d.items || !d.items.length){ rdToast('当前没有可导出的数据', 'error'); return; }
  const esc = v => '"' + String(v == null ? '' : v).replace(/"/g, '""') + '"';
  const head = ['CVE', '严重度', 'CVSS', '中文名', 'CNVD', '产品', '包类型', '包分类', '版本', '文件名', '发布时间', '匹配证据', '置信度', '来源链接'];
  const lines = [head.map(esc).join(',')];
  d.items.forEach(it => (it.matches || []).forEach(m => {
    lines.push([it.cve_id, it.severity, it.cvss_score, _cveName(it) || _cveDesc(it), it.cnvd_id,
      m.product_name, m.package_type, m.pkg_kind === 'rule' ? '规则包' : '系统包',
      m.version_branch || m.package_version, m.file_name, m.released_at,
      m.evidence, Math.round((Number(m.confidence) || 0) * 100) + '%', _cveSourceUrl(m.source_url)]
      .map(esc).join(','));
  }));
  const blob = new Blob(['\ufeff' + lines.join('\r\n')], {type: 'text/csv;charset=utf-8'});
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = 'cve_rule_match_' + (d.q || 'all').replace(/[^A-Za-z0-9_-]/g, '_') + '.csv';
  document.body.appendChild(a); a.click(); a.remove();
  URL.revokeObjectURL(a.href);
  rdToast('已导出 CSV', 'success', 2500);
}

// ── RSAS / WVSS 漏洞库下载：按产品路径批量获取全部升级包下载链接 ──
// 仅处理「远程安全评估系统(RSAS)」的系统插件 / Web 插件升级包，以及
// 「WEB应用漏洞扫描系统(WVSS)」的 V6.0 系统 / 插件升级包与海光 HHA 系列（系统升级包V6 / 插件升级包V6）
const _RSAS_WHITELIST = new Set(['远程安全评估系统(RSAS)', 'WEB应用漏洞扫描系统(WVSS)']);
const _RSAS_PATH_LABEL_RE = /^(系统插件升级包|web插件升级包|WVSS V6\.0系统升级包|WVSS V6\.0插件升级包|系统升级包V6|插件升级包V6)$/i;
const _RSAS_WVSS_PLUGIN_PATH = 'WVSS V6.0插件升级包';
const _RSAS_KIND_META = {
  bundle: {label: '合集包', cls: 'rsas-kind-bundle'},
  incremental: {label: '增量包', cls: 'rsas-kind-inc'},
  full: {label: '全量包', cls: 'rsas-kind-full'},
  other: {label: '未标注', cls: 'rsas-kind-other'},
};
const _rsas = {
  data: null, filter: 'all', kw: '', sel: new Set(),
  chain: '', lastUrl: '', pendingChain: '',
  view: 'list', routeStart: '', route: [],
  roadSel: '', roadRuns: {}, roadYears: {}, roadIncOpen: {},
};

async function toolRsasDownloadOpen(){
  _rsas.data = null; _rsas.filter = 'all'; _rsas.kw = ''; _rsas.sel = new Set();
  _rsas.chain = ''; _rsas.pendingChain = '';
  _rsas.view = 'list'; _rsas.routeStart = ''; _rsas.route = [];
  _rsas.roadSel = ''; _rsas.roadRuns = {}; _rsas.roadYears = {}; _rsas.roadIncOpen = {};
  const app = document.getElementById('app');
  const last = localStorage.getItem('rsas_last_url') || '';
  app.innerHTML = `
    <div class="card">
      <div class="card-hd">
        ${icon('download')}RSAS / WVSS 漏洞库下载
        <button class="btn btn-outline btn-sm ml-auto" data-on-click="toolsPage">← 返回工具列表</button>
      </div>
      <div class="card-bd">
        <div class="rd-toolbar">
          <input type="text" id="rsasUrl" placeholder="https://update.nsfocus.com/update/listRsasDetail/v/vulsys2 （RSAS 或 WVSS 升级包路径 URL）" data-tip="可手动编辑 URL，或点「选择产品路径」从 RSAS / WVSS 产品目录选取">
          <button class="btn btn-outline" id="rsasPickerBtn" data-on-click="rsasOpenPicker" data-tip="从 RSAS / WVSS 产品目录选择系统 / 插件升级包路径">${icon('folder')} 选择产品路径</button>
          <button class="btn btn-primary" id="rsasFetchBtn" data-on-click="rsasFetch" data-args='${_dataArgs(false)}'>${icon('download')} 获取升级包</button>
          <button class="btn btn-outline btn-sm" id="rsasRefreshBtn" data-on-click="rsasFetch" data-args='${_dataArgs(true)}' data-tip="忽略缓存，重新从升级站点拉取当前路径">${icon('refresh')} 强制刷新</button>
          <span class="rd-status" id="rsasStatus"></span>
        </div>
        <div class="info-bar mt12"><b>💡 一次获取整条路径的全部升级包下载地址</b>：仅处理 RSAS 系统插件 / Web 插件升级包，以及 WVSS V6.0 系统 / 插件升级包与海光 HHA 系列（系统升级包V6 / 插件升级包V6），列出页面上全部历史升级包（不受本地采集保留数量限制），自动标明「合集包 / 增量包」，并可切换到「升级路线图」按当前版本生成最短升级顺序、复制路线链接用下载工具批量下载，或生成下载指引。</div>
        <div id="rsasBody"></div>
      </div>
    </div>
  `;
  const input = document.getElementById('rsasUrl');
  if (input) input.value = last;
  rsasRenderEmpty();
}

function rsasRenderEmpty(msg){
  const body = document.getElementById('rsasBody');
  if (!body) return;
  body.innerHTML = `<div class="rsas-empty">
    <div class="rsas-empty-ico">${icon('download')}</div>
    <div class="rsas-empty-title">${escHtml(msg || '尚未获取升级包')}</div>
    <div class="muted-12">点击上方「选择产品路径」选择 RSAS / WVSS 路径，或粘贴路径 URL 后点击「获取升级包」</div>
  </div>`;
}

async function rsasFetch(refresh){
  refresh = !!refresh;
  const input = document.getElementById('rsasUrl');
  const url = input ? input.value.trim() : '';
  if (!url) { rdToast('请选择或输入 RSAS / WVSS 产品路径 URL', 'error'); return; }
  const btn = document.getElementById('rsasFetchBtn');
  const rbtn = document.getElementById('rsasRefreshBtn');
  const status = document.getElementById('rsasStatus');
  if (btn) { btn.disabled = true; btn.textContent = '获取中...'; }
  if (rbtn) rbtn.disabled = true;
  if (status) status.textContent = '正在拉取升级包页面...';
  if (_rsas.lastUrl !== url) { _rsas.chain = _rsas.pendingChain || ''; }
  else if (_rsas.pendingChain) { _rsas.chain = _rsas.pendingChain; }
  _rsas.lastUrl = url;
  _rsas.pendingChain = '';
  try {
    const r = await api('/tools/rsas/packages?url=' + encodeURIComponent(url) + (refresh ? '&refresh=1' : ''));
    if (r.code !== 0) throw new Error(r.message || '获取失败');
    _rsas.data = r.data || {};
    _rsas.filter = 'all'; _rsas.kw = ''; _rsas.sel = new Set();
    _rsas.view = 'list'; _rsas.routeStart = ''; _rsas.route = [];
    _rsas.roadSel = ''; _rsas.roadRuns = {}; _rsas.roadYears = {}; _rsas.roadIncOpen = {};
    localStorage.setItem('rsas_last_url', _rsas.data.url || url);
    if (input && _rsas.data.url) input.value = _rsas.data.url;
    rsasRender();
    const s = _rsas.data.summary || {};
    if (status) status.textContent = `已获取 ${s.total || 0} 个升级包`;
    rdToast(`已获取 ${s.total || 0} 个升级包（合集包 ${s.bundle || 0} · 增量包 ${s.incremental || 0}）`, 'success', 3000);
  } catch (e) {
    if (status) status.textContent = '';
    rdToast(e.message || String(e), 'error', 5000);
    rsasRenderEmpty('获取失败：' + (e.message || String(e)));
  } finally {
    if (btn) { btn.disabled = false; btn.innerHTML = `${icon('download')} 获取升级包`; }
    if (rbtn) rbtn.disabled = false;
  }
}

function _rsasFmtTime(iso){
  if (!iso) return '—';
  const dt = new Date(iso);
  if (isNaN(dt.getTime())) return String(iso);
  const pad = n => String(n).padStart(2, '0');
  return `${dt.getFullYear()}-${pad(dt.getMonth() + 1)}-${pad(dt.getDate())} ${pad(dt.getHours())}:${pad(dt.getMinutes())}`;
}

// 当前数据属于哪个产品：'WVSS' 或 'RSAS'（优先取后端 product 字段）
function _rsasProduct(d){
  const data = d || _rsas.data || {};
  if (data.product) return String(data.product).toUpperCase() === 'WVSS' ? 'WVSS' : 'RSAS';
  const blob = [data.url || '', data.path_type || '', _rsas.chain || ''].join(' ').toLowerCase();
  return blob.indexOf('wvss') >= 0 ? 'WVSS' : 'RSAS';
}

// 列表页说明文案（WVSS 标准插件升级包为累积升级，与 RSAS 的增量包语义不同）
function _rsasListNote(d){
  if (_rsasProduct(d) === 'WVSS' && _rsasPathType(d) === _RSAS_WVSS_PLUGIN_PATH) {
    return '说明：WVSS V6.0 插件升级包为累积升级，合集包已包含其覆盖范围内的增量；适用基线写作「>=版本」，表示当前插件版本不低于该版本即可直接升级到该包。勾选后可复制下载链接粘贴到下载工具批量下载，或点「生成下载指引」获取按升级顺序整理的版本、适用版本与下载路径清单。';
  }
  return '说明：合集包已包含其覆盖范围内的增量升级，通常只需下载最新合集包 + 之后的增量包即可；勾选后可复制下载链接粘贴到下载工具批量下载，或点「生成下载指引」获取按升级顺序整理的版本、适用版本与下载路径清单。';
}

function rsasRender(){
  const d = _rsas.data;
  const body = document.getElementById('rsasBody');
  if (!body || !d) return;
  const s = d.summary || {};
  const pathLabel = _rsas.chain || (d.chains && d.chains[0]) || d.path || d.url || '';
  const counts = [
    ['all', '全部', s.total || 0],
    ['bundle', '合集包', s.bundle || 0],
    ['incremental', '增量包', s.incremental || 0],
    ['full', '全量包', s.full || 0],
    ['other', '未标注', s.other || 0],
  ].filter(([k, , n]) => k === 'all' || n > 0);
  const chips = counts.map(([k, label, n]) =>
    `<button class="rsas-chip${_rsas.filter === k ? ' active' : ''}" data-kind="${k}" data-on-click="rsasSetFilter" data-args='${_dataArgs(k)}'>${label}<span class="n">${n}</span></button>`
  ).join('');
  body.innerHTML = `
    <div class="rsas-head">
      <div class="rsas-path-line">
        <span class="rsas-path">${escHtml(pathLabel)}</span>
        <span class="muted-12">共 <b>${s.total || 0}</b> 个升级包 · 拉取时间 ${escHtml(_rsasFmtTime(d.fetched_at))}${d.cache === 'hit' ? ' · 缓存' : ''}</span>
        <div class="rsas-viewtabs">
          <button class="rsas-viewtab${_rsas.view === 'list' ? ' active' : ''}" data-view="list" data-on-click="rsasSwitchView" data-args='${_dataArgs('list')}'>${icon('list')} 升级包列表</button>
          <button class="rsas-viewtab${_rsas.view === 'roadmap' ? ' active' : ''}" data-view="roadmap" data-on-click="rsasSwitchView" data-args='${_dataArgs('roadmap')}'>${icon('zap')} 升级路线图</button>
        </div>
      </div>
    </div>
    <div id="rsasListView" class="${_rsas.view === 'list' ? '' : 'hidden'}">
      <div class="rsas-filter-row rsas-filter-card">
        <div class="rsas-kind-chips" id="rsasKindChips">${chips}</div>
        <input type="search" id="rsasSearch" class="rsas-search" placeholder="筛选版本号 / 文件名 / 基线…" value="${escHtml(_rsas.kw)}" data-on-input="rsasOnSearch" data-args='${_dataArgs('$value')}'>
      </div>
      <div class="rsas-actionbar">
        <label class="flex items-center gap8 fs12 pointer"><input type="checkbox" id="rsasSelAll" data-on-change="rsasToggleAll" data-args='${_dataArgs('$checked')}'> 全选当前筛选</label>
        <span class="muted-12" id="rsasSelInfo"></span>
        <span class="flex-1"></span>
        <button class="btn btn-outline btn-sm" data-on-click="rsasCopySelectedLinks">${icon('copy')} 复制已选链接</button>
        <button class="btn btn-outline btn-sm" data-on-click="rsasExportCsv" data-tip="导出当前筛选结果（CSV 含 BOM，Excel 可直接打开）">${icon('download')} 导出 CSV</button>
        <button class="btn btn-outline btn-sm" data-on-click="rsasOpenGuide" data-tip="按当前路径生成包含升级顺序、适用版本与下载路径的指引">${icon('list')} 生成下载指引</button>
      </div>
      <div class="rd-table-container rsas-table-wrap">
        <table class="rd-table rsas-table">
          <thead><tr>
            <th></th><th>类型</th><th>版本号</th><th>适用基线</th>
            <th>文件名 / MD5</th><th>大小</th><th>发布时间 (CST)</th>
            <th>下载链接</th><th>操作</th>
          </tr></thead>
          <tbody id="rsasTbody"></tbody>
        </table>
      </div>
      <div class="muted-12 mt8">${escHtml(_rsasListNote(d))}</div>
    </div>
    <div id="rsasRoadView" class="${_rsas.view === 'roadmap' ? '' : 'hidden'}"></div>
  `;
  if (_rsas.view === 'roadmap') rsasRenderRoadmap();
  else rsasRenderRows();
}

function rsasSwitchView(view){
  _rsas.view = view === 'roadmap' ? 'roadmap' : 'list';
  const lv = document.getElementById('rsasListView');
  const rv = document.getElementById('rsasRoadView');
  if (lv) lv.classList.toggle('hidden', _rsas.view !== 'list');
  if (rv) rv.classList.toggle('hidden', _rsas.view !== 'roadmap');
  document.querySelectorAll('.rsas-viewtab').forEach(b => {
    b.classList.toggle('active', b.getAttribute('data-view') === _rsas.view);
  });
  if (_rsas.view === 'roadmap') rsasRenderRoadmap();
  else rsasRenderRows();
}

// ── 升级路线图：里程碑时间线 + 按当前版本生成升级步骤 ─────────
function _rsasVKey(v){
  const m = String(v || '').match(/\d+/g) || [];
  return m.map(Number);
}

function _rsasVCmp(a, b){
  const ka = _rsasVKey(a), kb = _rsasVKey(b);
  const n = Math.max(ka.length, kb.length);
  for (let i = 0; i < n; i++) {
    const x = ka[i] || 0, y = kb[i] || 0;
    if (x !== y) return x - y;
  }
  return 0;
}

// 与后端 base_matches 保持一致：精确 / 前缀通配 X* / 累积基线 >=X / 区间 lo~hi
function _rsasBaseMatch(base, ver){
  base = String(base || '').trim();
  ver = String(ver || '').trim();
  if (!base) return true;
  if (base.indexOf('>=') === 0) return _rsasVCmp(ver, base.slice(2)) >= 0;
  if (base.indexOf('~') >= 0) {
    const parts = base.split('~');
    return _rsasVCmp(ver, parts[0]) >= 0 && _rsasVCmp(ver, parts[1]) <= 0;
  }
  if (base.charAt(base.length - 1) === '*') return ver.indexOf(base.slice(0, -1)) === 0;
  return base === ver;
}

function _rsasPkgByVersion(v){
  const pkgs = (_rsas.data && _rsas.data.packages) || [];
  for (let i = 0; i < pkgs.length; i++) {
    if (pkgs[i].package_version === v) return pkgs[i];
  }
  return null;
}

// 与后端 plan_upgrade_route 保持同一贪心策略：每一步选版本最高的合法后继
function _rsasPlanRoute(start){
  const road = (_rsas.data && _rsas.data.roadmap) || {};
  const nodes = road.nodes || [];
  const latest = road.latest || '';
  if (!start || !nodes.length || !latest) return [];
  if (_rsasVCmp(start, latest) >= 0) return [];
  let cur = start;
  const route = [];
  const used = new Set([start]);
  for (let g = 0; g < nodes.length + 2 && cur !== latest; g++) {
    let best = null;
    nodes.forEach(n => {
      const v = n.v;
      if (!v || used.has(v) || _rsasVCmp(v, cur) <= 0) return;
      const k = n.kind || 'other';
      if (k !== 'bundle' && k !== 'incremental' && k !== 'full') return;
      const base = n.base || '';
      if (!(k === 'full' && !base) && !_rsasBaseMatch(base, cur)) return;
      if (!best || _rsasVCmp(v, best.v) > 0) best = n;
    });
    if (!best) break;
    route.push(best);
    used.add(best.v);
    cur = best.v;
  }
  return cur === latest ? route : [];
}

// ── 升级路线图：路线链（Current → stops → Latest）+ 纵向版本主线 ──
function _rsasSeries(){
  return ((_rsas.data && _rsas.data.roadmap) || {}).series || '';
}

// 版本号去掉公共系列前缀（如 V6.0R02F01.4700 → 4700、V6.0R03F02SP16 → 16），便于在「线路」上紧凑展示
function _rsasShortV(v){
  v = String(v || '');
  const series = _rsasSeries();
  if (!series) return v;
  if (v.indexOf(series + '.') === 0) return v.slice(series.length + 1);
  if (/[A-Za-z]$/.test(series) && v.indexOf(series) === 0 && v.length > series.length) return v.slice(series.length);
  return v;
}

function _rsasNodeByVersion(v){
  const nodes = ((_rsas.data && _rsas.data.roadmap) || {}).nodes || [];
  for (let i = 0; i < nodes.length; i++) {
    if (nodes[i].v === v) return nodes[i];
  }
  return null;
}

function _rsasGroups(nodes){
  const groups = [];
  let grp = null;
  (nodes || []).forEach(n => {
    if (n.kind === 'bundle' || n.kind === 'full') {
      grp = {bundle: n, incs: []};
      groups.push(grp);
    } else if (n.kind === 'incremental') {
      if (!grp) { grp = {bundle: null, incs: []}; groups.push(grp); }
      grp.incs.push(n);
    }
  });
  return groups;
}

// 可作为「当前版本」的候选：升级包版本 + 精确适用基线版本（如 WVSS 海光系统升级包的 V6.0R04F00）
function _rsasStartVersions(nodes){
  const list = nodes || [];
  const seen = new Set(list.map(n => n.v));
  const extra = [];
  const add = v => {
    v = String(v || '').trim();
    if (!v || v.indexOf('*') >= 0 || v.indexOf('>=') === 0) return;
    if (v.indexOf('~') >= 0) { v.split('~').forEach(add); return; }
    if (!seen.has(v) && extra.indexOf(v) < 0) extra.push(v);
  };
  list.forEach(n => add(n.base));
  return list.map(n => n.v).concat(extra).sort((a, b) => _rsasVCmp(b, a));
}

// 默认当前版本：无合集包路径（WVSS 系统升级包）取最新包的精确基线版本，否则取最新的非最新合集包
function _rsasDefaultStart(nodes){
  if (!nodes || !nodes.length) return '';
  const last = nodes[nodes.length - 1];
  const latest = last.v;
  const hasBundle = nodes.some(n => n.kind === 'bundle' || n.kind === 'full');
  if (!hasBundle) {
    const base = String(last.base || '').trim();
    if (base && base.indexOf('*') < 0 && base.indexOf('~') < 0 && base.indexOf('>=') !== 0
        && _rsasVCmp(base, latest) < 0) return base;
    return nodes.length > 1 ? nodes[nodes.length - 2].v : nodes[0].v;
  }
  for (let i = nodes.length - 1; i >= 0; i--) {
    const n = nodes[i];
    if ((n.kind === 'bundle' || n.kind === 'full') && _rsasVCmp(n.v, latest) < 0) return n.v;
  }
  return nodes[0].v;
}

function _rsasRouteSegments(route){
  const segs = [];
  (route || []).forEach((n, i) => {
    if (n.kind === 'incremental') {
      const last = segs[segs.length - 1];
      if (last && last.type === 'run' && last.end === i) {
        last.items.push(n);
        last.end = i + 1;
        return;
      }
      segs.push({type: 'run', items: [n], start: i, end: i + 1});
    } else {
      segs.push({type: 'node', node: n, idx: i});
    }
  });
  return segs;
}

function _rsasRunKey(seg){
  const items = seg.items;
  return items[0].v + '~' + items[items.length - 1].v;
}

function _rsasRunOpen(key, seg){
  if (_rsas.roadRuns[key] !== undefined) return !!_rsas.roadRuns[key];
  return seg.items.length <= 3;
}

function _rsasStepOf(route, ver){
  for (let i = 0; i < (route || []).length; i++) {
    if (route[i].v === ver) return i + 1;
  }
  return 0;
}

function _rsasResolveSel(route, fallback){
  if (_rsas.roadSel && _rsasNodeByVersion(_rsas.roadSel)) return _rsas.roadSel;
  _rsas.roadSel = (route && route.length ? route[0].v : '') || fallback || '';
  return _rsas.roadSel;
}

function _rsasStartOptions(nodes){
  const byVer = new Map((nodes || []).map(n => [n.v, n]));
  return _rsasStartVersions(nodes).map(v => {
    const n = byVer.get(v);
    const km = n ? (_RSAS_KIND_META[n.kind] || _RSAS_KIND_META.other) : null;
    const date = n ? (n.published_at || '').slice(0, 10) : '';
    const tail = km ? ` · ${km.label}${date ? ' · ' + date : ''}` : ' · 设备当前版本（基线版本）';
    return `<option value="${escHtml(v)}"${v === _rsas.routeStart ? ' selected' : ''}>${escHtml(v)}${escHtml(tail)}</option>`;
  }).join('');
}

function _rsasStopHtml(node, stepNo, selVer, extraCls){
  const km = _RSAS_KIND_META[node.kind] || _RSAS_KIND_META.other;
  const cls = 'rsas-stop' + (extraCls ? ' ' + extraCls : '') + (node.v === selVer ? ' is-sel' : '');
  const tip = node.v + ' · ' + km.label + (node.base ? ' · 基线 ' + node.base : '') + (node.published_at ? ' · ' + node.published_at.slice(0, 10) : '');
  return `<button class="${cls}" data-on-click="rsasSelectStop" data-args='${_dataArgs(node.v)}' data-tip="${escHtml(tip)}">
    <span class="rsas-stop-node"><span class="rsas-stop-dot">${stepNo}</span></span>
    <span class="rsas-stop-cap">${escHtml(km.label)}</span>
    <span class="rsas-stop-ver font-mono">${escHtml(_rsasShortV(node.v))}</span>
    <span class="rsas-stop-sub">${escHtml((node.published_at || '').slice(0, 10))}</span>
  </button>`;
}

function _rsasEndStopHtml(ver, node, selVer, isStart){
  const cls = 'rsas-stop is-end ' + (isStart ? 'is-start' : 'is-latest') + (ver === selVer ? ' is-sel' : '');
  const date = node && node.published_at ? node.published_at.slice(0, 10) : '';
  const tip = isStart ? ('当前版本 ' + ver) : ('最新版本 ' + ver + (date ? ' · ' + date : ''));
  const sub = isStart ? (date || '起始') : (date || '最新');
  return `<button class="${cls}" data-on-click="rsasSelectStop" data-args='${_dataArgs(ver)}' data-tip="${escHtml(tip)}">
    <span class="rsas-stop-node"><span class="rsas-stop-dot">${isStart ? '' : icon('check')}</span></span>
    <span class="rsas-stop-cap">${isStart ? '当前版本' : '最新版本'}</span>
    <span class="rsas-stop-ver font-mono">${escHtml(_rsasShortV(ver))}</span>
    <span class="rsas-stop-sub">${escHtml(sub)}</span>
  </button>`;
}

function _rsasDetailHtml(ver, stepNo){
  if (!ver) return '';
  const node = _rsasNodeByVersion(ver);
  const p = _rsasPkgByVersion(ver) || {};
  if (!node && !p.download_url) {
    return `<div class="rsas-detail">
      <span class="rsas-detail-no is-none">${icon('info')}</span>
      <div class="rsas-detail-main"><div class="rsas-detail-top">
        <b class="rsas-detail-ver font-mono">${escHtml(ver)}</b>
        <span class="muted-12">设备当前版本（升级包列表之外的基线版本，按适用基线匹配后续升级包）</span>
      </div></div>
    </div>`;
  }
  const kind = node ? node.kind : (p.kind || 'other');
  const km = _RSAS_KIND_META[kind] || _RSAS_KIND_META.other;
  const dl = p.download_url || (node && node.download_url) || '';
  const base = node ? node.base : (p.base_version || '');
  const date = (node && node.published_at ? node.published_at : (p.published_at || '')).slice(0, 10);
  const size = (node && node.file_size) || p.file_size_raw || '';
  const fname = p.file_name || (node && node.file_name) || '';
  return `<div class="rsas-detail">
    ${stepNo ? `<span class="rsas-detail-no">${stepNo}</span>` : `<span class="rsas-detail-no is-none">${icon('info')}</span>`}
    <div class="rsas-detail-main">
      <div class="rsas-detail-top">
        <span class="rsas-kind ${km.cls}">${escHtml(km.label)}</span>
        <b class="rsas-detail-ver font-mono">${escHtml(ver)}</b>
        <span class="muted-12">适用基线 <b class="font-mono">${escHtml(base || '任意版本')}</b></span>
        <span class="muted-12">${escHtml(date || '—')}</span>
        <span class="muted-12">${escHtml(size || '—')}</span>
        ${stepNo ? `<span class="rsas-detail-step">升级路线第 ${stepNo} 步</span>` : ''}
      </div>
      <div class="rsas-fn">${escHtml(fname || '—')}</div>
    </div>
    <div class="rsas-detail-act">
      ${dl ? `<button class="btn btn-xs btn-outline rsas-copy-btn" data-on-click="rsasCopyLink" data-args='${_dataArgs(dl)}' data-tip="复制下载链接">${icon('copy')}</button>
      <a class="btn btn-xs btn-primary" href="${escHtml(dl)}">${icon('download')} 下载此包</a>` : '<span class="text-muted fs12">无下载地址</span>'}
    </div>
  </div>`;
}

function _rsasStationHtml(g, stepByVer, latest, start){
  const b = g.bundle;
  const incs = g.incs || [];
  if (!b) {
    // 页面缺少合集包时，退化为普通节点展示
    return incs.map(n => {
      const step = stepByVer[n.v] || 0;
      const km = _RSAS_KIND_META[n.kind] || _RSAS_KIND_META.other;
      return `<div class="rsas-st${step ? ' is-route' : ''}">
        <span class="rsas-st-dot">${step || ''}</span>
        <div class="rsas-st-main"><div class="rsas-st-hd">
          <span class="rsas-st-ver font-mono">${escHtml(n.v)}</span>
          <span class="rsas-kind ${km.cls}">${escHtml(km.label)}</span>
          <span class="rsas-st-meta">${escHtml((n.published_at || '').slice(0, 10))}${n.file_size ? ' · ' + escHtml(n.file_size) : ''}</span>
        </div></div>
      </div>`;
    }).join('');
  }
  const step = stepByVer[b.v] || 0;
  const km = _RSAS_KIND_META[b.kind] || _RSAS_KIND_META.bundle;
  const isLatest = b.v === latest;
  const isStart = b.v === start;
  const date = (b.published_at || '').slice(0, 10);
  const routeInc = incs.filter(n => stepByVer[n.v]).length;
  const hasStartInc = incs.some(n => n.v === start);
  const spurExplicit = _rsas.roadIncOpen[b.v];
  const spurOpen = spurExplicit !== undefined ? !!spurExplicit : (routeInc > 0 || hasStartInc);
  let spurHtml = '';
  if (incs.length) {
    const chips = incs.map(n => {
      const s = stepByVer[n.v] || 0;
      const chipStart = n.v === start;
      const tip = `${n.v} · ${(n.published_at || '').slice(0, 10)}${n.file_size ? ' · ' + n.file_size : ''}${s ? ' · 路线第 ' + s + ' 步' : ''}${chipStart ? ' · 当前版本' : ''} · 点击设为当前版本`;
      return `<button class="rsas-inc${s ? ' is-route' : ''}${n.v === latest ? ' is-latest' : ''}${chipStart ? ' is-start' : ''}" data-on-click="rsasUseAsStart" data-args='${_dataArgs(n.v)}' data-tip="${escHtml(tip)}">${s ? `<i class="rsas-inc-no">${s}</i>` : ''}<span class="font-mono">${escHtml(_rsasShortV(n.v))}</span></button>`;
    }).join('<span class="rsas-inc-sep"></span>');
    spurHtml = `<div class="rsas-spur${spurOpen ? ' is-open' : ''}">
      <button class="rsas-spur-toggle" data-on-click="rsasToggleSpur" data-args='${_dataArgs(b.v, spurOpen ? '1' : '0')}'>
        <span class="rsas-spur-cap">增量 ${incs.length} 个</span>
        <span class="rsas-spur-range font-mono">${escHtml(_rsasShortV(incs[0].v))} → ${escHtml(_rsasShortV(incs[incs.length - 1].v))}</span>
        <span class="rsas-spur-arrow">${spurOpen ? '▴ 收起' : '▾ 展开'}</span>
      </button>
      <div class="rsas-spur-track${spurOpen ? '' : ' hidden'}">${chips}</div>
    </div>`;
  }
  return `<div class="rsas-st${step ? ' is-route' : ''}${isLatest ? ' is-latest' : ''}${isStart ? ' is-start' : ''}">
    <span class="rsas-st-dot">${step || ''}</span>
    <div class="rsas-st-main">
      <div class="rsas-st-hd">
        <span class="rsas-st-ver font-mono">${escHtml(b.v)}</span>
        <span class="rsas-kind ${km.cls}">${escHtml(km.label)}</span>
        ${isLatest ? '<span class="rsas-st-tag is-latest">最新</span>' : ''}
        ${isStart ? '<span class="rsas-st-tag is-start">当前版本</span>' : ''}
        ${step ? `<span class="rsas-st-tag is-route">路线第 ${step} 步</span>` : ''}
        <span class="rsas-st-meta">${escHtml(date || '—')}${b.file_size ? ' · ' + escHtml(b.file_size) : ''}${b.base ? ' · 基线 ' + escHtml(b.base) : ''}</span>
        <span class="rsas-st-act">
          ${isStart ? '' : `<button class="btn btn-xs btn-outline" data-on-click="rsasUseAsStart" data-args='${_dataArgs(b.v)}'>设为当前版本</button>`}
          ${b.download_url ? `<a class="btn btn-xs btn-outline" href="${escHtml(b.download_url)}">${icon('download')} 下载</a>` : ''}
        </span>
      </div>
      ${spurHtml}
    </div>
  </div>`;
}

function _rsasYearHasRoute(y, stepByVer, startYear, latestYear){
  if (y.year === latestYear || y.year === startYear) return true;
  return y.groups.some(g => (g.bundle && stepByVer[g.bundle.v]) || g.incs.some(n => stepByVer[n.v]));
}

function _rsasHistHtml(groups, route, latest, start){
  const stepByVer = {};
  (route || []).forEach((n, i) => { stepByVer[n.v] = i + 1; });
  const years = [];
  const byYear = new Map();
  (groups || []).forEach(g => {
    const ref = g.bundle || g.incs[0] || {};
    const y = String(ref.published_at || '').slice(0, 4) || '未知';
    if (!byYear.has(y)) {
      const item = {year: y, groups: []};
      byYear.set(y, item);
      years.push(item);
    }
    byYear.get(y).groups.push(g);
  });
  years.sort((a, b) => b.year.localeCompare(a.year));
  const latestYear = String((_rsasNodeByVersion(latest) || {}).published_at || '').slice(0, 4);
  const startYear = String((_rsasNodeByVersion(start) || {}).published_at || '').slice(0, 4);
  const isYearOpen = y => {
    const explicit = _rsas.roadYears[y.year];
    return explicit !== undefined ? !!explicit : _rsasYearHasRoute(y, stepByVer, startYear, latestYear);
  };
  const allOpen = years.length > 0 && years.every(isYearOpen);
  const yearHtml = years.map(y => {
    const open = isYearOpen(y);
    const hasRoute = _rsasYearHasRoute(y, stepByVer, startYear, latestYear);
    const bl = y.groups.filter(g => g.bundle);
    const nI = y.groups.reduce((s, g) => s + g.incs.length, 0);
    const vs = bl.map(g => g.bundle.v);
    const range = vs.length ? (vs.length > 1 ? `${_rsasShortV(vs[0])} – ${_rsasShortV(vs[vs.length - 1])}` : _rsasShortV(vs[0])) : '';
    const body = y.groups.slice().reverse().map(g => _rsasStationHtml(g, stepByVer, latest, start)).join('');
    return `<div class="rsas-year${open ? ' is-open' : ''}" data-year="${escHtml(y.year)}">
      <button class="rsas-year-hd" data-on-click="rsasToggleYear" data-args='${_dataArgs(y.year)}'>
        <span class="rsas-year-arrow">▶</span>
        <span class="rsas-year-num">${escHtml(y.year)}</span>
        <span class="rsas-year-meta">${bl.length} 个合集包${nI ? ` · ${nI} 个增量包` : ''}</span>
        ${hasRoute ? '<span class="rsas-year-tag">含升级路线</span>' : ''}
        <span class="rsas-year-range font-mono">${escHtml(range)}</span>
      </button>
      <div class="rsas-year-body${open ? '' : ' hidden'}">${body}</div>
    </div>`;
  }).join('');
  return `<div class="rsas-hist">
    <div class="rsas-hist-hd">
      <div class="rsas-hist-title">${icon('history')} 版本演进主线<span class="rsas-hist-desc">合集包在线上，增量包挂在所属合集包下；蓝点 = 当前升级路线经过的版本，点击版本可设为当前版本</span></div>
      <div class="rsas-hist-tools">
        <span class="rsas-lg"><i class="rsas-lg-dot is-b"></i>合集包</span>
        <span class="rsas-lg"><i class="rsas-lg-dot is-i"></i>增量包</span>
        <span class="rsas-lg"><i class="rsas-lg-dot is-r"></i>路线经过</span>
        <button class="btn btn-xs btn-outline" data-on-click="rsasToggleAllYears">${allOpen ? '全部收起' : '全部展开'}</button>
      </div>
    </div>
    <div class="rsas-hist-scroll" id="rsasTimeline">${yearHtml}</div>
  </div>`;
}

function rsasRenderRoute(){
  const body = document.getElementById('rsasRouteBody');
  if (!body) return;
  const road = (_rsas.data && _rsas.data.roadmap) || {};
  const latest = road.latest || '';
  const start = _rsas.routeStart || '';
  const prevRail = document.getElementById('rsasRailScroll');
  const prevLeft = prevRail ? prevRail.scrollLeft : 0;
  if (!start) {
    body.innerHTML = '<div class="muted-12 p8x12">请选择当前版本</div>';
    return;
  }
  if (start === latest || _rsasVCmp(start, latest) >= 0) {
    _rsas.route = [];
    const sel = _rsasResolveSel([], latest);
    body.innerHTML = `<div class="rsas-route-ok">${icon('check')} 当前版本已是最新版本 <b class="font-mono">${escHtml(start)}</b>，无需升级；可在下方「版本演进主线」查看历史版本与合集包。</div>` + _rsasDetailHtml(sel, 0);
    return;
  }
  const route = _rsasPlanRoute(start);
  _rsas.route = route;
  if (!route.length) {
    _rsas.roadSel = '';
    const latestNode = _rsasNodeByVersion(latest) || {};
    const latestBase = String(latestNode.base || '').trim();
    let hint;
    if (latestBase.indexOf('>=') === 0) {
      // WVSS 标准插件升级包：累积基线，当前版本未达到可衔接的依赖基线（常见于历史过渡包未发布）
      hint = `<div class="rsas-detail-note">最新升级包 <b class="font-mono">${escHtml(latest)}</b> 的依赖基线为 <b class="font-mono">${escHtml(latestBase)}</b>，当前版本未达到可衔接的升级包基线（可能存在未发布的历史过渡包）。可先在「升级包列表」中按「适用基线」查找覆盖当前版本的升级包，或联系厂商获取完整升级包${latestNode.download_url ? `：<a class="rsas-link" href="${escHtml(latestNode.download_url)}">${escHtml(latestNode.file_name || latest)}</a>` : ''}。</div>`;
    } else {
      const bundles = road.milestones || [];
      const latestBundle = bundles.length ? bundles[bundles.length - 1] : null;
      hint = latestBundle && latestBundle.download_url ? `<div class="rsas-detail-note">建议直接下载最新合集包安装：<a class="rsas-link" href="${escHtml(latestBundle.download_url)}">${escHtml(latestBundle.file_name || latestBundle.v)}</a></div>` : '';
    }
    body.innerHTML = `<div class="rsas-route-warn">未能在基线依赖中找到从 <b class="font-mono">${escHtml(start)}</b> 到最新版本 <b class="font-mono">${escHtml(latest)}</b> 的连续升级路径。</div>` + hint;
    return;
  }
  const selVer = _rsasResolveSel(route, latest);
  const nB = route.filter(n => n.kind === 'bundle' || n.kind === 'full').length;
  const nI = route.length - nB;
  const segs = _rsasRouteSegments(route);
  let stops = _rsasEndStopHtml(start, _rsasNodeByVersion(start), selVer, true);
  segs.forEach(seg => {
    stops += '<span class="rsas-rail-link"></span>';
    if (seg.type === 'node') {
      const cls = (seg.node.kind === 'bundle' || seg.node.kind === 'full') ? 'is-bundle' : '';
      stops += _rsasStopHtml(seg.node, seg.idx + 1, selVer, cls);
      return;
    }
    const key = _rsasRunKey(seg);
    if (_rsasRunOpen(key, seg)) {
      seg.items.forEach((n, j) => {
        if (j) stops += '<span class="rsas-rail-link"></span>';
        stops += _rsasStopHtml(n, seg.start + j + 1, selVer, 'is-inc');
      });
      stops += '<span class="rsas-rail-link"></span>';
      stops += `<button class="rsas-stop is-fold" data-on-click="rsasToggleRun" data-args='${_dataArgs(key, '1')}' data-tip="收起这 ${seg.items.length} 个连续增量步骤">
        <span class="rsas-stop-node"><span class="rsas-stop-fold">▴ 收起 ${seg.items.length} 个</span></span>
        <span class="rsas-stop-sub">连续增量包</span>
      </button>`;
    } else {
      stops += `<button class="rsas-stop is-run" data-on-click="rsasToggleRun" data-args='${_dataArgs(key, '0')}' data-tip="点击展开这 ${seg.items.length} 个连续增量步骤（第 ${seg.start + 1}–${seg.end} 步）">
        <span class="rsas-stop-node"><span class="rsas-stop-dot is-pill">×${seg.items.length}</span></span>
        <span class="rsas-stop-cap">连续增量包</span>
        <span class="rsas-stop-ver font-mono">${escHtml(_rsasShortV(seg.items[0].v))} → ${escHtml(_rsasShortV(seg.items[seg.items.length - 1].v))}</span>
        <span class="rsas-stop-sub">第 ${seg.start + 1}–${seg.end} 步 · 点击展开</span>
      </button>`;
    }
  });
  stops += '<span class="rsas-rail-link"></span>' + _rsasEndStopHtml(latest, _rsasNodeByVersion(latest), selVer, false);
  body.innerHTML = `
    <div class="rsas-plan-bar">
      <span class="rsas-plan-info" id="rsasRouteInfo">从 <b class="font-mono">${escHtml(_rsasShortV(start))}</b> 升级到 <b class="font-mono">${escHtml(_rsasShortV(latest))}</b> · 共 <b>${route.length}</b> 步（合集包 ${nB} · 增量包 ${nI}）</span>
      <span class="flex-1"></span>
      <button class="btn btn-outline btn-sm" data-on-click="rsasCopyRouteLinks" data-tip="按升级顺序复制下载链接，可粘贴到下载工具批量下载">${icon('copy')} 复制本路线链接</button>
      <button class="btn btn-outline btn-sm" data-on-click="rsasOpenGuide" data-tip="生成包含升级顺序、适用版本与下载路径的指引">${icon('list')} 生成下载指引</button>
    </div>
    <div class="muted-12 mb8">💡 复制本路线链接后，粘贴到下载工具（如 IDM / 迅雷 / aria2）即可按升级顺序批量下载；下载后请按「生成下载指引」中的顺序依次安装。</div>
    <div class="rsas-rail-scroll" id="rsasRailScroll">
      <div class="rsas-rail" id="rsasRail">${stops}</div>
    </div>
    ${_rsasDetailHtml(selVer, _rsasStepOf(route, selVer))}
  `;
  const rs = document.getElementById('rsasRailScroll');
  if (rs) rs.scrollLeft = prevLeft;
}

function rsasRenderRoadmap(keepScroll){
  const wrap = document.getElementById('rsasRoadView');
  if (!wrap) return;
  const d = _rsas.data || {};
  const road = d.roadmap || {};
  const nodes = road.nodes || [];
  if (!nodes.length) {
    wrap.innerHTML = '<div class="rsas-empty"><div class="rsas-empty-title">当前路径没有可用于生成路线图的升级包</div></div>';
    return;
  }
  const prevHist = document.getElementById('rsasTimeline');
  const prevTop = prevHist ? prevHist.scrollTop : 0;
  const prevRail = document.getElementById('rsasRailScroll');
  const prevLeft = keepScroll === false ? 0 : (prevRail ? prevRail.scrollLeft : 0);

  const latest = road.latest || nodes[nodes.length - 1].v;
  const latestNode = _rsasNodeByVersion(latest) || nodes[nodes.length - 1];
  const groups = _rsasGroups(nodes);
  const milestones = nodes.filter(n => n.kind === 'bundle' || n.kind === 'full');
  const incTotal = nodes.filter(n => n.kind === 'incremental').length;
  const years = [...new Set(nodes.map(n => String(n.published_at || '').slice(0, 4)).filter(Boolean))].sort();
  if (!_rsas.routeStart || _rsasStartVersions(nodes).indexOf(_rsas.routeStart) < 0) {
    _rsas.routeStart = _rsasDefaultStart(nodes);
  }
  const route = _rsasPlanRoute(_rsas.routeStart);

  wrap.innerHTML = `
    <div class="rsas-hero">
      <div class="rsas-hero-main">
        <span class="rsas-hero-cap">${icon('zap')} 最新版本</span>
        <span class="rsas-hero-ver font-mono">${escHtml(latest)}</span>
        <span class="rsas-hero-date">发布于 ${escHtml((latestNode.published_at || '').slice(0, 10) || '—')}</span>
      </div>
      <div class="rsas-hero-stats">
        <span><b>${milestones.length}</b> 个合集包里程碑</span>
        <span><b>${incTotal}</b> 个增量包</span>
        ${years.length ? `<span>时间跨度 <b>${escHtml(years[0])} → ${escHtml(years[years.length - 1])}</b></span>` : ''}
      </div>
    </div>
    <div class="rsas-plan">
      <div class="rsas-plan-hd">
        <div class="rsas-plan-title">${icon('zap')} 升级路线<span class="rsas-plan-desc">选择当前版本，按「适用基线」自动推导到最新版本的最短升级顺序（优先合集包，自动跳过被覆盖的增量包）</span></div>
        <div class="rsas-plan-pick">
          <label for="rsasRouteStart">当前版本</label>
          <select id="rsasRouteStart" data-on-change="rsasOnRouteStart" data-args='${_dataArgs('$value')}'>${_rsasStartOptions(nodes)}</select>
          <span class="rsas-plan-target">目标 <b class="font-mono">${escHtml(_rsasShortV(latest))}</b></span>
        </div>
      </div>
      <div id="rsasRouteBody"></div>
    </div>
    ${_rsasHistHtml(groups, route, latest, _rsas.routeStart)}
  `;
  const hist = document.getElementById('rsasTimeline');
  if (hist) hist.scrollTop = prevTop;
  rsasRenderRoute();
  const rs = document.getElementById('rsasRailScroll');
  if (rs) rs.scrollLeft = prevLeft;
}

function rsasSelectStop(ver){
  _rsas.roadSel = String(ver || '');
  rsasRenderRoute();
}

function rsasUseAsStart(ver){
  ver = String(ver || '');
  if (!ver || ver === _rsas.routeStart || !_rsasNodeByVersion(ver)) return;
  const sel = document.getElementById('rsasRouteStart');
  if (sel) sel.value = ver;
  _rsas.routeStart = ver;
  _rsas.roadSel = '';
  _rsas.roadRuns = {};
  rsasRenderRoadmap();
}

function rsasOnRouteStart(value){
  const v = String(value || '');
  if (!v || v === _rsas.routeStart) return;
  const nodes = ((_rsas.data && _rsas.data.roadmap) || {}).nodes || [];
  if (_rsasStartVersions(nodes).indexOf(v) < 0) return;
  _rsas.routeStart = v;
  _rsas.roadSel = '';
  _rsas.roadRuns = {};
  _rsas.roadYears = {};
  rsasRenderRoadmap(false);
}

function rsasToggleRun(key, isOpen){
  _rsas.roadRuns[String(key)] = String(isOpen) !== '1';
  rsasRenderRoadmap();
}

function rsasToggleSpur(ver, isOpen){
  _rsas.roadIncOpen[String(ver)] = String(isOpen) !== '1';
  rsasRenderRoadmap();
}

function rsasToggleYear(year){
  const el = document.querySelector(`.rsas-year[data-year="${year}"]`);
  const open = el ? el.classList.contains('is-open') : false;
  _rsas.roadYears[String(year)] = !open;
  rsasRenderRoadmap();
}

function rsasToggleAllYears(){
  const els = [...document.querySelectorAll('.rsas-year')];
  if (!els.length) return;
  const allOpen = els.every(e => e.classList.contains('is-open'));
  els.forEach(e => { _rsas.roadYears[e.getAttribute('data-year')] = !allOpen; });
  rsasRenderRoadmap();
}

function _rsasFiltered(){
  const d = _rsas.data;
  if (!d || !Array.isArray(d.packages)) return [];
  const kw = (_rsas.kw || '').trim().toLowerCase();
  const out = [];
  d.packages.forEach((p, idx) => {
    if (_rsas.filter !== 'all' && (p.kind || 'other') !== _rsas.filter) return;
    if (kw) {
      const hay = [p.package_version, p.file_name, p.base_version, p.kind_label, p.package_type, p.description_short || p.description_raw].join(' ').toLowerCase();
      if (hay.indexOf(kw) < 0) return;
    }
    out.push({p, idx});
  });
  return out;
}

function rsasRenderRows(){
  const tbody = document.getElementById('rsasTbody');
  if (!tbody) return;
  const rows = _rsasFiltered();
  if (!rows.length) {
    tbody.innerHTML = '<tr><td colspan="9" class="ta-center p30 text-muted">当前筛选条件下没有升级包</td></tr>';
    rsasUpdateSelUI();
    return;
  }
  tbody.innerHTML = rows.map(({p, idx}) => {
    const km = _RSAS_KIND_META[p.kind] || _RSAS_KIND_META.other;
    const checked = _rsas.sel.has(idx);
    const dl = p.download_url || '';
    const linkShort = dl ? dl.replace(/^https?:\/\/[^/]+/, '') : '—';
    const descTip = escHtml((p.description || p.description_short || p.description_raw || p.file_name || '').replace(/\s+/g, ' ').slice(0, 240));
    const rowType = (_rsas.data && _rsas.data.path_type) || p.path_type || p.package_type || '';
    const kindTip = p.kind_inferred ? '按升级包描述推断为增量包' : '';
    return `<tr class="${checked ? 'rsas-row-sel' : ''}" data-idx="${idx}">
      <td><input type="checkbox" class="rsas-cb" data-idx="${idx}" ${checked ? 'checked' : ''} data-on-change="rsasToggleSel" data-args='${_dataArgs(idx, '$checked')}'></td>
      <td><span class="rsas-kind ${km.cls}"${kindTip ? ` data-tip="${escHtml(kindTip)}"` : ''}>${escHtml(p.kind_label || km.label)}</span>${rowType ? `<div class="rsas-md5">${escHtml(rowType)}</div>` : ''}</td>
      <td class="font-mono fs12">${escHtml(p.package_version || '—')}</td>
      <td class="font-mono fs12 muted-12">${escHtml(p.base_version || '—')}</td>
      <td><div class="rsas-fn" data-tip="${descTip}">${escHtml(p.file_name)}</div><div class="rsas-md5">MD5: ${escHtml(p.md5_hash || '—')}</div></td>
      <td class="fs12">${escHtml(p.file_size_raw || '—')}</td>
      <td class="fs12">${escHtml(p.published_at || '—')}</td>
      <td>${dl ? `<a class="rsas-link" href="${escHtml(dl)}" data-tip="${escHtml(dl)}">${escHtml(linkShort)}</a><button class="btn btn-xs btn-outline rsas-copy-btn" data-on-click="rsasCopyLink" data-args='${_dataArgs(dl)}' data-tip="复制下载链接">${icon('copy')}</button>` : '<span class="text-muted">—</span>'}</td>
      <td>${dl ? `<a class="btn btn-xs btn-primary" href="${escHtml(dl)}">${icon('download')} 下载</a>` : '—'}</td>
    </tr>`;
  }).join('');
  rsasUpdateSelUI();
}

function rsasUpdateSelUI(){
  const rows = _rsasFiltered();
  const total = (_rsas.data && _rsas.data.summary && _rsas.data.summary.total) || 0;
  const selCount = _rsas.sel.size;
  const info = document.getElementById('rsasSelInfo');
  if (info) info.textContent = `已选 ${selCount} 个 · 当前筛选 ${rows.length} / 全部 ${total} 个`;
  const all = document.getElementById('rsasSelAll');
  if (all) {
    const visSel = rows.filter(r => _rsas.sel.has(r.idx)).length;
    all.checked = rows.length > 0 && visSel === rows.length;
    all.indeterminate = visSel > 0 && visSel < rows.length;
  }
  document.querySelectorAll('#rsasKindChips .rsas-chip').forEach(ch => {
    ch.classList.toggle('active', ch.getAttribute('data-kind') === _rsas.filter);
  });
}

function rsasSetFilter(kind){
  _rsas.filter = kind || 'all';
  rsasRenderRows();
}

function rsasOnSearch(value){
  _rsas.kw = value || '';
  rsasRenderRows();
}

function rsasToggleSel(idx, checked){
  const i = Number(idx);
  if (checked) _rsas.sel.add(i); else _rsas.sel.delete(i);
  const tr = document.querySelector(`#rsasTbody tr[data-idx="${i}"]`);
  if (tr) tr.classList.toggle('rsas-row-sel', !!checked);
  rsasUpdateSelUI();
}

function rsasToggleAll(checked){
  _rsasFiltered().forEach(({idx}) => { if (checked) _rsas.sel.add(idx); else _rsas.sel.delete(idx); });
  rsasRenderRows();
}

function _rsasSelectedPackages(){
  const pkgs = (_rsas.data && _rsas.data.packages) || [];
  return [..._rsas.sel].sort((a, b) => a - b).map(i => pkgs[i]).filter(Boolean);
}

function _rsasRoutePackages(){
  return (_rsas.route || []).map(n => _rsasPkgByVersion(n.v) || n).filter(p => p && p.download_url);
}

function _rsasCopyText(text, okMsg, duration){
  const done = () => rdToast(okMsg || '已复制到剪贴板', 'success', duration || 2200);
  const fallback = () => {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand('copy'); done(); }
    catch (e) { rdToast('复制失败，请手动复制', 'error', 3000); }
    finally { document.body.removeChild(ta); }
  };
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(done).catch(fallback);
  } else {
    fallback();
  }
}

function rsasCopyLink(url){
  if (!url) return;
  _rsasCopyText(url, '下载链接已复制');
}

function rsasCopySelectedLinks(){
  const sel = _rsasSelectedPackages();
  if (!sel.length) { rdToast('请先勾选要复制链接的升级包', 'error', 2600); return; }
  _rsasCopyText(sel.map(p => p.download_url).join('\n'),
    `已复制 ${sel.length} 条下载链接；可粘贴到下载工具中批量下载`, 5500);
}

function rsasExportCsv(){
  const rows = _rsasFiltered();
  if (!rows.length) { rdToast('当前没有可导出的升级包', 'error'); return; }
  const esc = v => '"' + String(v == null ? '' : v).replace(/"/g, '""') + '"';
  const head = ['类型', '版本号', '适用基线', '文件名', '大小', '发布时间(CST)', 'MD5', '下载链接'];
  const lines = [head.map(esc).join(',')];
  rows.forEach(({p}) => {
    lines.push([p.kind_label, p.package_version, p.base_version, p.file_name, p.file_size_raw, p.published_at, p.md5_hash, p.download_url].map(esc).join(','));
  });
  const d = _rsas.data || {};
  const slug = (d.path || 'rsas').split('/').pop().replace(/[^A-Za-z0-9_-]/g, '_') || 'rsas';
  const blob = new Blob(['\ufeff' + lines.join('\r\n')], {type: 'text/csv;charset=utf-8'});
  const a = document.createElement('a');
  const url = URL.createObjectURL(blob);
  a.href = url;
  a.download = `rsas_${slug}_${_rsas.filter}.csv`;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
  rdToast(`已导出 ${rows.length} 条升级包记录`, 'success', 2500);
}

function rsasCopyRouteLinks(){
  const pkgs = _rsasRoutePackages();
  if (!pkgs.length) { rdToast('当前没有可复制的升级路线', 'error', 2600); return; }
  _rsasCopyText(pkgs.map(p => p.download_url).join('\n'),
    `已复制本路线 ${pkgs.length} 条下载链接（按升级顺序排列）；可粘贴到下载工具（IDM / 迅雷 / aria2 等）中批量下载，再按指引顺序升级`,
    7000);
}

// ── 升级包下载指引：按当前路径生成顺序 / 类型 / 描述 / 适用版本 / 下载路径清单 ──
function _rsasKindText(n){
  return (n && (n.kind_label || (_RSAS_KIND_META[n.kind] || {}).label)) || '未标注';
}

// 当前选择的产品路径类型（系统插件升级包 / Web插件升级包），用于补全包类型
function _rsasPathType(d){
  const data = d || _rsas.data || {};
  const direct = data.path_type || (data.types && data.types[0]) || '';
  if (direct) return direct;
  const chain = _rsas.chain || (data.chains && data.chains[0]) || '';
  const leaf = chain.split('›').pop().trim();
  return _RSAS_PATH_LABEL_RE.test(leaf) ? leaf : '';
}

function _rsasGuideData(){
  const d = _rsas.data || {};
  const road = d.roadmap || {};
  const nodes = road.nodes || [];
  const pathLabel = _rsas.chain || (d.chains && d.chains[0]) || d.path || d.url || '';
  const pathType = _rsasPathType(d);
  const latest = road.latest || (nodes.length ? nodes[nodes.length - 1].v : '');
  const start = _rsas.routeStart || (nodes.length ? _rsasDefaultStart(nodes) : '');
  const route = (start && nodes.length) ? _rsasPlanRoute(start) : [];
  const rowOf = n => _rsasPkgByVersion(n.v) || n;
  const toRow = (n, idx) => {
    const p = rowOf(n);
    const kind = _rsasKindText(p);
    const ptype = pathType || p.path_type || p.package_type;
    const kindText = kind && kind !== '未标注'
      ? (ptype ? `${ptype} · ${kind}` : kind)
      : (ptype || '未标注');
    const desc = (p.description_short || p.description || p.description_raw || '')
      .replace(/\s+/g, ' ').trim().slice(0, 150);
    const descFull = (p.description || p.description_raw || '').replace(/\s+/g, ' ').trim();
    return {
      no: idx,
      kind: kindText,
      kindShort: kind,
      desc: desc,
      descFull: descFull,
      version: p.package_version || n.v || '',
      base: p.base_version || n.base || '',
      date: p.published_at || n.published_at || '',
      size: p.file_size_raw || '',
      file: p.file_name || '',
      md5: p.md5_hash || '',
      url: p.download_url || '',
    };
  };
  const chain = [start || '当前版本'];
  const flowNodes = [{label: '当前版本', version: start || '—', kind: 'start', base: '', bundle: false}];
  route.forEach((n, i) => {
    const p = rowOf(n);
    const k = p.kind || n.kind || 'incremental';
    const base = p.base_version || n.base || '';
    chain.push(`第 ${i + 1} 步 ${n.v}（${_rsasKindText(n)} · 适用版本 ${base || '不限'}）`);
    flowNodes.push({
      label: `第 ${i + 1} 步`, version: p.package_version || n.v || '',
      kind: k, base: base, bundle: k === 'bundle' || k === 'full',
    });
  });
  chain.push(`目标 ${latest || '最新版本'}`);
  flowNodes.push({label: '目标版本', version: latest || '—', kind: 'end', base: '', bundle: false});
  const product = _rsasProduct(d);
  return {
    product: product, isWvss: product === 'WVSS',
    pathLabel: pathLabel, pathType: pathType, url: d.url || '', latest: latest, start: start,
    route: route, routeRows: route.map((n, i) => toRow(n, i + 1)),
    chain: chain, flowNodes: flowNodes,
    fetchedAt: _rsasFmtTime(d.fetched_at), summary: d.summary || {},
  };
}

// 指引标题按产品切换：RSAS / WVSS 升级包下载与升级指引
function _rsasGuideTitle(g){
  return `${(g && g.product) || 'RSAS'} 升级包下载与升级指引`;
}

// 指引说明与步骤：RSAS 与 WVSS 的升级语义不同（WVSS 插件为累积基线 >=X、系统包为精确/区间基线）
function _rsasGuideNotes(g){
  const wvss = !!(g && g.isWvss);
  const pt = String((g && g.pathType) || '');
  const pluginPath = pt === _RSAS_WVSS_PLUGIN_PATH;
  let baseNote, typeNote, installStep, tailStep, emptyNote;
  if (!wvss) {
    baseNote = '适用版本说明：合集包的适用版本为通配基线（如 V6.0R02F01.45*），可覆盖该系列下任意旧版本；增量包的适用版本为精确前置版本，必须从上一步版本开始依次升级。';
    typeNote = `类型说明：类型按当前产品路径「${pt || '所选路径'}」补全；升级包描述取自升级站点原始说明（已去除表头套话与注意事项）。`;
    installStep = '按「序号」顺序依次安装升级包：先安装合集包，再按序安装其后的增量包，不要跳过中间增量包。';
    tailStep = '若设备当前版本不在本页历史范围内，或无法找到连续升级路径，可直接下载最新版本合集包升级。';
    emptyNote = '当前版本未匹配到连续升级路径，请在「升级路线图」中重新选择当前版本，或直接下载最新版本合集包升级。';
  } else if (pluginPath) {
    baseNote = '适用版本说明：WVSS V6.0 插件升级包为累积升级，适用版本为依赖基线（>=X 表示当前插件版本不低于 X 即可直接升级到该包，该包已包含基线之后至当前版本的全部插件变动）；路线已按依赖基线取最短升级顺序，无需逐个安装中间版本。';
    typeNote = `类型说明：类型按当前产品路径「${pt || '所选路径'}」补全，历史未标注类型的升级包在 WVSS 下统一按增量包归类；升级包描述取自升级站点原始说明（已去除表头套话与注意事项）。`;
    installStep = '按「序号」顺序依次安装升级包；WVSS V6.0 插件升级包为累积升级，路线已取最短顺序，无需逐个安装中间版本。';
    tailStep = '若设备当前版本低于最新升级包的最低依赖基线、无法找到连续升级路径，请先升级到满足基线的版本，或联系厂商获取完整升级包。';
    emptyNote = '当前版本未匹配到连续升级路径（低于最新升级包的依赖基线或历史过渡包缺失），请在「升级路线图」中重新选择当前版本，或查看升级包列表选择适用基线覆盖当前版本的升级包。';
  } else if (pt === 'WVSS V6.0系统升级包' || pt === '系统升级包V6') {
    baseNote = pt === '系统升级包V6'
      ? '适用版本说明：海光 HHA 系列系统升级包的适用版本为设备当前系统版本（如 V6.0R04F00），仅当设备当前版本匹配适用版本时才可安装。'
      : '适用版本说明：WVSS V6.0 系统升级包的适用版本为精确前置版本、版本区间（如 6.0.1.0~6.0.1.10）或通配；必须从匹配的适用版本开始按顺序依次安装。';
    typeNote = `类型说明：类型按当前产品路径「${pt || '所选路径'}」补全，历史未标注类型的升级包在 WVSS 下统一按增量包归类；升级包描述取自升级站点原始说明（已去除表头套话与注意事项）。`;
    installStep = '按「序号」顺序依次安装升级包，不要跳过中间版本。';
    tailStep = '若设备当前版本不在本页适用范围内，或无法找到连续升级路径，请确认设备当前版本后重新选择。';
    emptyNote = '当前版本未匹配到连续升级路径，请在「升级路线图」中重新选择当前版本。';
  } else {
    baseNote = '适用版本说明：海光 HHA 系列插件升级包中，合集包的适用版本为通配基线（如 V6.0R04F00.38*），可覆盖该系列下任意旧版本；增量包的适用版本为精确前置版本，必须从上一步版本开始依次升级。';
    typeNote = `类型说明：类型按当前产品路径「${pt || '所选路径'}」补全，历史未标注类型的升级包在 WVSS 下统一按增量包归类；升级包描述取自升级站点原始说明（已去除表头套话与注意事项）。`;
    installStep = '按「序号」顺序依次安装升级包：先安装合集包，再按序安装其后的增量包，不要跳过中间增量包。';
    tailStep = '若设备当前版本不在本页适用范围内，或无法找到连续升级路径，请确认设备当前版本后重新选择。';
    emptyNote = '当前版本未匹配到连续升级路径，请在「升级路线图」中重新选择当前版本。';
  }
  const steps = [
    '复制下方「下载明细」中的本路线下载清单（含文件名与 MD5，便于核对）或纯下载链接，粘贴到下载工具（如 IDM / 迅雷 / aria2）中批量下载，并按序号保存文件。',
    '下载完成后批量校验 MD5：将「MD5SUMS.txt」与升级包放在同一目录，Linux / macOS / Git Bash 执行 md5sum -c MD5SUMS.txt（Windows 可用 PowerShell 校验脚本），全部显示 OK 后再升级。',
    installStep,
    tailStep,
  ];
  return {baseNote: baseNote, typeNote: typeNote, steps: steps, emptyNote: emptyNote};
}

// md5sum 标准格式：<md5>  <文件名>（两个空格），可直接用于 md5sum -c 批量校验
function _rsasGuideMd5Lines(rows){
  return (rows || []).filter(r => r.url && r.md5 && r.file).map(r =>
    `${String(r.md5).toLowerCase()}  ${r.file}`);
}

// Windows PowerShell 批量校验脚本（与 MD5SUMS.txt 放同一目录运行）
function _rsasGuidePs1(slug){
  const sumFile = `MD5SUMS_${slug}.txt`;
  return [
    '$ErrorActionPreference = "Stop"',
    `$sumFile = Join-Path $PSScriptRoot '${sumFile}'`,
    'if (-not (Test-Path -LiteralPath $sumFile)) { Write-Host "Not found: $sumFile"; exit 1 }',
    '$results = Get-Content -LiteralPath $sumFile | ForEach-Object {',
    '  if ($_ -notmatch "^\\s*([0-9a-fA-F]{32})\\s{2}(.+)$") { return }',
    '  $name = $Matches[2].Trim()',
    '  $path = Join-Path $PSScriptRoot $name',
    '  if (-not (Test-Path -LiteralPath $path)) { Write-Host "MISSING  $name"; return [pscustomobject]@{Status="FAIL"} }',
    '  $actual = (Get-FileHash -LiteralPath $path -Algorithm MD5).Hash.ToLower()',
    '  if ($actual -eq $Matches[1].ToLower()) { Write-Host "OK       $name"; [pscustomobject]@{Status="OK"} }',
    '  else { Write-Host "FAIL     $name  expected=$($Matches[1]) actual=$actual"; [pscustomobject]@{Status="FAIL"} }',
    '}',
    '$ok = @($results | Where-Object { $_.Status -eq "OK" }).Count',
    '$fail = @($results | Where-Object { $_.Status -ne "OK" }).Count',
    'Write-Host "Result: OK=$ok FAIL=$fail"',
    '',
  ].join('\r\n');
}

const _RSAS_MD5_TIP = '将 MD5SUMS.txt 与升级包放在同一目录：Linux / macOS / Git Bash 执行 md5sum -c MD5SUMS.txt；Windows 可执行 PowerShell 校验脚本，全部显示 OK 即校验通过（下载文件不要重命名）。';
const _RSAS_PS_TIP = 'Get-Content .\\MD5SUMS.txt | ForEach-Object { $m,$f = $_ -split "  ",2; if ((Get-FileHash $f -Algorithm MD5).Hash.ToLower() -eq $m) {"OK  $f"} else {"FAIL  $f"} }';

function _rsasGuideMarkdown(g){
  const mdCell = v => String(v == null ? '' : v).replace(/\|/g, '\\|').replace(/\r?\n/g, ' ');
  const table = rows => [
    '| 序号 | 类型 | 升级包描述 | 版本号 | 适用版本（基线） | 发布时间 | 大小 | 文件名 | MD5 | 下载路径 |',
    '| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |',
    ...rows.map(r => '| ' + [r.no, r.kind, r.desc || '—', r.version, r.base || '不限', r.date, r.size, r.file, r.md5, r.url]
      .map(mdCell).join(' | ') + ' |'),
  ].join('\n');
  const linkBlock = (rows, title) => [
    '### ' + title,
    '',
    '| 序号 | 文件名 | MD5 | 下载路径 |',
    '| --- | --- | --- | --- |',
    ...rows.filter(r => r.url).map(r => '| ' + [r.no, r.file || '—', r.md5 || '—', r.url].map(mdCell).join(' | ') + ' |'),
    '',
    '### 纯下载链接（每行一个，可粘贴到下载工具批量下载）',
    '',
    '```text',
    ...rows.filter(r => r.url).map(r => r.url),
    '```',
    '',
    '### MD5 批量校验（md5sum 格式）',
    '',
    '将以下内容保存为 `MD5SUMS.txt`，与下载好的升级包放在同一目录：',
    '',
    '```text',
    ..._rsasGuideMd5Lines(rows),
    '```',
    '',
    '> ' + _RSAS_MD5_TIP,
    '> Windows PowerShell 一键校验：' + _RSAS_PS_TIP,
  ].join('\n');
  const notes = _rsasGuideNotes(g);
  const L = [
    '# ' + _rsasGuideTitle(g),
    '',
    `- 产品路径：${g.pathLabel}`,
    `- 路径地址：${g.url}`,
    `- 当前版本：${g.start || '未选择'} · 目标版本：${g.latest || '—'}`,
    `- 路径升级包总数：${g.summary.total || 0}（合集包 ${g.summary.bundle || 0} · 增量包 ${g.summary.incremental || 0}）；本路线需下载 ${g.routeRows.length} 个`,
    `- 页面拉取时间：${g.fetchedAt}`,
    '',
    '## 一、升级路径',
    '',
    g.chain.join(' → '),
    '',
    '> ' + notes.baseNote,
    '> ' + notes.typeNote,
    '',
  ];
  L.push('## 二、下载与升级步骤', '',
    ...notes.steps.map((s, i) => `${i + 1}. ${s}`),
    '');
  if (g.routeRows.length) {
    L.push(`## 三、按升级顺序下载清单（共 ${g.routeRows.length} 步）`, '', table(g.routeRows), '',
      '## 四、下载明细', '',
      linkBlock(g.routeRows, '本路线下载清单（序号 / 文件名 / MD5 / 下载路径，按升级顺序）'), '');
  } else {
    L.push('## 三、升级路径不可用', '', '> ' + notes.emptyNote, '');
  }
  return L.join('\n');
}

function _rsasGuideHtml(g, standalone){
  const descCell = r => {
    const short = escHtml(r.desc || '—');
    const full = escHtml(r.descFull || '');
    return `<div class="rsas-guide-desc">${short}${full.length > short.length + 4
      ? `<details><summary>完整描述</summary><div class="rsas-guide-desc-full">${full}</div></details>` : ''}</div>`;
  };
  const table = rows => `<table class="rsas-guide-tb"><thead><tr>
    <th>序号</th><th>类型</th><th>升级包描述</th><th>版本号</th><th>适用版本（基线）</th><th>发布时间</th>
    <th>大小</th><th>文件名 / MD5</th><th>下载路径</th>
  </tr></thead><tbody>${rows.map(r => `<tr>
    <td>${r.no}</td><td>${escHtml(r.kind)}</td>
    <td>${descCell(r)}</td><td class="font-mono">${escHtml(r.version)}</td>
    <td class="font-mono">${escHtml(r.base || '不限')}</td><td>${escHtml(r.date || '—')}</td>
    <td>${escHtml(r.size || '—')}</td>
    <td><div class="rsas-guide-fn">${escHtml(r.file || '—')}</div><div class="rsas-guide-md5">MD5: ${escHtml(r.md5 || '—')}</div></td>
    <td>${r.url ? `<a href="${escHtml(r.url)}" target="_blank" rel="noopener">${escHtml(r.url)}</a>` : '—'}</td>
  </tr>`).join('')}</tbody></table>`;
  const detailTable = rows => `<table class="rsas-guide-tb rsas-guide-dt"><thead><tr>
    <th>序号</th><th>文件名</th><th>MD5</th><th>下载路径</th>
  </tr></thead><tbody>${rows.filter(r => r.url).map(r => `<tr>
    <td>${r.no}</td><td class="font-mono">${escHtml(r.file || '—')}</td>
    <td class="font-mono">${escHtml(r.md5 || '—')}</td>
    <td>${r.url ? `<a href="${escHtml(r.url)}" target="_blank" rel="noopener">${escHtml(r.url)}</a>` : '—'}</td>
  </tr>`).join('')}</tbody></table>`;
  const links = (rows, title) => `<div class="rsas-guide-links-wrap">
      <div class="rsas-guide-links-hd"><h3>${escHtml(title)}</h3>${standalone ? '' : `
        <button class="btn btn-xs btn-outline" data-on-click="rsasCopyGuideBlock" data-args='${_dataArgs('table')}'>${icon('copy')} 复制清单表格</button>
        <button class="btn btn-xs btn-outline" data-on-click="rsasCopyGuideBlock" data-args='${_dataArgs('plain')}'>${icon('copy')} 仅复制下载链接</button>
        <button class="btn btn-xs btn-outline" data-on-click="rsasCopyGuideBlock" data-args='${_dataArgs('md5')}'>${icon('copy')} 复制 md5sum</button>
        <button class="btn btn-xs btn-outline" data-on-click="rsasDownloadMd5" data-args='${_dataArgs('md5')}'>${icon('download')} 下载 MD5SUMS.txt</button>
        <button class="btn btn-xs btn-outline" data-on-click="rsasDownloadMd5" data-args='${_dataArgs('ps1')}'>${icon('download')} 下载 Windows 校验脚本</button>`}
      </div>
      ${detailTable(rows)}
      <div class="rsas-guide-links-hd"><span class="muted-12">纯下载链接（每行一个，可粘贴到下载工具批量下载）</span></div>
      <pre class="rsas-guide-links">${escHtml(rows.filter(r => r.url).map(r => r.url).join('\n'))}</pre>
      <div class="rsas-guide-links-hd"><h3>MD5 批量校验（md5sum 格式）</h3></div>
      <div class="rsas-guide-note">${escHtml(_RSAS_MD5_TIP)}</div>
      <pre class="rsas-guide-links">${escHtml(_rsasGuideMd5Lines(rows).join('\n'))}</pre>
      <details class="rsas-guide-ps"><summary>Windows PowerShell 一键校验命令</summary>
        <pre class="rsas-guide-links">${escHtml(_RSAS_PS_TIP)}</pre>
      </details>
    </div>`;
  const notes = _rsasGuideNotes(g);
  const body = `
    <div class="rsas-guide">
      <h1>${escHtml(_rsasGuideTitle(g))}</h1>
      <div class="rsas-guide-meta">
        <div><b>产品路径：</b>${escHtml(g.pathLabel)}</div>
        <div><b>路径地址：</b>${escHtml(g.url)}</div>
        <div><b>当前版本：</b><span class="font-mono">${escHtml(g.start || '未选择')}</span> · <b>目标版本：</b><span class="font-mono">${escHtml(g.latest || '—')}</span></div>
        <div><b>路径升级包总数：</b>${g.summary.total || 0}（合集包 ${g.summary.bundle || 0} · 增量包 ${g.summary.incremental || 0}） · <b>本路线需下载：</b>${g.routeRows.length} 个 · <b>拉取时间：</b>${escHtml(g.fetchedAt)}</div>
      </div>
      <h2>一、升级路径</h2>
      <div class="rsas-guide-flow">${(g.flowNodes && g.flowNodes.length ? g.flowNodes : []).map(n => {
        const cls = n.kind === 'start' ? 'is-start' : n.kind === 'end' ? 'is-end' : (n.bundle ? 'is-bundle' : 'is-inc');
        return `<span class="rsas-guide-node ${cls}"><i>${escHtml(n.label)}</i><b>${escHtml(n.version)}</b>${n.base ? `<em>适用 ${escHtml(n.base)}</em>` : ''}</span>`;
      }).join('<i class="rsas-guide-arrow">→</i>')}</div>
      <div class="rsas-guide-legend"><span class="lg-start"></span>当前版本 <span class="lg-bundle"></span>合集包 <span class="lg-inc"></span>增量包 <span class="lg-end"></span>目标版本</div>
      <div class="rsas-guide-note">${escHtml(notes.baseNote)}</div>
      <div class="rsas-guide-note">${escHtml(notes.typeNote)}</div>
      <h2>二、下载与升级步骤</h2>
      <ol class="rsas-guide-steps">
        ${notes.steps.map(s => `<li>${escHtml(s)}</li>`).join('')}
      </ol>
      ${g.routeRows.length ? `<h2>三、按升级顺序下载清单（共 ${g.routeRows.length} 步）</h2>${table(g.routeRows)}
      <h2>四、下载明细</h2>${links(g.routeRows, '本路线下载清单（序号 / 文件名 / MD5 / 下载路径，按升级顺序）')}`
      : `<h2>三、升级路径不可用</h2><div class="rsas-guide-note">${escHtml(notes.emptyNote)}</div>`}
    </div>`;
  if (!standalone) return body;
  const style = `body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei",sans-serif;color:#1f2937;background:#fff;margin:0;padding:24px;line-height:1.6;font-size:13px}
h1{font-size:20px;margin:0 0 12px}h2{font-size:15px;margin:22px 0 8px;padding-bottom:6px;border-bottom:1px solid #e5e7eb}h3{font-size:13px;margin:14px 0 6px}
.rsas-guide-meta{background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:10px 14px;font-size:12.5px}
.rsas-guide-flow{display:flex;flex-wrap:wrap;align-items:stretch;gap:4px;margin:10px 0 6px}
.rsas-guide-node{display:flex;flex-direction:column;align-items:center;justify-content:center;min-width:96px;padding:5px 8px;border-radius:8px;border:1px solid #cbd5e1;background:#fff;color:#1e293b;font-size:10.5px;line-height:1.35}
.rsas-guide-node i{font-style:normal;font-size:9.5px;color:#64748b}
.rsas-guide-node b{font-family:Consolas,monospace;font-size:10.5px}
.rsas-guide-node em{font-style:normal;font-size:9px;color:#94a3b8}
.rsas-guide-node.is-start{background:#1e293b;border-color:#1e293b;color:#fff}
.rsas-guide-node.is-start i,.rsas-guide-node.is-start em{color:#cbd5e1}
.rsas-guide-node.is-bundle{background:#4361ee;border-color:#4361ee;color:#fff}
.rsas-guide-node.is-bundle i,.rsas-guide-node.is-bundle em{color:#e0e7ff}
.rsas-guide-node.is-inc{background:#f8fafc;border-color:#bfdbfe}
.rsas-guide-node.is-end{background:#16a34a;border-color:#16a34a;color:#fff}
.rsas-guide-node.is-end i,.rsas-guide-node.is-end em{color:#dcfce7}
.rsas-guide-arrow{display:flex;align-items:center;color:#94a3b8;font-style:normal;font-size:13px;padding:0 2px}
.rsas-guide-legend{display:flex;align-items:center;gap:6px;flex-wrap:wrap;font-size:10.5px;color:#64748b;margin:4px 0 8px}
.rsas-guide-legend span{display:inline-block;width:9px;height:9px;border-radius:3px;margin-left:8px}
.rsas-guide-legend span:first-child{margin-left:0}
.rsas-guide-legend .lg-start{background:#1e293b}
.rsas-guide-legend .lg-bundle{background:#4361ee}
.rsas-guide-legend .lg-inc{background:#f8fafc;border:1px solid #bfdbfe}
.rsas-guide-legend .lg-end{background:#16a34a}
.rsas-guide-note{color:#64748b;font-size:12px;margin:8px 0}
table{width:100%;border-collapse:collapse;font-size:12px;margin:8px 0}
th,td{border:1px solid #e2e8f0;padding:5px 7px;text-align:left;vertical-align:top;word-break:break-all;font-size:11.5px}
th{background:#f1f5f9;white-space:nowrap}
th:nth-child(1),td:nth-child(1),th:nth-child(2),td:nth-child(2),
th:nth-child(4),td:nth-child(4),th:nth-child(5),td:nth-child(5),
th:nth-child(6),td:nth-child(6),th:nth-child(7),td:nth-child(7){white-space:nowrap}
td:nth-child(3){min-width:220px;max-width:340px;white-space:normal}
.rsas-guide-dt th:nth-child(n),.rsas-guide-dt td:nth-child(n){white-space:nowrap}
.rsas-guide-dt th:nth-child(4),.rsas-guide-dt td:nth-child(4){white-space:normal;word-break:break-all}
.rsas-guide-dt td:nth-child(2),.rsas-guide-dt td:nth-child(3){font-family:Consolas,monospace}
.rsas-guide-dt td:nth-child(3){min-width:0;max-width:none}
.rsas-guide-ps{margin:6px 0}
.rsas-guide-ps summary{cursor:pointer;color:#4361ee;font-size:11.5px}
.rsas-guide-desc{line-height:1.55}
.rsas-guide-links-hd{display:flex;align-items:center;justify-content:space-between;gap:8px;margin:12px 0 4px}
.rsas-guide-links-hd h3{margin:0}
.rsas-guide-desc details{margin-top:4px}
.rsas-guide-desc summary{cursor:pointer;color:#4361ee;font-size:11px}
.rsas-guide-desc-full{margin-top:4px;padding:6px 8px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:6px;white-space:pre-wrap}
a{color:#4361ee;text-decoration:none}
.rsas-guide-fn{font-family:Consolas,monospace}.rsas-guide-md5{color:#94a3b8;font-size:11px;font-family:Consolas,monospace}
.rsas-guide-links{background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:10px;white-space:pre-wrap;word-break:break-all;font-size:11.5px;font-family:Consolas,monospace}
.rsas-guide-steps{padding-left:20px;font-size:12.5px}`;
  return `<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><title>${escHtml(_rsasGuideTitle(g))}</title><style>${style}</style></head><body>${body}</body></html>`;
}

function rsasOpenGuide(){
  if (!_rsas.data || !_rsas.data.packages) { rdToast('请先获取升级包', 'error'); return; }
  const old = document.getElementById('rsasGuideOverlay');
  if (old) old.remove();
  const g = _rsasGuideData();
  const overlay = document.createElement('div');
  overlay.id = 'rsasGuideOverlay';
  overlay.className = 'rd-picker-overlay';
  overlay.onclick = ev => { if (ev.target === overlay) overlay.remove(); };
  overlay.innerHTML = `
    <div class="rd-picker-modal rsas-guide-modal">
      <div class="rd-picker-hd">
        <span class="rd-picker-title">📖 ${escHtml(_rsasGuideTitle(g))}</span>
        <button class="btn btn-xs btn-outline" data-on-click="_removeById" data-args='${_dataArgs('rsasGuideOverlay')}'>✕ 关闭</button>
      </div>
      <div class="rd-picker-bd rsas-guide-bd">${_rsasGuideHtml(g, false)}</div>
      <div class="rd-picker-hd flex items-center gap8">
        <span class="muted-12">按当前选择路径生成；可复制或下载 PDF / DOCX / Markdown / HTML 指引</span>
        <button class="btn btn-outline btn-sm" data-on-click="rsasCopyGuide">${icon('copy')} 复制指引</button>
        <button class="btn btn-primary btn-sm" data-on-click="rsasDownloadGuide" data-args='${_dataArgs('pdf')}'>${icon('download')} 下载 PDF</button>
        <button class="btn btn-outline btn-sm" data-on-click="rsasDownloadGuide" data-args='${_dataArgs('docx')}'>${icon('download')} 下载 DOCX</button>
        <button class="btn btn-outline btn-sm" data-on-click="rsasDownloadGuide" data-args='${_dataArgs('md')}'>${icon('download')} 下载 Markdown</button>
        <button class="btn btn-outline btn-sm" data-on-click="rsasDownloadGuide" data-args='${_dataArgs('html')}'>${icon('download')} 下载 HTML</button>
      </div>
    </div>`;
  document.body.appendChild(overlay);
}

function rsasCopyGuide(){
  const g = _rsasGuideData();
  _rsasCopyText(_rsasGuideMarkdown(g), '升级指引已复制；其中的下载路径可粘贴到下载工具批量下载', 5000);
}

function rsasCopyGuideBlock(mode){
  const g = _rsasGuideData();
  const rows = g.routeRows.filter(r => r.url);
  let text, msg;
  if (mode === 'table') {
    text = [
      '| 序号 | 文件名 | MD5 | 下载路径 |',
      '| --- | --- | --- | --- |',
      ...rows.map(r => '| ' + [r.no, r.file || '—', r.md5 || '—', r.url]
        .map(v => String(v).replace(/\|/g, '\\|')).join(' | ') + ' |'),
    ].join('\n');
    msg = `已复制 ${rows.length} 行下载清单表格（含文件名与 MD5）`;
  } else if (mode === 'md5') {
    text = _rsasGuideMd5Lines(rows).join('\n');
    msg = `已复制 ${rows.length} 条 md5sum 校验记录，保存为 MD5SUMS.txt 后执行 md5sum -c 批量校验`;
  } else {
    text = rows.map(r => r.url).join('\n');
    msg = `已复制 ${rows.length} 条纯下载链接，可粘贴到下载工具批量下载`;
  }
  if (!text.trim()) { rdToast('当前没有可复制的下载链接', 'error', 2600); return; }
  _rsasCopyText(text, msg, 5000);
}

function rsasDownloadMd5(kind){
  const g = _rsasGuideData();
  const slug = (g.url || 'rsas').split('/').pop().replace(/[^A-Za-z0-9_-]/g, '_') || 'rsas';
  const md5Lines = _rsasGuideMd5Lines(g.routeRows);
  if (!md5Lines.length) { rdToast('当前没有可生成校验文件的升级包', 'error', 2600); return; }
  const isPs = kind === 'ps1';
  const content = isPs ? _rsasGuidePs1(slug) : (md5Lines.join('\n') + '\n');
  const name = isPs ? `校验MD5_${slug}.ps1` : `MD5SUMS_${slug}.txt`;
  const blob = new Blob([content], {type: 'text/plain;charset=utf-8'});
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url; a.download = name;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
  rdToast(isPs
    ? '已下载 Windows 校验脚本，与 MD5SUMS.txt 和升级包放同一目录运行即可'
    : '已下载 md5sum 校验文件，与升级包同目录执行 md5sum -c 批量校验', 'success', 4500);
}

async function rsasDownloadGuide(fmt){
  const g = _rsasGuideData();
  const slug = (g.url || 'rsas').split('/').pop().replace(/[^A-Za-z0-9_-]/g, '_') || 'rsas';
  const filename = `${g.product || 'RSAS'}升级包下载指引_${slug}.${fmt}`;
  if (fmt === 'pdf' || fmt === 'docx') {
    try {
      const r = await fetch(API + '/tools/rsas/guide/export', {
        method: 'POST',
        headers: _authHeaders(),
        credentials: 'same-origin',
        body: JSON.stringify({fmt, guide: g}),
      });
      if (r.status === 401) { _handleUnauthorized(); return; }
      if (!r.ok) {
        let msg = 'HTTP ' + r.status;
        try { const j = await r.json(); msg = j.message || msg; } catch (e) {}
        rdToast('导出失败: ' + msg, 'error', 4000);
        return;
      }
      const blob = await r.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = filename;
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
      rdToast(`已下载 ${fmt.toUpperCase()} 升级指引`, 'success', 2500);
    } catch (e) {
      rdToast('导出失败: ' + e.message, 'error', 4000);
    }
    return;
  }
  const isHtml = fmt === 'html';
  const text = isHtml ? _rsasGuideHtml(g, true) : _rsasGuideMarkdown(g);
  const blob = new Blob([isHtml ? text : ('\ufeff' + text)],
    {type: isHtml ? 'text/html;charset=utf-8' : 'text/markdown;charset=utf-8'});
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
  rdToast('下载指引已生成', 'success', 2500);
}

// RSAS 产品路径：优先用发现结果，老产品/手工维护的回退到 package_type.paths
function _rsasProductPaths(p){
  const parse = v => {
    if (typeof v === 'string') { try { return JSON.parse(v); } catch (e) { return {}; } }
    return v || {};
  };
  const disc = parse(p.package_type_discovered);
  if (disc && Array.isArray(disc.paths) && disc.paths.length) return disc.paths;
  const base = parse(p.package_type);
  return (base && Array.isArray(base.paths)) ? base.paths : [];
}

async function rsasOpenPicker(){
  const existing = document.getElementById('rsasPickerOverlay');
  if (existing) existing.remove();
  const overlay = document.createElement('div');
  overlay.id = 'rsasPickerOverlay';
  overlay.className = 'rd-picker-overlay';
  overlay.onclick = ev => { if (ev.target === overlay) overlay.remove(); };
  overlay.innerHTML = `
    <div class="rd-picker-modal">
      <div class="rd-picker-hd">
        <span class="rd-picker-title">📂 选择产品路径 · RSAS / WVSS 漏洞库下载</span>
        <button class="btn btn-xs btn-outline" data-on-click="_removeById" data-args='${_dataArgs('rsasPickerOverlay')}'>✕ 关闭</button>
      </div>
      <div class="rd-picker-bd">
        <div class="muted-11 p8x18" id="rsasPickerHint">加载 RSAS / WVSS 产品目录…</div>
        <div class="p8x18"><input type="text" id="rsasPickerFilter" class="input-sm w-full-center" placeholder="筛选产品名…"></div>
        <div id="rsasPickerList"><div class="rd-picker-loading">加载产品目录中...</div></div>
      </div>
      <div class="rd-picker-hd flex items-center gap8">
        <span class="muted-12">展开产品并点击产品路径右侧「✅ 选取」，自动获取该路径全部升级包及下载地址</span>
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
  if (hint) hint.innerHTML = `仅列出已启用的 <b>RSAS / WVSS</b> 产品：RSAS 的系统插件 / Web 插件升级包，WVSS 的 V6.0 系统 / 插件升级包与海光 HHA 系列（系统升级包V6 / 插件升级包V6）；展开产品后点击路径右侧「✅ 选取」即可一次获取该路径全部升级包的下载地址。`;

  // 只展示支持的系统 / 插件升级包路径，其他类型路径隐藏；同一 URL 只保留一条
  const filterPaths = paths => {
    const seen = new Set();
    const out = [];
    (paths || []).forEach(pth => {
      const chain = pth.chain || [];
      const leaf = String(chain[chain.length - 1] || '').trim();
      if (!_RSAS_PATH_LABEL_RE.test(leaf)) return;
      const u = String(pth.url || '').trim();
      if (!u || seen.has(u)) return;
      seen.add(u);
      out.push(pth);
    });
    return out;
  };
  const rdpKind = 'rsas_p';
  list.innerHTML = products.map((p, idx) => {
    const allPaths = filterPaths(_rsasProductPaths(p));
    const cardId = `${rdpKind}_card_${idx}`;
    const bodyId = cardId + '_body';
    let treeHtml;
    if (!allPaths.length) {
      treeHtml = '<div class="muted-12 p8x12">该产品下没有支持的系统 / 插件升级包路径</div>';
    } else {
      treeHtml = buildDataTreeHtml({paths: allPaths}, {}, typeCN, {}, '', `${rdpKind}_${idx}`);
    }
    return `<div class="rd-picker-product" id="${cardId}" data-rsas-name="${escHtml(p.name)}">
      <div class="rd-picker-prod-hd" data-on-click="toolDiffToggleProduct" data-args='${_dataArgs('$el')}'>
        <span class="rd-picker-arrow">▶</span>
        <span>${escHtml(p.name)}</span>
        <span class="rd-picker-count">${allPaths.length} paths</span>
      </div>
      <div class="rd-picker-paths-wrap hidden" id="${bodyId}">${treeHtml}</div>
    </div>`;
  }).join('');

  // 路径数量很少（最多 6 条），默认展开产品卡片与树形层级，减少点击
  list.querySelectorAll('.rd-picker-prod-hd').forEach(h => h.classList.add('open'));
  list.querySelectorAll('.rd-picker-paths-wrap').forEach(w => w.classList.remove('hidden'));
  list.querySelectorAll('.tree-children').forEach(c => {
    if (c.querySelector('.tree-node')) c.classList.remove('hidden');
  });
  list.querySelectorAll('.tree-node').forEach(n => {
    const ch = n.nextElementSibling;
    if (!ch || !ch.classList.contains('tree-children') || !ch.querySelector('.tree-node')) return;
    const toggle = [...n.children].find(c => c.classList.contains('tree-toggle'));
    if (toggle) toggle.innerHTML = '&#9660;';
  });

  const filter = overlay.querySelector('#rsasPickerFilter');
  if (filter) filter.addEventListener('input', () => {
    const kw = filter.value.trim().toLowerCase();
    list.querySelectorAll('.rd-picker-product').forEach(item => {
      item.classList.toggle('hidden', !!kw && (item.getAttribute('data-rsas-name') || '').toLowerCase().indexOf(kw) < 0);
    });
  });

  list.querySelectorAll('.tree-node[data-isleaf="1"]').forEach(leaf => {
    if (leaf.querySelector('.rd-picker-select-btn')) return;
    const url = leaf.getAttribute('data-url') || '';
    const chainJson = leaf.getAttribute('data-chain') || '[]';
    const btn = document.createElement('button');
    btn.className = 'rd-picker-select-btn btn btn-xs btn-primary';
    btn.textContent = '✅ 选取';
    btn.onclick = ev => {
      ev.stopPropagation();
      let chainStr = '';
      try { chainStr = JSON.parse(chainJson).join(' › '); } catch (e) {}
      rsasSelectPathByUrl(url, chainStr);
    };
    leaf.appendChild(btn);
  });

  overlay.addEventListener('click', function(ev){
    if (ev.target.closest('.rd-picker-select-btn')) return;
    const leafNode = ev.target.closest('.tree-node[data-isleaf="1"]');
    if (!leafNode) return;
    ev.preventDefault();
    const url = leafNode.getAttribute('data-url') || '';
    const chainJson = leafNode.getAttribute('data-chain') || '[]';
    let chainStr = '';
    try { chainStr = JSON.parse(chainJson).join(' › '); } catch (e) {}
    rsasSelectPathByUrl(url, chainStr);
  });
}

function rsasSelectPathByUrl(url, chainStr){
  if (!url) { rdToast('该路径没有 URL，无法获取升级包', 'error'); return; }
  const full = url.startsWith('http') ? url : (vendorBase() + (url.startsWith('/') ? url : '/' + url));
  const input = document.getElementById('rsasUrl');
  if (input) input.value = full;
  const overlay = document.getElementById('rsasPickerOverlay');
  if (overlay) overlay.remove();
  _rsas.pendingChain = chainStr || '';
  return rsasFetch(false);
}
