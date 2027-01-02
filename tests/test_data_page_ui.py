"""采集数据页左侧产品卡片回归。

产品名可能很长（如「WEB应用防护系统(WAF)」），卡片头 flex-wrap 会让
徽标和「采」按钮被挤到第二行。产品名改为单行省略并保留完整提示。
"""
from tests.frontend_source import WEB, js_source

CSS = (WEB / 'static' / 'css' / 'app.css').read_text(encoding='utf-8')


def test_product_card_title_is_single_line_ellipsis():
    source = js_source()
    assert 'class="flex-1 min-w0 ellipsis data-prod-name" data-tip="${escHtml(prodName)}"' in source
    assert 'const prodName = src.display_name || src.name || String(sid);' in source


def test_product_card_dot_left_and_rounded_box():
    """产品卡：状态点在左侧替代三角指示，卡片为圆角矩形框；单击展开/再点收起。"""
    source = js_source()
    # 左侧产品卡头部不再有三角箭头，状态点挪到名称左侧
    assert 'tree-arrow data-prod-arrow' not in source
    assert '<span class="data-prod-dot data-prod-dot-${freshness}" data-tip="${freshTip}"></span>\n        <span class="flex-1 min-w0 ellipsis data-prod-name"' in source
    # 圆角矩形卡片
    assert '.data-prod{margin-bottom:4px;border:1px solid var(--border);border-radius:8px;background:var(--card);box-shadow:none}' in CSS
    assert '.data-prod:hover{border-color:var(--primary-light)}' in CSS
    # 单击展开/再点收起：cardToggle 委托 + productCardToggle 懒渲染
    assert 'data-action="cardToggle" data-body-id="${treeBodyId}"' in source
    assert 'function productCardToggle(bodyId)' in source


def test_branch_row_click_toggles_children():
    """有下一级目录的分支行：单击整行即展开/收起，选中语义不变。"""
    source = js_source()
    assert 'const kids = node.nextElementSibling;' in source
    assert "if (kids && kids.classList.contains('tree-children')) {" in source
    assert 'treeToggleById(kids.id, null);' in source


def test_online_read_button_and_table():
    """在线读取按钮：直接拉取绿盟站点全部升级包，按名称/版本/MD5/大小/描述/发布时间展示。"""
    source = js_source()
    assert 'function dataOnlineRead()' in source
    assert 'function dataOnlineBack()' in source
    assert 'function dataRenderOnline()' in source
    assert 'function _dataFmtSize(n)' in source
    assert "api('/latest/online-packages?source_id=' + encodeURIComponent(_dataSelectedSid) + chainQ)" in source
    assert 'data-on-click="dataOnlineRead"' in source
    assert 'data-on-click="dataOnlineBack"' in source
    assert 'if (_dataOnline) { dataRenderOnline(); return; }' in source
    assert '_dataOnline = null; // 清除选择同时退出在线读取视图' in source
    for col in ('名称', '版本', 'MD5', '大小', '描述', '发布时间', '操作'):
        assert f'>{col}</div>' in source, col
    for needle in ('.online-list{', '.online-row{', '.online-c-md5{', '.online-c-size{', '.online-errors{', '.online-c-dl{'):
        assert needle in CSS, needle


def test_online_rows_have_download_button():
    """在线列表行带「下载」按钮：vendor 直链，与本地 feed 下载一致。"""
    source = js_source()
    assert 'const dlHref = it.download_id ? (vendorBase() + \'/update/downloads/id/\' + encodeURIComponent(String(it.download_id))) : \'\';' in source
    assert 'target="_blank" rel="noopener" download data-tip="从绿盟站点下载升级包文件">下载</a>' in source
    assert '.online-c-dl{flex:0 0 64px;' in CSS


def test_online_row_click_expands_detail():
    """v39：在线读取行单击展开完整详情（描述 pre-wrap 全量展示），与本地 feed 行同一 .feed-detail 视觉。"""
    source = js_source()
    assert 'function dataOnlineToggleRow(rowId)' in source
    # 委托处理同时覆盖 .feed-row 与 .online-row
    assert "const row = t.closest('.feed-row') || t.closest('.online-row');" in source
    assert "if (row.classList.contains('online-row')) dataOnlineToggleRow(row.id);" in source
    # 在线视图渲染时绑定行点击
    assert '_bindDataRowToggle(); // 在线行同样支持单击展开/收起详情' in source
    # 行可键盘触达 + aria 状态
    assert 'tabindex="0" role="button" aria-expanded="false"' in source
    # 展开态样式与本地一致；行可点击
    assert '.online-row.feed-expanded,.online-row.feed-expanded:hover{background:#f1f5f9;box-shadow:inset 0 0 0 1px var(--border)}' in CSS
    assert '.online-row{display:flex;align-items:center;min-height:36px;border-bottom:1px solid var(--gray-border);background:#fff;font-size:12px;transition:background .12s ease;cursor:pointer}' in CSS
    # 详情里描述用 diff-box 全量展示（escHtml 原文，含换行）
    assert "desc ? `<span class=\"data-detail-k\">描述</span><span class=\"diff-box\">${escHtml(desc)}</span>` : ''" in source


