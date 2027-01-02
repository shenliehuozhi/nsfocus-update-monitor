// 经典脚本，无构建；按 index.html 中的顺序加载，跨文件共享全局作用域。
// ── Data ──

// ═══════════════════════════════════════════════════════════════
// TIMEZONE CONVENTION (DO NOT CHANGE):
//   DB stores UTC (datetime('now') in SQLite = UTC).
//   fmtTZ parses as UTC (t+'Z') and converts to LOCAL time.
//   Uses getHours()/getMinutes() — NOT toISOString() — by design.
//   toISOString() would show UTC (8h behind CST). See commit 884a835.
// ═══════════════════════════════════════════════════════════════
// 2026-08-31: 服务端时间(CST/UTC+8),避开浏览器时区差异
// 直接对 UTC 字符串加 8 小时,不依赖浏览器 getHours()
// 解析规则：带 Z / ±HH:MM 的按自身时区；无时区后缀视为 UTC（DB 存储约定）。
function _parseServerMs(t){
  if(!t) return null;
  const s = String(t).trim().replace(/\.\d+/, '');
  const naive = /^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2})?$/.test(s);
  const ms = Date.parse(naive ? s.replace(' ', 'T') + 'Z' : s.replace(' ', 'T'));
  return isNaN(ms) ? null : ms;
}
function _fmtCST(ms, full){
  const cst = new Date(ms + 8 * 3600 * 1000);
  const p = n => String(n).padStart(2, '0');
  const y = cst.getUTCFullYear(), m = p(cst.getUTCMonth()+1), d = p(cst.getUTCDate());
  return full ? `${y}-${m}-${d} ${p(cst.getUTCHours())}:${p(cst.getUTCMinutes())}` : `${y}-${m}-${d}`;
}
function serverTime(t, full){
  const ms = _parseServerMs(t);
  if(ms === null) return !t ? '' : (full ? String(t).substring(0,16) : String(t).substring(0,10));
  return _fmtCST(ms, full);
}

// 2026-09-02: 与 serverTime 对齐 — 强制 +8h 输出 CST,不依赖浏览器时区
function fmtTZ(t,full){
  const ms = _parseServerMs(t);
  if(ms === null) return !t ? '' : (full ? String(t).substring(0,16) : String(t).substring(0,10));
  return _fmtCST(ms, full);
}

// 渠道类型 chip:统一中性灰胶囊 + 深灰字母圆,不占用红/绿/蓝/紫等语义色
// 红色专用于告警(已过期/失效/条件失效/投递失败),避免正常渠道看起来像报错
const CH_TYPE_STYLE = {
  email:    {icon:'M'},
  wecom:    {icon:'GW'},
  dingtalk: {icon:'DT'},
  feishu:   {icon:'FS'},
  apprise:  {icon:'AP'},
};
const CH_TYPE_CN = {email:'邮件',wecom:'企微',dingtalk:'钉钉',feishu:'飞书',apprise:'Apprise'};
function chTypeName(type){return CH_TYPE_CN[type]||type||'';}
function chTypeChip(type, withIcon=true){
  const s = CH_TYPE_STYLE[type] || {icon:'•'};
  const cn = CH_TYPE_CN[type] || type;
  const tc = CH_TYPE_STYLE[type] ? type : 'default';
  const iconHtml = withIcon ? `<span class="ch-type-icon">${s.icon}</span>` : '';
  return `<span class="ch-type-chip ch-type-${tc}">${iconHtml}${cn}</span>`;
}

function toggleChTypeDropdown(){
  const m=document.getElementById('chTypeMenu');
  if(m)m.classList.toggle('hidden');
}
function selectChType(t, triggerCfgChange=true){
  document.getElementById('cht').value=t;
  const cur=document.getElementById('chTypeCurrent');
  if(cur)cur.innerHTML=chTypeChip(t)+' <span class="muted-11 ml4">▾</span>';
  document.querySelectorAll('.ch-type-option').forEach(o=>{
    const isSel=o.dataset.t===t;
    o.dataset.selected=isSel?'1':'';
  });
  const m=document.getElementById('chTypeMenu');
  if(m)m.classList.add('hidden');
  if(triggerCfgChange && typeof chTypeCh==='function')chTypeCh();
}
// 关闭下拉(点击外部)
document.addEventListener('click',function(e){
  const dd=document.getElementById('chTypeDropdown');
  if(dd && !dd.contains(e.target)){
    const m=document.getElementById('chTypeMenu');
    if(m)m.classList.add('hidden');
  }
});

// ── Dashboard Charts ─────────────────────────────────────────────
const PIE_COLORS = ['#4363e8','#f58536','#26a269','#e66100','#3d5afe','#bf4b8a','#00b8d4','#7cb101','#e6194b','#9e480e'];
// 产品颜色唯一来源: 趋势曲线 / 图例 / 产品分布表必须用同一份按名称索引的色表,
// 否则同一个产品在三处会显示成三种颜色(此前图例按数量排序、曲线按名称排序)
const _PROD_PALETTE = [
  '#4c78a8','#f58518','#54a24b','#e45756','#72b7b2',
  '#e0a584','#b07aa1','#ff9da6','#9d755d','#bab0ac',
  '#5e81ac','#d47e93','#a3be8b','#b48ead','#d08770',
  '#729ece','#ff9e6c','#a4c969','#6cc3d5','#dba1bc',
  '#cf9c5e','#7eb0d5','#d28b9b','#9bc995'
];
function _buildProdColorMap(names){
  const sorted=[...new Set((names||[]).filter(Boolean))].sort((a,b)=>a.localeCompare(b,'zh'));
  const map={};
  sorted.forEach((p,i)=>{
    map[p]= i<_PROD_PALETTE.length ? _PROD_PALETTE[i] : `hsl(${(i*137.508)%360}, 55%, 50%)`;
  });
  return map;
}
// 与 _buildProdColorMap 同序，返回 0..23 的调色板下标，供 DOM 用 .pal-N class 上色
function _buildProdColorIdxMap(names){
  const sorted=[...new Set((names||[]).filter(Boolean))].sort((a,b)=>a.localeCompare(b,'zh'));
  const map={};
  sorted.forEach((p,i)=>{ map[p]=i%24; });
  return map;
}

// ── Email provider templates ───────────────────────────────────────────────
// Quick-select preset for common SMTP providers. User picks one to autofill
// host/port (still editable). "custom" leaves fields blank for manual entry.
// Recipients are no longer collected on channel config — see the rule-level
// `customer_emails` field on subscription rules for that.
const EMAIL_PROVIDERS = {
  '163':     { name: '163 邮箱',     host: 'smtp.163.com',     port: 465, user_ph: 'liloyo_x@163.com',   hint: '需用 163 邮箱授权码(非登录密码)。设置 → POP3/SMTP/IMAP → 开启并生成授权码。' },
  'qq':      { name: 'QQ 邮箱',      host: 'smtp.qq.com',      port: 465, user_ph: '123456789@qq.com',   hint: '需用 QQ 邮箱授权码。设置 → 账户 → POP3/IMAP/SMTP/Exchange/CardDAV/CalDAV服务 → 开启。' },
  'nsfocus': { name: 'nsfocus 邮箱', host: 'mail.nsfocus.com', port: 465, user_ph: 'xuzijun@nsfocus.com',hint: '绿盟企业邮箱,请登录企业微信-工作台-IT智能客服,点击账号相关,再点击获取外网邮箱账号,获取发信密码。' },
  'custom':  { name: '自定义',        host: '',                 port: 465, user_ph: 'user@example.com',   hint: '请手动填写 SMTP 服务器地址、端口和完整邮箱地址(含 @domain)。仅支持 SSL(465)或 STARTTLS(587)加密连接。' },
};

function _matchEmailProvider(host){
  // Find the template whose configured host matches the given SMTP host.
  // Exact string match only — anything else falls back to "custom".
  if(!host) return 'custom';
  for(const [key, p] of Object.entries(EMAIL_PROVIDERS)){
    if(p.host && p.host === host) return key;
  }
  return 'custom';
}

// 全局 table thead 高度统一（规则在 app.css 末尾，CSP 禁止运行时注入 <style>）

function _renderProdDistTable(data){
  const container = document.getElementById('prodDistTable');
  if(!container) return;
  if(!data || data.length===0){
    container.innerHTML='<div class="p16 ta-center disabled-12">暂无数据</div>'; return;
  }
  const total = data.reduce((s,e)=>s+e.count,0);
  const cmap = _buildProdColorIdxMap(data.map(d=>d.name));
  container.innerHTML='<table class="table-base">'+
    '<thead><tr class="data-stats-thead">'+
      '<th class="data-th">产品</th>'+
      '<th class="data-th-num ta-right">包数量</th>'+
      '<th class="data-th-num w160">占比</th>'+
    '</tr></thead><tbody>'+
    data.map((item)=>{
      const pct = total>0 ? (item.count/total*100).toFixed(1) : '0';
      const pi = cmap[item.name] ?? 0;
      return `<tr class="data-stats-row">
        <td class="data-stats-td">
          <div class="flex items-center gap6 min-w0">
            <span class="pal-dot pal-${pi}"></span>
            <span class="ellipsis flex-1" data-tip="${escHtml(item.name)}">${escHtml(item.name)}</span>
          </div>
        </td>
        <td class="data-num-pad ta-right text-disabled">${item.count}</td>
        <td class="data-stats-td">
          <div class="flex items-center gap6">
            <div class="progress-track">
              <div class="pal-bar pal-${pi}" data-pct="${pct}"></div>
            </div>
            <span class="gray-muted-11 min-w36 ta-right">${pct}%</span>
          </div>
        </td>
      </tr>`;
    }).join('')+
    '</tbody></table>';
  _applyPctBars(container);
}

// 最近更新按 snapshot 聚合: 同一包推给 N 个客户只占一行
function _recentPackageGroups(list){
  const map=new Map();
  (list||[]).forEach(r=>{
    const key=r.snapshot_id||`${r.product_name||''}|${r.package_version||''}|${r.file_name||''}`;
    let g=map.get(key);
    if(!g){
      g={product:r.product_name,ver:r.package_version,file:r.file_name,sent_at:r.sent_at,total:0,sent:0,failed:0,customers:new Set()};
      map.set(key,g);
    }
    g.total++;
    if(r.delivery_status==='sent')g.sent++;
    else if(r.delivery_status==='failed')g.failed++;
    const cname=r.customer_name||(r.customer_id!=null?('#'+r.customer_id):'');
    if(cname)g.customers.add(cname);
    if(r.sent_at&&(!g.sent_at||String(r.sent_at)>String(g.sent_at)))g.sent_at=r.sent_at;
  });
  return [...map.values()]
    .sort((a,b)=>String(b.sent_at||'').localeCompare(String(a.sent_at||'')))
    .slice(0,8);
}

// feat/customer-push-card 2026-09-02: 客户维度推送聚合卡片
// 下钻: 点击客户行 → location.hash='history?days='+rng+'&cust='+cid
// 2026-11-09: 全量显示所有客户; 近N天 0 推送的客户置灰沉底显示"无推送", 不再隐藏
//              (此前过滤掉 0 推送行导致 5 个客户只看到 3 个 —— "客户显示不全")
// 跟产品发布分布保持一致的布局骨架: 色点+名称 / 数字右对齐 / 进度条+百分比
// 状态列 = 成功率 (success/total*100%): >=95% 绿, >=80% 橙, 其余红
function _hashIdx(s){let h=0;for(let i=0;i<s.length;i++){h=((h<<5)-h+s.charCodeAt(i))|0;}return Math.abs(h);}
function _renderCustPushTable(items, days, windowLabel){
  const container = document.getElementById('custPushTable');
  if(!container) return;
  if(!items || items.length===0){
    container.innerHTML='<div class="p16 ta-center disabled-12">暂无客户</div>';
    return;
  }
  const emptyLabel = windowLabel || ('近'+days+'天');
  // 2026-11-09 修复"客户显示不全": 0 推送客户不再隐藏, 全量渲染(后端已按 total DESC 排序, 0 推送自然沉底)
// 2026-09-04: 客户推送表 — 响应式: 渲染后用 JS 算 card 实际宽度按比例分配三列, 任意视口都对齐
  // 列宽比例 35%/15%/50% (跟用户截图的视觉比例一致), padding 让 td 内容左/右对齐
  // 用 table-layout:fixed + JS 设 th/td width (table-layout:auto 下 td 内容长度会破坏比例)
  container.innerHTML='<table class="table-base table-fixed">'+
'<thead><tr class="data-stats-thead">'+
      '<th class="data-th" data-col="0">客户</th>'+
      '<th class="data-th" data-col="1">推送</th>'+
      '<th class="data-th-num w160 ta-left" data-col="2">成功率</th>'+
    '</tr></thead><tbody>'+
    items.map((c,i)=>{
      const total = c.total||0, success = c.success||0, failed = c.failed||0;
      const isZero = total === 0;
      const successPct = total > 0 ? success/total*100 : 0;
      const successText = successPct.toFixed(1);
      const barCls = isZero ? 'bar-success'
        : (successPct >= 95 ? 'bar-success' : (successPct >= 80 ? 'bar-warn' : 'bar-danger'));
      const tipLines = [
        `客户: ${c.name}`,
        `总数/成功/失败: ${total} / ${(c.success||0)} / ${failed}`,
        c.last_product ? `最近推送: ${c.last_product}` : '',
        c.last_sent_at ? `时间: ${fmtTZ(c.last_sent_at, true)}` : `${emptyLabel}无推送`,
        '点击查看该客户推送历史',
      ].filter(Boolean).join('\n');
      const pi = _hashIdx(String(c.id||c.name))%PIE_COLORS.length;
      return `<tr class="pill-tip cust-row${isZero?' is-zero':''}" data-tip="${escHtml(tipLines)}" data-on-click="_gotoHistoryDays" data-args='${_dataArgs(days, c.id)}'>
        <td class="data-stats-td box-border" data-col="0">
          <div class="flex items-center gap6 min-w0">
            <span class="pal-dot ${isZero?'muted-dot':'pie-c'+pi}"></span>
            <span class="ellipsis" data-tip="${escHtml(c.name)}">${escHtml(c.name)}</span>
          </div>
        </td>
        <td data-col="1" class="cust-num ${isZero?'text-disabled':(failed>0?'text-danger':'text-success-text')}">${total}</td>
        <td class="data-stats-td box-border" data-col="2">
          ${isZero
            ? '<span class="disabled-11">无推送</span>'
            : `<div class="flex items-center gap6">
                <div class="progress-track">
                  <div class="pal-bar ${barCls}" data-pct="${successText}"></div>
                </div>
                <span class="gray-muted-11 min-w36 ta-right ${successPct >= 95 ? 'text-success-text' : (successPct >= 80 ? 'text-warn' : 'text-danger')}">${successText}%</span>
              </div>`}
        </td>
      </tr>`;
    }).join('')+
    '</tbody></table>';
  _applyPctBars(container);
  // 响应式列宽: 渲染后立刻算 card 实际 content 宽度, 按 35%/15%/50% 分配到 th/td
  // 任意视口下三列都等比例伸缩, th/td 严格对齐
  setTimeout(()=>{
    const tbl=container.querySelector('table');
    if(!tbl)return;
    const cardW=tbl.clientWidth;
    const ratios=[0.35,0.15,0.50];
    const widths=ratios.map(r=>Math.floor(cardW*r));
    // 最后一列拿剩余, 避免舍入误差
    widths[2]=cardW-widths[0]-widths[1];
    container.querySelectorAll('th[data-col],td[data-col]').forEach(el=>{
      const col=parseInt(el.dataset.col);
      el.style.width=widths[col]+'px';
    });
  },0);
}

function _renderTimelineChart(canvasId, data, days, visible){
  const canvas = document.getElementById(canvasId);
  if(!canvas) return;
  const ctx = canvas.getContext('2d');
  const dpr = window.devicePixelRatio || 1;
  const W = canvas.offsetWidth || 700;
  const H = 200;
  canvas.width = W * dpr; canvas.height = H * dpr;
  canvas.style.width = W + 'px'; canvas.style.height = H + 'px';
  ctx.scale(dpr, dpr);
  ctx.clearRect(0,0,W,H);

  if(!data || data.length===0){
    ctx.font='13px system-ui'; ctx.fillStyle='var(--gray-disabled)'; ctx.textAlign='center';
    ctx.fillText('暂无数据', W/2, H/2); return;
  }

  const allProducts = [...new Set(data.flatMap(d => Object.keys(d.counts)))];
  const visibleProds = allProducts.filter(p => visible[p]);
  if(visibleProds.length===0){
    ctx.font='12px system-ui'; ctx.fillStyle='var(--gray-disabled)'; ctx.textAlign='center';
    ctx.fillText('请点击上方产品标签显示曲线', W/2, H/2); return;
  }

  // 与图例/产品分布表共用一份按产品名索引的色表
  const prodColor = _buildProdColorMap(allProducts);

  // 填充日期空洞
  const today=new Date();
  const dateMap={};
  data.forEach(d=>{ dateMap[d.date]=d.counts; });
  const points=[];
  for(let i=days-1;i>=0;i--){
    const dt=new Date(today); dt.setDate(dt.getDate()-i);
    const ds=dt.toISOString().substring(0,10);
    const counts={};
    allProducts.forEach(p=>{ counts[p] = (dateMap[ds] && dateMap[ds][p]) || 0; });
    points.push({date:ds, counts});
  }

  const max = Math.max(...points.map(p=>Math.max(...visibleProds.map(pd=>p.counts[pd]),0)),1);
  const pad=46, top=16, bot=H-16, right=12;
  const chartW=W-pad-right, chartH=bot-top;
  const xStep=chartW/(days-1||1);

  // 网格线（淡色）
  ctx.strokeStyle='var(--gray-border)'; ctx.lineWidth=1;
  const gridN=4;
  for(let g=0;g<=gridN;g++){
    const y=top+(chartH/gridN)*g;
    ctx.beginPath(); ctx.moveTo(pad,y); ctx.lineTo(W-right,y); ctx.stroke();
    ctx.fillStyle='var(--gray-disabled)'; ctx.font='11px system-ui'; ctx.textAlign='right';
    ctx.fillText(Math.round(max-(max/gridN)*g),pad-6,y+4);
  }
  // Y轴线
  ctx.strokeStyle='var(--gray-border)';
  ctx.lineWidth=1;
  ctx.beginPath(); ctx.moveTo(pad,top); ctx.lineTo(pad,bot); ctx.stroke();
  // X轴底线
  ctx.beginPath(); ctx.moveTo(pad,bot); ctx.lineTo(W-right,bot); ctx.stroke();

  // X轴标签：每个点都显示
  ctx.textAlign='center';
  for(let i=0;i<points.length;i++){
    const x=pad+i*xStep;
    const dt=new Date(points[i].date);
    ctx.fillStyle='var(--gray-disabled)'; ctx.font='10px system-ui';
    ctx.fillText((dt.getMonth()+1)+'/'+dt.getDate(),x,bot+14);
  }

  // 绘制每条可见产品曲线（hover 高亮：被悬停产品加粗，其他变淡）
  const hover = window._tlHover;
  const isHover = (p) => hover && hover === p;
  const isDim   = (p) => hover && hover !== p;
  visibleProds.forEach(product => {
    ctx.beginPath();
    points.forEach((p,i)=>{
      const x=pad+i*xStep;
      const y=bot-(p.counts[product]/max)*chartH;
      i===0?ctx.moveTo(x,y):ctx.lineTo(x,y);
    });
    ctx.strokeStyle=prodColor[product];
    ctx.lineWidth=isHover(product)?4:2;
    ctx.globalAlpha=isDim(product)?0.22:1;
    ctx.stroke();

    // 数据点（稍大一点）
    points.forEach((p,i)=>{
      if(p.counts[product]===0) return;
      const x=pad+i*xStep;
      const y=bot-(p.counts[product]/max)*chartH;
      ctx.beginPath();
      ctx.arc(x,y,isHover(product)?5:3,0,Math.PI*2);
      ctx.fillStyle=prodColor[product];
      ctx.fill();
    });
  });
  ctx.globalAlpha=1;

  // 保存数据供 tooltip 使用
  canvas._chartData = { points, allProducts, visibleProds, prodColor, max, pad, top, bot, chartW, chartH, xStep, days, W, right };
  canvas.onmousemove = (ev) => _showChartTooltip(ev, canvas);
  canvas.onmouseleave = (ev) => _hideChartTooltip(ev, canvas);
}

