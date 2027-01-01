// RSAS / WVSS 漏洞库下载 · 产品路径选择
// 复用共享层级路径选择器 path_picker.js（产品 → 版本 / 系列分支 → 升级包类型）；
// 这里只保留 RSAS / WVSS 专用的产品白名单与路径过滤规则。
// 依赖 tools.js 中的 _RSAS_WHITELIST / _RSAS_PATH_LABEL_RE / rsasSelectPathByUrl
// （仅在用户点击事件后执行，跨文件引用无需关心加载先后；本文件在 tools.js 之前加载）。

function _rsasPickerPaths(p){
  return (ppPathsOf(p) || []).filter(pth => {
    const chain = (pth && pth.chain) || [];
    const leaf = String(chain[chain.length - 1] || '').trim();
    return _RSAS_PATH_LABEL_RE.test(leaf);
  });
}

async function rsasOpenPicker(){
  return ppOpen({
    overlayId: 'rsasPickerOverlay',
    filterId: 'rsasPickerFilter',
    hintId: 'rsasPickerHint',
    listId: 'rsasPickerList',
    title: '📂 选择产品路径 · RSAS / WVSS 漏洞库下载',
    filterPlaceholder: '筛选产品或路径…',
    loadingHint: '加载 RSAS / WVSS 产品目录…',
    footerHint: '展开到最末级路径后点击类型行，即获取该路径全部升级包及下载地址',
    errorExtra: '请手动输入 URL 或重试',
    currentUrl: () => {
      const input = document.getElementById('rsasUrl');
      return input ? input.value : '';
    },
    load: async () => {
      const r = await api('/system/products');
      if (r.code !== 0) throw new Error(r.message || '加载失败');
      const dataObj = r.data || {};
      const all = Array.isArray(dataObj) ? dataObj : (dataObj.products || []);
      const products = all.filter(p => p.is_active && _RSAS_WHITELIST.has(p.name));
      const hintHtml = products.length
        ? '仅列出已启用的 <b>RSAS / WVSS</b> 产品插件升级包路径：RSAS 的系统插件 / Web 插件升级包，WVSS 的 V6.0 插件升级包与海光 HHA 插件升级包V6。'
        : `仅列出已启用的 <b>RSAS / WVSS</b> 产品（白名单：${escHtml([..._RSAS_WHITELIST].join(' / '))}）`;
      return {
        products: products,
        hintHtml: hintHtml,
        emptyHtml: '当前没有可用的 RSAS / WVSS 产品<br><span class="muted-11">请先到「产品」页启用 RSAS 或 WVSS 产品并完成包路径发现</span>',
      };
    },
    pathsOf: p => _rsasPickerPaths(p),
    emptyText: () => '该产品下没有可用的插件升级包路径',
    onPick: (url, chainStr) => rsasSelectPathByUrl(url, chainStr),
  });
}