def test_path_highlight_skipped_when_all_rows_match():
    """v37：选中最末级节点时列表全部行都匹配该路径 → 不加 feed-row-selected，整表不再变蓝。"""
    source = js_source()
    assert 'const matched = [];' in source
    assert 'if (matched.length && matched.length < rows.length) {' in source
    assert "matched.forEach(row => row.classList.add('feed-row-selected'));" in source
    assert 'let firstMatch = null;' not in source


def test_online_md5_column_fits_full_hash():
    """MD5 列放宽到 232px 完整显示 32 位哈希，不留大片空白（v34 用户反馈）。"""
    assert '.online-c-md5{flex:0 0 232px;' in CSS
    assert '.online-c-name{flex:1 1 160px;' in CSS
    assert '.online-c-desc{flex:1.4 1 200px;' in CSS
    assert '.online-c-md5{flex:0 0 150px;' not in CSS


def test_online_read_leaf_only_with_hint():
    """v35/v36：「在线读取」按钮任何选中节点都可见；非最末级禁用（btn-locked）并悬停说明。"""
    source = js_source()
    assert '} else if (_dataSelectedIsLeaf) {' in source
    assert 'data-on-click="dataOnlineRead"' in source
    # 非最末级：同一按钮禁用呈现，悬停提示原因（不隐藏，保持功能可发现）
    assert '<button class="btn btn-xs btn-outline btn-locked data-ctx-online" disabled data-on-click="dataOnlineRead" data-tip="在线读取只支持最末级节点（升级包列表）：请在左侧展开并选择具体的升级包节点">' in source
    # 防御性兜底：非最末级调用时 toast 提示
    assert "if (!_dataSelectedIsLeaf) { toast('在线读取仅支持最末级节点，请在左侧选择具体的升级包列表节点', 'warn'); return; }" in source


def test_online_result_cached_per_node():
    """v35：每个节点各自的在线结果缓存——切换路径后返回原节点仍显示，点「返回本地数据」才清除。"""
    source = js_source()
    assert 'let _dataOnlineCache = {};' in source
    assert 'function _dataOnlineKey(sid, chain) {' in source
    # 切换节点：从缓存恢复该节点的在线结果（不再直接清空）
    assert '_dataOnline = _dataOnlineCache[_dataOnlineKey(sid, chain)] || null;' in source
    # 读取成功后写入缓存（带 _key 归属）
    assert '_dataOnline = Object.assign({}, r.data || {}, { _key: key });' in source
    assert '_dataOnlineCache[key] = _dataOnline;' in source
    # 只有点「返回本地数据」才删除该节点的缓存
    assert 'delete _dataOnlineCache[_dataOnline._key];' in source
    # 清除选择退出在线视图但保留缓存
    assert '_dataOnline = null; // 清除选择同时退出在线读取视图（各节点在线缓存保留，点「返回本地数据」才清）' in source
    # 按选中节点 chain 过滤读取（最末级只读自己的列表页）
    assert "'&chain=' + encodeURIComponent(JSON.stringify(_dataSelectedChain || []))" in source
    assert '_dataSelectedIsLeaf = isLeaf; // 最末级节点才提供「在线读取」入口' in source


def test_ellipsis_utilities_are_defined():
    assert '.ellipsis{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}' in CSS
    assert '.min-w0{min-width:0}' in CSS
    assert '.flex-1{flex:1}' in CSS


def test_data_page_has_manual_full_collect_button():
    source = js_source()
    assert 'data-on-click="triggerFullCollect"' in source
    assert "${icon('refresh')} ${isRunning?'采集中':'全量采集'}" in source
    assert "async function triggerFullCollect()" in source
    assert "async function startCollect(mode='quick')" in source
    assert "body:JSON.stringify({mode})" in source
    assert '开始全量采集' in source