function _tlFindHoveredProduct(d, mx, my){
  // 在 mx 最近的 X 索引上,找鼠标 Y 距离哪条可见产品曲线最近(阈值 8px)
  if(!d || d.visibleProds.length===0) return null;
  const idx = Math.round((mx - d.pad) / d.xStep);
  if(idx < 0 || idx >= d.points.length) return null;
  const pt = d.points[idx];
  const chartH = d.chartH, bot = d.bot, max = d.max;
  let best = null, bestDist = 8;  // 8px 阈值
  for(const p of d.visibleProds){
    const v = pt.counts[p] || 0;
    const y = bot - (v / max) * chartH;
    const dist = Math.abs(my - y);
    if(dist < bestDist){ bestDist = dist; best = p; }
  }
  return best;
}

function _showChartTooltip(e, canvas){
  const d = canvas._chartData;
  if(!d) return;
  const rect = canvas.getBoundingClientRect();
  const scaleX = canvas.width / rect.width;
  const mx = (e.clientX - rect.left) * scaleX / (window.devicePixelRatio||1);
  const scaleY = canvas.height / rect.height;
  const my = (e.clientY - rect.top) * scaleY / (window.devicePixelRatio||1);
  if(mx < d.pad || mx > d.pad + d.chartW) { _hideChartTooltip(e, canvas); return; }

  // 检测鼠标是否靠近某条曲线 → 设置 hover 高亮
  const hovered = _tlFindHoveredProduct(d, mx, my);
  window._tlHover = hovered;

  // 重绘图表清除旧线
  _renderTimelineChart_Redraw(d, mx, e);
}

function _renderTimelineChart_Redraw(d, mx, e){
  const canvas = document.getElementById('chartTimeline');
  if(!canvas) return;
  const ctx = canvas.getContext('2d');
  const W = canvas.offsetWidth || 700;
  const H = 200;
  ctx.clearRect(0,0,W,H);
  const pad=d.pad, top=d.top, bot=d.bot, chartH=d.chartH, chartW=d.chartW, right=d.right;
  const max=d.max, points=d.points, visibleProds=d.visibleProds, prodColor=d.prodColor;
  const xStep=d.xStep;

  // 重新绘制网格和轴
  ctx.strokeStyle='var(--gray-border)'; ctx.lineWidth=1;
  const gridN=4;
  for(let g=0;g<=gridN;g++){
    const y=top+(chartH/gridN)*g;
    ctx.beginPath(); ctx.moveTo(pad,y); ctx.lineTo(W-right,y); ctx.stroke();
    ctx.fillStyle='var(--gray-disabled)'; ctx.font='11px system-ui'; ctx.textAlign='right';
    ctx.fillText(Math.round(max-(max/gridN)*g),pad-6,y+4);
  }
  ctx.strokeStyle='var(--gray-border)'; ctx.lineWidth=1;
  ctx.beginPath(); ctx.moveTo(pad,top); ctx.lineTo(pad,bot); ctx.stroke();
  ctx.beginPath(); ctx.moveTo(pad,bot); ctx.lineTo(W-right,bot); ctx.stroke();

  // X轴标签
  ctx.textAlign='center';
  for(let i=0;i<points.length;i++){
    const x=pad+i*xStep;
    const dt=new Date(points[i].date);
    ctx.fillStyle='var(--gray-disabled)'; ctx.font='10px system-ui';
    ctx.fillText((dt.getMonth()+1)+'/'+dt.getDate(),x,bot+14);
  }

  // 绘制曲线（hover 高亮：被悬停产品加粗，其他变淡）
  const hover = window._tlHover;
  const isHover = (p) => hover && hover === p;
  const isDim   = (p) => hover && hover !== p;
  visibleProds.forEach(product => {
    ctx.beginPath();
    points.forEach((p,i)=>{
      const x=pad+i*xStep;
      const y=bot-(p.counts[product]/max)*chartH;
      i===0?ctx.moveTo(x,y):ctx.lineTo(x,y);
    });
    ctx.strokeStyle=prodColor[product];
    ctx.lineWidth=isHover(product)?4:2;
    ctx.globalAlpha=isDim(product)?0.22:1;
    ctx.stroke();

    points.forEach((p,i)=>{
      if(p.counts[product]===0) return;
      const x=pad+i*xStep;
      const y=bot-(p.counts[product]/max)*chartH;
      ctx.beginPath();
      ctx.arc(x,y,isHover(product)?5:3,0,Math.PI*2);
      ctx.fillStyle=prodColor[product];
      ctx.fill();
    });
  });
  ctx.globalAlpha=1;

  // 垂直参考线
  const idx = Math.round((mx - pad) / xStep);
  const clampedX = Math.max(pad, Math.min(pad + idx * xStep, pad + chartW));
  ctx.beginPath();
  ctx.moveTo(clampedX, top);
  ctx.lineTo(clampedX, bot);
  ctx.strokeStyle='var(--gray-disabled)'; ctx.lineWidth=1; ctx.setLineDash([4,4]); ctx.stroke(); ctx.setLineDash([]);

  // tooltip（仅在有效范围内绘制）
  if(mx >= pad && mx <= pad + chartW){
    const ptIdx = Math.round((clampedX - pad) / xStep);
    if(ptIdx >=0 && ptIdx < points.length){
    const pt = points[ptIdx];
    const dt = new Date(pt.date);
    const dateStr = (dt.getMonth()+1)+'月'+dt.getDate()+'日';

    // Sort products by today's publish count (desc) so the most active ones
    // appear first and don't get cut off by the tooltip height.
    // Then split into 2 columns to keep the tooltip compact.
    const sortedProds = visibleProds.slice().sort((a, b) =>
      (pt.counts[b] || 0) - (pt.counts[a] || 0));
    const half = Math.ceil(sortedProds.length / 2);
    const left = sortedProds.slice(0, half);
    const right = sortedProds.slice(half);
    const buildCol = (prods) => prods.map(p => {
      const val = pt.counts[p] || 0;
      const pi = prodIdx[p] ?? 0;
      const isHovered = window._tlHover && window._tlHover === p;
      const isDimmed  = window._tlHover && window._tlHover !== p;
      // Highlight: 当前 hover 的产品加粗 + 名字加产品色 + 数字大
      // 其他产品变淡 (透明度 0.45)
      return `<div class="tt-row pal-${pi}${isHovered?' tt-row-hot':''}${isDimmed?' tt-row-dim':''}">
        <span class="tt-dot${isHovered?' tt-dot-hot':''}"></span>
        <span class="tt-name${isHovered?' tt-name-hot':''}" data-tip="${p}">${p}</span>
        <span class="tt-val${isHovered?' tt-val-hot':''}">${val}</span>
      </div>`;
    }).join('');

    let html = `<div class="gray-muted-11 mb6">${dateStr}</div>`;
    html += `<div class="flex gap14">`;
    html += `<div class="flex-1 min-w140">${buildCol(left)}</div>`;
    if (right.length) html += `<div class="flex-1 min-w140">${buildCol(right)}</div>`;
    html += `</div>`;

    let tip = document.getElementById('chartTip');
    if(!tip){ tip=document.createElement('div'); tip.id='chartTip'; document.body.appendChild(tip); }
    tip.style.cssText='position:fixed;background:#fff;border:1px solid var(--gray-border);border-radius:8px;padding:10px 12px;box-shadow:0 4px 12px rgba(0,0,0,.1);z-index:9999;pointer-events:none;font-family:system-ui;max-width:360px';
    tip.innerHTML = html;
    const tx = e.clientX + 14, ty = e.clientY - 10;
    tip.style.left = tx + 'px';
    tip.style.top = ty + 'px';
    tip.classList.remove('hidden');
    }
  }
}

function _hideChartTooltip(e, canvas){
  const tip = document.getElementById('chartTip');
  if(tip) tip.classList.add('hidden');
  // 清空 hover 状态
  if(window._tlHover){ window._tlHover = null; }
  // 重绘清除虚线
  const d = canvas._chartData;
  if(d) _renderTimelineChart_Redraw(d, -9999);
}

function _renderTlLegend(allProducts, visible){
  const container = document.getElementById('tlLegend');
  if(!container) return;
  const prodIdx = _buildProdColorIdxMap(allProducts);
  // 图例固定按名称排序,与曲线色表同源,避免顺序变化导致颜色对不上
  const sorted = [...new Set(allProducts||[])].sort((a,b)=>a.localeCompare(b,'zh'));
  container.innerHTML = sorted.map((p) => {
    const on = visible[p];
    return `<span data-on-click="_toggleTlProd" data-args='${_dataArgs(p)}' class="tl-legend pal-${prodIdx[p] ?? 0}${on?' tl-legend-on':''}">
      <span class="tl-legend-dot"></span>
      ${escHtml(p)}
    </span>`;
  }).join('');
}

function _toggleTlProd(p){
  window._tlVisible[p] = !window._tlVisible[p];
  _renderTimelineChart('chartTimeline', window._tlData, window._tlDays, window._tlVisible);
  const allProds = Object.keys(window._tlVisible);
  _renderTlLegend(allProds, window._tlVisible);
}
// ── Data Page ──────────────────────────────────────────────
const PAGE_SIZE = 20;
let _dataQuery = '';
let _dataFilters = { has_new: false, has_rb: false, empty: false };
// 搜索字段 (由 select 决定):
//   'description'  → 后端 search 端点 (整段 description_raw LIKE) — hit ids 入 _dataSearchHitIds
//   其他字段       → 前端本地匹配对应单字段
let _dataSearchField = 'description';
// Set of snap ids that match the current /api/latest/search?q=
// null = search not active or not yet returned (frontend falls back to local match).
// Set = backend returned hits; frontend shows ONLY those (full-text incl. description_raw).
let _dataSearchHitIds = null;
// Map<snap_id, list[chain]> 缓存后端 search 返回的 chain 列表,供 dataBuildFeed
// 按 chain 展开 hit 行用。同物理文件 + N chain → N 行,前端可见。
// null = search 未激活或未返回。
let _dataSearchSnapChains = null;
let _lastScheduler = null; // cached scheduler for header display across polls
let _dataPage = 1;
let _dataAll = {};
// Chain prefix cache: keyed by 'sid|chain.join("/")', value = precomputed prefixSegCount[]
// Eliminates repeated O(paths) traversal in dataRightToggleRow
let _dataChainPrefixCache = {};
// Name → sid map (built when _dataAll loads); used to detect stale chain
// subscriptions whose paths no longer exist after a vendor re-discovery.
let _nameToSid = {};
// Cached name|chain match results so render rules can reuse without recompute
let _chainStaleCache = {};
// Snapshot detail cache: keyed by snapshot_id, value = Promise from /api/snapshot/{id}
let _snapDetailCache = {};
// Per-source URL→chain map: keyed by sid, value = { normalizedUrl: chain }
// Built once in dataPage() after _dataAll loads, reused by dataBuildFeed every render
let _srcUrlChainMap = {};
// Per-source URL→path_id map (matches save_snapshot 4-tuple UNIQUE index).
// Backend attaches path_id = MD5(BASE_URL + url + JSON(chain))[:12] to each
// path in /latest/snapshots; we index by URL for O(1) lookup in dataRightGoto.
let _srcUrlPathIdMap = {};
// 左树面板（折叠状态持久化）与树内产品/路径筛选关键词
let _dataTreeQuery = '';
let _dataTreeCollapsed = false;
try { _dataTreeCollapsed = localStorage.getItem('nsf_data_tree_collapsed') === '1'; } catch (e) { _dataTreeCollapsed = false; }
let _dataTreeSearchTimer = null;

function _dataIsMobileLeft() {
  return !!(window.matchMedia && window.matchMedia('(max-width:768px)').matches);
}

// 桌面：折叠/展开左栏（持久化）；移动端：打开/关闭抽屉
function dataToggleLeft() {
  const layout = document.querySelector('.data-layout');
  if (!layout) return;
  if (_dataIsMobileLeft()) {
    const open = layout.classList.toggle('data-left-open');
    const mask = document.getElementById('dataLeftMask');
    if (mask) mask.classList.toggle('hidden', !open);
  } else {
    const collapsed = layout.classList.toggle('data-left-collapsed');
    _dataTreeCollapsed = collapsed;
    try { localStorage.setItem('nsf_data_tree_collapsed', collapsed ? '1' : '0'); } catch (e) {}
  }
  const btn = document.querySelector('.data-tree-toggle');
  if (btn) btn.setAttribute('aria-expanded', layout.classList.contains('data-left-collapsed') ? 'false' : 'true');
}

function _dataCloseLeftIfMobile() {
  if (!_dataIsMobileLeft()) return;
  const layout = document.querySelector('.data-layout');
  if (!layout || !layout.classList.contains('data-left-open')) return;
  layout.classList.remove('data-left-open');
  const mask = document.getElementById('dataLeftMask');
  if (mask) mask.classList.add('hidden');
}

function _dataSourceMatchesTreeQuery(src, q) {
  const name = (src.display_name || src.name || '').toLowerCase();
  if (name.includes(q)) return true;
  const paths = (src.package_type && src.package_type.paths) || [];
  return paths.some(p => Array.isArray(p.chain) && p.chain.some(seg => String(seg).toLowerCase().includes(q)));
}

function dataTreeSearch(v) {
  _dataTreeQuery = String(v || '').trim();
  dataRenderLeft();
}

function dataTreeSearchDebounced(v) {
  if (_dataTreeSearchTimer) clearTimeout(_dataTreeSearchTimer);
  _dataTreeSearchTimer = setTimeout(() => { _dataTreeSearchTimer = null; dataTreeSearch(v); }, 200);
}

function _dataLeftPanelHtml() {
  return `<div id="dataLeft" class="data-left">
    <div class="data-left-head">
      <span class="data-left-title">${icon('folder')} 产品树 <span class="data-left-count" id="dataLeftCount"></span></span>
      <button class="icon-btn data-left-close" data-on-click="dataToggleLeft" data-tip="收起产品树" aria-label="收起产品树">${icon('close')}</button>
    </div>
    <div class="data-left-search">
      <span class="data-left-search-ico">${icon('search')}</span>
      <input id="dataTreeSearch" class="data-left-search-inp" placeholder="筛选产品或路径…" value="${escHtml(_dataTreeQuery)}" aria-label="筛选产品或路径" data-on-input="dataTreeSearchDebounced" data-args='${_dataArgs('$value')}'>
    </div>
    <div class="data-left-body" id="dataLeftBody"></div>
    <div class="data-left-legend" data-tip="产品活跃状态按最近发包时间判定：30 天内为活跃，1 年内为低频，超过 1 年为沉寂">
      <span class="data-left-legend-item"><span class="data-prod-dot data-prod-dot-new"></span>活跃 <span class="data-left-legend-range">30 天内</span></span>
      <span class="data-left-legend-item"><span class="data-prod-dot data-prod-dot-lowfreq"></span>低频 <span class="data-left-legend-range">1 年内</span></span>
      <span class="data-left-legend-item"><span class="data-prod-dot data-prod-dot-idle"></span>沉寂 <span class="data-left-legend-range">超过 1 年</span></span>
    </div>
  </div>
  <div id="dataLeftMask" class="data-left-mask hidden" data-on-click="dataToggleLeft"></div>`;
}


// 由全局采集轮询 pollCollectBannerGlobal 调用，避免额外起定时器
function _updateDataProgress(p){
  const el=document.getElementById('dataCollectProgress');
  if(!el) return;
  const active=!!(p && p.active && p.phase);
  el.classList.toggle('hidden',!active);
  const btn=document.querySelector('.data-meta [data-on-click="triggerFullCollect"]');
  if(btn){btn.disabled=active;btn.innerHTML=active?`${icon('refresh')} 采集中`:`${icon('refresh')} 全量采集`;}
  if(!active) return;
  const pct=p.products_total?Math.round(p.products_done/p.products_total*100):0;
  el.innerHTML=`<span class="text-primary fw600">⏳ ${pct}% · ${escHtml(_collectPhaseText(p))} (${p.products_done||0}/${p.products_total||0})</span>`;
}