def test_tree_path_labels_truncate_single_line():
    """长路径名（如「V6.0R04F04及以前（RSASNX3-X/...）」）不能把树行折成两行。"""
    source = js_source()
    # 采集数据页树保留 .tree-name 省略；产品页包类型树与订阅「添加路径」已统一改用 .pp-* 层级树
    assert source.count('class="tree-name" data-tip="${escHtml(label)}"') >= 1
    assert 'class="pp-name" data-tip="${escHtml(label)}"' in source
    assert '<span class="tree-meta">' in source
    assert 'gray-muted-13-shrink' not in source
    assert '.tree-row-click{cursor:pointer;flex-wrap:nowrap}' in CSS
    assert '.tree-name{' in CSS and 'text-overflow:ellipsis' in CSS
    assert '.tree-meta{' in CSS and 'flex-shrink:0' in CSS


def test_left_tree_panel_collapse_drawer_and_search():
    """左栏收窄可折叠、移动端抽屉、树内筛选与树计数降噪。"""
    source = js_source()
    assert 'function dataToggleLeft()' in source
    assert 'function dataTreeSearchDebounced(v)' in source
    assert 'function _dataApplyTreeSearch()' in source
    assert '_dataSourceMatchesTreeQuery' in source
    assert 'data-on-input="dataTreeSearchDebounced"' in source
    assert 'data-left-collapsed' in source and 'data-left-open' in source
    assert '.data-left{width:var(--data-left-width,240px)' in CSS
    assert '_dataFitLeftWidth' in source and "style.setProperty('--data-left-width'" in source
    assert '.data-layout.data-left-collapsed .data-left{display:none}' in CSS
    assert 'transform:translateX(-105%)' in CSS


def test_tree_counts_and_status_dots_are_muted():
    source = js_source()
    assert 'class="tree-count"' in source
    assert 'class="tree-dot tree-dot-${node.__freshness}"' in source
    assert '.tree-count{' in CSS and '.tree-dot{' in CSS
    assert '.tree-node.tree-match{' in CSS


def test_right_context_bar_and_redesigned_rows():
    """上下文条提供当前路径/包数/采集此产品/清除选择；列表去徽标 emoji，紧急度圆点，类型轻描边。"""
    source = js_source()
    assert 'function _renderDataCtx(total)' in source
    assert 'id="dataCtx"' in source
    assert 'function _urgencyHtml(u)' in source
    assert 'function _rowStatusHtml(status)' in source
    assert 'data-on-click="dataCollectProduct"' in source
    assert 'data-ctx-collect' in source and 'data-ctx-clear' in source
    assert 'class="feed-type-tag"' in source
    assert 'feed-urg-dot' in source
    assert '_rowStatusHtml(r.status)' in source
    # 列表行不再使用旧「最新包」徽标与彩色 emoji 紧急度
    assert '🆕最新包</span>' not in source.split('function dataRenderRight')[1].split('function dataHighlightPathMatches')[0]
    assert '.feed-c-type{' in CSS and '.feed-c-prod{' in CSS
    assert '.feed-type-tag{' in CSS and '.feed-urg-dot{' in CSS
    # 操作列新增下载按钮、列宽可收缩；横向滚动只发生在列表体内，上下文条不跟着滚
    assert '.feed-c-act{flex:0 0 146px;width:146px}' in CSS
    assert 'feed-act-dl' in source and 'download data-tip="下载升级包文件"' in source
    assert "encodeURIComponent(String(r.download_id))" in source
    assert '_drEl.scrollLeft = 0;' in source
    wrap_rule = CSS.split('.data-right-wrap{', 1)[1].split('}', 1)[0]
    assert 'overflow-x:auto' not in wrap_rule


def test_detail_panel_neutral_copy_and_selection_distinction():
    source = js_source()
    assert 'function dataCopyVal(val, label)' in source
    assert 'function _fallbackCopy(text, ok, fail)' in source
    assert "data-on-click=\"dataCopyVal\"" in source
    assert 'detail-copy' in source
    assert '.feed-detail{background:#f8fafc' in CSS
    assert '.feed-row.feed-expanded.feed-row-selected' in CSS
    assert '.feed-row.feed-expanded .feed-arrow{transform:rotate(90deg)}' in CSS
    assert '.data-prod-arrow{display:inline-flex;align-items:center;justify-content:center;width:6px;flex:0 0 6px;font-size:7px' in CSS
    assert '.feed-arrow-w,.feed-arrow-hd{width:12px;flex:0 0 12px}' in CSS
    assert '&#9656;' in source and '&#9662;' in source and '&#9658;' not in source and '&#9660;' not in source