async function dataPage() {
  const _seq=_navSeq;
  _dataPage = 1;
  _dataSelectedSid = null;
  _dataSelectedChain = null;
  _dataSelectedUrl = null;
  _dataSelectedNode = null;
  _dataCmpMode = false; // 进入页面重置对比模式与勾选集
  _dataCmpReset();

  // 立即渲染加载占位：四个接口返回前先给出明确反馈，避免点击后旧页面停留、看似卡住
  const _appEl = document.getElementById('app');
  if (_appEl) _appEl.innerHTML = `<div class="data-page">
    <div class="data-toolbar">
      <div class="data-toolbar-title">${icon('database')}采集数据 <span class="muted-11 fw400">按产品查看已采集的升级包与发布详情，支持单产品采集或全量采集</span></div>
    </div>
    <div class="data-layout${_dataTreeCollapsed ? ' data-left-collapsed' : ''}">
      ${_dataLeftPanelHtml()}
      <div class="data-right-wrap">
        <div class="data-ctx" id="dataCtx"></div>
        <div class="data-right-body" id="dataRight"><div class="data-right-empty">⏳ 正在加载采集数据…</div></div>
        <div class="feed-pager" id="dataPager"></div>
      </div>
    </div>
  </div>`;
  const _loadBody = document.getElementById('dataLeftBody');
  if (_loadBody) _loadBody.innerHTML = '<div class="data-left-loading">⏳ 正在加载产品列表…</div>';

  // 首屏四个请求互不依赖，一次并发发出，避免第二批再等一个往返
  const [r, cfgR, sR, prR] = await Promise.all([
    api('/latest/snapshots').catch(() => ({ data: {} })),
    api('/settings/config').catch(() => ({})),
    api('/settings/scheduler').catch(() => ({})),
    api('/system/collect/progress').catch(() => ({})),
  ]);
  _dataAll = r.data || {};
  _feedPkgLimit = Math.max(1, parseInt(cfgR.data?.snapshots_per_group) || 5);
  // Rebuild name→sid index; clear stale-chain cache since _dataAll changed
  _nameToSid = {};
  Object.entries(_dataAll).forEach(([sid, src]) => {
    const nm = src.display_name || src.name;
    if (nm) _nameToSid[nm] = String(sid);
  });
  _chainStaleCache = {};
  const t0 = performance.now();
  // Build _srcUrlChainMap once: URL→chain lookup per source
  // Also clear chain prefix cache since _dataAll changed
  _srcUrlChainMap = {};
  _srcUrlPathIdMap = {};
  _dataChainPrefixCache = {};
  Object.entries(_dataAll).forEach(([sid, src]) => {
    if (!src.package_type?.paths) return;
    const map = {};
    const pathIdMap = {};
    src.package_type.paths.forEach(p => {
      if (p.url && Array.isArray(p.chain) && p.chain.length > 0) {
        const norm = ('/' + p.url).replace(/\/+$/, '');
        map[norm] = p.chain;
        // Backend attaches path_id to each path in /latest/snapshots — use it
        // directly (matches save_snapshot 4-tuple UNIQUE index).
        if (p.path_id) pathIdMap[norm] = p.path_id;
      }
    });
    _srcUrlChainMap[sid] = map;
    _srcUrlPathIdMap[sid] = pathIdMap;
  });

  console.log('[debug scheduler]', JSON.stringify(sR));
  const sch = sR.data || {};
  _lastScheduler = sch; // cache for poll updates
  const p = prR.data?.progress || {};  // detailed progress (current_product, products_done/total, etc.)
  const mode_label = { quick: '⚡Quick', full: '🔍Full', '': '' };
  const isRunning = sch.is_running;
  const curMode = mode_label[sch.current_mode] || sch.current_mode || '';
  let lastText = sch.last_run ? fmtTZ(sch.last_run, true) : '—';
  let nextText = '—';
  if (sch.last_run) {
    const d = new Date(sch.last_run + 'Z');
    d.setUTCHours(d.getUTCHours() + (sch.interval_hours || 24));
    nextText = fmtTZ(d.toISOString().substring(0, 19), true);
  }
  // Progress % for display
  const pct = (p.products_total && p.products_total > 0) ? Math.round(p.products_done / p.products_total * 100) : 0;
  const progressHtml = isRunning
    ? `<span class="text-primary fw600 shrink0">⏳ ${pct}% · ${escHtml(_collectPhaseText(p))} (${p.products_done||0}/${p.products_total||0})</span>`
    : '';

  const totalActive = Object.values(_dataAll).filter(s => s.is_active).length;
  const filterHtml = [
    dataChipHtml('has_new', '近 30 天发包'),
    dataChipHtml('has_rb', '含撤回'),
    dataChipHtml('empty', '空数据'),
  ].join('');
  const searchFieldLabel = { description: '描述', product_name: '产品名', version_branch: '版本号', file_name: '文件名', package_type: '包类型' };

  let h = `<div class="data-page">
    <div class="data-toolbar">
      <div class="data-toolbar-title">${icon('database')}采集数据 <span class="muted-11 fw400">按产品查看已采集的升级包与发布详情，支持单产品采集或全量采集</span></div>
      <div class="data-toolbar-controls">
<div class="data-search-wrap">
        <span class="data-search-icon">🔍</span>
        <input class="data-search" id="dataSearch" placeholder="${escHtml(_dataSearchPlaceholder())}" value="${escHtml(_dataQuery)}" aria-label="搜索升级包" data-on-input="dataSearchDebounced" data-args='${_dataArgs('$value')}'>
        <select id="dataSearchField" class="sel-sm dd ml6" data-on-change="dataSearchFieldChange" aria-label="选择搜索字段">
          ${Object.entries(searchFieldLabel).map(([v,l])=>`<option value="${v}" ${v===_dataSearchField?'selected':''}>${l}</option>`).join('')}
        </select>
        ${_dataQuery ? `<span class="data-search-clear" data-on-click="dataSearch" data-args='[""]'>×</span>` : ''}
      </div>
      <div class="data-filters" role="group" aria-label="产品筛选">
        <span class="data-filter-label">产品筛选</span>
        ${filterHtml}
      </div>
      <div class="data-filters" role="group" aria-label="紧急度筛选">
        <span class="data-filter-label">紧急度</span>
        <select id="dataUrgencyFilter" class="sel-sm dd" data-on-change="dataUrgencyChange" data-args='${_dataArgs('$value')}'>
          <option value="">全部</option>
          <option value="critical">高危 critical</option>
          <option value="high">中危 high</option>
          <option value="normal">常规 normal</option>
        </select>
      </div>
      <div class="data-meta">
        <button class="btn btn-xs btn-outline" data-on-click="triggerFullCollect" ${isRunning?'disabled':''} data-tip="重新抓取全部产品的全部升级包，耗时较长（约 25 分钟）；采集期间请勿重复触发">${icon('refresh')} ${isRunning?'采集中':'全量采集'}</button>
        <span class="data-count-badge">${totalActive} 个产品</span>
      </div>
      </div>
      <div id="dataCollectProgress" class="data-collect-progress${isRunning?'':' hidden'}">${progressHtml}</div>
    </div>
    <div class="data-layout${_dataTreeCollapsed ? ' data-left-collapsed' : ''}">
      ${_dataLeftPanelHtml()}
      <div class="data-right-wrap">
        <div class="data-ctx" id="dataCtx"></div>
        <div class="data-right-body" id="dataRight"></div>
        <div class="feed-pager" id="dataPager"></div>
      </div>
    </div>
  </div>`;

  if(navStale(_seq))return;
  document.getElementById('app').innerHTML = h;
  dataRenderLeft();
  dataRenderRight(sch, p, { lastText, nextText, isRunning, curMode, mode_label, progressHtml });
  console.log('[perf] dataPage total:', Math.round(performance.now() - t0), 'ms');

  // ── Collect progress polling (banner 由全局轮询维护,这里只更新 header) ──
  if (isRunning) {
    _collectRunning = true;
    // banner 由 pollCollectBannerGlobal 全局维护,这里不重复启动
  } else {
    _collectRunning = false;
    // DataPage 进入但采集没在跑 → 不停全局轮询 (可能其他页面刚启动采集)
  }

  // ── One-time event delegation (NEVER inside dataRenderLeft) ──
  document.getElementById('dataLeft').addEventListener('click', function(e) {
    // data-on-* 委托在 document 上执行；带 data-stop 的子元素等价于原内联 stopPropagation，
    // 必须在祖先监听器里提前放行，否则会同时触发树节点/卡片折叠。
    if (e.target.closest('[data-stop]')) return;
    // Card header toggle
    var cardHd = e.target.closest('[data-action="cardToggle"]');
    if (cardHd) {
      var targetId = cardHd.getAttribute('data-body-id');
      if (targetId) {
        var card = cardHd.closest('.card');
        var body = document.getElementById(targetId);
        var wasVisible = body && !body.classList.contains('hidden');
        productCardToggle(targetId);
        // Highlight card when expanded; remove highlight when collapsed
        if (card) {
          if (!wasVisible) {
            document.querySelectorAll('.card-selected').forEach(el => el.classList.remove('card-selected'));
            card.classList.add('card-selected');
          } else {
            card.classList.remove('card-selected');
          }
        }
      }
      return;
    }
    // Tree arrow toggle (no inline onclick needed)
    var arrow = e.target.closest('[data-action="treeToggle"]');
    if (arrow) {
      treeToggleById(arrow.getAttribute('data-target'));
      return;
    }
    // Chain selector tree arrow toggle
    var csArrow = e.target.closest('[data-action="csTreeToggle"]');
    if (csArrow) {
      csTreeToggleById(csArrow.getAttribute('data-target'));
      return;
    }
    // Tree node click
    var node = e.target.closest('[data-action="treeNode"]');
    if (!node) {
      // Chain selector tree node click
      var csNode = e.target.closest('[data-action="csTreeNode"]');
      if (csNode) {
        const chain = JSON.parse(csNode.getAttribute('data-chain') || '[]');
        const url = csNode.getAttribute('data-url') || '';
        csTreeNodeClick(chain, url, csNode);
        return;
      }
      return;
    }
    if (!node) return;
    const sid = node.getAttribute('data-sid');
    const chain = JSON.parse(node.getAttribute('data-chain') || '[]');
    const url = node.getAttribute('data-url') || '';
    const isLeaf = node.getAttribute('data-isleaf') === '1';
    const snapIds = (node.getAttribute('data-snapids') || '').split(',').filter(Boolean);
    const verHint = node.getAttribute('data-verhint') || '';
    const pkgHint = node.getAttribute('data-pkghint') || '';
    // Backend-computed path_id for exact chain match (preferred over verHint).
    const pathId = node.getAttribute('data-pathid') || '';
    dataTreeNodeClick(sid, chain, url, isLeaf, snapIds, node, verHint, pkgHint, pathId);
    // 有下一级目录的分支：单击整行即展开/收起（再次点击收起），
    // 选中语义不变；点小三角（data-stop）仍只切换不选中。
    const kids = node.nextElementSibling;
    if (kids && kids.classList.contains('tree-children')) {
      treeToggleById(kids.id, null);
    }
  });
}

let _dataSelectedSid = null; // currently selected source id
let _dataSelectedChain = null; // selected tree node chain
let _dataSelectedUrl = null; // selected leaf URL (for exact URL filtering)
let _dataSelectedVerHint = null; // version_branch hint for intermediate node filtering
let _dataSelectedPkgHint = null; // package_type hint for intermediate node filtering
let _dataSelectedPathId = null; // path_id for exact chain match (avoids URL-collision false positives)
let _dataSelectedNode = null; // the tree node the user clicked (for descendants URL collection)
let _dataSelectedIsLeaf = false; // 选中节点是否为最末级（升级包列表）节点：只有最末级才提供「在线读取」
let _dataOnline = null; // 「在线读取」结果 {product, items, errors, _key}；null = 本地采集数据视图
let _dataOnlineCache = {}; // 每个选中节点各自的在线读取结果（key: sid|chain）。切换路径后返回原节点仍显示；只有点「返回本地数据」才清除该节点的结果
function _gotoHistoryDays(days,cust){
  location.hash=`history?days=${days}&cust=${cust}`;
  setTimeout(()=>showPage('history'),0);
}
function _pushChannelChanged(val){_pushChannelId=parseInt(val);updatePushConfirmState();}

const DATA_CHIP_TIPS = {
  has_new: '只看近 30 天有发包且尚未推送过的产品',
  has_rb: '只看包含撤回/回滚包的产品',
  empty: '只看还没有采集到升级包的产品'
};
function dataChipHtml(key, label) {
  const active = _dataFilters[key] ? 'data-chip-active' : '';
  return `<button class="data-chip ${active}" data-filter-key="${key}" data-on-click="dataToggleFilter" data-args='${_dataArgs(key)}' data-tip="${escHtml(DATA_CHIP_TIPS[key]||label)}" aria-pressed="${_dataFilters[key]?'true':'false'}">${label}</button>`;
}

function _dataSearchPlaceholder(){
  const label={ description:'描述', product_name:'产品名', version_branch:'版本号', file_name:'文件名', package_type:'包类型' }[_dataSearchField] || '描述';
  return `在「${label}」中搜索…`;
}

function dataSearchFieldChange() {
  const sel = document.getElementById('dataSearchField');
  if (!sel) return;
  _dataSearchField = sel.value;
  const inp = document.getElementById('dataSearch');
  if (inp) inp.placeholder = _dataSearchPlaceholder();
  // 字段切换 → 立即重新匹配 (用现有 query)
  if (_dataQuery) {
    dataSearch(_dataQuery);
  }
}

function dataResetFilters(){
  ['has_new','has_rb','empty'].forEach(k=>{_dataFilters[k]=false;});
  _dataFilters.urgency='';
  _dataQuery='';
  _dataSearchHitIds=null;
  _dataSearchSnapChains=null;
  _dataTreeQuery = '';
  if (_dataTreeSearchTimer) { clearTimeout(_dataTreeSearchTimer); _dataTreeSearchTimer = null; }
  const _tq = document.getElementById('dataTreeSearch'); if (_tq) _tq.value = '';
  const inp=document.getElementById('dataSearch');if(inp)inp.value='';
  const u=document.getElementById('dataUrgencyFilter');if(u)u.value='';
  const clear=document.querySelector('.data-search-clear');if(clear)clear.remove();
  dataClearFilter();
}

function dataSearch(v) {
  _dataQuery = v.trim();
  _dataPage = 1;
  const _searchWrap=document.querySelector('.data-search-wrap');
  if(_searchWrap){
    const _clear=_searchWrap.querySelector('.data-search-clear');
    if(_dataQuery&&!_clear){
      const _s=document.createElement('span');
      _s.className='data-search-clear';
      _s.setAttribute('data-on-click','dataSearch');
      _s.setAttribute('data-args','[""]');
      _s.textContent='×';
      _searchWrap.appendChild(_s);
    }else if(!_dataQuery&&_clear)_clear.remove();
  }
  if (!_dataQuery || _dataQuery.length < 2) {
    _dataSearchHitIds = null;  // 清空: 进入本地匹配模式
    dataRenderLeft();
    dataRenderRight();
    return;
  }
  // 2026-08-21: 所有字段都走后端 /api/latest/search,统一获取每条 hit 的 chains
  // (解决 chain 共享 URL 搜索漏命中问题)。后端已为每个 ALLOWED_SEARCH_FIELDS
  // 实现对应 SQL 分支:description, product_name, version_branch,
  // package_type, file_name, all。
  _dataSearchHitIds = null;
  _dataSearchSnapChains = null;
  dataRenderLeft();
  dataRenderRight();
  const field = _dataSearchField || 'description';
  api('/latest/search?q=' + encodeURIComponent(_dataQuery) + '&field=' + encodeURIComponent(field) + '&limit=200')
    .then(r => {
      const hits = (r.data && r.data.snapshots) || [];
      // 仅在用户没改 query 时覆盖
      if (_dataQuery === v.trim()) {
        _dataSearchHitIds = new Set(hits.map(h => h.id));
        // 2026-08-21: 缓存每条 hit 的 chains 列表,dataBuildFeed 用它按 chain 展开 N 行
        const chainsBySnap = new Map();
        for (const h of hits) {
          if (Array.isArray(h.chains) && h.chains.length > 0) {
            chainsBySnap.set(h.id, h.chains);
          }
        }
        _dataSearchSnapChains = chainsBySnap;
        dataRenderLeft();
        dataRenderRight();
      }
    })
    .catch(() => {
      _dataSearchHitIds = null;
      _dataSearchSnapChains = null;
    });
}

// Debounce wrapper: 输入时延迟 250ms 才调 dataSearch,
// 避免每个按键都 re-render 80 个 card + 2200 行 feed row。
// 2026-07-28: 用户原始问题 - 输入搜索框时实时渲染 2200+ 行 feed,卡顿。
// fix(P0-C): 输入框 oninput 加 250ms debounce。
// clear (×) 按钮保持 immediate 调用 dataSearch('') — 用户期望即时响应。
let _dataSearchTimer = null;
function dataSearchDebounced(v) {
  if (_dataSearchTimer) clearTimeout(_dataSearchTimer);
  _dataSearchTimer = setTimeout(() => {
    _dataSearchTimer = null;
    dataSearch(v);
  }, 250);
}

function dataToggleFilter(key) {
  // 互斥单选 (radio-style toggle): 点击同一 key (已开) → 关掉,显示所有产品;
  // 点击另一个 key → 关掉其他 chip,只开这个。
  // 2026-07-28: 修复 3-chip AND 累积导致"未找到匹配条件的产品"反模式
  // (用户原话:多点击恢复成初始状态/清空筛选)。3 chip 是 chip group,互斥。
  // urgency 由 dataUrgencyChange 单独处理。
  const wasOn = !!_dataFilters[key];
  // 先关所有 chip key
  ['has_new', 'has_rb', 'empty'].forEach(k => { _dataFilters[k] = false; });
  // 若之前是关的,这次打开;否则保持全关(显示所有)
  if (!wasOn) _dataFilters[key] = true;
  _dataPage = 1;
  dataRenderLeft();
  dataRenderRight();
}

function dataUrgencyChange(v) {
  _dataFilters.urgency = v;
  _dataPage = 1;
  dataRenderLeft();
  dataRenderRight();
}

function dataSourceFlags(src) {
  const snaps = src.snapshots || [];
  const hasRb = snaps.some(s => s.status === 'withdrawn');
  // hasNew: 有 active 且未推送过(delivery_log 没有 sent 记录)的快照
  const hasNew = snaps.some(s => s.status === 'active' && !s.last_delivered_at);
  const isEmpty = snaps.length === 0;
  // freshness: newest published_at among all snapshots
  let freshness = 'idle'; // 'new' ≤30d, 'lowfreq' 31-365d, 'idle' >365d 或无 published_at
  let latestPublishedTs = 0; // 0 = 从未发布过包,排到末尾
  if (!isEmpty) {
    const now = Date.now();
    latestPublishedTs = snaps.reduce((max, s) => {
      if (!s.published_at) return max;
      const t = new Date(s.published_at).getTime();
      return t > max ? t : max;
    }, 0);
    if (latestPublishedTs > 0) {
      const days = (now - latestPublishedTs) / 86400000;
      if (days <= 30) freshness = 'new';
      else if (days <= 365) freshness = 'lowfreq';
    }
  }
  return { hasRb, hasNew, freshness, isEmpty, latestPublishedTs };
}

function dataFilteredSources() {
  return Object.entries(_dataAll).filter(([sid, src]) => {
    if (!src.is_active) return false;
    if (_dataQuery) {
      const q = _dataQuery.toLowerCase();
      // 2026-08-21: 所有字段搜索都走后端 /api/latest/search,统一通过
      // _dataSearchHitIds 判断 src 下是否有 snap 命中。
      // 1) srcHasHit:src.snapshots 中任一在 _dataSearchHitIds 集合里
      // 2) nameMatch:产品名匹配 (产品名不依赖后端搜索)
      // 任一为真就保留 src。
      if (_dataSearchHitIds) {
        const srcHasHit = (src.snapshots || []).some(s => _dataSearchHitIds.has(s.id));
        const nameMatch = (src.display_name || src.name || '').toLowerCase().includes(q);
        if (!nameMatch && !srcHasHit) return false;
      } else {
        // 后端 search 还没返回 (异步),先按 file_name 粗略匹配,避免空挡
        // 这是 search 后端返回前的 fallback。
        const matchSnap = (s) => (s.file_name || '').toLowerCase().includes(q);
        const nameMatch = (src.display_name || src.name || '').toLowerCase().includes(q);
        const verMatch = (src.snapshots || []).some(matchSnap);
        if (!nameMatch && !verMatch) return false;
      }
    }
    const { hasRb, freshness, isEmpty } = dataSourceFlags(src);
    if (_dataFilters.has_new && freshness !== 'new') return false;
    if (_dataFilters.has_rb && !hasRb) return false;
    if (_dataFilters.empty && !isEmpty) return false;
    if (_dataFilters.urgency) {
      const matchUrg = (src.snapshots || []).some(s => s.urgency === _dataFilters.urgency && s.status === 'active');
      if (!matchUrg) return false;
    }
    return true;
  });
}

function dataSortedSources(filt) {
  // 主排序:最近发布过更新的产品在前(latestPublishedTs 倒序)
  // 0 = 从未发布过包 → 排到末尾(其他产品之后)
  // 次排序:有未推送(hasNew)在前 → 含撤回(hasRb)在前
  return filt.sort(([sid, a], [sid2, b]) => {
    const fa = dataSourceFlags(a), fb = dataSourceFlags(b);
    const aHas = fa.latestPublishedTs > 0;
    const bHas = fb.latestPublishedTs > 0;
    if (aHas !== bHas) return aHas ? -1 : 1;
    if (fa.latestPublishedTs !== fb.latestPublishedTs) return fb.latestPublishedTs - fa.latestPublishedTs;
    if (fa.hasNew !== fb.hasNew) return fa.hasNew ? -1 : 1;
    if (fa.hasRb !== fb.hasRb) return fa.hasRb ? -1 : 1;
    return 0;
  });
}

// ── Left panel: multi-level directory tree ──
// Builds from paths.chain: 产品 → 子分类 → 版本 → 包类型
// ── Data Render (single-column product cards with multi-level tree) ──
// Fallback: render flat version list when no paths data
// ── 快照状态 badge helper ──
// active → 🆕最新包(绿)
// withdrawn → ↩已撤回(红 + 删除线)
// superseded → ⊘已替代(灰)
function statusBadge(status) {
  if (status === 'withdrawn')  return '<span class="badge badge-err badge-xs">↩已撤回</span>';
  if (status === 'superseded') return '<span class="badge badge-grey badge-xs">⊘已替代</span>';
  return '<span class="badge badge-ok badge-xs">🆕最新包</span>';
}
// 右侧列表：紧急度用「圆点 + 文字」替代彩色徽标与 emoji；状态仅异常时用徽标，常态弱化为文字
function _urgencyHtml(u) {
  if (u === 'critical') return '<span class="feed-urg feed-urg-critical"><span class="feed-urg-dot"></span>高危</span>';
  if (u === 'high') return '<span class="feed-urg feed-urg-high"><span class="feed-urg-dot"></span>中危</span>';
  if (u === 'normal') return '<span class="feed-urg feed-urg-normal"><span class="feed-urg-dot"></span>常规</span>';
  return '<span class="muted-11">—</span>';
}
function _rowStatusHtml(status) {
  if (status === 'withdrawn') return '<span class="feed-st feed-st-rb">已撤回</span>';
  if (status === 'superseded') return '<span class="feed-st feed-st-old">已替代</span>';
  return '<span class="feed-st feed-st-cur">最新</span>';
}
// 是否是已撤回/已替代的旧包(用于视觉弱化)
function isOldSnapshot(s) {
  return s && (s.status === 'withdrawn' || s.status === 'superseded');
}

// Detect if a subscription chain is still present in the vendor package_type.paths.
// Used to flag rules whose chains went stale after a re-discovery trimmed
// redundant ser_c_b_tit segments (commit 8c41709) or vendor-side structure changes.
// Returns true when the chain no longer matches any current path:
//   - leaf: requires exact chain match in vendor paths
//   - subtree: requires at least one path whose chain starts with this chain
// Also returns true when the product name in chain[0] is no longer registered.
function isChainStale(chain, match) {
  if (!Array.isArray(chain) || chain.length === 0) return false;
  const cacheKey = JSON.stringify(chain) + '|' + (match || 'leaf');
  if (cacheKey in _chainStaleCache) return _chainStaleCache[cacheKey];
  const sid = _nameToSid[chain[0]];
  if (!sid) return _chainStaleCache[cacheKey] = true;
  const paths = (_dataAll[sid] && _dataAll[sid].package_type && _dataAll[sid].package_type.paths) || [];
  if (paths.length === 0) return _chainStaleCache[cacheKey] = true;
  let stale;
  if (match === 'subtree') {
    const prefixLen = chain.length;
    stale = !paths.some(p => Array.isArray(p.chain) && p.chain.length >= prefixLen
      && p.chain.slice(0, prefixLen).every((seg, i) => seg === chain[i]));
  } else {
    const exact = JSON.stringify(chain);
    stale = !paths.some(p => Array.isArray(p.chain) && JSON.stringify(p.chain) === exact);
  }
  return _chainStaleCache[cacheKey] = stale;
}

// Diagnose why a subscription chain is stale; returns user-facing explanation
// suitable for a tooltip. Three failure modes:
//   1. product not found (renamed/deleted)
//   2. product has no discovered paths yet
//   3. chain text no longer matches any vendor path (vendor changed, or our
//      8c41709 trim removed redundant ser_c_b_tit middle layers)
function _diagnoseChainStale(chain, match) {
  if (!Array.isArray(chain) || chain.length === 0) {
    return '订阅路径为空';
  }
  const sid = _nameToSid[chain[0]];
  if (!sid) {
    return `订阅的产品「${chain[0]}」已不存在或已禁用，无法匹配任何快照。请编辑订阅重新选择产品。`;
  }
  const paths = (_dataAll[sid] && _dataAll[sid].package_type && _dataAll[sid].package_type.paths) || [];
  if (paths.length === 0) {
    return `产品「${chain[0]}」当前还没有可采集的包路径（可能尚未完成包类型发现），无法匹配订阅。请先完成发现后再编辑订阅。`;
  }
  const modeLabel = match === 'subtree' ? '子树（前缀）' : '精确（整条）';
  const chainStr = chain.join(' › ');
  // Show sibling paths under the same section (chain[1]) so user can pick a
  // replacement without opening the discovery tree.
  const sameSection = paths.filter(p => Array.isArray(p.chain)
    && p.chain[0] === chain[0] && p.chain[1] === chain[1]);
  if (sameSection.length === 0) {
    return `订阅路径已失效（${modeLabel}匹配）\n\n订阅路径：${chainStr}\n\n产品「${chain[0]}」下当前没有任何以「${chain[1] || ''}」开头的路径。可能原因：产品分组结构已变更（如新增/删除/重命名，或系统升级砍掉了冗余的 ser_c_b_tit 中间层）。\n\n请编辑订阅重新选择路径。`;
  }
  const sample = sameSection.slice(0, 3).map(p => '• ' + p.chain.join(' › ')).join('\n');
  const more = sameSection.length > 3 ? `\n… 共 ${sameSection.length} 条` : '';
  return `订阅路径已失效（${modeLabel}匹配）\n\n订阅路径：${chainStr}\n\n产品「${chain[0]}」的「${chain[1]}」分组下当前存在的路径为：\n${sample}${more}\n\n请编辑订阅,从上述路径中重新选择。`;
}

// Red ⚠ badge shown on stale-chain pills; tooltip explains the cause.
function chainWarnBadge(chain, match) {
  const tip = _diagnoseChainStale(chain, match);
  return `<span class="chain-stale-warn text-danger fw700 cursor-help fs13 shrink0 ml2" data-tip="${escHtml(tip)}">⚠️</span>`;
}

function buildFlatVerTreeHtml(snapshots) {
  const MAP = { sys: '系统', rule: '规则', nti: '威胁情报', av: '病毒库', apprule: '应用规则', url: 'URL库', wcs: '恶意站点', judge: '研判', geo: '地理库', interface: '接口', special: '特殊', other: '其他', merge: '合并', client: '客户端', av_stream: '流式病毒库', test: '测试', engine: '引擎' };
  if (!snapshots || snapshots.length === 0) return '<div class="muted-12 p8">暂无数据</div>';
  const byVer = {};
  // 2026-08-08: 用 _dataSelectedChain 派生 group key,不读 snap.version_branch。
  // 路径不空(走 buildFlatVerTreeHtml 通常意味着 paths 空)时 — group key 只能是
  // snap 行字段,但推送按钮显示用 _dataSelectedChain 的 chain[-2](fallback)。
  snapshots.forEach(s => {
    // 优先用 _dataSelectedChain[-2] (用户点的 chain 的版本层),fallback 到 s.version_branch
    const v = (_dataSelectedChain && _dataSelectedChain.length >= 2)
      ? _dataSelectedChain[_dataSelectedChain.length - 2]
      : (s.version_branch || '?');
    if (!byVer[v]) byVer[v] = [];
    byVer[v].push(s);
  });
  const vers = Object.keys(byVer).sort((a, b) => {
    const na = parseFloat(a), nb = parseFloat(b);
    if (!isNaN(na) && !isNaN(nb)) return nb - na;
    return b.localeCompare(a, 'zh');
  });

  // 用于推送按钮 — 从 _dataSelectedChain 派生
  const pushVer = (_dataSelectedChain && _dataSelectedChain.length >= 2)
    ? _dataSelectedChain[_dataSelectedChain.length - 2] : '';
  const pushPkg = (_dataSelectedChain && _dataSelectedChain.length > 0)
    ? _dataSelectedChain[_dataSelectedChain.length - 1] : '';
  let html = '';
  vers.forEach(ver => {
    const snaps = byVer[ver];
    const blockId = 'fv_' + ver.replace(/\W/g, '_');
    const isRb = snaps.some(s => s.status === 'withdrawn');
    const badge = isRb ? ' <span class="danger-10">↩</span>' : '';
    const freshSnap = snaps.reduce((latest, s) => {
      if (!s.published_at) return latest;
      const t = new Date(s.published_at).getTime();
      const lt = latest ? new Date(latest).getTime() : 0;
      return t > lt ? s.published_at : latest;
    }, null);
    const now = Date.now();
    let freshBadge = '';
    if (freshSnap) {
      const days = (now - new Date(freshSnap).getTime()) / 86400000;
      if (days <= 30) freshBadge = ' <span class="success-10" data-tip="活跃：该版本近 30 天内有发布">活跃</span>';
      else if (days <= 365) freshBadge = ' <span class="text-warn fs10" data-tip="低频：该版本 30 天～1 年内有发布">低频</span>';
      else freshBadge = ' <span class="disabled-10" data-tip="沉寂：该版本超过 1 年未发布">沉寂</span>';
    }
    const verLabel = escHtml(ver) + badge + freshBadge;
    html += `<div class="ver-bar mb4" data-on-click="verBarToggle" data-args='${_dataArgs('$el', blockId)}'>
      <span class="tree-arrow mr4">&#9656;</span>
      <span class="fw600 fs13">${verLabel}</span>
      <span class="ml-auto muted-11">${snaps.length} 个包</span>
    </div>`;
    // Build snapshot table
    let tbl = `<div id="${blockId}" class="hidden ver-block">`;
    snaps.forEach(s => {
      const sz = s.file_size > 1048576 ? (s.file_size / 1048576).toFixed(1) + 'M' : (s.file_size / 1024).toFixed(0) + 'K';
      const did = 'dd_v_' + s.id;
      const isRb = s.status === 'withdrawn';
      const isOld = isOldSnapshot(s);
      const pkgTypeBadge = `<span class="badge pkg-type-badge">${MAP[s.package_type] || s.package_type || ''}</span>`;
      const statusBadges = statusBadge(s.status) + (s.status === 'active' && !s.last_delivered_at ? ' <span class="badge badge-blue badge-xs">未推送</span>' : '');
      tbl += `<div class="snap-row${isRb ? ' snap-row-rb' : isOld ? ' snap-row-old' : ''}" data-on-click="_toggleByIdClass" data-args='${_dataArgs(did, 'hidden')}'>
        ${pkgTypeBadge}
        ${statusBadges}
        <span class="text-primary flex-1 ellipsis" data-tip="${escHtml(s.file_name || '')}">${escHtml(s.file_name || '')}</span>
        <span class="muted-11">${fmtTZ(s.last_seen_at, true)}</span>
        <span class="muted-11">${sz}</span>
        <span class="badge badge-${s.urgency === 'critical' ? 'err' : s.urgency === 'high' ? 'warn' : 'ok'} badge-xs">${escHtml(s.urgency || '')}</span>
        <button class="btn btn-xs btn-soft-success" data-on-click="showPushModal" data-stop data-args='${_dataArgs(s.id, s.product_name, pushVer, pushPkg)}'>推送</button>
      </div>
      <div id="${did}" class="hidden indent-row">
        <div class="net-summary">
          <b>文件:</b><span class="mono">${escHtml(s.file_name || '')}</span>
          <b>版本:</b><span>${escHtml(s.package_version || '')}</span>
          <b>MD5:</b><span class="mono">${escHtml(s.md5_hash || '')}</span>
          <b>大小:</b><span>${sz}</span>
          ${s.min_sys_version ? `<b>依赖:</b><span>≥ ${escHtml(s.min_sys_version)}</span>` : ''}
          ${s.published_at ? `<b>发布:</b><span>${fmtTZ(s.published_at, true)}</span>` : ''}
          ${s.source_url ? `<b>详情:</b><span><a href="${vendorBase()}${escHtml(s.source_url)}" target="_blank">绿盟更新页</a></span>` : ''}
          ${s.download_id ? `<b>下载:</b><span><a href="${vendorBase()}/update/downloads/id/${escHtml(s.download_id)}" target="_blank">downloads/id/${escHtml(s.download_id)}</a></span>` : ''}
        </div>${s.description_raw ? `<div class="desc-box mt8">${escHtml(s.description_raw.substring(0, 1200))}</div>` : ''}
      </div>`;
    });
    tbl += '</div>';
    html += tbl;
  });
  return html;
}

function verBarToggle(el, blockId) {
  const block = document.getElementById(blockId);
  if (!block) return;
  const hidden = block.classList.contains('hidden');
  block.classList.toggle('hidden', !hidden);
  const arrow = el.querySelector('.tree-arrow');
  if (arrow) arrow.innerHTML = hidden ? '&#9662;' : '&#9656;';
}

// 单产品树内容按需生成（卡片首次展开时才构建）。
// 进入采集数据页时为 80+ 个产品预先构建全部树/DOM（~1MB HTML、1 万+ 节点）是首屏卡顿主因。
function _dataTreeHtmlForSid(sid) {
  const src = _dataAll[sid];
  if (!src) return '';
  // Build snapshots_map (URL -> snapshot[]) for buildDataTreeHtml
  if (!src.snapshots_map) {
    src.snapshots_map = {};
    const BASE_URL = vendorBase();
    (src.snapshots || []).forEach(s => {
      if (s.source_url) {
        // Strip BASE_URL origin so key matches tree node __pathId (relative path)
        const urlKey = s.source_url.startsWith(BASE_URL)
          ? s.source_url.slice(BASE_URL.length)
          : s.source_url;
        if (!src.snapshots_map[urlKey]) src.snapshots_map[urlKey] = [];
        src.snapshots_map[urlKey].push(s);
      }
    });
  }
  const pt = src.package_type || {};
  const paths = pt.paths || [];
  if (!paths.length) {
    // Fallback: no paths → render flat version list (old behavior)
    return buildFlatVerTreeHtml(src.snapshots || []);
  }
  return buildDataTreeHtml(pt, src.snapshots_map, typeCN, src.ver_type_map || {}, src.name || '', sid);
}

// 展开卡片时确保树内容已填充（重复调用无副作用）
function _dataEnsureTree(cardBody) {
  if (!cardBody) return;
  const treeEl = cardBody.querySelector('[data-tree-sid]');
  if (!treeEl || treeEl.innerHTML) return;
  const sid = treeEl.getAttribute('data-tree-sid');
  if (sid != null) {
    treeEl.innerHTML = _dataTreeHtmlForSid(sid);
    _dataFitLeftWidth();
  }
}

// 左侧产品树宽度自适应：按当前可见的最长路径（含缩进与右侧徽标）按需撑开，
// 默认 240px，上限为视口 32% / 440px，既不截断路径又尽量少占右侧表格空间。
let _dataFitRaf = 0;
function _dataFitLeftWidth(){
  if (_dataFitRaf) return;
  _dataFitRaf = requestAnimationFrame(() => {
    _dataFitRaf = 0;
    const layout = document.querySelector('.data-layout');
    const panel = document.getElementById('dataLeft');
    const body = document.getElementById('dataLeftBody');
    if (!layout || !panel || !body) return;
    if (window.innerWidth <= 900 || layout.classList.contains('data-left-collapsed')) return;
    layout.style.setProperty('--data-left-width', '240px');
    const panelW = panel.getBoundingClientRect().width;
    let grow = 0;
    body.querySelectorAll('.data-prod-hd, .tree-row').forEach(row => {
      if (!row.offsetParent) return;
      const name = row.querySelector('.tree-name, .data-prod-name');
      if (!name) return;
      const delta = name.scrollWidth - name.clientWidth;
      if (delta > grow) grow = delta;
    });
    const max = Math.min(440, Math.round(window.innerWidth * 0.32));
    const width = Math.max(240, Math.min(max, Math.ceil(panelW + grow)));
    layout.style.setProperty('--data-left-width', width + 'px');
  });
}
if (!window._dataFitBound && typeof window.addEventListener === 'function'){
  window._dataFitBound = true;
  window.addEventListener('resize', _dataFitLeftWidth);
}

function dataRenderLeft() {
  const allFilt = dataFilteredSources();
  const sorted = dataSortedSources(allFilt.slice());
  const q = _dataTreeQuery.toLowerCase();
  const pageSlice = q ? sorted.filter(([sid, src]) => _dataSourceMatchesTreeQuery(src, q)) : sorted;

  // Update filter chip active states
  document.querySelectorAll('.data-chip').forEach(c => {
    const key = c.getAttribute('data-filter-key');
    if (key != null) c.classList.toggle('data-chip-active', !!_dataFilters[key]);
  });

  const countEl = document.getElementById('dataLeftCount');
  if (countEl) countEl.textContent = q ? `${pageSlice.length}/${sorted.length}` : String(sorted.length);

  const bodyEl = document.getElementById('dataLeftBody') || document.getElementById('dataLeft');
  if (!bodyEl) return;

  if (pageSlice.length === 0) {
    bodyEl.innerHTML = `<div class="data-left-empty">${emptyStateHtml('search', '没有匹配的产品', q ? '换个关键词，或重置筛选条件后重试' : '当前筛选条件下没有产品，可重置筛选查看全部', '<button class="btn btn-xs btn-outline" data-on-click="dataResetFilters">重置筛选</button>')}</div>`;
    _dataFitLeftWidth();
    return;
  }

  // Build all product cards (树内容懒渲染，展开时由 _dataEnsureTree 填充)
  let html = '';
  pageSlice.forEach(([sid, src]) => {
    const { freshness } = dataSourceFlags(src);
    const freshTip = freshness === 'new' ? '活跃：近 30 天内发布过升级包'
      : (freshness === 'lowfreq' ? '低频：30 天～1 年内发布过升级包' : '沉寂：超过 1 年未发布或暂无数据');
    const cardId = 'dpc_' + sid;
    const treeBodyId = cardId + '_body';
    const prodName = src.display_name || src.name || String(sid);
    const isSel = _dataSelectedSid != null && String(_dataSelectedSid) === String(sid);
    html += `<div class="card data-prod${isSel ? ' card-selected' : ''}" id="${cardId}">
      <div class="card-hd data-prod-hd pointer" data-action="cardToggle" data-body-id="${treeBodyId}">
        <span class="data-prod-dot data-prod-dot-${freshness}" data-tip="${freshTip}"></span>
        <span class="flex-1 min-w0 ellipsis data-prod-name" data-tip="${escHtml(prodName)}">${escHtml(prodName)}</span>
      </div>
      <div class="card-bd pt0 data-prod-bd hidden" id="${treeBodyId}">
        <div class="py8-4" id="${cardId}_tree" data-tree-sid="${escHtml(String(sid))}"></div>
      </div>
    </div>`;
  });

  bodyEl.innerHTML = html;
  if (_dataTreeQuery) _dataApplyTreeSearch();
  _dataFitLeftWidth();
}

// 树内筛选：命中较少时自动展开并高亮匹配节点；命中过多只保留产品列表，避免批量建树卡顿
function _dataApplyTreeSearch() {
  const q = _dataTreeQuery.toLowerCase();
  const body = document.getElementById('dataLeftBody');
  if (!q || !body) return;
  const cards = body.querySelectorAll('.data-prod');
  if (!cards.length || cards.length > 15) return;
  let firstHit = null;
  cards.forEach(card => {
    const bd = card.querySelector('.data-prod-bd');
    if (!bd) return;
    _dataEnsureTree(bd);
    bd.classList.remove('hidden');
    const arrow = card.querySelector('.tree-arrow');
    if (arrow) arrow.innerHTML = '&#9662;';
    bd.querySelectorAll('.tree-node').forEach(node => {
      const nm = node.querySelector('.tree-name');
      const txt = nm ? nm.textContent : '';
      if (!txt.toLowerCase().includes(q)) return;
      node.classList.add('tree-match');
      if (!firstHit) firstHit = node;
      let parent = node.parentElement;
      while (parent && !parent.classList.contains('card-bd')) {
        if (parent.classList.contains('tree-children') && parent.classList.contains('hidden')) {
          parent.classList.remove('hidden');
          const ar = parent.previousElementSibling && parent.previousElementSibling.querySelector('.tree-arrow, .tree-toggle');
          if (ar) ar.innerHTML = '&#9662;';
        }
        parent = parent.parentElement;
      }
    });
  });
  if (firstHit) firstHit.scrollIntoView({ block: 'nearest' });
  _dataFitLeftWidth();
}

// ── Tree toggle (inline onclick) ──
// Two callers:
//   1. User clicks arrow: treeToggleById(childId, thisArrowSpan)
//   2. Programmatic: treeToggleById(childId) — no arrowEl, must look it up
//
// Note: data-target="childId" is set on the <span class="tree-children"> itself
// (NOT on the arrow span), so a querySelector fallback would return the
// children div — not a tree-node ancestor. We resolve the tree-node via the
// arrow when available, otherwise via children.previousElementSibling.
function treeToggleById(childrenId, arrowEl) {
  if (!childrenId) return;
  let treeNode = null;
  if (arrowEl && arrowEl.closest) {
    treeNode = arrowEl.closest('.tree-node');
  }
  if (!treeNode) {
    const children = document.getElementById(childrenId);
    if (children && children.previousElementSibling && children.previousElementSibling.classList.contains('tree-node')) {
      treeNode = children.previousElementSibling;
    }
  }
  if (!treeNode) return;
  const children = treeNode.nextElementSibling;
  if (!children || !children.classList.contains('tree-children')) return;
  // Find the arrow inside this tree-node to update its glyph
  const arrow = treeNode.querySelector('span[data-toggle-arrow], .tree-arrow, .tree-toggle');
  const isHidden = children.classList.contains('hidden');
  children.classList.toggle('hidden', !isHidden);
  if (arrow) arrow.innerHTML = isHidden ? '&#9662;' : '&#9656;';
  if (children._wasHidden === undefined) children._wasHidden = isHidden;
  _dataFitLeftWidth();
}