def test_activity_legend_moved_into_left_panel():
    """活跃状态图例从工具栏整行移入左栏底部，工具栏不再占一整行空间。"""
    source = js_source()
    assert '<div class="feed-legend">' not in source
    assert '.feed-legend{' not in CSS
    assert 'class="data-left-legend"' in source
    assert source.count('class="data-left-legend-item"') == 3
    assert '.data-left-legend{' in CSS
    assert 'height:calc(100vh - 210px);min-height:360px' in CSS


def test_detail_description_expands_without_scroll():
    """展开详情的描述铺开显示，不限制高度、不出现内部滚动条。"""
    assert '.diff-box{' in CSS
    diff_rule = CSS.split('.diff-box{', 1)[1].split('}', 1)[0]
    assert 'max-height' not in diff_rule
    assert 'overflow-y' not in diff_rule


def test_detail_copy_icons_and_lazy_load_feedback():
    """下载/发布地址、MD5、文件名、层级路径、描述可复制；页面哈希不需要复制；懒加载失败可重试，需重启总有明确文案。"""
    source = js_source()
    index = (WEB / 'templates' / 'index.html').read_text(encoding='utf-8')
    assert 'id="i-copy"' in index
    assert 'function _snapCopyBtn(val, label, tip)' in source
    assert "_snapCopyBtn(dlUrl, '下载链接', '复制下载链接')" in source
    assert "_snapCopyBtn(pubUrl, '发布地址', '复制发布地址')" in source
    assert "_snapCopyBtn(d.md5_hash, 'MD5', '复制 MD5')" in source
    assert "_snapCopyBtn(snap.file_name, '文件名', '复制文件名')" in source
    assert "_snapCopyBtn(chainPlain, '层级路径', '复制层级路径')" in source
    assert 'function dataCopyDesc(snapId)' in source
    assert 'data-on-click="dataCopyDesc"' in source
    # 页面哈希仅展示，不再提供复制按钮
    assert "_snapCopyBtn(d.page_hash, '页面哈希', '复制页面哈希')" not in source
    assert ">${icon('copy')}</button>" in source
    assert '>复制</button>' not in source
    assert 'function _loadSnapDetail(snapId)' in source
    assert 'function _snapDetailFail(snapId)' in source
    assert 'function dataReloadDetail(snapId)' in source
    assert '详情加载失败，' in source
    assert '无需重启' in source
    assert 'descEl.innerHTML = escHtml(d.description_raw)' in source
    assert '.detail-copy{display:inline-flex' in CSS
    assert '.detail-retry{' in CSS


def test_feed_columns_fit_type_and_time_without_truncation():
    """类型列够宽且超长可换行，发布时间列不再省略；窄屏按最小宽度收缩。"""
    assert '.feed-c-type{flex:0 1 118px;width:118px;min-width:88px;padding-right:10px}' in CSS
    assert '.feed-c-time{flex:0 0 102px;width:102px}' in CSS
    # v41 列配比：产品/版本/文件按内容长度分配弹性空间，消除宽屏下版本列后的大片空白
    assert '.feed-c-prod{flex:1.6 1 170px;width:170px;min-width:110px;padding-right:10px}' in CSS
    assert '.feed-cell.feed-ver{flex:1 1 130px;padding-right:10px}' in CSS
    assert '.feed-cell.feed-file{flex:2.4 1 260px;padding-right:10px}' in CSS
    assert '.feed-row{min-height:38px;' in CSS
    source = js_source()
    assert '<div class="feed-cell flex-1 min-w96 ellipsis feed-ver">版本</div>' in source
    assert '<div class="feed-cell flex-1 min-w140 ellipsis feed-file">文件</div>' in source
    tag_rule = CSS.split('.feed-type-tag{', 1)[1].split('}', 1)[0]
    assert 'white-space:normal' in tag_rule and 'overflow-wrap:anywhere' in tag_rule
    assert 'text-overflow:ellipsis' not in tag_rule
    assert '.feed-list .min-w140{min-width:110px}' in CSS


def test_context_path_wraps_fully_and_can_be_copied():
    """v40：上下文条路径不再逐段省略截断，允许换行完整展示，并可一键复制完整路径。"""
    source = js_source()
    assert "const chainSegs = (chain.length && chain[0] === prodName) ? chain.slice(1) : chain;" in source
    assert "const fullPath = [prodName, ...chainSegs].join(' › ');" in source
    assert "_snapCopyBtn(fullPath, '当前路径', '复制当前路径')" in source
    assert '.data-ctx-path-wrap{display:inline-flex' in CSS
    path_rule = CSS.split('.data-ctx-path{', 1)[1].split('}', 1)[0]
    assert 'flex-wrap:wrap' in path_rule
    assert 'overflow-x:auto' not in path_rule
    seg_rule = CSS.split('.data-ctx-seg{', 1)[1].split('}', 1)[0]
    assert 'text-overflow:ellipsis' not in seg_rule
    assert 'nowrap' not in seg_rule
    assert 'max-width:180px' not in seg_rule
    assert 'max-width:110px' not in CSS


def test_jump_to_path_syncs_leaf_state_for_online_read():
    """v40：列表行「跳转」到路径后同步叶子节点状态，「在线读取」按钮可点击（不再灰显）。"""
    source = js_source()
    goto = source.split('function dataRightGoto(', 1)[1].split('function _fallbackCopy', 1)[0]
    assert 'targetIsLeaf = true;' in goto
    assert '_dataSelectedIsLeaf = targetIsLeaf;' in goto
    assert '_dataSelectedUrl = targetUrl;' in goto
    assert '_dataOnline = _dataOnlineCache[_dataOnlineKey(sid, targetChain)] || null;' in goto
    assert '_dataSelectedNode = targetNode;' in goto
    assert '_lastSelectedNode = targetNode;' in goto
def test_compare_mode_toggle_and_both_views():
    """v44：勾选框不常驻——点上下文条「对比」进入对比模式后才出现；与「在线读取」
    同款叶子门槛：仅最末级节点（或在线读取视图）可点，非叶子灰显。在线/本地视图通用。"""
    source = js_source()
    # 工具栏对比按钮：进入/退出对比模式，激活态样式随模式切换
    assert 'id="dataCmpModeBtn"' in source
    # 「对比」按钮在上下文条按钮排（在线读取旁），不在顶部筛选栏
    ctx = source.split('function _renderDataCtx(', 1)[1].split('// ── 在线读取模式', 1)[0]
    assert ctx.count('id="dataCmpModeBtn"') == 3  # 在线视图 / 叶子 / 非叶子三分支各一个
    assert 'data-meta' not in ctx
    meta = source.split('<div class="data-meta">', 1)[1].split('</div>', 1)[0]
    assert 'dataCmpModeBtn' not in meta
    # 三分支：在线视图可点；叶子可点；非叶子灰显（btn-locked + disabled），悬停说明原因
    assert 'data-ctx-cmp' in ctx
    assert 'btn-locked data-ctx-cmp" id="dataCmpModeBtn" disabled' in ctx
    # 可用分支用实心主色（btn-primary），是按钮排里唯一的蓝色，醒目易发现
    assert ctx.count('btn btn-xs btn-primary${_dataCmpMode ? ') == 2
    assert '对比只支持最末级节点（升级包列表）' in ctx
    assert "btn.classList.toggle('cmp-mode-on', _dataCmpMode)" in source
    assert 'function dataCmpModeToggle()' in source
    # 两个视图的行勾选框都必须以 _dataCmpMode 为前提条件渲染，不常驻
    online = source.split('function dataRenderOnline()', 1)[1].split('function dataCmpModeToggle', 1)[0]
    assert online.count("_dataCmpMode ?") >= 2  # 表头 + 行
    local = source.split('let html = `${_dataCmpBarHtml()}<div class="feed-list">', 1)[1].split('function dataCmpRefresh', 1)[0]
    assert local.count('_dataCmpMode ?') >= 2  # 表头 + 行
    assert 'data-cmp-sid="${escHtml(r._sid)}"' in local  # 本地勾选带 sid，弹窗按快照查详情
    # 对比条仅对比模式下显示，少于 2 个禁用并排对比
    bar = source.split('function _dataCmpBarHtml()', 1)[1].split('function dataCmpModeToggle', 1)[0]
    assert 'if (!_dataCmpMode || !n)' in bar
    assert "data-on-click=\"dataCmpOpen\"" in bar
    assert "${n < 2 ? 'disabled' : ''}" in bar
    # 对比模式切换要清空勾选集并关闭残留弹窗
    toggle = source.split('function dataCmpModeToggle()', 1)[1].split('function dataCmpToggle', 1)[0]
    assert '_dataCmpReset();' in toggle
    # 函数级兜底守卫（与在线读取同门槛）
    toggle_guard = source.split('function dataCmpModeToggle()', 1)[1].split('_dataCmpMode = !_dataCmpMode;', 1)[0]
    assert 'if (!_dataSelectedIsLeaf && !_dataOnline)' in toggle_guard
    assert "toast('对比只支持最末级节点（升级包列表），请在左侧选择具体的升级包节点', 'warn')" in toggle_guard
    assert 'dataCmpClose();' in toggle
    # 进入采集数据页重置对比模式
    page = source.split('async function dataPage()', 1)[1].split('const t0 = performance.now()', 1)[0]
    assert '_dataCmpMode = false;' in page
    # 换结果（重读/换节点/跳转/返回本地/清除选择）清空勾选集
    assert source.count('_dataCmpReset();') >= 5
    # 上限 4 个 + 超限回同步复选框
    assert 'const DATA_CMP_MAX = 8' in source
    assert 'dataCmpRefresh(); // 把浏览器已自动勾上的复选框同步回真实集合' in source