// Card product toggle (body id string, not element reference)
function productCardToggle(bodyId) {
  if (!bodyId) return;
  var target = document.getElementById(bodyId);
  if (!target) return;
  var isOpen = !target.classList.contains('hidden');
  // isOpen 为切换前状态（false=当前折叠）。折叠→展开时同步填充该产品的树内容（懒渲染）
  if (!isOpen) _dataEnsureTree(target);
  target.classList.toggle('hidden', isOpen);
  var card = target.closest('.card');
  if (!card) return;
  var hd = card.querySelector('.card-hd');
  if (!hd) return;
  var arrow = hd.querySelector('.tree-arrow');
  if (arrow) arrow.innerHTML = isOpen ? '&#9656;' : '&#9662;';
  _dataFitLeftWidth();
}

let _lastSelectedNode = null; // track last clicked tree node for toggle-off

function dataTreeNodeClick(sid, chain, url, isLeaf, snapIds, node, verHint, pkgHint, pathId) {
  // Toggle off 同一 node: 直接 return, 不做任何操作。
  //
  // 2026-07-29: 用户原始反馈:
  //   "点同节点应该只是把节点下方的目录收起来, 不是整个产品一起收起"
  //   "链式状态退到上一层反模式让我没法识别当前选中的是哪一层"
  //
  // 改语义:
  //   - 折叠 children = 点击节点的箭头 (独立 span, 走 treeToggleById, 已存在)
  //   - 改变选中 = 点其他节点
  //   - 完全清空 = 点重置筛选按钮 (dataClearFilter, 在右 header)
  //
  // 点击同一节点 = 选中保持不变 (避免误触清空)
  if (_lastSelectedNode === node && _dataSelectedSid === sid) {
    // No-op: 保持当前选中, 不清空、不退 chain
    return;
  }

  // 切换节点：各节点自己的在线读取结果保留在 _dataOnlineCache 里，
  // 返回原节点（再次点选）仍显示其在线结果；只有点「返回本地数据」才清除。
  _dataOnline = _dataOnlineCache[_dataOnlineKey(sid, chain)] || null;
  _dataCmpReset();

  // Set selection
  _dataSelectedSid = sid;
  _dataSelectedChain = chain;
  _dataSelectedUrl = url || null;
  _dataSelectedNode = node; // 记下点击的 tree node,dataBuildFeed 从它收集 descendants URL
  _dataSelectedIsLeaf = isLeaf; // 最末级节点才提供「在线读取」入口
  // Backend path_id takes precedence over ver/pkg hints (the latter are
  // guessed by propagateHints and break when several chains share one URL).
  // For leaf nodes path_id is exact; for intermediate nodes fall back to
  // ver/pkg if no path_id was provided.
  if (pathId) {
    _dataSelectedPathId = pathId;
    _dataSelectedVerHint = null;
    _dataSelectedPkgHint = null;
  } else {
    _dataSelectedPathId = null;
    _dataSelectedVerHint = verHint || null;
    _dataSelectedPkgHint = pkgHint || null;
  }
  _lastSelectedNode = node;
  _dataFeedPage = 1;

  // Update visual selection highlight
  document.querySelectorAll('.tree-node-selected').forEach(el => el.classList.remove('tree-node-selected'));
  node.classList.add('tree-node-selected');
  _dataCloseLeftIfMobile();

  // Update card selected state
  document.querySelectorAll('.card-selected').forEach(el => el.classList.remove('card-selected'));
  var selectedCard = node.closest('.card');
  if (selectedCard) selectedCard.classList.add('card-selected');

  // Expand parent tree children (so selected node is visible)
  let parent = node.parentElement;
  while (parent && !parent.classList.contains('card-bd')) {
    if (parent.classList.contains('tree-children') && parent.classList.contains('hidden')) {
      parent.classList.remove('hidden');
      const arrow = parent.previousElementSibling?.querySelector('.tree-arrow, .tree-toggle');
      if (arrow) arrow.innerHTML = '&#9662;';
    }
    parent = parent.parentElement;
  }

  // Build _chainToUrlMap for dataBuildFeed filtering
  _chainToUrlMap = {};
  if (chain.length > 0) {
    const src = _dataAll[sid];
    if (src && src.package_type && src.package_type.paths) {
      src.package_type.paths.forEach(p => {
        if (p.url) {
          const key = sid + '|' + (p.chain || []).join('/');
          _chainToUrlMap[key] = p.url;
        }
      });
    }
  }

  // Re-render right panel immediately with current scheduler cache
  dataRenderRight();
  // Then refresh scheduler cache in background and re-render when API returns
  api('/settings/scheduler').then(r => {
    if (r.data?.scheduler) {
      _lastScheduler = r.data.scheduler;
      dataRenderRight();
    }
  });

  // If leaf node with snaps, auto-expand the LATEST snap row in right panel
  // (snaps already sorted by published_at DESC, so [0] is the most recent).
  // 2026-08-08: previously expanded every snap row in the leaf (snapIds.forEach),
  // which ended up toggling each in sequence and landing on the last one —
  // which is the OLDEST row, not the latest. Defaulting to latest.
  if (isLeaf && snapIds.length > 0) {
    setTimeout(() => {
      // snapIds[0] is the latest (snaps.map(s => s.id) preserves published_at DESC order)
      const firstId = snapIds[0];
      const row = document.getElementById('fr_' + String(firstId));
      if (row) dataRightToggleRow('fr_' + String(firstId));
    }, 30);
  }
}

function dataGoPage(p) {
  const filt = dataFilteredSources();
  const totalPages = Math.max(1, Math.ceil(filt.length / PAGE_SIZE));
  _dataPage = Math.min(Math.max(1, p), totalPages);
  dataRenderLeft();
  dataRenderRight();
}

// ── Right panel: latest feed ──
const FEED_PAGE_SIZE = 50;
let _dataFeedPage = 1;
let _feedPkgLimit = 3; // per (version+pkgtype) history limit, set from config
let _chainToUrlMap = {};

function dataBuildFeed() {
  const MAP = { sys: '系统', rule: '规则', nti: '威胁情报', av: '病毒库', apprule: '应用规则', url: 'URL库', wcs: '恶意站点', judge: '研判', geo: '地理库', interface: '接口', special: '特殊', other: '其他', merge: '合并', client: '客户端', av_stream: '流式病毒库', test: '测试', engine: '引擎' };

  let sources = dataFilteredSources();
  if (_dataSelectedSid) {
    const src = _dataAll[_dataSelectedSid];
    sources = src ? [[_dataSelectedSid, src]] : [];
  }

  // Determine if this is a leaf or intermediate node click with hints/path_id for filtering.
  // Path_id (preferred) takes precedence over ver/pkg hints. For leaf nodes
  // (isLeaf=true → _dataSelectedUrl is set), isHintClick MUST be true so the
  // exact path_id filter runs; otherwise all snaps sharing the leaf URL leak
  // through and wrong-chain rows appear in the feed.
  const isHintClick = (
    !!_dataSelectedPathId || _dataSelectedVerHint || _dataSelectedPkgHint
  );

  const rows = [];
  sources.forEach(([sid, src]) => {
    const snaps = src.snapshots || [];
    const byKey = {};
    // Use cached urlChainMap from _srcUrlChainMap (built once in dataPage)
    const urlChainMap = _srcUrlChainMap[sid] || {};

    snaps.forEach(s => {
      // 基础状态过滤(has_new/has_rb/urgency)
      if (_dataFilters.has_new && (s.status !== 'active' || s.last_delivered_at)) return;
      if (_dataFilters.has_rb && s.status !== 'withdrawn') return;
      if (_dataFilters.urgency && (s.urgency !== _dataFilters.urgency || s.status !== 'active')) return;

      // 2026-08-08: snap 过滤:用 _dataSelectedChain 找 src.package_type.paths[] 子树
            // 的 url 集合(链前缀匹配),snap.source_url 必须在该集合内。
            // - leaf click: chain 长度 = path chain 全长 → 严格匹配 → 1 个 path
            // - 中间节点 click: chain 长度 < path chain 全长 → 前缀匹配 → 该节点
            //   子树所有 leaf 的 path
            // 数据来源:content_sources.package_type.paths[] (不读 snap 行)。
            if (_dataSelectedChain && _dataSelectedChain.length > 0) {
                const allPaths = (src.package_type && src.package_type.paths) || [];
                const selChain = _dataSelectedChain;
                const inSubtreeUrls = new Set();
                for (const p of allPaths) {
                  if (!Array.isArray(p.chain) || p.chain.length < selChain.length) continue;
                  let isPrefix = true;
                  for (let i = 0; i < selChain.length; i++) {
                    if (p.chain[i] !== selChain[i]) { isPrefix = false; break; }
                  }
                  if (isPrefix && p.url) {
                    const full = p.url.startsWith('http') ? p.url :
                      (vendorBase() + (p.url.startsWith('/') ? p.url : '/' + p.url));
                    inSubtreeUrls.add(full.replace(/\/+$/, ''));
                  }
                }
                if (inSubtreeUrls.size === 0) return;
                // 把 snap.source_url (相对路径) 展成 full URL
                const srcUrl = s.source_url || '';
                const snapFullUrl = srcUrl.startsWith('http')
                  ? srcUrl
                  : vendorBase() + (srcUrl.startsWith('/') ? srcUrl : '/' + srcUrl);
                const snapUrl = snapFullUrl.replace(/\/+$/, '');
                if (!inSubtreeUrls.has(snapUrl)) return;
            }
            // 2026-08-21: search 激活时,每条 hit 按其 chains 列表展开成 N 行(同物理文件 +
            // 多 chain 共享 URL 时,N = chains.length)。非 search 模式走原 path_id 分组。
            // - _dataSearchHitIds 是后端返回的 snap id 集合
            // - _dataSearchSnapChains 是 Map<snap_id, [chain, chain, ...]>,由
            //   dataSearch 的 .then 回调填充(从 /api/latest/search response 读
            //   hit.chains 字段)
            // - 有 _dataSearchHitIds 但 _dataSearchSnapChains 为空 (说明后端响应
            //   还在路上),保持单行模式不展开 — 避免异步 race
            if (_dataQuery && _dataSearchHitIds && _dataSearchSnapChains) {
              if (!_dataSearchHitIds.has(s.id)) return;  // 搜索未命中 → 过滤
              const snapChains = _dataSearchSnapChains.get(s.id);
              if (snapChains && snapChains.length > 0) {
                // 每条 chain 一行:用 snap_id + chain 索引做唯一 key(避免 path_id 重复)
                for (let i = 0; i < snapChains.length; i++) {
                  const k = s.path_id + '||chain||' + i;
                  if (!byKey[k]) byKey[k] = [];
                  // 用 s 的浅拷贝附带 _chain 字段,后续 Object.values 渲染用
                  byKey[k].push(Object.assign({}, s, { _chain: snapChains[i] }));
                }
                return;  // 已展开,跳过下面 path_id 分支
              }
            } else if (_dataQuery && _dataSearchHitIds) {
              // 后端响应还在路上:_dataSearchHitIds 已设但 _dataSearchSnapChains 还没
              // 此时仍按 path_id 分组(单行),不展开 — 异步数据一致
              if (!_dataSearchHitIds.has(s.id)) return;
            }
            // 左侧选中一个 source card (无 _dataSelectedChain):显示该 source 全量

            // Group by path_id (= MD5(url + chain)) instead of (version_branch, package_type).
            const k = s.path_id;
            if (!byKey[k]) byKey[k] = [];
            byKey[k].push(s);
        });
    // Sort + limit AFTER all snaps are collected (not per push)
    Object.entries(byKey).forEach(([k, snapList]) => {
      snapList.sort((a, b) => (b.published_at || '').localeCompare(a.published_at || ''));
      if (!isHintClick) {
        byKey[k] = snapList.slice(0, _feedPkgLimit);
      }
    });
    Object.values(byKey).forEach(snapList => snapList.forEach(s => {
      // Attach chain for chain display in row: prefer the path whose chain
      // 包含 _dataSelectedChain (用户点的 chain 是它前缀)。即 r._chain 反映用户
      // 选中的 chain 上下文。
      // - leaf click: _dataSelectedChain 是 leaf chain → 找精确 chain
      // - 中间节点 click: _dataSelectedChain 是中间 chain → 找 chain 前缀匹配
      //   (length >= _dataSelectedChain.length + first N match)
      // 这样多 chain 共享 URL 时,row 类型按用户选中的 chain 上下文显示。
      let _chain = null;
      const allPaths0 = (_dataAll[sid] && _dataAll[sid].package_type && _dataAll[sid].package_type.paths) || [];
      if (_dataSelectedChain && _dataSelectedChain.length > 0) {
        // 优先精确 chain length 匹配 (leaf)
        let matched = allPaths0.find(p =>
          Array.isArray(p.chain) &&
          p.chain.length === _dataSelectedChain.length &&
          p.chain.every((seg, i) => seg === _dataSelectedChain[i])
        );
        // fallback: chain prefix 匹配 (中间节点)
        if (!matched) {
          matched = allPaths0.find(p =>
            Array.isArray(p.chain) &&
            p.chain.length >= _dataSelectedChain.length &&
            p.chain.slice(0, _dataSelectedChain.length).every((seg, i) => seg === _dataSelectedChain[i])
          );
        }
        if (matched && matched.chain) _chain = matched.chain;
      }
      // fallback: path_id 反查 (URL-only, 多 chain 共享时取第一条 — 不准但兜底)
      if (!_chain && s.path_id) {
        const matched = allPaths0.find(p => p.path_id === s.path_id);
        if (matched && matched.chain) _chain = matched.chain;
      }
      if (!_chain && s.source_url) {
        const norm = ('/' + s.source_url).replace(/\/+$/, '');
        _chain = urlChainMap[norm] || null;
      }
      rows.push({ ...s, _sid: sid, _srcName: src.display_name || src.name, _chain });
    }));
  });

  rows.sort((a, b) => (b.published_at || '').localeCompare(a.published_at || ''));

  let filtered = rows;
  if (_dataQuery && !_dataSelectedPathId) {
    const q = _dataQuery.toLowerCase();
    const localMatch = r => {
      switch (_dataSearchField) {
        case 'product_name':   return (r._srcName || '').toLowerCase().includes(q);
        case 'version_branch': return (r.package_version || '').toLowerCase().includes(q);
        case 'file_name':      return (r.file_name || '').toLowerCase().includes(q);
        case 'package_type':   return (r.package_type || '').toLowerCase().includes(q);
        case 'description':
        default:
          // description: 后端走 /latest/search, 这里用 file_name 做 fallback (避免空显示)
          return (r.file_name || '').toLowerCase().includes(q);
      }
    };
    if (_dataSearchField === 'description' && _dataSearchHitIds) {
      // 后端已返回: 命中集合优先
      filtered = filtered.filter(r => _dataSearchHitIds.has(r.id));
    } else {
      // 其他字段/后端未回: 本地单字段匹配
      filtered = filtered.filter(localMatch);
    }
  }
  if (_dataFilters.urgency) {
    filtered = filtered.filter(r => r.urgency === _dataFilters.urgency && r.status === 'active');
  }
  return { rows: filtered, MAP };
}

// 右侧顶部上下文条：当前筛选路径、升级包数量、采集当前产品、清除选择/重置筛选、左树开关
function _renderDataCtx(total) {
  const el = document.getElementById('dataCtx');
  if (!el) return;
  const src = _dataSelectedSid ? _dataAll[_dataSelectedSid] : null;
  const prodName = src ? (src.display_name || src.name || String(_dataSelectedSid)) : '';
  const chain = Array.isArray(_dataSelectedChain) ? _dataSelectedChain : [];
  const treeBtn = `<button class="data-tree-toggle" data-on-click="dataToggleLeft" aria-expanded="${_dataTreeCollapsed ? 'false' : 'true'}" data-tip="展开 / 收起左侧产品树" aria-label="展开或收起产品树">${icon('folder')}<span>产品树</span></button>`;
  let pathHtml;
  if (_dataSelectedSid) {
    // 叶子 node.chain 首段即产品名（树渲染时省略了顶层产品节点），面包屑已单列产品名，避免重复一段
    const chainSegs = (chain.length && chain[0] === prodName) ? chain.slice(1) : chain;
    const segs = [`<span class="data-ctx-seg data-ctx-prod" data-tip="${escHtml(prodName)}">${escHtml(prodName)}</span>`];
    chainSegs.forEach(seg => {
      segs.push('<span class="data-ctx-sep" aria-hidden="true">›</span>');
      segs.push(`<span class="data-ctx-seg" data-tip="${escHtml(seg)}">${escHtml(seg)}</span>`);
    });
    const fullPath = [prodName, ...chainSegs].join(' › ');
    pathHtml = `<span class="data-ctx-path-wrap"><span class="data-ctx-path">${segs.join('')}</span>${_snapCopyBtn(fullPath, '当前路径', '复制当前路径')}</span>`;
  } else {
    pathHtml = `<span class="data-ctx-path"><span class="data-ctx-all">${icon('database')} 全部产品</span></span>`;
  }
  const hasFilter = !!(_dataQuery || _dataFilters.urgency || _dataFilters.has_new || _dataFilters.has_rb || _dataFilters.empty);
  let metaHtml = `<span class="data-ctx-count">${_dataOnline ? ((_dataOnline.items || []).length + ' 个升级包 · 在线') : (total + ' 个升级包')}</span>`;
  if (_dataSelectedSid) metaHtml += '<span class="data-ctx-tag">已选节点</span>';
  else if (!hasFilter && !_dataTreeQuery) metaHtml += '<span class="data-ctx-hint">在左侧选择产品 / 版本 / 包类型以缩小范围</span>';
  let actions = '';
  if (_dataSelectedSid && src) {
    const collectName = src.name || src.display_name || String(_dataSelectedSid);
    actions += `<button class="btn btn-xs btn-outline data-ctx-collect" data-on-click="dataCollectProduct" data-args='${_dataArgs(_dataSelectedSid, collectName)}' data-tip="立即采集当前产品（快速采集）">${icon('refresh')}采集此产品</button>`;
    if (_dataOnline) {
      actions += `<button class="btn btn-xs btn-primary data-ctx-online" data-on-click="dataOnlineBack" data-tip="返回本地采集数据视图">${icon('database')}返回本地数据</button>`;
      // 在线读取视图下对比始终可用（列表就在眼前）
      actions += `<button class="btn btn-xs btn-primary${_dataCmpMode ? ' cmp-mode-on' : ''} data-ctx-cmp" id="dataCmpModeBtn" data-on-click="dataCmpModeToggle" data-tip="进入对比模式：列表出现勾选框，最多选 8 个升级包并排对比描述信息">${icon('expand')}对比</button>`;
    } else if (_dataSelectedIsLeaf) {
      actions += `<button class="btn btn-xs btn-outline data-ctx-online" data-on-click="dataOnlineRead" data-tip="在线读取当前节点在绿盟站点上的全部升级包信息（名称 / 版本 / MD5 / 大小 / 描述 / 发布时间），不写入数据库">${icon('refresh')}在线读取</button>`;
      // 实心主色：这是整排按钮里唯一的蓝色，扫一眼就能找到
      actions += `<button class="btn btn-xs btn-primary${_dataCmpMode ? ' cmp-mode-on' : ''} data-ctx-cmp" id="dataCmpModeBtn" data-on-click="dataCmpModeToggle" data-tip="进入对比模式：列表出现勾选框，最多选 8 个升级包并排对比描述信息（在线读取 / 本地数据通用）">${icon('expand')}对比</button>`;
    } else {
      // 非最末级节点：按钮保留但禁用（功能可见、可发现），悬停说明原因
      actions += `<button class="btn btn-xs btn-outline btn-locked data-ctx-online" disabled data-on-click="dataOnlineRead" data-tip="在线读取只支持最末级节点（升级包列表）：请在左侧展开并选择具体的升级包节点">${icon('refresh')}在线读取</button>`;
      // 与「在线读取」同款逻辑：非最末级节点灰显不可点
      actions += `<button class="btn btn-xs btn-outline btn-locked data-ctx-cmp" id="dataCmpModeBtn" disabled data-on-click="dataCmpModeToggle" data-tip="对比只支持最末级节点（升级包列表）：请在左侧展开并选择具体的升级包节点">${icon('expand')}对比</button>`;
    }
    actions += `<button class="btn btn-xs btn-outline data-ctx-clear" data-on-click="dataClearFilter" data-tip="清除左侧选中节点，返回全部产品">清除选择</button>`;
  } else if (hasFilter || _dataTreeQuery) {
    actions += `<button class="btn btn-xs btn-outline data-ctx-clear" data-on-click="dataResetFilters" data-tip="清空搜索与所有筛选条件">重置筛选</button>`;
  }
  el.innerHTML = `${treeBtn}
    <div class="data-ctx-main">${pathHtml}<span class="data-ctx-meta">${metaHtml}</span></div>
    <div class="data-ctx-actions">${actions}</div>`;
}

// ── 在线读取模式：直接展示绿盟站点上的全部升级包（不写库）──────────────
function _dataFmtSize(n) {
  const v = Number(n) || 0;
  if (v >= 1073741824) return (v / 1073741824).toFixed(2) + ' GB';
  if (v >= 1048576) return (v / 1048576).toFixed(2) + ' MB';
  if (v >= 1024) return (v / 1024).toFixed(1) + ' KB';
  return v + ' B';
}

async function dataOnlineRead() {
  if (!_dataSelectedSid) { toast('请先在左侧选择一个产品', 'warn'); return; }
  if (!_dataSelectedIsLeaf) { toast('在线读取仅支持最末级节点，请在左侧选择具体的升级包列表节点', 'warn'); return; }
  const src = _dataAll[_dataSelectedSid];
  const name = src ? (src.display_name || src.name || String(_dataSelectedSid)) : String(_dataSelectedSid);
  toast(`正在在线读取「${name}」当前节点的升级包信息，可能需要数十秒…`, 'info');
  // 按选中节点的 chain 前缀过滤路径：最末级节点只读它自己的列表页
  const chainQ = '&chain=' + encodeURIComponent(JSON.stringify(_dataSelectedChain || []));
  const r = await api('/latest/online-packages?source_id=' + encodeURIComponent(_dataSelectedSid) + chainQ);
  if (r.code !== 0) { toast(r.message || '在线读取失败', 'error'); return; }
  const key = _dataOnlineKey(_dataSelectedSid, _dataSelectedChain);
  _dataOnline = Object.assign({}, r.data || {}, { _key: key });
  _dataOnlineCache[key] = _dataOnline;
  _dataCmpReset();
  const cacheKeys = Object.keys(_dataOnlineCache);
  if (cacheKeys.length > 30) delete _dataOnlineCache[cacheKeys[0]]; // FIFO 上限，避免无限增长
  dataRenderRight();
  const errN = (_dataOnline.errors || []).length;
  const cachedN = _dataOnline.cached_pages || 0;
  toast(`在线读取完成：共 ${(_dataOnline.items || []).length} 个升级包${errN ? `，${errN} 个页面读取失败` : ''}${cachedN ? `，${cachedN} 个页面内容无变化已复用缓存` : ''}`, errN ? 'warn' : 'success');
}

function dataOnlineBack() {
  if (_dataOnline && _dataOnline._key) delete _dataOnlineCache[_dataOnline._key]; // 点「返回」才清除该节点的在线结果
  _dataOnline = null;
  _dataCmpReset();
  dataRenderRight();
}

function dataRenderOnline() {
  const items = _dataOnline.items || [];
  const errs = _dataOnline.errors || [];
  _renderDataCtx(items.length);
  const cmpCol = _dataCmpMode
    ? '<div class="online-c-cmp"><input type="checkbox" class="online-cmp-cb" data-cmp-idx="-1" data-on-change="dataCmpAll" data-tip="全选前 4 个升级包加入对比"></div>'
    : '';
  const headHtml = `<div class="feed-hd online-hd">
    ${cmpCol}
    <div class="feed-cell online-c-name">名称</div>
    <div class="feed-cell online-c-ver">版本</div>
    <div class="feed-cell online-c-md5">MD5</div>
    <div class="feed-cell online-c-size">大小</div>
    <div class="feed-cell online-c-desc">描述</div>
    <div class="feed-cell online-c-time">发布时间</div>
    <div class="feed-cell online-c-dl">操作</div>
  </div>`;
  const rowsHtml = items.length ? items.map((it, i) => {
    const desc = String(it.description || '').replace(/\s+/g, ' ').trim();
    const time = String(it.published_at || '').replace('T', ' ').slice(0, 16);
    const dlHref = it.download_id ? (vendorBase() + '/update/downloads/id/' + encodeURIComponent(String(it.download_id))) : '';
    const dlBtn = dlHref
      ? `<a class="btn btn-xs feed-act feed-act-dl" href="${escHtml(dlHref)}" target="_blank" rel="noopener" download data-tip="从绿盟站点下载升级包文件">下载</a>`
      : '<span class="online-dl-none"></span>';
    return `<div class="online-row" id="onr_${i}" tabindex="0" role="button" aria-expanded="false" data-tip="点击查看完整详情">
      ${_dataCmpMode ? `<div class="online-c-cmp"><input type="checkbox" class="online-cmp-cb" data-cmp-idx="${i}" data-on-change="dataCmpToggle" data-args='${_dataArgs(i)}' ${_dataCmpSel.has(i) ? 'checked' : ''} data-tip="勾选 2-4 个升级包可并排对比描述信息"></div>` : ''}
      <div class="feed-cell online-c-name" data-tip="${escHtml(it.file_name)}">${escHtml(it.file_name)}</div>
      <div class="feed-cell online-c-ver">${escHtml(it.version || '')}</div>
      <div class="feed-cell online-c-md5" data-tip="${escHtml(it.md5 || '')}">${escHtml(it.md5 || '')}</div>
      <div class="feed-cell online-c-size">${escHtml(it.size ? _dataFmtSize(it.size) : '')}</div>
      <div class="feed-cell online-c-desc" data-tip="${escHtml(it.description || '')}">${escHtml(desc)}</div>
      <div class="feed-cell online-c-time">${escHtml(time)}</div>
      <div class="feed-cell online-c-dl nowrap">${dlBtn}</div>
    </div>`;
  }).join('') : emptyStateHtml('search', '站点上没有读取到升级包', '列表页可能为空或站点会话已失效，检查会话后可重新在线读取', '<button class="btn btn-xs btn-outline" data-on-click="dataOnlineBack">返回本地数据</button>');
  const errsHtml = errs.length ? `<div class="online-errors">${icon('alert')} ${errs.length} 个页面读取失败：${escHtml(errs[0])}${errs.length > 1 ? ` 等 ${errs.length} 项` : ''}</div>` : '';
  document.getElementById('dataRight').innerHTML = `${errsHtml}${_dataCmpBarHtml()}<div class="online-list">${headHtml}${rowsHtml}</div>`;
  document.getElementById('dataPager').innerHTML = '';
  _bindDataRowToggle(); // 在线行同样支持单击展开/收起详情
}

function dataRenderRight(sch, p, info) {
  if (_dataOnline) { dataRenderOnline(); return; }
  const { rows, MAP } = dataBuildFeed();
  const totalPages = Math.max(1, Math.ceil(rows.length / FEED_PAGE_SIZE));
  if (_dataFeedPage > totalPages) _dataFeedPage = totalPages;
  const page = _dataFeedPage;
  const start = (page - 1) * FEED_PAGE_SIZE;
  const pageSlice = rows.slice(start, start + FEED_PAGE_SIZE);
  _renderDataCtx(rows.length);

  if (rows.length === 0) {
    const _hasCond = !!(_dataQuery || _dataFilters.urgency || ['has_new','has_rb','empty'].some(k => _dataFilters[k]));
    const _emptyHtml = _hasCond
      ? emptyStateHtml('search','没有符合当前条件的升级包','可清空筛选条件或换一个关键词重新查找','<button class="btn btn-xs btn-primary" data-on-click="dataResetFilters">重置筛选</button>')
      : emptyStateHtml('database','当前节点暂无升级包','在左侧选择「产品 → 包类型节点」，点击「采集」获取升级包，再点击列表行查看详情','<button class="btn btn-xs btn-outline" data-on-click="dataClearFilter">返回全部产品</button>');
    document.getElementById('dataRight').innerHTML = _emptyHtml;
    document.getElementById('dataPager').innerHTML = '';
    return;
  }

  let html = `${_dataCmpBarHtml()}<div class="feed-list">
<div class="feed-hd">
  ${_dataCmpMode ? '<div class="online-c-cmp"><input type="checkbox" class="online-cmp-cb" data-cmp-idx="-1" data-on-change="dataCmpAll" data-tip="全选本页前 4 个升级包加入对比"></div>' : ''}
  <div class="feed-cell feed-arrow-hd feed-arrow-w"></div>
  <div class="feed-cell feed-c-type">类型</div>
  <div class="feed-cell feed-c-urg" data-tip="紧急程度根据描述关键词判定：高危=高危/严重/远程代码执行/紧急，中危=漏洞/绕过，常规=其他">紧急度</div>
  <div class="feed-cell feed-c-st">状态</div>
  <div class="feed-cell feed-c-prod">产品</div>
  <div class="feed-cell flex-1 min-w96 ellipsis feed-ver">版本</div>
  <div class="feed-cell flex-1 min-w140 ellipsis feed-file">文件</div>
  <div class="feed-cell feed-c-time">发布时间</div>
  <div class="feed-cell feed-c-act">操作</div>
</div>`;

  pageSlice.forEach(r => {
    // 2026-08-08: 类型/版本字段用 _dataSelectedChain (用户点的 chain) 派生。
    // 完全不读 snap.version_branch / snap.package_type。
    const chainPkg = (r._chain && r._chain.length > 0) ? r._chain[r._chain.length - 1] : '';
    const chainVer = (r._chain && r._chain.length >= 2) ? r._chain[r._chain.length - 2] : '';
    const typeLabel = MAP[chainPkg] || chainPkg || r.package_type || '';
    const isRb = r.status === 'withdrawn';
    const rowClass = isRb ? 'rollback' : '';
    const urgencyCell = _urgencyHtml(r.urgency);
    const rid = 'fr_' + r.id;
    const dlHref = r.download_id ? (vendorBase() + '/update/downloads/id/' + encodeURIComponent(String(r.download_id))) : '';
    html += `<div class="feed-row ${rowClass}" id="${rid}" data-sid="${escHtml(r._sid)}" data-id="${r.id}" data-snap-id="${r.id}" tabindex="0" aria-expanded="false">
  ${_dataCmpMode ? `<div class="online-c-cmp"><input type="checkbox" class="online-cmp-cb" data-cmp-idx="${r.id}" data-cmp-sid="${escHtml(r._sid)}" data-on-change="dataCmpToggle" data-args='${_dataArgs(r.id, r._sid)}' ${_dataCmpSel.has(r.id) ? 'checked' : ''} data-tip="勾选 2-4 个升级包可并排对比描述信息"></div>` : ''}
  <div class="feed-cell feed-arrow feed-arrow-w" aria-hidden="true">&#9656;</div>
  <div class="feed-cell feed-c-type ellipsis"><span class="feed-type-tag" data-tip="${escHtml(typeLabel)}">${escHtml(typeLabel)}</span></div>
  <div class="feed-cell feed-c-urg">${urgencyCell}</div>
  <div class="feed-cell feed-c-st">${_rowStatusHtml(r.status)}</div>
  <div class="feed-cell feed-c-prod ellipsis feed-prod" data-tip="${escHtml(r._srcName || '')}">${escHtml(r._srcName || '')}</div>
  <div class="feed-cell flex-1 min-w96 ellipsis feed-ver" data-tip="${escHtml(r.package_version || chainVer || '')}">${escHtml(r.package_version || chainVer || '')}</div>
  <div class="feed-cell flex-1 min-w140 ellipsis feed-file" data-tip="${escHtml(r.file_name || '')}">${escHtml(r.file_name || '')}</div>
  <div class="feed-cell feed-c-time ellipsis feed-time" data-tip="${escHtml(fmtTZ(r.published_at, true))}">${fmtTZ(r.published_at, true)}</div>
  <div class="feed-cell feed-c-act nowrap">
    <div class="data-right-actions">
      <button class="btn btn-xs feed-act feed-act-goto" data-on-click="dataRightGoto" data-args='${_dataArgs(r._sid, JSON.stringify(r._chain || []))}'>跳转</button>
      <button class="btn btn-xs feed-act feed-act-push" data-on-click="showPushModal" data-args='${_dataArgs(r.id, r._srcName, (r._chain && r._chain.length >= 2) ? r._chain[r._chain.length - 2] : r.version_branch || '', (r._chain && r._chain.length > 0) ? r._chain[r._chain.length - 1] : r.package_type || '', JSON.stringify(r._chain || []))}'>推送</button>
      ${dlHref ? `<a class="btn btn-xs feed-act feed-act-dl" href="${escHtml(dlHref)}" target="_blank" rel="noopener" download data-tip="下载升级包文件">下载</a>` : ''}
    </div>
  </div>
</div>`;
  });

  html += '</div>';
  const _drEl = document.getElementById('dataRight');
  _drEl.innerHTML = html;
  _drEl.scrollLeft = 0;
  _dataRightBuilt = true;
  _bindDataRowToggle();

  // 联动左侧 path 选中: 给匹配行加 .feed-row-selected 类,并滚动到第一个
  // 2026-07-28: 修复"左侧选 path 右侧看不到对应行"反模式
  // 匹配逻辑: _dataSelectedSid/_dataSelectedPathId/_dataSelectedUrl/_dataSelectedVerHint/_dataSelectedPkgHint
  dataHighlightPathMatches();

  const tp2 = Math.max(1, Math.ceil(rows.length / FEED_PAGE_SIZE));
  if (tp2 > 1) {
    const pg = _dataFeedPage;
    let phtml = '';
    if (pg > 1) phtml += `<button class="btn btn-xs" data-on-click="dataFeedGoPage" data-args='${_dataArgs(pg-1)}'>‹</button>`;
    const win = 5;
    const st = Math.max(1, pg - Math.floor(win/2));
    const en = Math.min(tp2, st + win - 1);
    const s2 = Math.max(1, en - win + 1);
    if (s2 > 1) { phtml += `<button class="btn btn-xs" data-on-click="dataFeedGoPage" data-args='${_dataArgs(1)}'>1</button>`; if (s2 > 2) phtml += `<span class="text-muted px2">…</span>`; }
    for (let i = s2; i <= en; i++) { phtml += `<button class="btn btn-xs${i===pg?' btn-primary':''}" data-on-click="dataFeedGoPage" data-args='${_dataArgs(i)}'>${i}</button>`; }
    if (en < tp2) { if (en < tp2-1) phtml += `<span class="text-muted px2">…</span>`; phtml += `<button class="btn btn-xs" data-on-click="dataFeedGoPage" data-args='${_dataArgs(tp2)}'>${tp2}</button>`; }
    if (pg < tp2) phtml += `<button class="btn btn-xs" data-on-click="dataFeedGoPage" data-args='${_dataArgs(pg+1)}'>›</button>`;
    document.getElementById('dataPager').innerHTML = phtml + `<span class="muted-11 ml8">${rows.length}条/共${tp2}页</span>`;
  } else {
    document.getElementById('dataPager').innerHTML = '';
  }
}

// 联动高亮: 给匹配当前左侧 path 选择的 feed-row 加 .feed-row-selected,
//            并滚动到第一个匹配行。配合 dataRenderRight() 在末尾调用。
// 2026-07-28: 修复"左侧选 path 右侧看不到对应行"反模式 — 用户原始问题:
// 选了 path 节点,右侧表格看上去跟没选一样,不告诉用户"已生效"。
// 复用 dataBuildFeed 的过滤规则(1930-1945),但绕过 _dataFilters.has_new 等,
// 只对 path 匹配生效。
// 注: 仅在精确选中 (path_id 或 url) 时高亮整批匹配;
//     中间节点的 ver/pkg hint (说明 "选了某个产品下某个版本的所有包")
//     因为该版本下所有包都合理显示,不高亮反而避免视觉污染。
function dataHighlightPathMatches() {
  const dr = document.getElementById('dataRight');
  if (!dr) return;
  dr.querySelectorAll('.feed-row-selected').forEach(el => el.classList.remove('feed-row-selected'));
  // 没选任何 → 不高亮,也不滚动
  if (!_dataSelectedSid) return;
  // 仅精确匹配才高亮 (path_id / url),中间节点 hint 不过滤
  const isExact = !!( _dataSelectedPathId || _dataSelectedUrl );
  if (!isExact) return;
  // 用与右侧已渲染的 feed-row DOM 一致的方式判定
  const rows = dr.querySelectorAll('.feed-row[data-snap-id]');
  const matched = [];
  rows.forEach(row => {
    const sid = row.dataset.sid;
    const srcObj = _dataAll[sid];
    if (!srcObj) return;
    const snap = (srcObj.snapshots || []).find(s => String(s.id) === String(row.dataset.snapId));
    if (!snap) return;
    // 复用 dataBuildFeed 的 path 过滤链 (line 1929-1945)
    let match = true;
    if (_dataSelectedPathId) {
      if (snap.path_id !== _dataSelectedPathId) match = false;
    } else if (_dataSelectedUrl) {
      const stripSlashes = s => s.replace(/^\/+|\/+$/g, '');
      const normSnap = '/' + stripSlashes(snap.source_url || '');
      const normSel = '/' + stripSlashes(_dataSelectedUrl);
      if (normSnap !== normSel) match = false;
    } else if (_dataSelectedVerHint || _dataSelectedPkgHint) {
      if (_dataSelectedVerHint && (snap.version_branch || '') !== _dataSelectedVerHint) match = false;
      if (_dataSelectedPkgHint && (snap.package_type || '') !== _dataSelectedPkgHint) match = false;
    }
    if (match) matched.push(row);
  });
  // 全部行都匹配时高亮没有信息量（如选中最末级节点：列表本就只含该路径的包，
  // 整表变蓝反而像出了问题）——此时不高亮也不滚动；仅部分匹配才标蓝+滚动定位。
  if (matched.length && matched.length < rows.length) {
    matched.forEach(row => row.classList.add('feed-row-selected'));
    matched[0].scrollIntoView({behavior: 'smooth', block: 'start', inline: 'nearest'});
  }
}

function dataFeedGoPage(p) {
  // Count total rows WITHOUT re-running the full feed build.
  // We stored byKey counts during the last dataBuildFeed call.
  // For simplicity, rebuild just the key statistics: count filtered rows per (ver,pkgtype).
  let totalFiltered = 0;
  const sources = dataFilteredSources();
  const selSid = _dataSelectedSid;
  const selSrc = selSid ? (_dataAll[selSid] || null) : null;
  const isHintClick = !_dataSelectedUrl && (_dataSelectedVerHint || _dataSelectedPkgHint);

  if (selSrc) {
    const byKey = {};
    (selSrc.snapshots || []).forEach(s => {
      if (_dataSelectedUrl && s.source_url !== _dataSelectedUrl) return;
      if (isHintClick) {
        if (_dataSelectedVerHint && (s.version_branch || '') !== _dataSelectedVerHint) return;
        if (_dataSelectedPkgHint && (s.package_type || '') !== _dataSelectedPkgHint) return;
      }
      if (_dataFilters.urgency && (s.urgency !== _dataFilters.urgency || s.status !== 'active')) return;
      const k = (s.version_branch || '?') + '|' + (s.package_type || '?');
      if (!byKey[k]) { byKey[k] = 0; }
      byKey[k]++;
    });
    if (!isHintClick) {
      Object.values(byKey).forEach(c => { totalFiltered += Math.min(c, _feedPkgLimit); });
    } else {
      totalFiltered = Object.values(byKey).reduce((a, b) => a + b, 0);
    }
  } else {
    sources.forEach(([sid, src]) => {
      const byKey = {};
      (src.snapshots || []).forEach(s => {
        if (_dataFilters.urgency && (s.urgency !== _dataFilters.urgency || s.status !== 'active')) return;
        const k = (s.version_branch || '?') + '|' + (s.package_type || '?');
        if (!byKey[k]) byKey[k] = 0;
        byKey[k]++;
      });
      Object.values(byKey).forEach(c => { totalFiltered += Math.min(c, _feedPkgLimit); });
    });
  }

  const totalPages = Math.max(1, Math.ceil(totalFiltered / FEED_PAGE_SIZE));
  _dataFeedPage = Math.min(Math.max(1, p), totalPages);
  dataRenderRight();
}