def test_compare_modal_supports_local_and_online_sources():
    """v43b：对比弹窗双数据源——在线项直接渲染；本地项描述/MD5/大小并发懒加载补全。"""
    source = js_source()
    open_body = source.split('function dataCmpOpen()', 1)[1].split('function dataCmpClose', 1)[0]
    assert 'if (_dataOnline)' in open_body
    assert "api('/snapshot/' + snapId)" in open_body
    assert 'd.description_raw' in open_body and 'd.md5_hash' in open_body and 'd.file_size' in open_body
    assert "'加载失败'" in open_body  # 失败兜底文案
    # 列模板：loading 占位与（无描述）兜底
    col = source.split('function _dataCmpColHtml(', 1)[1].split('function dataCmpOpen', 1)[0]
    assert "c.loading ? '加载中…' : (escHtml(c.desc) || '（无描述）')" in col
    # 弹窗复用 modal-overlay（点遮罩/ESC 可关），列数随所选数量变化
    assert "m.className = 'modal-overlay online-cmp-overlay'" in open_body
    assert 'cmp-grid cmp-grid-auto' in open_body  # 自适应网格：放不下自动换行，无横向滚动
    assert "'cmp-desc-' + snapId" in open_body
    assert "data-on-click=\"dataCmpClose\"" in open_body


def test_online_compare_css_layout():
    """v45：对比条与并排列的布局样式（上限 8、自适应换行、MD5 完整、描述无内滚动）。"""
    assert '.online-c-cmp{flex:0 0 34px' in CSS
    assert '.online-cmp-bar{' in CSS
    assert '.online-cmp-overlay{align-items:flex-start' in CSS
    # 自适应网格：一行放得下就一行（1920 屏 8 列正好一行），放不下按 200px 列宽换行铺满
    assert '.cmp-grid-auto{grid-template-columns:repeat(auto-fit,minmax(200px,1fr))}' in CSS
    assert '.cmp-grid-2{grid-template-columns:1fr 1fr}' in CSS
    # 弹窗加宽：8 个包在常规屏分两行铺满，不做左右滚动
    assert '.online-cmp-box{max-width:96vw;width:min(1800px,96vw);max-height:92vh;display:flex;flex-direction:column}' in CSS
    # MD5 完整显示：不截断省略，放不下自动折行
    md5_rule = CSS.split('.cmp-col-md5 .detail-text{', 1)[1].split('}', 1)[0]
    assert 'text-overflow:ellipsis' not in md5_rule
    assert 'max-width' not in md5_rule
    assert 'overflow-wrap:anywhere' in md5_rule
    # 描述完整展开：列内不滚动，整窗只保留弹窗 body 一个滚动容器
    assert '.cmp-desc-box{white-space:pre-wrap' in CSS
    desc_rule = CSS.split('.cmp-desc-box{', 1)[1].split('}', 1)[0]
    assert 'max-height' not in desc_rule
    assert 'overflow-y' not in desc_rule
    # 对比按钮激活态
    assert '.cmp-mode-on{background:var(--primary-fade)' in CSS
    # 对比条「并排对比」用实心主色白字，在浅蓝对比条上醒目
    assert '.online-cmp-bar .btn-xs.btn-primary{background:var(--primary);color:#fff;border-color:var(--primary)}' in CSS