// 整行单击展开/收起详情：操作按钮/链接/文本选中不触发；键盘 Enter/Space 同效。
// 用 onclick 属性覆盖绑定，dataRenderRight 多次重绘也不会累积监听器。
function _bindDataRowToggle() {
  const dr = document.getElementById('dataRight');
  if (!dr) return;
  dr.onclick = function(e) {
    const t = e.target;
    if (!t || !t.closest) return;
    if (t.closest('button,a,input,select,textarea,label')) return;
    const row = t.closest('.feed-row') || t.closest('.online-row');
    if (!row || !dr.contains(row)) return;
    const sel = window.getSelection && window.getSelection();
    if (sel && String(sel).trim()) return; // 拖选文本时不误触
    if (row.classList.contains('online-row')) dataOnlineToggleRow(row.id);
    else dataRightToggleRow(row.id);
  };
  dr.onkeydown = function(e) {
    if (e.key !== 'Enter' && e.key !== ' ') return;
    const row = e.target && e.target.closest ? (e.target.closest('.feed-row') || e.target.closest('.online-row')) : null;
    if (!row || e.target !== row) return; // 仅整行获得焦点时响应，不干扰行内按钮
    e.preventDefault();
    if (row.classList.contains('online-row')) dataOnlineToggleRow(row.id);
    else dataRightToggleRow(row.id);
  };
}

// 在线读取行单击展开/收起详情：与本地 feed 行同一 .feed-detail 视觉，
// 描述完整展示（pre-wrap 保留换行），数据直接来自 _dataOnline.items 无需请求。
function dataOnlineToggleRow(rowId) {
  const rowEl = typeof rowId === 'string' ? document.getElementById(rowId) : rowId;
  if (!rowEl) return;
  const wasOpen = rowEl.classList.contains('feed-expanded');
  // 关闭任何已展开详情（本地/在线通用，防残留）
  const openDetail = document.querySelector('.feed-detail');
  if (openDetail) {
    const prevRow = openDetail.previousElementSibling;
    if (prevRow && (prevRow.classList.contains('feed-row') || prevRow.classList.contains('online-row'))) {
      prevRow.classList.remove('feed-expanded');
      prevRow.setAttribute('aria-expanded', 'false');
    }
    openDetail.remove();
  }
  if (wasOpen) {
    rowEl.classList.remove('feed-expanded');
    rowEl.setAttribute('aria-expanded', 'false');
    return;
  }
  const idx = parseInt(String(rowId).replace('onr_', ''), 10);
  const it = (_dataOnline && _dataOnline.items && _dataOnline.items[idx]) || null;
  if (!it) return;
  const desc = String(it.description || '').trim();
  const time = String(it.published_at || '').replace('T', ' ').slice(0, 16);
  const size = it.size ? _dataFmtSize(it.size) : '';
  const dlUrl = it.download_id ? (vendorBase() + '/update/downloads/id/' + encodeURIComponent(String(it.download_id))) : '';
  rowEl.classList.add('feed-expanded');
  rowEl.setAttribute('aria-expanded', 'true');
  const detailHtml = `<div class="feed-detail" id="online-detail-${idx}">
  <div class="detail-inner">
    <span class="data-detail-k">文件名</span><span class="fs125 detail-val"><span class="detail-text">${escHtml(it.file_name || '')}</span>${it.file_name ? _snapCopyBtn(it.file_name, '文件名', '复制文件名') : ''}</span>
    <span class="data-detail-k">版本</span><span class="fs125">${escHtml(it.version || '')}</span>
    <span class="data-detail-k">MD5</span><span class="fs125 detail-val"><span class="detail-text">${escHtml(it.md5 || '')}</span>${it.md5 ? _snapCopyBtn(it.md5, 'MD5', '复制MD5') : ''}</span>
    <span class="data-detail-k">文件大小</span><span class="fs125">${escHtml(size)}</span>
    <span class="data-detail-k">发布时间</span><span class="fs125">${escHtml(time)}</span>
    ${dlUrl ? `<span class="data-detail-k">下载地址</span><span class="fs125 detail-val"><a class="text-success" href="${escHtml(dlUrl)}" target="_blank" rel="noopener" download>${escHtml(dlUrl)}</a>${_snapCopyBtn(dlUrl, '下载链接', '复制下载链接')}</span>` : ''}
    ${desc ? `<span class="data-detail-k">描述</span><span class="diff-box">${escHtml(desc)}</span>` : ''}
</div>
</div>`;
  rowEl.insertAdjacentHTML('afterend', detailHtml);
}

function dataRightToggleRow(rowId) {
  const t0 = performance.now();
  const rowEl = typeof rowId === 'string' ? document.getElementById(rowId) : rowId;
  if (!rowEl) return;
  const wasOpen = rowEl.classList.contains('feed-expanded');

  // Close any open detail（同步清掉上一行的展开态与 aria，避免残留导致二次点击失效）
  const t1 = performance.now();
  const openDetail = document.querySelector('.feed-detail');
  if (openDetail) {
    const prevRow = openDetail.previousElementSibling;
    if (prevRow && prevRow.classList.contains('feed-row')) {
      prevRow.classList.remove('feed-expanded');
      prevRow.setAttribute('aria-expanded', 'false');
    }
    openDetail.remove();
    const snapId = prevRow ? prevRow.dataset.sid : null;
    if (snapId && _snapDetailCache[snapId]) {
      delete _snapDetailCache[snapId];
    }
  }

  if (wasOpen) {
    rowEl.classList.remove('feed-expanded');
    rowEl.setAttribute('aria-expanded', 'false');
    console.log('[perf] toggle close:', (performance.now() - t0).toFixed(1) + 'ms');
    return;
  }

  const t2 = performance.now();
  const sid = rowEl.dataset.sid;
  const snapId = rowEl.dataset.id ? parseInt(rowEl.dataset.id) : null;
  if (!sid || !snapId) return;

  const MAP = { sys: '系统', rule: '规则', nti: '威胁情报', av: '病毒库', apprule: '应用规则', url: 'URL库', wcs: '恶意站点', judge: '研判', geo: '地理库', interface: '接口', special: '特殊', other: '其他', merge: '合并', client: '客户端', av_stream: '流式病毒库', test: '测试', engine: '引擎' };
  const src = _dataAll[sid];
  if (!src) return;
  const snaps = src.snapshots || [];
  const snap = snaps.find(s => s.id === snapId);
  if (!snap) return;

  const t3 = performance.now();
  let chainDisplayHtml = '';
  const pt = src.package_type || {};
  const paths = pt.paths || [];
  const entryUrl = src.entry_url || '';
  // Match path by snap.path_id (exact, distinguishes multi-chain shared URLs).
  // Fall back to URL match only for legacy rows that have no path_id.
// 2026-08-08: matchedPath 反查只用 _dataSelectedChain(用户点的 chain 上下文)
// + path_id / URL 反查 — 不读 snap.version_branch / snap.package_type。
// 严格按你"不读数据库的 ver packageType,从 chain 构造"原则。
// URL 去重下,8703 这种同 URL 多 chain 的 snap 反查总是取第一条(URL-only
// path_id 区分不了 chain)— 这是 URL-only path_id 的固有限制。8703 用户点
// WAF leaf 显示 WAF 元数据,点海光 leaf 显示海光元数据(用户意图主导)。
let matchedPath = null;
const allPaths = paths || [];
if (_dataSelectedChain && _dataSelectedChain.length > 0) {
  // 用户点的 chain:精确匹配优先(leaf),prefix 匹配 fallback(中间节点)
  matchedPath = allPaths.find(p =>
    Array.isArray(p.chain) &&
    p.chain.length === _dataSelectedChain.length &&
    p.chain.every((seg, i) => seg === _dataSelectedChain[i])
  );
  if (!matchedPath) {
    matchedPath = allPaths.find(p =>
      Array.isArray(p.chain) &&
      p.chain.length >= _dataSelectedChain.length &&
      p.chain.slice(0, _dataSelectedChain.length).every((seg, i) => seg === _dataSelectedChain[i])
    );
  }
}
if (!matchedPath && snap.path_id) {
  matchedPath = allPaths.find(p => p.path_id === snap.path_id);
}
if (!matchedPath && snap.source_url) {
  matchedPath = allPaths.find(p => p.url === snap.source_url);
}
  if (matchedPath && matchedPath.chain && matchedPath.chain.length > 0) {
    const chain = matchedPath.chain;
    const leafUrl = matchedPath.url || '';
    const cacheKey = sid + '|' + chain.join('/');

    if (!_dataChainPrefixCache[cacheKey]) {
      const prefixSegCount = new Array(chain.length).fill(null);
      paths.forEach(p => {
        if (!p.url || !p.chain) return;
        let sharedLen = 0;
        const minLen = Math.min(p.chain.length, chain.length);
        for (let i = 0; i < minLen; i++) {
          if (p.chain[i] === chain[i]) sharedLen++;
          else break;
        }
        if (sharedLen === 0) return;
        const segs = p.url.split('/').filter(Boolean);
        const leafDepth = p.chain.length;
        for (let d = 1; d <= sharedLen; d++) {
          const segCount = segs.length - (leafDepth - d);
          const effectiveSegs = segCount > 0 ? segCount : 1;
          if (prefixSegCount[d - 1] === null) {
            prefixSegCount[d - 1] = effectiveSegs;
          } else {
            prefixSegCount[d - 1] = Math.min(prefixSegCount[d - 1], effectiveSegs);
          }
        }
      });
      _dataChainPrefixCache[cacheKey] = prefixSegCount;
    }
    const prefixSegCount = _dataChainPrefixCache[cacheKey];

    function findNodeUrl(depth) {
      if (depth === 0) return entryUrl;
      const idx = depth - 1;
      if (idx >= prefixSegCount.length || prefixSegCount[idx] === null) return entryUrl;
      const segCount = prefixSegCount[idx];
      const segs = leafUrl.split('/').filter(Boolean);
      const base = '/' + segs.slice(0, segCount).join('/');
      return base || entryUrl;
    }

    chainDisplayHtml = chain.map((name, i) => {
      const isLast = (i === chain.length - 1);
      if (isLast) {
        const fullUrl = vendorBase() + leafUrl;
        return `<a class="text-primary underline" href="${escHtml(fullUrl)}" target="_blank">${escHtml(name)}</a>`;
      }
      const nodeUrl = findNodeUrl(i + 1);
      const fullNodeUrl = nodeUrl ? (vendorBase() + nodeUrl) : '';
      if (fullNodeUrl && nodeUrl !== entryUrl) {
        return `<a class="text-primary underline" href="${escHtml(fullNodeUrl)}" target="_blank">${escHtml(name)}</a>`;
      }
      return escHtml(name);
    }).join(' <span class="text-disabled">›</span> ');
  }

  const t4 = performance.now();
  const chainPlain = (matchedPath && Array.isArray(matchedPath.chain) && matchedPath.chain.length)
    ? matchedPath.chain.join(' › ')
    : '';
  rowEl.classList.add('feed-expanded');
  rowEl.setAttribute('aria-expanded', 'true');
  // 2026-08-08: 类型字段用 chain 派生,不读 snap.package_type(URL 去重后
  // snap 行被互相覆盖,snap.package_type 脏)。matchedPath 来自上方按
  // snap.path_id 在 paths[] 里 find,拿到 chain 后 chain[-1] 即为 pkg_type。
  const matchedPathPkg = (matchedPath && matchedPath.chain && matchedPath.chain.length > 0)
    ? matchedPath.chain[matchedPath.chain.length - 1]
    : '';

  const dlUrl = vendorBase() + '/update/downloads/id/' + (snap.download_id || '');
  const pubUrl = vendorBase() + (snap.source_url || '');
  const fileNameCopyBtn = snap.file_name ? _snapCopyBtn(snap.file_name, '文件名', '复制文件名') : '';
  const detailUrgencyHtml = _urgencyHtml(snap.urgency);
  const detailHtml = `<div class="feed-detail" id="snap-detail-${snapId}">
  <div class="detail-inner">
    <span class="data-detail-k">文件名</span><span class="fs125 detail-val"><span class="detail-text">${escHtml(snap.file_name || '')}</span>${fileNameCopyBtn}</span>
    <span class="data-detail-k">版本</span><span class="fs125">${escHtml(snap.package_version || (matchedPath && matchedPath.chain && matchedPath.chain.length >= 2 ? matchedPath.chain[matchedPath.chain.length - 2] : '') || '')}</span>
    <span class="data-detail-k">类型</span><span class="fs125">${MAP[matchedPathPkg] || matchedPathPkg || ''}</span>
    <span class="data-detail-k">紧急度</span><span class="fs125">${detailUrgencyHtml}</span>
    <span class="data-detail-k">文件大小</span><span class="fs125" id="snap-fs-${snapId}">—</span>
    <span class="data-detail-k">发布时间</span><span class="fs125">${fmtTZ(snap.published_at, true)}</span>
    <span class="data-detail-k">首次发现</span><span class="fs125">${fmtTZ(snap.first_seen_at, true)}</span>
    <span class="data-detail-k">最近采集</span><span class="fs125">${fmtTZ(snap.last_seen_at, true)}</span>
    ${snap.download_id ? `<span class="data-detail-k">下载地址</span><span class="fs125 detail-val"><a class="text-success" href="${escHtml(dlUrl)}" target="_blank" rel="noopener">${escHtml(dlUrl)}</a>${_snapCopyBtn(dlUrl, '下载链接', '复制下载链接')}</span>` : ''}
    <span class="data-detail-k">发布地址</span><span class="fs125 detail-val"><a class="text-primary" href="${escHtml(pubUrl)}" target="_blank" rel="noopener">${escHtml(pubUrl)}</a>${_snapCopyBtn(pubUrl, '发布地址', '复制发布地址')}</span>
    ${chainDisplayHtml ? `<span class="data-detail-k">层级路径</span><span class="fs12 detail-val">${chainDisplayHtml}${chainPlain ? _snapCopyBtn(chainPlain, '层级路径', '复制层级路径') : ''}</span>` : ''}
    <span class="data-detail-k">MD5</span><span class="fs125 detail-val" id="snap-md5-${snapId}">—</span>
    <span class="data-detail-k">页面哈希</span><span class="fs125 detail-val" id="snap-ph-${snapId}">—</span>
    <span class="data-detail-k">需重启</span><span class="fs125" id="snap-rr-${snapId}">—</span>
    <span class="data-detail-k idx-1-3" id="snap-desc-k-${snapId}">描述</span><span class="diff-box" id="snap-desc-${snapId}">加载中…</span>
</div>
</div>`;
  const t5 = performance.now();
  rowEl.insertAdjacentHTML('afterend', detailHtml);
  const t6 = performance.now();

  // Lazy load detail fields: description_raw, md5_hash, page_hash, file_size, restart_required
  // Do NOT cache by snapId — multiple detail rows can share the same snapId (e.g. history list).
  // Check element existence before updating so closed/removed details are safely skipped.
  _loadSnapDetail(snapId);

  console.log('[perf] toggle open — close:' + (t1-t0).toFixed(1) + 'ms data:' + (t3-t2).toFixed(1) + 'ms chain:' + (t4-t3).toFixed(1) + 'ms html:' + (t5-t4).toFixed(1) + 'ms insert:' + (t6-t5).toFixed(1) + 'ms total:' + (t6-t0).toFixed(1) + 'ms');
}

// 详情字段复制按钮：仅图标，避免文字按钮占位（hover 显示提示，aria-label 供读屏）
function _snapCopyBtn(val, label, tip) {
  return `<button type="button" class="detail-copy" data-on-click="dataCopyVal" data-args='${_dataArgs(val, label)}' data-tip="${escHtml(tip)}" aria-label="${escHtml(tip)}">${icon('copy')}</button>`;
}

// 快照详情懒加载：加载失败不再静默保留「—」，在描述区给出重试入口
function _snapDetailFail(snapId) {
  const descEl = document.getElementById(`snap-desc-${snapId}`);
  if (!descEl) return;
  descEl.innerHTML = `<span class="text-danger">详情加载失败，</span><button type="button" class="detail-retry" data-on-click="dataReloadDetail" data-args='${_dataArgs(snapId)}'>点击重试</button>`;
}

function dataReloadDetail(snapId) {
  const descEl = document.getElementById(`snap-desc-${snapId}`);
  if (descEl) descEl.textContent = '加载中…';
  _loadSnapDetail(snapId);
}

function _loadSnapDetail(snapId) {
  api(`/snapshot/${snapId}`).then(r => {
    if (r.code !== 0 || !r.data) {
      _snapDetailFail(snapId);
      return;
    }
    const d = r.data;
    const descEl = document.getElementById(`snap-desc-${snapId}`);
    if (descEl) {
      if (d.description_raw) {
        descEl.innerHTML = escHtml(d.description_raw);
        const descK = document.getElementById(`snap-desc-k-${snapId}`);
        if (descK) {
          descK.classList.add('detail-k-copy');
          descK.innerHTML = '描述' + `<button type="button" class="detail-copy" data-on-click="dataCopyDesc" data-args='${_dataArgs(snapId)}' data-tip="复制描述" aria-label="复制描述">${icon('copy')}</button>`;
        }
      } else {
        descEl.classList.add('hidden');
        const descK = document.getElementById(`snap-desc-k-${snapId}`);
        if (descK) descK.classList.add('hidden');
      }
    }
    const md5El = document.getElementById(`snap-md5-${snapId}`);
    if (md5El) {
      md5El.innerHTML = d.md5_hash
        ? `<span class="detail-mono">${escHtml(d.md5_hash)}</span>${_snapCopyBtn(d.md5_hash, 'MD5', '复制 MD5')}`
        : '—';
    }
    const phEl = document.getElementById(`snap-ph-${snapId}`);
    if (phEl) {
      phEl.innerHTML = d.page_hash
        ? `<span class="detail-mono">${escHtml(d.page_hash)}</span>`
        : '—';
    }
    const fsEl = document.getElementById(`snap-fs-${snapId}`);
    if (fsEl) {
      if (d.file_size != null && d.file_size > 0) {
        fsEl.textContent = d.file_size > 1048576
          ? (d.file_size / 1048576).toFixed(1) + ' MB'
          : (d.file_size / 1024).toFixed(0) + ' KB';
      } else {
        fsEl.textContent = '—';
      }
    }
    const rrEl = document.getElementById(`snap-rr-${snapId}`);
    if (rrEl) {
      rrEl.innerHTML = d.restart_required
        ? '<span class="text-warn fw600">需要重启</span>'
        : '无需重启';
    }
  }).catch(() => { _snapDetailFail(snapId); });
}

function dataRightGoto(sid, chainJson) {
  _dataSelectedSid = sid;
  let targetChain = null;
  try { targetChain = JSON.parse(chainJson); } catch(e) { targetChain = []; }
  _dataSelectedChain = targetChain;
  _dataSelectedUrl = null;
  // Derive version & package type hints from the target chain's last node for right-panel filtering.
  // Match the FULL chain against paths to avoid ambiguity when multiple versions
  // share the same leaf name (e.g. several "入侵检测规则升级包" across versions
  // V2.0R00F01 / V2.0R00F05 / V2.0R00F06_CW would otherwise all match by leaf alone).
  const src = _dataAll[sid];
  let verHint = null, pkgHint = null;
  let targetPathId = null;
  let targetUrl = null;
  let targetIsLeaf = false;
  if (src && targetChain && targetChain.length > 0) {
    const pt = src.package_type;
    if (pt && pt.paths) {
      const path = pt.paths.find(p =>
        Array.isArray(p.chain) &&
        p.chain.length === targetChain.length &&
        p.chain.every((seg, i) => seg === targetChain[i])
      );
      if (path && path.url) {
        // Exact full-chain match == 左侧树的最末级（升级包列表）节点：
        // 跳转等同于点选该叶子节点，必须同步 isLeaf/url 状态，否则「在线读取」仍按旧选中态灰显。
        targetIsLeaf = true;
        targetUrl = path.url;
        // Backend attaches path_id to each path in /latest/snapshots; use it
        // directly to locate the snapshot row that belongs to *this* chain.
        // Without this, NSFocus's multi-chain-shared-URL structure would resolve
        // to the first matching snap (wrong chain) and feed would show wrong data.
        targetPathId = path.path_id || null;
        const snap = targetPathId
          ? (src.snapshots || []).find(s => s.path_id === targetPathId)
          : null;
        if (snap) {
          // 2026-08-08: ver/pkg 从 chain 派生,不读 snap 行(URL 去重后
          // snap 行被互相覆盖,snap.version_branch/snap.package_type 脏)
          verHint = path.chain.length >= 2 ? path.chain[path.chain.length - 2] : null;
          pkgHint = path.chain[path.chain.length - 1] || null;
        }
      }
    }
  }
  _dataSelectedVerHint = verHint;
  _dataSelectedPkgHint = pkgHint;
  _dataSelectedPathId = targetPathId;
  _dataSelectedUrl = targetUrl;
  _dataSelectedIsLeaf = targetIsLeaf;
  _dataSelectedNode = null;
  _lastSelectedNode = null;
  // 与点选树节点一致：切回该节点时恢复它自己的在线读取结果（若有缓存）
  _dataOnline = _dataOnlineCache[_dataOnlineKey(sid, targetChain)] || null;
  _dataCmpReset();
  _dataFeedPage = 1;
  // Do NOT call dataRenderLeft() — it rebuilds the DOM and wipes all expanded states.
  // Instead, directly manipulate the existing DOM: expand target card + tree path, then scroll.
  // The event delegation listener on #dataLeft is set up once in dataPage() and persists.
  setTimeout(() => {
    const card = document.getElementById('dpc_' + sid);
    if (!card) {
      // Card not yet in DOM — fall back to dataRenderLeft() for initial render
      dataRenderLeft();
      return;
    }

    // Expand the card body (tree container) via productCardToggle, then expand tree path
    const cardBody = card.querySelector('.card-bd');
    const wasHidden = cardBody && cardBody.classList.contains('hidden');
    if (wasHidden) {
      // Use the existing productCardToggle to expand the card body cleanly
      const targetId = cardBody.id;
      productCardToggle(targetId);
    }

    // Find the tree node whose data-chain matches targetChain
    const allNodes = card.querySelectorAll('[data-action="treeNode"]');
    let targetNode = null;
    if (targetChain && targetChain.length > 0) {
      allNodes.forEach(n => {
        try {
          const nc = JSON.parse(n.getAttribute('data-chain') || '[]');
          if (JSON.stringify(nc) === JSON.stringify(targetChain)) {
            targetNode = n;
          }
        } catch(e) {}
      });
    }

    if (targetNode) {
      // Expand all ancestor .tree-children so target is visible
      let parent = targetNode.parentElement;
      while (parent && !parent.classList.contains('card-bd')) {
        if (parent.classList.contains('tree-children') && parent.classList.contains('hidden')) {
          treeToggleById(parent.id); // use the named toggle to keep arrow icons in sync
        }
        parent = parent.parentElement;
      }
      // Highlight the target node
      document.querySelectorAll('.tree-node-selected').forEach(el => el.classList.remove('tree-node-selected'));
      targetNode.classList.add('tree-node-selected');
      targetNode.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
      // 跳转后当前节点即该树节点：同步记录，保证再次点选同一节点时按「同节点保持选中」处理
      _dataSelectedNode = targetNode;
      _lastSelectedNode = targetNode;
      // Highlight the parent card
      document.querySelectorAll('.card-selected').forEach(el => el.classList.remove('card-selected'));
      var pc = targetNode.closest('.card');
      if (pc) pc.classList.add('card-selected');
    } else if (card) {
      // No specific node but card found — highlight the card at least
      document.querySelectorAll('.card-selected').forEach(el => el.classList.remove('card-selected'));
      card.classList.add('card-selected');
    }
  }, 50);
  dataRenderRight();
}

// 复制字段值：优先异步剪贴板（HTTPS / localhost），HTTP 场景降级为 execCommand
function _fallbackCopy(text, ok, fail) {
  try {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.setAttribute('readonly', '');
    ta.style.cssText = 'position:fixed;left:-9999px;top:0;opacity:0';
    document.body.appendChild(ta);
    ta.select();
    const done = document.execCommand('copy');
    ta.remove();
    if (done) ok(); else fail();
  } catch (e) {
    fail();
  }
}

function dataCopyVal(val, label) {
  const text = String(val == null ? '' : val);
  if (!text) { toast('没有可复制的内容', 'warn'); return; }
  const ok = () => toast(label ? `已复制${label}` : '已复制', 'success', 1800);
  const fail = () => toast('复制失败，请手动选择文本复制', 'warn');
  if (navigator.clipboard && window.isSecureContext) {
    navigator.clipboard.writeText(text).then(ok).catch(() => _fallbackCopy(text, ok, fail));
  } else {
    _fallbackCopy(text, ok, fail);
  }
}

// 描述文本较长且懒加载，直接读取当前详情节点文本，避免把长文本塞进 data-args
function dataCopyDesc(snapId) {
  const el = document.getElementById(`snap-desc-${snapId}`);
  const text = el ? (el.textContent || '').trim() : '';
  if (!text || text === '加载中…') { toast('没有可复制的描述', 'warn'); return; }
  dataCopyVal(text, '描述');
}

function dataRightExpand(btn, sid, ver, pkgType) {
  dataRightToggleRow(btn.closest('tr'));
}

function dataClearFilter() {
  _dataSelectedSid = null;
  _dataSelectedChain = null;
  _dataSelectedUrl = null;
  _dataSelectedNode = null;
  _dataSelectedIsLeaf = false;
  _dataSelectedVerHint = null;
  _dataSelectedPkgHint = null;
  _lastSelectedNode = null;
  _dataOnline = null; // 清除选择同时退出在线读取视图（各节点在线缓存保留，点「返回本地数据」才清）
  _dataCmpReset();
  document.querySelectorAll('.card-selected').forEach(el => el.classList.remove('card-selected'));
  document.querySelectorAll('.tree-node-selected').forEach(el => el.classList.remove('tree-node-selected'));
  _dataFeedPage = 1;
  dataRenderLeft();
  dataRenderRight();
}



// ── Old data page helpers (kept for compatibility) ──
async function dataShowDrill(sid, url, verHint, pkgHint) {
  const src = _dataAll[sid];
  if (!src) return;

  document.getElementById('dataAggView').classList.add('hidden');
  document.getElementById('dataPager').innerHTML = '';

  const MAP = { sys: '系统', rule: '规则', nti: '威胁情报', av: '病毒库', apprule: '应用规则', url: 'URL库', wcs: '恶意站点', judge: '研判', geo: '地理库', interface: '接口', special: '特殊', other: '其他', merge: '合并', client: '客户端', av_stream: '流式病毒库', test: '测试', engine: '引擎' };
  let snaps = src.snapshots || [];

  // Filter by exact URL when provided (leaf node)
  if (url) {
    snaps = snaps.filter(s => s.source_url === url);
  }
  // Filter by hints when provided (intermediate node).
  // 2026-08-08: 不读 snap.version_branch / snap.package_type。改用 paths[] 找 chain
  // 包含 (verHint, pkgHint) 的 path,snap.source_url 匹配该 path 的 url。
  // 这样即使 URL 共享多 chain,ver/pkg hint 仍精确过滤。
  if (verHint || pkgHint) {
    const allPaths = (src.package_type && src.package_type.paths) || [];
    const hintPath = allPaths.find(p =>
      Array.isArray(p.chain) && p.chain.length >= 2 &&
      (verHint ? p.chain[p.chain.length - 2] === verHint : true) &&
      (pkgHint ? p.chain[p.chain.length - 1] === pkgHint : true)
    );
    if (hintPath && hintPath.url) {
      const normHint = hintPath.url.startsWith('http') ? hintPath.url :
        (vendorBase() + (hintPath.url.startsWith('/') ? hintPath.url : '/' + hintPath.url));
      snaps = snaps.filter(s => {
        const sFull = s.source_url && (s.source_url.startsWith('http') ? s.source_url :
          vendorBase() + (s.source_url.startsWith('/') ? s.source_url : '/' + s.source_url));
        return sFull && sFull.replace(/\/+$/, '') === normHint.replace(/\/+$/, '');
      });
    } else {
      snaps = []; // 没匹配的 path → 空
    }
  }

  // 用 _dataSelectedChain[-2] 作 group key(用户点的 chain 的版本层),不读 snap.version_branch
  const byVer = {};
  const verKeyHint = (_dataSelectedChain && _dataSelectedChain.length >= 2)
    ? _dataSelectedChain[_dataSelectedChain.length - 2] : null;
  snaps.forEach(s => {
    // 优先用 verKeyHint (group by chain layer),fallback 到 s.version_branch(legacy data)
    const v = verKeyHint || s.version_branch || '?';
    if (!byVer[v]) byVer[v] = [];
    byVer[v].push(s);
  });

  // 用于推送按钮 — 从 _dataSelectedChain 派生
  const pushVer = verKeyHint || '';
  const pushPkg = (_dataSelectedChain && _dataSelectedChain.length > 0)
    ? _dataSelectedChain[_dataSelectedChain.length - 1] : '';

  const versions = Object.keys(byVer).sort((a, b) => {
    const na = parseFloat(a), nb = parseFloat(b);
    if (!isNaN(na) && !isNaN(nb)) return nb - na;
    return b.localeCompare(a, 'zh');
  });

  let drillHtml = `<div class="data-drill">
    <div class="data-drill-hd">
      <button class="btn btn-xs btn-outline" data-on-click="dataBackToAgg">← 返回列表</button>
      <span class="data-drill-title">📦 ${escHtml(src.display_name || src.name)}</span>
    </div>
    <div class="data-drill-body">`;

  versions.forEach(ver => {
    const verSnaps = byVer[ver].sort((a, b) => (b.last_seen_at || '').localeCompare(a.last_seen_at || ''));
    const isHighlight = ver === verHint;

    const hasRb = verSnaps.some(s => s.status === 'withdrawn');
    const hasNew = verSnaps.some(s => s.status === 'active' && !s.last_delivered_at);
    const latestCollected = verSnaps[0] ? fmtTZ(verSnaps[0].last_seen_at, true) : '—';
    const hasCritical = verSnaps.some(s => s.urgency === 'critical' && s.status === 'active');

    const verFlags = [];
    if (hasCritical) verFlags.push('<span class="badge badge-err badge-xs">🔴critical</span>');
    if (hasRb) verFlags.push('<span class="danger-11">含撤回</span>');
    if (hasNew) verFlags.push('<span class="text-primary fs11">有未推送</span>');

    // 用 _dataSelectedChain[-1] 作 pkgType group key(用户点的 chain 的最深层),不读 snap.package_type
    const byType = {};
    const pkgKeyHint = (_dataSelectedChain && _dataSelectedChain.length > 0)
      ? _dataSelectedChain[_dataSelectedChain.length - 1] : null;
    verSnaps.forEach(s => {
      const t = pkgKeyHint || s.package_type || '?';
      if (!byType[t]) byType[t] = [];
      byType[t].push(s);
    });

    const typeKeys = Object.keys(byType).sort();
    const verKey = sid + '_' + ver;
    // Highlighted version: open by default
    const verBodyClass = isHighlight ? 'data-ver-body' : 'data-ver-body hidden';

    drillHtml += `<div class="data-ver-block ${isHighlight ? 'data-ver-highlight' : ''}" id="dvb_anchor_${escHtml(verKey)}">
      <div class="data-ver-hd" data-on-click="dataToggleVer" data-args='${_dataArgs('$el', verKey)}'>
        <span class="data-prod-arrow">${isHighlight ? '&#9662;' : '&#9656;'}</span>
        <span class="data-ver-label">${ver}</span>
        <div class="flex gap6 items-center ml-auto">${verFlags.join('')}</div>
        <span class="muted-11 ml8">采集 ${latestCollected}</span>
      </div>
      <div class="${verBodyClass}" id="dvb_${escHtml(verKey)}">`;

    typeKeys.forEach(pkgType => {
      const typeSnaps = byType[pkgType].sort((a, b) => (b.published_at || '').localeCompare(a.published_at || ''));
      const latest = typeSnaps[0];
      const historyCount = typeSnaps.length - 1;
      const typeLabel = MAP[pkgType] || pkgType || '';
      const isLatestPkg = historyCount > 0; // multiple packages exist, this one is the latest by published_at
      const urg = latest.urgency === 'critical' ? 'badge-err' : latest.urgency === 'high' ? 'badge-warn' : 'badge-ok';
      const isRb = latest.status === 'withdrawn';
      const isNewPkg = latest.status === 'active' && !latest.last_delivered_at;
      const histKey = verKey + '_' + pkgType;

      drillHtml += `<div class="data-type-row ${isRb ? 'data-type-rollback' : ''}">
        <div class="data-type-main" data-on-click="dataToggleSnapDetail" data-args='${_dataArgs('$el')}'>
          ${isNewPkg ? '<span class="data-pill-new-dot mr4"></span>' : ''}
          ${isLatestPkg ? '<span class="badge badge-blue fs10 mr4">最新</span>' : ''}
          <span class="data-type-label">${typeLabel}</span>
          <span class="mono text-primary fs12">${escHtml((latest.file_name || '').substring(0, 35))}</span>
          <span class="muted-11">${fmtTZ(latest.published_at)}</span>
          <span class="badge ${urg} badge-xs">${latest.urgency || ''}</span>
          ${latest.last_delivered_at ? '<span class="text-success fs11" data-tip="已推送">✅</span>' :
            (latest.status === 'active' ? '<span class="muted-11" data-tip="未推送">○</span>' : '')}
          <button class="btn btn-xs btn-soft-success ml-auto" data-on-click="showPushModal" data-stop data-args='${_dataArgs(latest.id, src.name, pushVer, pushPkg)}'>推送</button>
          ${historyCount > 0 ? `<span class="data-history-toggle" data-on-click="dataToggleHistory" data-stop data-args='${_dataArgs('$el', histKey)}'>+${historyCount} 条历史 ▼</span>` : ''}
        </div>
        <div class="data-snap-detail hidden">${dataSnapDetailHtml(latest, MAP)}</div>
        ${historyCount > 0 ? `<div class="data-history hidden" id="dh_${escHtml(histKey)}">
          ${typeSnaps.slice(1).map(s => {
            const urg2 = s.urgency === 'critical' ? 'badge-err' : s.urgency === 'high' ? 'badge-warn' : 'badge-ok';
            const isRb2 = s.status === 'withdrawn';
            return `<div class="data-hist-row ${isRb2 ? 'data-type-rollback' : ''}" data-on-click="_toggleClass" data-args='${_dataArgs('data-hist-expanded')}'>
              <span class="muted-11 w130 shrink0">${fmtTZ(s.published_at, true)}</span>
              <span class="mono text-primary fs12 flex-1 min-w0 ellipsis">${escHtml((s.file_name || '').substring(0, 30))}</span>
              <span class="badge ${urg2} badge-xs">${escHtml(s.urgency || '')}</span>
              ${s.last_delivered_at ? '<span class="text-success fs11">✅</span>' : '<span class="muted-11">○</span>'}
              <button class="btn btn-xs btn-soft-success ml4" data-on-click="showPushModal" data-stop data-args='${_dataArgs(s.id, src.name, pushVer, pushPkg)}'>推送</button>
              <div class="data-snap-detail hidden">${dataSnapDetailHtml(s, MAP)}</div>
            </div>`;
          }).join('')}
        </div>` : ''}
      </div>`;
    });

    drillHtml += `</div></div>`;
  });

  drillHtml += `</div></div>`;
  document.getElementById('dataDrillView').innerHTML = drillHtml;
  document.getElementById('dataDrillView').classList.remove('hidden');
  window.scrollTo({ top: 0, behavior: 'instant' });
  // Scroll to highlighted version block if one was specified
  if (verHint) {
    const anchor = document.getElementById('dvb_anchor_' + verHint.replace(/\\/g, '\\\\'));
    if (anchor) anchor.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }
}

function dataSnapDetailHtml(s, MAP) {
  // file_size is null in the list payload (detail endpoint has it); don't
  // render "NaN K" when it was never loaded.
  const sz = s.file_size != null
    ? (s.file_size > 1048576 ? (s.file_size / 1048576).toFixed(1) + 'M' : (s.file_size / 1024).toFixed(0) + 'K')
    : '';
  const typeLabel = MAP[s.package_type] || s.package_type || '';
  return `<div class="data-detail-grid">
    <span class="data-detail-k">类型</span><span>${typeLabel}</span>
    <span class="data-detail-k">版本</span><span>${escHtml(s.package_version || '')}</span>
    ${sz ? `<span class="data-detail-k">大小</span><span>${sz}</span>` : ''}
    ${s.min_sys_version ? `<span class="data-detail-k">依赖</span><span>≥ ${escHtml(s.min_sys_version)}</span>` : ''}
    ${s.published_at ? `<span class="data-detail-k">发布</span><span>${fmtTZ(s.published_at, true)}</span>` : ''}
    ${s.first_seen_at ? `<span class="data-detail-k">发现</span><span>${fmtTZ(s.first_seen_at, true)}</span>` : ''}
    ${s.md5_hash ? `<span class="data-detail-k">MD5</span><span class="mono">${escHtml(s.md5_hash)}</span>` : ''}
    ${s.download_id ? `<span class="data-detail-k">下载</span><span><a href="${vendorBase()}/update/downloads/id/${escHtml(s.download_id)}" target="_blank">downloads/id/${escHtml(s.download_id)}</a></span>` : ''}
    ${s.source_url ? `<span class="data-detail-k">详情</span><span><a href="${vendorBase()}${escHtml(s.source_url)}" target="_blank">绿盟更新页</a></span>` : ''}
    ${s.description_raw ? `<div class="data-desc-box">${escHtml(s.description_raw.substring(0, 800))}${s.description_raw.length > 800 ? '…' : ''}</div>` : ''}
  </div>`;
}

function dataToggleVer(el, key) {
  const body = document.getElementById('dvb_' + key);
  const arrow = el.querySelector('.data-prod-arrow');
  if (!body) return;
  const open = body.classList.toggle('hidden');
  if (arrow) arrow.innerHTML = open ? '&#9656;' : '&#9662;';
}

function dataToggleSnapDetail(el) {
  const detail = el.nextElementSibling;
  if (detail && detail.classList.contains('data-snap-detail')) detail.classList.toggle('hidden');
}

function dataToggleHistory(el, key) {
  const hist = document.getElementById('dh_' + key);
  if (!hist) return;
  const open = hist.classList.toggle('hidden');
  el.textContent = open ? `+${hist.querySelectorAll('.data-hist-row').length} 条历史 ▼` : `+${hist.querySelectorAll('.data-hist-row').length} 条历史 ▲`;
}

function dataBackToAgg() {
  document.getElementById('dataDrillView').classList.add('hidden');
  document.getElementById('dataDrillView').innerHTML = '';
  document.getElementById('dataAggView').classList.remove('hidden');
  document.getElementById('dataPager').innerHTML = '';
  const filt = dataFilteredSources();
  const totalPages = Math.max(1, Math.ceil(filt.length / PAGE_SIZE));
  if (_dataPage > totalPages) _dataPage = totalPages;
  dataRenderAgg();
}
