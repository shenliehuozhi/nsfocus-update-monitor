// 经典脚本，无构建；按 index.html 中的顺序加载，跨文件共享全局作用域。
// ── History ──
// 邮件附件结果：file=已附附件，alert=未附（悬停看原因）。非邮件渠道不显示。
function _histAttachBadge(d){
  if(d.channel_type !== 'email') return '';
  const st = d.attachment_status || '';
  if(!st) return '';
  if(st === 'attached'){
    const mb = d.attachment_size ? (d.attachment_size/1048576).toFixed(1) : '';
    return ` <span class="hist-att is-ok" data-tip="邮件已附带升级包附件${mb?' '+mb+'MB':''}">${icon('file')}</span>`;
  }
  const labels = {
    skipped_too_large: '未附附件：包大小超过附件上限',
    skipped_size_reject: '未附附件：对方以体积超限拒收，已改为链接下载',
    download_failed: '未附附件：下载失败，正文提供官网链接',
    skipped_no_url: '未附附件：没有下载链接',
    skipped_empty: '未附附件：文件大小为 0'
  };
  return ` <span class="hist-att is-warn" data-tip="${labels[st]||'未附附件'}">${icon('alert')}</span>`;
}
function _histUrgencyBadge(u){
  const m={critical:['严重','is-crit'],high:['高','is-high']};
  const [label,cls]=m[u]||['普通','is-normal'];
  return `<span class="hist-urg ${cls}" data-tip="紧急度: ${escHtml(u||'normal')}">${label}</span>`;
}
async function history(){
  const _seq=_navSeq;
  const _q=new URLSearchParams(location.hash.split('?')[1]||'');
  let days=_q.get('days')||'30';
  // feat/customer-push-card 2026-09-02: 支持 cust query 下钻 (来自仪表盘客户推送卡片)
  const cust=_q.get('cust')||'';
  const rule=_q.get('rule')||'';
  const status=_q.get('status')||''; // ''=全部, 'failed'=仅失败投递(前端过滤)
  // 2026-11-09 P1: 后端支持 limit/page,原先没有 page → 第 2 页之后的数据永远看不到
  // 2026-12-28 UX 第一批: 每页 200→50,一屏可读,避免长表滚动疲劳
  const HIST_PAGE_SIZE=50;
  const page=Math.max(1,parseInt(_q.get('page')||'1',10)||1);
  let _apiUrl='/history?limit='+HIST_PAGE_SIZE+'&page='+page+'&days='+days;
  if(cust) _apiUrl+='&customer_id='+encodeURIComponent(cust);
  if(rule) _apiUrl+='&rule_id='+encodeURIComponent(rule);
  // 过滤下拉的候选项: 客户全量 + 订阅规则全量 (与列表并行拉取,不额外等一轮)
  const [r,custR,ruleR]=await Promise.all([
    api(_apiUrl),
    api('/customers').catch(()=>({data:[]})),
    api('/subscriptions').catch(()=>({data:[]}))
  ]);
  let list=r.data?.items||[];
  // 订阅规则 id → 名称（后端已带 rule_name,这里兜底兼容规则被改名/旧缓存）
  const ruleNameById=new Map((ruleR.data||[]).map(x=>[String(x.id),x.name||('规则#'+x.id)]));
  // 渠道类型 → 中文标签
  const botTypes = new Set(['wecom','dingtalk','feishu','webhook']);
  const _deliveryRows=h=>status==='failed'
    ? (h.deliveries||[]).filter(d=>d.delivery_status!=='sent')
    : (h.deliveries||[]);
  if(status==='failed') list=list.filter(h=>_deliveryRows(h).length);
  let html='', deliveryCount=0;
  list.forEach(h=>{
    const dels=_deliveryRows(h);
    const pushedAt=fmtTZ(h.pushed_at||h.first_seen_at||'',true);
    const prodName=String(h.product_name||'—');
    const pkgTypeName=typeCN(h.package_type)||'—';
    const fileName=String(h.file_name||'');
    if(!dels.length){
      deliveryCount++;
      html+=`<tr class="bg-subtle">
        <td class="hist-time">${pushedAt}</td>
        <td class="hist-cell"><span class="hist-ell" data-tip="—">—</span></td>
        <td class="hist-cell"><span class="hist-ell" data-tip="${escHtml(prodName)}">${escHtml(prodName)}</span></td>
        <td class="hist-cell"><span class="hist-ell" data-tip="${escHtml(pkgTypeName)}">${escHtml(pkgTypeName)}</span></td>
        <td class="hist-file"><span class="hist-file-txt" data-tip="${escHtml(fileName)}">${escHtml(fileName||'—')}</span></td>
        <td class="hist-urg-cell">${_histUrgencyBadge(h.urgency)}</td>
        <td class="hist-rule-cell"><span class="hist-ell is-empty">—</span></td>
        <td class="hist-cell"><span class="hist-ell">—</span></td>
        <td class="hist-cell"><span class="hist-ell">—</span></td>
        <td class="hist-status-cell"><span class="hist-status is-muted"><i class="hist-status-dot"></i>无投递</span></td>
        <td class="hist-op-cell">—</td></tr>`;
      return;
    }
    // 同一升级包的多条投递合并包信息单元格（rowspan），避免重复列刷屏
    const span=dels.length;
    const custName=(dels.map(d=>{
      const cn=String(d.channel_name||'');
      if(cn.includes('|Nsf0cus|')) return cn.split('|Nsf0cus|').slice(1).join('|Nsf0cus|');
      return d.customer_name||'';
    }).find(Boolean))||'—';
    const shared=[
      `<td rowspan="${span}" class="hist-time">${pushedAt}</td>`,
      `<td rowspan="${span}" class="hist-cell"><span class="hist-ell" data-tip="${escHtml(custName)}">${escHtml(custName)}</span></td>`,
      `<td rowspan="${span}" class="hist-cell"><span class="hist-ell" data-tip="${escHtml(prodName)}">${escHtml(prodName)}</span></td>`,
      `<td rowspan="${span}" class="hist-cell"><span class="hist-ell" data-tip="${escHtml(pkgTypeName)}">${escHtml(pkgTypeName)}</span></td>`,
      `<td rowspan="${span}" class="hist-file"><span class="hist-file-txt" data-tip="${escHtml(fileName)}">${escHtml(fileName||'—')}</span></td>`,
      `<td rowspan="${span}" class="hist-urg-cell">${_histUrgencyBadge(h.urgency)}</td>`
    ].join('');
    dels.forEach((d,i)=>{
      deliveryCount++;
      // 2026-07-11: channel_name 可能含客户名,格式 "<原渠道名>|Nsf0cus|<客户名>"
      const _SEP='|Nsf0cus|';
      let _chanName = d.channel_name || '';
      if (_chanName.includes(_SEP)) _chanName = _chanName.split(_SEP)[0];
      const chType=d.channel_type||'';
      const chChip=chType?chTypeChip(chType):'';
      const sender=chType==='email'?(d.sender||d.recipient||''):'';
      const chTip=[chTypeName(chType),_chanName,sender?`发件: ${sender}`:''].filter(Boolean).join('\n');
      const channelDisp=`<span class="hist-channel" data-tip="${escHtml(chTip)}">${chChip}<span class="hist-channel-name">${escHtml(_chanName||'—')}</span></span>`;
      const isBot=botTypes.has(chType);
      const recipient=d.recipient||'—';
      const rcptDisp=isBot
        ? '<span class="hist-ell is-empty" data-tip="群机器人渠道无个人收件人">—</span>'
        : `<span class="hist-ell" data-tip="${escHtml(recipient)}">${escHtml(recipient)}</span>`;
      // package_type: 同 chain-scoped 派生,d.derived_package_type 来自 delivery_log 的 chain_json 末项
      const ok=d.delivery_status==='sent';
      const ruleId=d.rule_id||0;
      const ruleName=String(d.rule_name||(ruleId?ruleNameById.get(String(ruleId)):'')||'—');
      const ruleDisp=ruleId
        ? `<button type="button" class="hist-rule-link" data-on-click="histSetFilter" data-args='${_dataArgs('rule', ruleId)}' data-tip="订阅规则：${escHtml(ruleName)}\n点击按此规则筛选">${escHtml(ruleName)}</button>`
        : '<span class="hist-ell is-empty" data-tip="无关联订阅规则">—</span>';
      html += `<tr class="bg-subtle">${i===0?shared:''}
        <td class="hist-rule-cell">${ruleDisp}</td>
        <td class="hist-channel-cell">${channelDisp}</td>
        <td class="hist-rcpt-cell">${rcptDisp}</td>
        <td class="hist-status-cell"><span class="hist-status ${ok?'is-ok':'is-err'}"><i class="hist-status-dot"></i>${ok?'成功':'失败'}</span>${_histAttachBadge(d)}</td>
        <td class="hist-op-cell"><button type="button" class="prod-act-btn" data-resend-sid="${h.id}" data-on-click="resendTargeted" data-args='${_dataArgs(h.id, d.channel_id||0, d.customer_id||0, '$el')}' data-tip="重新推送此投递" aria-label="重新推送">${icon('refresh')}</button></td>
      </tr>`;
    });
  });
  // 过滤条 — 订阅规则 / 客户 / 时间范围, 三者都写进 hash, 可分享也可从仪表盘卡片带 cust 下钻进来
  const _opt=(v,l,sel)=>`<option value="${v}" ${String(v)===String(sel)?'selected':''}>${escHtml(l)}</option>`;
  const ruleSel=`<select id="histRule" class="sel-sm dd max-w190" data-on-change="histSetFilter" data-args='${_dataArgs('rule', '$value')}' data-tip="按订阅规则过滤">${_opt('','全部订阅规则',rule)}${(ruleR.data||[]).map(x=>_opt(x.id,x.name||('规则#'+x.id),rule)).join('')}</select>`;
  const custSel=`<select id="histCust" class="sel-sm dd max-w190" data-on-change="histSetFilter" data-args='${_dataArgs('cust', '$value')}' data-tip="按客户过滤">${_opt('','全部客户',cust)}${(custR.data||[]).map(c=>_opt(c.id,c.name,cust)).join('')}</select>`;
  const daysSel=`<select id="histDays" class="sel-sm dd max-w190" data-on-change="histSetFilter" data-args='${_dataArgs('days', '$value')}'>${[[1,'近1天'],[3,'近3天'],[7,'近7天'],[30,'近30天'],[90,'近90天'],[365,'近1年'],[0,'全部']].map(([v,l])=>_opt(v,l,days)).join('')}</select>`;
  const total=r.data?.total||0;
  const pages=Math.max(1,Math.ceil(total/HIST_PAGE_SIZE));
  const _pgBtn=(dis)=>`class="btn btn-xs btn-outline px2-10${dis?' pager-btn-disabled':''}"`;
  const pager=`<div class="cfg-foot hist-pager"><span>共 <b class="text-body">${total}</b> 个包 · ${deliveryCount} 条投递 · 第 ${page}/${pages} 页 (每页 ${HIST_PAGE_SIZE} 包)</span><button ${_pgBtn(page<=1)} data-on-click="histSetPage" data-args='${_dataArgs(page-1)}'>← 上一页</button><button ${_pgBtn(page>=pages)} data-on-click="histSetPage" data-args='${_dataArgs(page+1)}'>下一页 →</button></div>`;
  const _hasFilter=!!(rule||cust||days!=='30'||page>1||status);
  const statusTabs=[['','全部'],['failed','仅失败']].map(([v,l])=>{
    const on=status===v;
    return `<button type="button" role="tab" aria-selected="${on}" class="prod-tab${on?' is-active':''}" data-on-click="histSetFilter" data-args='${_dataArgs('status', v)}'>${l}</button>`;
  }).join('');
  const resetBtn=_hasFilter?`<button class="btn btn-xs btn-outline" data-on-click="histResetFilter" data-tip="清除筛选并回到第 1 页">${icon('refresh')} 重置筛选</button>`:'';
  const refreshBtn=`<button class="btn btn-xs btn-outline" data-on-click="history" data-tip="刷新列表">${icon('refresh')} 刷新</button>`;
  const clearBtn=`<button class="btn btn-xs btn-outline hist-clear-btn" data-on-click="confirmClearHistory" data-tip="按「时间范围」清空更早的推送历史（不影响近 N 天记录）">${icon('trash')} 清空</button>`;
  if(navStale(_seq))return;
  document.getElementById('app').innerHTML=`<div class="card hist-card"><div class="card-hd">${icon('history')}推送历史 <span class="ml-auto flex items-center gap6">${resetBtn}${refreshBtn}${clearBtn}</span></div><div class="card-bd pt0">
    <div class="hist-toolbar"><div class="hist-tabs" role="tablist" aria-label="按投递结果筛选">${statusTabs}</div><div class="hist-toolbar-right">${ruleSel}${custSel}${daysSel}</div></div>
    <div class="tbl-scroll hist-wrap"><table class="hist-tbl"><thead><tr><th class="w132">时间</th><th class="w88">客户</th><th class="w152">产品</th><th class="w132">类型</th><th>文件名</th><th class="w80">紧急度</th><th class="w152">订阅规则</th><th class="w178">渠道</th><th class="w160">收件人</th><th class="w96">状态</th><th class="w64">操作</th></tr></thead><tbody>${html||`<tr><td colspan="11" class="empty">${emptyStateHtml('history','暂无推送记录','创建订阅规则并触发采集后，系统会把每次推送的时间、渠道与结果记录在这里','<button class="btn btn-xs btn-primary" data-on-click="subscriptions">查看订阅规则</button>')}</td></tr>`}</tbody></table></div>${pager}</div></div>`;
}

// 翻页: 只改 page, 保留当前过滤条件
function histSetPage(n){
  const q=new URLSearchParams(location.hash.split('?')[1]||'');
  if(!q.get('days'))q.set('days','30');
  q.set('page',String(Math.max(1,n|0)));
  location.hash='history?'+q.toString();
  history();
}

// 重置全部筛选条件并回到第 1 页（默认近 30 天）
function histResetFilter(){
  location.hash='history?days=30';
  history();
}

// 改写 hash 里的过滤条件再重渲染;val 为空 = 清除该条件
function histSetFilter(key,val){
  const q=new URLSearchParams(location.hash.split('?')[1]||'');
  if(!q.get('days'))q.set('days','30');
  if(val)q.set(key,val);else q.delete(key);
  q.delete('page');   // 换过滤条件后回到第 1 页,否则会停在一张空页
  location.hash='history?'+q.toString();
  history();
}
async function confirmClearHistory(){
  let days=document.getElementById('histDays')?.value||'30';
  let label=days==='0'?'全部':`早于近 ${days} 天的`;
  await confirmAct(`确认清空${label}推送历史记录？此操作不可撤销。`, async ()=>{const r=await api('/history?days='+(days==='0'?'':days),{method:'DELETE'});toast(r.message||'已清空',r.code===0?'success':'error');if(r.code===0)history();}, 'trash', '确认清空', true, '', 'danger');
}

// ── Settings ──
function _toggleMaintenance(el){
  const v=el.checked?'1':'0';
  const flag=el.closest('.cfg-flag');
  if(flag)flag.classList.toggle('is-on-warn',!!el.checked);
  api('/settings/config',{method:'PUT',body:JSON.stringify({maintenance_mode:v})})
    .then(r=>toast(r.code===0?(v==='1'?'维护模式已开启':'维护模式已关闭'):'失败',r.code===0?'success':'error'));
}
function _webAllowlistSummary(enabled, raw){
  if(enabled!=='1') return '仅允许指定 IP / CIDR 访问页面与接口，本机回环始终放行';
  const items=(raw||'').split(/[,;\n]/).map(s=>s.trim()).filter(Boolean);
  if(!items.length) return '当前仅本机回环可访问 · 点「配置」添加来源';
  const shown=items.slice(0,2).join('、')+(items.length>2?' 等':'');
  return `已允许 ${items.length} 个来源：${shown} · 本机回环始终放行`;
}
function _updateWebAllowlistSummary(enabled, raw){
  const row=document.getElementById('cfg-weballow-row');
  if(row)row.dataset.list=raw||'';
  const desc=row?.querySelector('.cfg-flag-desc');
  if(desc)desc.textContent=_webAllowlistSummary(enabled, raw);
  if(row)row.classList.toggle('is-on-danger',enabled==='1');
}
async function _toggleWebAllowlist(el){
  const v=el.checked?'1':'0';
  const apply=async()=>{
    const r=await api('/settings/config',{method:'PUT',body:JSON.stringify({web_allowlist_enabled:v})});
    if(r.code===0){
      el.checked=(v==='1');
      _updateWebAllowlistSummary(v,document.getElementById('cfg-weballow-row')?.dataset.list||'');
      toast(v==='1'?'Web 访问白名单已启用':'Web 访问白名单已关闭');
    }else{
      el.checked=(v==='0');
      toast(r.message||'保存失败','error');
    }
  };
  if(v==='1'){
    el.checked=false;
    await confirmAct('确认启用「Web 访问来源白名单」？\n\n启用后页面、静态资源与全部接口仅允许已配置的 IP / CIDR 访问；未配置时仅允许本机回环。可点本行「配置」添加来源。校验 TCP 对端，请求头不可伪造。\n\n本机回环（127.0.0.1 / ::1）始终放行，SSH 隧道管理通道不受影响；若误将自己排除，需从本机或白名单内 IP 进入系统配置页修改。Docker 部署请务必把网桥网关 IP 加入列表。', apply,'alert','确认启用',true,'','danger');
  }else await apply();
}
async function openWebAllowlistModal(){
  const r=await api('/settings/config').catch(()=>({data:{}}));
  const cfg=r.data||{};
  const ip=cfg.current_remote_ip||'未知';
  const body=`<div class="wl-modal-body">
    <p class="cfg-hint">IP / CIDR，逗号或换行分隔；留空则仅本机回环。校验 TCP 对端，请求头不可伪造；本机回环始终放行。</p>
    <textarea id="cfg-web-allowlist" class="cfg-allowlist-input" rows="3" placeholder="例如：10.0.0.0/8, 172.19.0.1, 203.0.113.5">${escHtml(cfg.web_allowlist||'')}</textarea>
    <div class="wl-modal-ft">
      <span class="cfg-hint" id="web-allowlist-current" data-ip="${escAttr(ip)}">当前来源：${escHtml(ip)}</span>
      <button type="button" class="btn btn-outline btn-xs" data-on-click="fillCurrentRemoteIp">填入当前来源</button>
    </div>
  </div>`;
  await confirmAct('Web 访问来源白名单', async()=>{
    // confirmAct 先移除弹窗再执行回调，因此用 draft 缓存输入值
    const val=(window._webAllowlistDraft||'').trim();
    const res=await api('/settings/config',{method:'PUT',body:JSON.stringify({web_allowlist:val})});
    if(res.code===0){
      _updateWebAllowlistSummary(document.getElementById('cfg-weballow')?.checked?'1':'0',val);
      toast('白名单已应用');
    }else toast(res.message||'保存失败','error');
    delete window._webAllowlistDraft;
  },'key','保存白名单',false,body,'primary');
  const ta=document.getElementById('_confirmBox')?.querySelector('#cfg-web-allowlist');
  if(ta){
    window._webAllowlistDraft=ta.value;
    ta.addEventListener('input',()=>{window._webAllowlistDraft=ta.value;});
    ta.addEventListener('change',()=>{window._webAllowlistDraft=ta.value;});
  }
}
function fillCurrentRemoteIp(){
  const ip=document.getElementById('web-allowlist-current')?.dataset.ip;
  const el=document.getElementById('cfg-web-allowlist');
  if(!ip||!el)return;
  const items=el.value.split(/[,;\n]/).map(s=>s.trim()).filter(Boolean);
  if(!items.includes(ip))items.push(ip);
  el.value=items.join(', ');
  window._webAllowlistDraft=el.value;
}

async function clearAttachCache(){
  await confirmAct('清空附件缓存？不影响已发送的邮件，下次发送会重新下载。', async ()=>{
    const r=await api('/settings/attachment-cache/clear',{method:'POST',body:'{}'});
    if(r.code===0){toast(r.message||'已清理缓存');settings();}
    else toast(r.message||'清理失败','error');
  }, 'trash', '确认清理', false, '', 'warn');
}

async function settings(){
  const _seq=_navSeq;
  const r=await api('/settings/config').catch(()=>({data:{}}));
  const cfg=r.data||{};
  // 获取渠道列表（用于系统事件通知渠道选择）
  const ch=await api('/channels').catch(()=>({data:[]}));
  cfg.channels=ch.data||[];
  // 获取系统事件配置
  const ev=await api('/settings/event-config').catch(()=>({data:{}}));
  cfg.event_enabled=ev.data?.enabled||false;
  cfg.event_channel_id=ev.data?.channel_id||null;
  cfg.event_types=ev.data?.event_types||[];
  // 检查采集状态
  let isCollecting=false;
  try{const cr=JSON.parse(cfg.collection_running||'{}');isCollecting=cr.status==='1';}catch(e){}
  const bkTotal=Number(cfg.backup_total_size)||0;
  const bkTotalText=(bkTotal/1048576).toFixed(1)+' MB';
  // 附件缓存：默认关闭；占用按实际目录统计
  const acEnabled=cfg.attachment_cache_enabled==='1';
  const acBytes=Number(cfg.attachment_cache_total_size)||0;
  const acCount=Number(cfg.attachment_cache_count)||0;
  const acText=(acBytes/1048576).toFixed(1)+' MB（'+acCount+' 个文件）';
  // 磁盘剩余：低于安全阈值时缓存会跳过，需要显式提示
  const acFree=Number(cfg.attachment_cache_free_bytes)||0;
  const acFreeMin=Number(cfg.attachment_cache_min_free_bytes)||1073741824;
  const acFreeText=acFree>0?(acFree/1048576).toFixed(0)+' MB':'--';
  const acFreeMinText=(acFreeMin/1048576).toFixed(0)+' MB';
  const acLowDisk=acFree>0&&acFree<acFreeMin;

  if(navStale(_seq))return;
  document.getElementById('app').innerHTML=`<div class="card settings-card"><div class="card-hd settings-hd items-center">
    ${icon('settings')}<span>系统配置</span>
    <span class="settings-hd-note">即时生效项拨动即提交，其余修改请点击下方保存</span>
  </div>
  <div class="settings-save-bar" id="settings-save-bar">
    <span id="settings-save-state" class="settings-save-state">${isCollecting?'采集进行中 · 保存将同时停止采集':'修改后点击右侧按钮保存'}</span>
    <span class="ml-auto flex items-center gap8">
      <button class="btn btn-sm ${isCollecting?'btn-danger':'btn-primary'}" data-on-click="${isCollecting?'forceStopAndSave':'saveSettings'}">${icon('check')} ${isCollecting?'强制停止并保存':'保存配置'}</button>
    </span>
  </div>
  <div class="card-bd">
    ${isCollecting?`<div class="obs-alert danger">${icon('alert')} 采集正在进行中，保存配置将同时停止采集</div>`:''}
    <div class="cfg-switches">
      <div class="cfg-section cfg-switch-group is-instant">
        <div class="cfg-section-hd">${icon('zap')}即时生效开关 <span class="cfg-effect">拨动即提交</span></div>
        <div class="cfg-switch-grid">
        <div class="cfg-flag${cfg.maintenance_mode==='1'?' is-on-warn':''}">
          <div class="cfg-flag-copy"><div class="cfg-flag-title">${icon('pause')}<span>维护模式</span></div><span class="cfg-flag-desc">开启后所有推送静默（采集照常），调试时避免误发通知</span></div>
          <label class="toggle-switch"><input type="checkbox" id="cfg-maintenance" ${cfg.maintenance_mode==='1'?'checked':''} data-on-change="_toggleMaintenance" data-args='${_dataArgs('$el')}'><span class="toggle-slider"></span></label>
        </div>
        <div class="cfg-flag${cfg.web_allowlist_enabled==='1'?' is-on-danger':''}" id="cfg-weballow-row" data-list="${escAttr(cfg.web_allowlist||'')}">
          <div class="cfg-flag-copy"><div class="cfg-flag-title">${icon('key')}<span>Web 访问来源白名单</span><button type="button" class="btn btn-outline btn-xs cfg-allowlist-edit" data-on-click="openWebAllowlistModal">配置</button></div><span class="cfg-flag-desc">${escHtml(_webAllowlistSummary(cfg.web_allowlist_enabled, cfg.web_allowlist))}</span></div>
          <label class="toggle-switch"><input type="checkbox" id="cfg-weballow" ${cfg.web_allowlist_enabled==='1'?'checked':''} data-on-change="_toggleWebAllowlist" data-args='${_dataArgs('$el')}'><span class="toggle-slider"></span></label>
        </div>
        <div class="cfg-flag${cfg.scheduler_enabled!=='0'?' is-on':''}">
          <div class="cfg-flag-copy"><div class="cfg-flag-title">${icon('activity')}<span>启用调度器</span></div><span class="cfg-flag-desc">关闭后采集和心跳任务暂停，可用于维护调试</span></div>
          <label class="toggle-switch"><input id="cfg-scheduler-enabled" type="checkbox" ${cfg.scheduler_enabled!=='0'?'checked':''} data-on-change="handleSchedulerToggle" data-args='${_dataArgs('$el')}'><span class="toggle-slider"></span></label>
        </div>
        </div>
      </div>
      <div class="cfg-section cfg-switch-group">
        <div class="cfg-section-hd">${icon('settings')}保存后生效开关 <span class="cfg-effect is-muted-eff">随「保存配置」提交</span></div>
        <div class="cfg-switch-grid">
        <div class="cfg-flag">
          <div class="cfg-flag-copy"><div class="cfg-flag-title">${icon('database')}<span>附件本地缓存</span></div><span class="cfg-flag-desc">同一文件在有效期内发给多个客户时只下载一次，按 MD5 校验${acLowDisk?' · 磁盘剩余不足，开启后也会跳过':''}</span></div>
          <label class="toggle-switch"><input id="cfg-attach-cache-enabled" type="checkbox" ${acEnabled?'checked':''} data-on-change="_setDisplay" data-args='${_dataArgs('attach-cache-opts','$checked')}'><span class="toggle-slider"></span></label>
        </div>
        <div class="cfg-flag">
          <div class="cfg-flag-copy"><div class="cfg-flag-title">${icon('pause')}<span>静默时段</span></div><span class="cfg-flag-desc">${cfg.quiet_hours_enabled==='1'?'每日 '+escHtml(cfg.quiet_hours_start||'22:00')+' – '+escHtml(cfg.quiet_hours_end||'08:00')+' 不发送任何通知（采集照常）':'开启后指定时段内不发送邮件 / Webhook 通知（采集照常）'}</span></div>
          <label class="toggle-switch"><input type="checkbox" id="cfg-quiet-enabled" ${cfg.quiet_hours_enabled==='1'?'checked':''} data-on-change="_setDisplay" data-args='${_dataArgs('quiet-times', '$checked')}' aria-label="启用静默时段"><span class="toggle-slider"></span></label>
        </div>
        <div class="cfg-flag">
          <div class="cfg-flag-copy"><div class="cfg-flag-title">${icon('refresh')}<span>主动心跳</span></div><span class="cfg-flag-desc">开启后定时发送心跳请求维持 Session 活跃，间隔在「探测与预检」中设置</span></div>
          <label class="toggle-switch"><input type="checkbox" id="cfg-heartbeat-enabled" ${cfg.heartbeat_enabled==='1'?'checked':''} data-on-change="_setDisplay" data-args='${_dataArgs('heartbeat-interval-row', '$checked')}'><span class="toggle-slider"></span></label>
        </div>
        <div class="cfg-flag">
          <div class="cfg-flag-copy"><div class="cfg-flag-title">${icon('check')}<span>每日渠道体检</span></div><span class="cfg-flag-desc">每天 04:00 对邮件渠道只做 SMTP 连接+登录（不发信），失败产生「渠道体检失败」事件</span></div>
          <label class="toggle-switch"><input type="checkbox" id="cfg-channel-health" ${cfg.channel_health_enabled==='0'?'':'checked'}><span class="toggle-slider"></span></label>
        </div>
        <div class="cfg-flag">
          <div class="cfg-flag-copy"><div class="cfg-flag-title">${icon('history')}<span>升级包超期检测</span></div><span class="cfg-flag-desc">每 6 小时按全量发布日期基线动态判断超期，每次采集到新包自动更新基线并调整阈值；默认关闭，关闭后不再检查、不再写入事件</span></div>
          <label class="toggle-switch"><input type="checkbox" id="cfg-release-watch" ${cfg.release_watch_enabled==='1'?'checked':''}><span class="toggle-slider"></span></label>
        </div>
        <div class="cfg-flag">
          <div class="cfg-flag-copy"><div class="cfg-flag-title">${icon('alert')}<span>启用系统事件通知</span></div><span class="cfg-flag-desc">系统异常时发送告警通知，与订阅规则推送独立；渠道与事件类型见下方「系统事件通知」</span></div>
          <label class="toggle-switch"><input id="cfg-event-enabled" type="checkbox" ${cfg.event_enabled?'checked':''} data-on-change="_setBlock" data-args='${_dataArgs('event-config-area', '$checked')}'><span class="toggle-slider"></span></label>
        </div>
        </div>
      </div>
    </div>
    <div class="cfg-grid">
    <div class="cfg-col"><div class="cfg-section">
      <div class="cfg-section-hd">${icon('activity')}采集设置</div>
      <div class="cfg-row">
        <div class="form-group"><label>采集间隔 <span class="cfg-unit">(小时)</span></label><input id="cfg-interval" type="number" value="${cfg.collect_interval||4}" min="1" max="24"><p class="cfg-hint">快速采集周期，建议1-4小时；过短易被封IP</p></div>
      </div>
      <div class="cfg-row">
        <div class="form-group"><label>速率下限 <span class="cfg-unit">(秒)</span></label><input id="cfg-delay-min" type="number" value="${cfg.collect_delay_min||1.0}" min="0.1" max="10" step="0.1"><p class="cfg-hint">每次请求间隔随机下限，建议0.3-1秒</p></div>
        <div class="form-group"><label>速率上限 <span class="cfg-unit">(秒)</span></label><input id="cfg-delay-max" type="number" value="${cfg.collect_delay_max||3.0}" min="0.1" max="10" step="0.1"><p class="cfg-hint">每次请求间隔随机上限，建议不超过5秒</p></div>
      </div>
      <div class="cfg-row">
        <div class="form-group"><label>升级包跟踪数量</label>
          <select id="cfg-pkg-track" class="dd">
            <option value="5" ${(cfg.pkg_track_limit||'5')==='5'?'selected':''}>最新 5 个（默认）</option>
            <option value="3" ${cfg.pkg_track_limit==='3'?'selected':''}>最新 3 个</option>
            <option value="10" ${cfg.pkg_track_limit==='10'?'selected':''}>最新 10 个</option>
            <option value="all" ${cfg.pkg_track_limit==='all'?'selected':''}>全部（不推荐）</option>
          </select>
          <p class="cfg-hint">每轮只入库/推送最新的 N 个包，下一轮采集生效、无需重启</p>
        </div>
      </div>
      <div class="cfg-row">
        <div class="form-group"><label>站点域名 <span class="cfg-unit">(绿盟更新站)</span></label>
          <input id="cfg-vendor-base" type="url" value="${escHtml(cfg.vendor_base_url||'https://update.nsfocus.com')}" placeholder="https://update.nsfocus.com">
          <p class="cfg-hint">扫描、探测、通知与页面链接统一使用该地址，变更时自动迁移历史快照；环境变量 MONITOR_SITE_BASE_URL 优先</p>
        </div>
      </div>
    </div>

    <div class="cfg-section">
      <div class="cfg-section-hd">${icon('database')}存储与保留</div>
      <div class="cfg-stats">
        <span class="cfg-stat">上次备份 <b>${cfg.backup_last_at?fmtTZ(cfg.backup_last_at,true):'暂无'}</b></span>
        <span class="cfg-stat">备份占用 <b>${bkTotalText}</b></span>
        <span class="cfg-stat${acLowDisk?' is-warn':''}">磁盘剩余 <b>${acFreeText}</b></span>
      </div>
      <div class="cfg-row">
        <div class="form-group"><label>附件上限 <span class="cfg-unit">(MB)</span></label><input id="cfg-attach" type="number" value="${Math.min(100,parseInt(cfg.attachment_max_mb||10,10)||10)}" min="1" max="100"><p class="cfg-hint">1–100 MB（100 MB 为硬上限）；超过则正文只给下载地址，建议不超过 50 MB</p></div>
      </div>
      <div id="attach-cache-opts" class="${acEnabled?'':'hidden'}">
        <div class="cfg-row">
          <div class="form-group"><label>缓存有效期 <span class="cfg-unit">(小时)</span></label><input id="cfg-attach-cache-ttl" type="number" value="${cfg.attachment_cache_ttl_hours||24}" min="1" max="720"><p class="cfg-hint">默认 24 小时，过期后自动删除并在下次发送时重新下载</p></div>
          <div class="form-group"><label>缓存上限 <span class="cfg-unit">(MB)</span></label><input id="cfg-attach-cache-max" type="number" value="${cfg.attachment_cache_max_mb||100}" min="10" max="4096"><p class="cfg-hint">超出后按最旧优先淘汰</p></div>
        </div>
        <p class="cfg-hint"><span class="cfg-stat">当前占用 <b>${acText}</b> · 磁盘剩余 ${acFreeText}（安全阈值 ${acFreeMinText}）</span> <button type="button" class="btn btn-xs btn-outline" data-on-click="clearAttachCache">${icon('trash')} 清理</button></p>
        ${acLowDisk?`<p class="cfg-hint text-warn fw600">${icon('alert')} 当前磁盘剩余 ${acFreeText}，已低于安全阈值，开启后也会跳过缓存</p>`:''}
      </div>
      <div class="cfg-row">
        <div class="form-group"><label>历史保留条数 <span class="muted-10">(每版本+包类型组合)</span></label><input id="cfg-snapshots-per-group" type="number" value="${cfg.snapshots_per_group||5}" min="1" max="10"><p class="cfg-hint">每个「版本+包类型」组合保留的快照数，超出自动删旧（存储与采集数据页共用）</p></div>
      </div>
      <div class="cfg-row">
        <div class="form-group"><label>自动备份间隔 <span class="cfg-unit">(天)</span></label><input id="cfg-backup-days" type="number" value="${cfg.backup_interval_days||30}" min="1" max="365"><p class="cfg-hint">每天 03:30 检查，距上次备份超 N 天生成</p></div>
        <div class="form-group"><label>保留份数</label><input id="cfg-backup-keep" type="number" value="${cfg.backup_keep_count||6}" min="1" max="24"><p class="cfg-hint">超出后自动删最旧；调小并保存会立即清理多余备份（不可恢复）</p></div>
      </div>
    </div>

    <div class="cfg-section">
      <div class="cfg-section-hd">${icon('users')}通知联系信息 <span class="cfg-effect is-muted-eff">三项全填才展示</span></div>
      <p class="cfg-section-sub">在邮件正文与底部展示运维联系方式，降低第三方 SMTP 发件被误判为钓鱼邮件的概率；<span class="text-amber-dark">姓名、邮箱、电话三项必须全部填写</span>。</p>
      <div class="cfg-row">
        <div class="form-group"><label>工程师姓名</label><input id="cfg-ops-name" type="text" value="${cfg.ops_contact_name||''}" placeholder="如:张三" maxlength="50"></div>
        <div class="form-group"><label>工程师邮箱</label><input id="cfg-ops-email" type="email" value="${cfg.ops_contact_email||''}" placeholder="如:zhangsan@company.com" maxlength="100"></div>
      </div>
      <div class="cfg-row">
        <div class="form-group"><label>联系电话</label><input id="cfg-ops-phone" type="tel" value="${cfg.ops_contact_phone||''}" placeholder="如:138-0000-0000" maxlength="30"><p class="cfg-hint">邮件中会渲染为 tel: 链接,手机端可点击直接拨号</p></div>
      </div>
    </div>

    </div>
    <div class="cfg-col"><div class="cfg-section">
      <div class="cfg-section-hd">${icon('refresh')}探测与预检</div>
      <div class="cfg-row${cfg.heartbeat_enabled==='1'?'':' hidden'}" id="heartbeat-interval-row">
        <div class="form-group"><label>心跳间隔 <span class="cfg-unit">(分钟)</span></label><input id="cfg-heartbeat" type="number" value="${cfg.heartbeat_interval||30}" min="5" max="120"><p class="cfg-hint">Session 保活间隔，默认30分钟</p></div>
      </div>
      <div class="cfg-row">
        <div class="form-group"><label>预检 URL <span class="tp" data-tip="采集前/主动心跳时用于快速探测 Session 状态的轻量接口。\n\n【判定机制】\n• HTTP 200 + 正常 HTML → Session 正常\n• 重定向到 /update/upLic → Session 已过期(vendor 把过期会话踢到 license 页)\n• 响应 body 含 downloadsVm/id → Session 被虚拟化上下文污染(被带进 upLic/Vm 格式上下文,返回的不是预期页面)\n\n【选择建议】需是返回 v2 升级包列表的轻量 GET 接口,响应稳定 + 无重定向。默认 /update/listBvsV6/v/bvssys 是绿盟升级站点默认入口(对应 v2 升级包列表页)。改错会导致 Session 状态判错:过期/污染漏报或误报。\n\n【生效时机】保存后下次采集/心跳生效,无需重启进程。">ⓘ</span></label>
          <div class="flex gap6 items-center">
            <input class="bg-subtle flex-1" id="cfg-heartbeat-url" type="text" value="${cfg.heartbeat_url||'/update/listBvsV6/v/bvssys'}" placeholder="/update/listBvsV6/v/bvssys" readonly>
            <button type="button" id="cfg-heartbeat-url-edit" class="btn btn-xs btn-outline" data-on-click="editHeartbeatUrl">${icon('edit')} 编辑</button>
          </div>
          <p class="cfg-hint">默认 /update/listBvsV6/v/bvssys；修改会影响 Session 状态判断，需二次确认</p>
        </div>
      </div>
    </div>

    <div class="cfg-section">
      <div class="cfg-section-hd">${icon('pause')}静默与频率</div>
      <div id="quiet-times" class="${cfg.quiet_hours_enabled==='1'?'':'hidden'}">
        <div class="cfg-row cfg-row-inline">
          <div class="form-group"><label>静默开始时间</label><input id="cfg-quiet-start" type="time" value="${cfg.quiet_hours_start||'22:00'}"></div>
          <span class="cfg-sep">—</span>
          <div class="form-group"><label>静默结束时间</label><input id="cfg-quiet-end" type="time" value="${cfg.quiet_hours_end||'08:00'}"></div>
        </div>
        <p class="cfg-hint mt-neg6">此时段内不发送任何通知（邮件/Webhook），采集仍正常进行</p>
      </div>
      <p class="cfg-section-sub">防止 Bug 导致邮件轰炸。0=不限制。</p>
      <div class="cfg-row">
        <div class="form-group"><label>全局-每小时上限</label><input id="cfg-email-global-h" type="number" value="${cfg.email_global_hourly_limit||100}" min="0" max="9999"></div>
        <div class="form-group"><label>全局-每天上限</label><input id="cfg-email-global-d" type="number" value="${cfg.email_global_daily_limit||500}" min="0" max="99999"></div>
      </div>
      <div class="cfg-row">
        <div class="form-group"><label>客户-每小时上限</label><input id="cfg-email-cust-h" type="number" value="${cfg.email_customer_hourly_limit||10}" min="0" max="9999"><p class="cfg-hint">每个客户独立计数</p></div>
        <div class="form-group"><label>客户-每天上限</label><input id="cfg-email-cust-d" type="number" value="${cfg.email_customer_daily_limit||50}" min="0" max="99999"><p class="cfg-hint">每个客户独立计数</p></div>
      </div>
    </div>

    <div class="cfg-section">
      <div class="cfg-section-hd">${icon('alert')}系统事件通知</div>
      <div id="event-config-area" class="${cfg.event_enabled?'':'hidden'}">
        <div class="cfg-row">
          <div class="form-group"><label>通知渠道</label>
            <select class="dd" id="cfg-event-channel">
              <option value="">-- 选择渠道 --</option>
              ${(cfg.channels||[]).filter(ch=>ch.type!=='email').map(ch=>`<option value="${ch.id}" ${cfg.event_channel_id==ch.id?'selected':''}>${escHtml(ch.name)} (${escHtml(chTypeName(ch.type))})</option>`).join('')}
            </select>
            <p class="cfg-hint">通知将发送到此渠道（需先在渠道管理中添加）。仅支持企微/钉钉/飞书：邮件渠道已不保存收件人，系统通知会发不出去</p>
          </div>
        </div>
        <div class="cfg-row">
          <div class="form-group"><label>事件类型</label>
            <div class="flex wrap gap8 mt6 nowrap">
              <label class="cfg-event-label"><input type="checkbox" class="cfg-event-type" value="push_summary" ${(cfg.event_types||[]).includes('push_summary')?'checked':''}> 推送汇总</label>
              <label class="cfg-event-label"><input type="checkbox" class="cfg-event-type" value="collection_summary" ${(cfg.event_types||[]).includes('collection_summary')?'checked':''}> 采集完成</label>
              <label class="cfg-event-label"><input type="checkbox" class="cfg-event-type" value="log_error" ${(cfg.event_types||[]).includes('log_error')?'checked':''}> 日志异常<span class="muted-11">（含心跳/采集/邮件/网络/系统错误）</span></label>
              <label class="cfg-event-label"><input type="checkbox" class="cfg-event-type" value="session_error" ${(cfg.event_types||[]).includes('session_error')?'checked':''}> Session异常</label>
              <label class="cfg-event-label"><input type="checkbox" class="cfg-event-type" value="channel_error" ${(cfg.event_types||[]).includes('channel_error')?'checked':''}> 渠道体检失败</label>
              <label class="cfg-event-label"><input type="checkbox" class="cfg-event-type" value="delivery_error" ${(cfg.event_types||[]).includes('delivery_error')?'checked':''}> 投递终止</label>
              <label class="cfg-event-label"><input type="checkbox" class="cfg-event-type" value="release_overdue" ${(cfg.event_types||[]).includes('release_overdue')?'checked':''}> 升级包超期</label>
              <label class="cfg-event-label"><input type="checkbox" class="cfg-event-type" value="release_recovered" ${(cfg.event_types||[]).includes('release_recovered')?'checked':''}> 升级包恢复</label>
            </div>
            <p class="cfg-hint">推送汇总合并本 cycle 所有推送成功/失败详情(单条不再发);采集完成=cycle 末汇总;空=全部启用</p>
          </div>
        </div>
        <div class="cfg-row">
          <div class="form-group"><label>心跳通知</label>
            <div class="flex wrap gap8 mt6 nowrap">
              <label class="cfg-event-label"><input type="checkbox" id="cfg-hb-notify-failure" ${(cfg.heartbeat_log_notify_on_failure===undefined?'1':cfg.heartbeat_log_notify_on_failure)==='1'?'checked':''}> 失效通知（过期 / 污染 / 错误）</label>
              <label class="cfg-event-label"><input type="checkbox" id="cfg-hb-notify-success" ${cfg.heartbeat_log_notify_on_success==='1'?'checked':''}> 恢复正常也通知</label>
            </div>
            <p class="cfg-hint">同一 Session 持续同一状态只通知一次，状态变化才再次推送；心跳类通知同样受「日志异常」事件类型开关控制</p>
          </div>
        </div>
      </div>
    </div>

    </div>
    <p class="obs-foot mt12">「即时生效开关」拨动即提交；其余修改请点击上方「保存配置」。</p>
  </div></div>
`;
  // 表单有改动时在标题旁提示，避免误以为开关类配置已自动保存
  const body=document.querySelector('.settings-card .card-bd');
  if(body){
    const markDirty=e=>{
      const t=e.target;
      if(!t||!t.closest) return;
      // 即时生效的开关已自行保存，不计入未保存修改
      if(t.closest('.cfg-switch-group.is-instant')||t.closest('.cfg-allowlist')||t.id==='cfg-scheduler-enabled') return;
      _settingsMarkDirty();
    };
    body.addEventListener('input',markDirty);
    body.addEventListener('change',markDirty);
  }
}

function _settingsMarkDirty(){
  const el=document.getElementById('settings-save-state');
  if(el){
    el.textContent='有未保存修改';
    el.className='settings-save-state is-dirty';
  }
  document.getElementById('settings-save-bar')?.classList.add('is-dirty');
}

function _settingsSaved(){
  const el=document.getElementById('settings-save-state');
  if(el){
    el.textContent='已保存';
    el.className='settings-save-state is-saved';
  }
  document.getElementById('settings-save-bar')?.classList.remove('is-dirty');
}

// 自动发现 banner — 仅在产品管理页面显示，支持手动关闭/重新打开
// 由 products() 和 MutationObserver 触发
let _discObs;
function _initDiscObserver(){
  if(_discObs) return;
  const app=document.getElementById('app');
  if(!app) return;
  _discObs=new MutationObserver(()=>{ _checkDiscBanner(); });
  _discObs.observe(app,{childList:true});
}
function _checkDiscBanner(fromNav){
  if(!U) return;  // 未登录不发请求，避免 /auth/me 之前的 401 噪音
  // 只在产品管理页面处理；侧边栏 [data-page="products"] 始终存在，不能作为当前页判断
  const isProductsPage=!!document.getElementById('disc-area');
  if(!isProductsPage) return;
  // 仅切页/新任务时重置隐藏态；MutationObserver 触发时尊重用户已关闭的选择
  if(fromNav) window._discBannerHidden=false;
  if(window._discBannerHidden) return;
  if(window._discTimer){clearInterval(window._discTimer);window._discTimer=null;}
  api('/system/products/discover/status').then(s=>{
    if(s.code===0 && s.data?.active){
      _showDiscBanner(s.data);
    } else if(s.code===0 && s.data?.phase==='done' && (window._discLastDone || s.data.result)){
      // 页面刷新后 window._discLastDone 丢失，优先用 is_stale 标记提示用户
      if(s.data.is_stale){
        // 服务重启恢复：保存结果到内存，按钮变为待确认状态，等用户点击按钮再显示弹窗
        window._pendingDiscResult=s.data.result;
        window._pendingDiscStale=true;
        updateNavPendingBadge();
      } else if(window._discLastDone){
        showDiscoverResult(window._discLastDone);
      }
      window._discLastDone=null;
    }
  });
}
function _hideDiscBanner(){
  window._discBannerHidden=true;
  if(window._discTimer){clearInterval(window._discTimer);window._discTimer=null;}
  const b=document.getElementById('disc-banner');
  if(b) b.remove();
  // 显示一个小悬浮按钮，点击恢复 banner
  if(document.getElementById('disc-mini-btn')) return;
  const mini=document.createElement('div');
  mini.id='disc-mini-btn';
  mini.className='disc-mini-btn';
  mini.innerHTML='<span class="fs15">🔍</span><span>自动发现进行中…</span>';
  mini.onclick=async()=>{
    mini.remove();
    const s=await api('/system/products/discover/status');
    if(s.code===0 && s.data?.active) _showDiscBanner(s.data);
  };
  document.body.appendChild(mini);
}

// ── Collect banner (2026-08-21) ─────────────────────────────────────────
// 仿 _showDiscBanner 风格: 底部悬浮卡片 + 进度条 + 阶段文案, 替代旧的
// 顶部红条 (dashRunningBar / .collecting-warning)。 配色用 primary 蓝,
// 区别于 auto-discover 的紫色, 避免视觉混淆。
function collectPhaseLabel(phase) {
  return {
    'init': '初始化',
    'starting': '启动中',
    'collecting': '采集中',
    'detecting': '变更检测',
    'notifying': '推送通知',
    'done': '已完成',
    'error': '采集失败',
    'cancelled': '已取消',
  }[phase] || phase || '处理中';
}
function _collectPhaseText(state) {
  // 阶段文案由 phase 决定，current_product 仅在 collecting 阶段附加；
  // 否则 detecting/notifying 阶段会残留上一个产品名（甚至 "Starting..."）。
  const label = collectPhaseLabel(state.phase);
  if (state.phase === 'collecting' && state.current_product && state.current_product !== 'Starting...') {
    return label + ' · ' + state.current_product;
  }
  return label;
}
function _collectBannerHasError(state) {
  return (state.errors && state.errors.length > 0) || state.status === 'error';
}

function _collectBannerHtml(state) {
  // 纯函数: state → HTML 字符串 (不含 DOM 操作)。
  // pct 直接按 products_done / products_total 算 (0-100%), 不做 ETA 估算。
  const isError = state.phase === 'error';
  const hasError = _collectBannerHasError(state);
  const isDone = state.phase === 'done' || isError;
  const pct = isDone ? 100 :
    (state.products_total > 0 ?
      Math.min(100, Math.round((state.products_done / state.products_total) * 100)) : 0);
  const phaseText = _collectPhaseText(state);
  // 失败/含异常用橙红，正常完成用绿色，进行中用 primary 蓝
  const titleText = isError ? '❌ 采集失败' :
    (isDone ? (hasError ? '⚠️ 采集完成（含异常）' : '✅ 采集完成') : '⏳ 采集中');
  // 旧顶部红条的核心提醒挪到 phase 行右边，终态不显示
  const warnSuffix = isDone ? '' :
    ' <span class="text-red-light fw600">⚠️ 请勿增删改配置</span>';
  const errSummary = (isError || hasError) && state.errors && state.errors.length
    ? `<div class="opacity-90 fs11 lh15 mt4">${escHtml(state.errors[0])}${state.errors.length > 1 ? ` 等 ${state.errors.length} 项` : ''}</div>` : '';
  return `
    <div class="flex1">
      <div class="fw600 mb6 lh14">${titleText}${warnSuffix}</div>
      <div class="opacity-90 fs12 lh15" id="collect-banner-phase">
        <span>${escHtml(phaseText)} (${state.products_done || 0}/${state.products_total || 0})</span>
      </div>${errSummary}
      <div class="banner-bar-3">
        <div id="collect-banner-bar" class="banner-bar-fill-white" data-pct="${pct}"></div>
      </div>
    </div>
    <div class="banner-chip pointer" data-on-click="_openCollectLog" data-stop>📋 日志</div>
    <div class="banner-close" data-on-click="_hideCollectBanner" data-stop data-tip="关闭">×</div>`;
}

function _showCollectBanner(state) {
  // 渲染: 底部悬浮卡片, 进度条 + 阶段文案 + 日志按钮。
  // state 字段 (来自 /system/collect/progress.data.progress):
  //   phase, products_done, products_total, current_product, started_at, ...
  if (!state || !state.phase) return;
  let banner = document.getElementById('collect-banner');
  if (!banner) {
    banner = document.createElement('div');
    banner.id = 'collect-banner';
    banner.className = 'collect-banner';
    document.body.appendChild(banner);
    // 点击 banner (空白处) 跳转到仪表盘
    banner.addEventListener('click', (e) => {
      if (e.target.closest('[data-on-click]')) return;
      showPage('observability');
    });
  }
  const fail = state.phase === 'error' || _collectBannerHasError(state);
  const ok = state.phase === 'done' && !fail;
  banner.classList.toggle('done', ok);
  banner.classList.toggle('error', fail);
  banner.innerHTML = _collectBannerHtml(state);
  _applyPctBars(banner);
}

function _hideCollectBanner() {
  if (typeof _collectBannerHideTimer !== 'undefined' && _collectBannerHideTimer) {
    clearTimeout(_collectBannerHideTimer); _collectBannerHideTimer = null;
  }
  const b = document.getElementById('collect-banner');
  if (b) b.remove();
}

function _openCollectLog() {
  // 跳转系统日志页 + 定位 app.log 并滚到底部（实现见 log_viewer.js）
  location.hash = 'logs';
  openLogsPage('app.log');
}

function _showDiscBanner(state){
  // 防止并发触发叠加多个轮询
  if(window._discTimer){clearInterval(window._discTimer);window._discTimer=null;}
  const existing=document.getElementById('disc-banner');
  if(existing) existing.remove();
  // phase 文案统一走 formatDiscPhase(支持并发 running_products 显示)
  const pct=state.phase==='done'?100:
    state.phase==='scanning_products'?5:
    state.phase==='discovering_pkg_types' && state.total?
      5+Math.round((state.progress/state.total)*90):0;
  const banner=document.createElement('div');
  banner.id='disc-banner';
  banner.className='disc-banner';
  banner.innerHTML=`
    <div class="flex-1">
      <div class="fw600-mb4">🔍 自动发现任务进行中</div>
      <div class="opacity-90 fs12" id="disc-banner-phase">${formatDiscPhase(state)}</div>
      <div class="banner-bar-3-tight">
        <div id="disc-banner-bar" class="banner-bar-fill-white" data-pct="${pct}"></div>
      </div>
    </div>
    <div class="banner-chip" data-on-click="_showDiscLogFloat" data-stop>📋 日志</div>
    <div class="banner-chip" data-on-click="_reopenDiscModal" data-stop>查看</div>
    <div class="banner-chip-lit pointer" data-on-click="_cancelDisc" data-stop data-tip="停止自动发现(已完成产品丢弃)">⏹ 停止</div>
    <div class="banner-close" data-on-click="_hideDiscBanner" data-stop data-tip="关闭">×</div>`;
  // 空白区域点击打开进度弹窗；chip 自身已由事件委托处理，避免双触发
  banner.onclick=(e)=>{ if(e.target.closest('[data-on-click],[data-stop]')) return; _reopenDiscModal(); };
  document.body.appendChild(banner);
  _applyPctBars(banner);

  // ETA tracking — single timestamp shared with polling closure
  window._discStartTs = Date.now();

  let done=false;
  window._discTimer=setInterval(async()=>{
    if(done) return;
    const s=await api('/system/products/discover/status');
    if(s.code===0){
      // 服务重启/状态丢失：后端返回 {active:false} 无 phase，必须收尾而不是空转 0%
      if(!s.data || !s.data.phase){
        done=true;clearInterval(window._discTimer);window._discTimer=null;
        const bb=document.getElementById('disc-banner');if(bb)bb.remove();
        const mm=document.getElementById('disc-mini-btn');if(mm)mm.remove();
        toast('自动发现任务已结束（服务可能已重启）','warn');
        return;
      }
      const phase=document.getElementById('disc-banner-phase');
      const bar=document.getElementById('disc-banner-bar');
      // Phase text + ETA suffix (estimated time remaining)
      let phaseText = formatDiscPhase(s.data);
      if(s.data.phase==='discovering_pkg_types' && s.data.total && s.data.progress){
        const elapsedSec = (Date.now() - (window._discStartTs||Date.now())) / 1000;
        const ratio = s.data.progress / s.data.total;
        // Skip ETA in first 5s to avoid divide-by-tiny
        if(elapsedSec > 5 && ratio > 0.05){
          const remainSec = Math.round(elapsedSec * (1 - ratio) / ratio);
          if(remainSec > 0 && remainSec < 3600){
            phaseText += ` · 约剩 ${remainSec<60?remainSec+'秒':Math.round(remainSec/60)+'分钟'}`;
          }
        }
      }
      if(phase) phase.textContent=phaseText;
      if(bar){
        const p=s.data.phase==='done'?100:
          s.data.phase==='scanning_products'?5:
          s.data.phase==='discovering_pkg_types' && s.data.total?
            5+Math.round((s.data.progress/s.data.total)*90):0;
        bar.style.width=p+'%';
      }
      // 更新浮窗日志（如果已创建）
      const discLogId=window.__discLogId||'disc-float-log';
      const logBody=document.getElementById(discLogId+'-body');
      if(logBody && s.data.log_lines?.length){
        const renderLogLine=l=>{
          const txt=escHtml(l);
          if(l.startsWith('🔍')) return `<div class="rd-ver-line text-primary">${txt}</div>`;
          if(l.startsWith('📦')&&l.includes('发现包类型')) return `<div class="rd-ver-line text-purple fw600">${txt}</div>`;
          if(l.startsWith('  →')) return `<div class="rd-ver-line text-cyan">${txt}</div>`;
          if(l.startsWith('✅')||l.startsWith('✔')) return `<div class="rd-ver-line text-success-text fw600">${txt}</div>`;
          if(l.startsWith('❌')||l.startsWith('⚠️')) return `<div class="rd-ver-line text-danger">${txt}</div>`;
          if(l.startsWith('[')) return `<div class="rd-ver-line text-disabled">${txt}</div>`;
          return `<div class="rd-ver-line text-gray-muted">${txt}</div>`;
        };
        logBody.innerHTML=s.data.log_lines.map(renderLogLine).join('');
        logBody.scrollTop=logBody.scrollHeight;
      }
      if(s.data.phase==='done'){
        done=true;clearInterval(window._discTimer);window._discTimer=null;
        const banner=document.getElementById('disc-banner');
        if(banner){banner.querySelector('#disc-banner-phase').textContent='✅ 发现完成 — 点击查看结果';banner.querySelector('#disc-banner-bar').style.width='100%';banner.classList.add('done');}
        window._discLastDone=s.data.result;
        const mini=document.getElementById('disc-mini-btn');if(mini)mini.remove();
        setTimeout(()=>{const b=document.getElementById('disc-banner');if(b)b.remove();_reopenDiscModal();},500);
      } else if(s.data.phase==='cancelled'){
        done=true;clearInterval(window._discTimer);window._discTimer=null;
        toast('自动发现已取消','warn');
        const b=document.getElementById('disc-banner');if(b)b.remove();
        const mini=document.getElementById('disc-mini-btn');if(mini)mini.remove();
      } else if(s.data.phase==='error'){
        done=true;clearInterval(window._discTimer);window._discTimer=null;
        toast('自动发现失败: '+(s.data.result?.error_message||s.data.result?.error||''),'error');
        const b=document.getElementById('disc-banner');if(b)b.remove();
        const mini=document.getElementById('disc-mini-btn');if(mini)mini.remove();
      }
      // 跨 tab 广播:任一终态通知其他 tab 刷新 UI
      if(done){try{localStorage.setItem('nsm_disc_status_update', String(Date.now()));}catch(e){}}
    }
  },2000);
}

async function products(keepState){
  const _seq=_navSeq;
  // 检查是否有待确认的发现结果（来自temp file）
  let pendingDiscResult = null;
  try {
    const s=await api('/system/products/discover/status');
    if(s.code===0 && s.data?.phase==='done' && s.data?.result && !s.data?.active){
      pendingDiscResult = s.data.result;
      window._pendingDiscResult = s.data.result;
      window._pendingDiscStale = !!s.data.is_stale;
      updateNavPendingBadge();
    }
  } catch(e){ console.error('[products] discover status error:', e); }
  const r=await api('/system/products');
  const allProds=r.data?.products||[];
  window._allProducts=allProds;
  if(!keepState){
    window._prodPage=1;
    window._prodFilter='all';
    window._prodSort='default';
    window._prodQuery='';
  }
  if(!window._prodFilter) window._prodFilter='all';
  if(!window._prodSort) window._prodSort='default';

  const sortOpts=[['default','默认顺序'],['name_asc','名称 A→Z'],['name_desc','名称 Z→A'],['recent_desc','最近采集 新→旧'],['recent_asc','最近采集 旧→新']]
    .map(([v,l])=>`<option value="${v}"${(window._prodSort||'default')===v?' selected':''}>${l}</option>`).join('');

  let h=`<div class="card prod-card">
    <div class="card-hd flex items-center justify-between">
      <div class="flex items-center gap4">
        ${icon('box')}产品管理
        <span class="tp" data-tip="自动扫描绿盟升级站点，发现并添加新产品的入口页面">ⓘ</span>
      </div>
      <div class="flex items-center gap8">
        <button class="btn btn-sm disc-btn${pendingDiscResult?' disc-btn-pending':''}" id="disc-btn" data-on-click="_handleDiscBtn">${pendingDiscResult?'⚠️ 待确认':icon('search')+' 自动发现'}</button>
        <span class="tp" data-tip="自动扫描绿盟更新站点:\n• 用途:发现新增/下线产品 + 重新发现每个产品的包类型\n• 场景:首次接入系统 / 绿盟上线新产品 / 没找到自己想要的产品时全量扫描(\u{1F50D})或在产品行点「刷新包类型」按钮重采单个产品\n• 耗时:长任务(数分钟到十几分钟,跟现有产品数相关),可中途取消\n• 注意:后台每 4 小时自动 quick cycle,无需手动定期刷;立刻抓取绿盟站点,确认发现 Session 有效">ⓘ</span>
        <button class="btn btn-sm tag-info-soft" data-on-click="showProductForm">+ 手动添加</button>
        <span class="tp" data-tip="手动录入产品:\n• 用途:自动发现没扫到的产品(自定义/灰度/私有/内部测试)\n• 建议:绿盟标准产品 — 用「自动发现」批量加\n• 不推荐:已有同名产品(去重检查会失败)\n• 下一步:保存后弹窗问是否立即刷新包类型">ⓘ</span>
      </div>
    </div>
    <div class="card-bd prod-bd">
      <div class="prod-toolbar">
        <div class="prod-tabs" id="prod-tabs" role="tablist" aria-label="按状态筛选产品"></div>
        <div class="prod-toolbar-right">
          <div class="prod-search-wrap" role="search">
            ${icon('search')}
            <input id="prod-search" class="prod-search" type="search" placeholder="搜索产品名或入口 URL" value="${escHtml(window._prodQuery||'')}" autocomplete="off" aria-label="搜索产品" data-on-input="filterProducts">
            <button type="button" class="prod-search-clear" data-on-click="prodClearSearch" data-tip="清空搜索" aria-label="清空搜索">${icon('close')}</button>
          </div>
          <select id="prod-sort" class="sel-sm dd" data-on-change="filterProducts" aria-label="排序方式">${sortOpts}</select>
          <button type="button" class="btn btn-xs btn-outline prod-mobile-select" id="btn-sel-all-page" data-on-click="toggleAllProdsBtn">全选本页</button>
        </div>
      </div>
      <div class="prod-batchbar hidden" id="prod-batchbar">
        <span class="prod-sel-count" id="prod-sel-count"></span>
        <button type="button" class="btn btn-xs btn-outline" id="btn-batch-enable" data-on-click="batchEnable" disabled>批量启用</button>
        <button type="button" class="btn btn-xs btn-outline prod-batch-danger" id="btn-batch-disable" data-on-click="batchDisable" disabled>批量禁用</button>
        <button type="button" class="btn btn-xs btn-outline" data-on-click="prodClearSelection">取消选择</button>
      </div>
      <div class="ox-auto tbl-scroll prod-table-wrap">
      <table class="table w-full tbl-prod">
        <thead><tr>
          <th class="prod-check-cell"><input class="pointer" type="checkbox" id="prod-sel-all" data-on-change="toggleAllProds" data-args='${_dataArgs('$checked')}' aria-label="全选本页产品"></th>
          <th class="prod-switch-cell">启用</th>
          <th class="prod-prod-cell">产品名称</th>
          <th class="prod-pkg-cell">监控包类型</th>
          <th class="prod-hlth-cell" data-tip="正常=上次采集成功；异常=上次采集失败；未采集=尚未采集">采集状态</th>
          <th class="prod-ops-cell">操作</th>
        </tr></thead>
        <tbody id="prod-tbody"></tbody></table></div>
      <div id="prodPager" class="prod-pager"></div>
    </div>
  </div>`;
  h+=`<div id="disc-area"></div>`;
  h+=`<div id="pform-area"></div>`;
  if(navStale(_seq))return;
  document.getElementById('app').innerHTML=h;
  if(typeof _renderProdTabs==='function') _renderProdTabs();
  if(typeof filterProducts==='function') filterProducts();
  else if(typeof _updateBatchUI==='function') _updateBatchUI();
  _initDiscObserver();
  _checkDiscBanner(true);
}

function _showDiscLogFloat(){
  let discLogId=window.__discLogId||'disc-float-log';
  let el=document.getElementById(discLogId);
  if(!el){
    // 动态创建（banner显示时disc-float-log可能还不存在）
    el=_createFloatLog(discLogId, '📋 自动发现日志');
    document.body.appendChild(el);
    window.__discLogId=discLogId;
  }
  el.classList.remove('hidden');
}

function _viewDiscResult(stale){
  closeModal('disc');
  showDiscoverResult(window._discLastDone||{}, !!stale);
}

function _discModalPct(st){
  return st.phase==='done'?100:
    st.phase==='scanning_products'?5:
    st.phase==='discovering_pkg_types'&&st.total?
      5+Math.round((st.progress/st.total)*90):0;
}
function _reopenDiscModal(){
  window._discBannerHidden=false;
  if(window._discModalTimer){clearInterval(window._discModalTimer);window._discModalTimer=null;}
  clearInterval(window._discTimer);window._discTimer=null;
  const b=document.getElementById('disc-banner');
  if(b) b.remove();
  api('/system/products/discover/status').then(s=>{
    if(s.code===0 && (s.data.active||s.data.phase==='done')){
      _showModal('disc');
      const logId=window.__discLogId||'disc-float-log';
      const st=s.data;
      const done=st.phase==='done';
      modalBody('disc',`<div class="p24 ta-center pos-rel">
        <div class="dialog-x-abs" data-on-click="closeModal" data-args='${_dataArgs('disc')}'>×</div>
        <div class="fs16 fw600 text-primary mb10" id="disc-modal-phase">${formatDiscPhase(st)}</div>
        <div class="gray-muted-13 mb12">${done?'发现完成':'任务运行中，可关闭此窗口'}</div>
        <div class="progress-80"><div class="progress-fill-purple" id="disc-modal-bar" data-pct="${_discModalPct(st)}"></div></div>
        <div class="mt12 flex gap8 justify-center wrap">
          <button class="btn btn-purple-outline" data-on-click="_showById" data-args='${_dataArgs(logId)}'>📋 查看日志</button>
          ${st.active?'<button class="btn btn-danger-outline" data-on-click="_cancelDisc">⏹ 停止</button>':''}
          ${done?`<button class="btn btn-primary" data-on-click="_viewDiscResult" data-args='${_dataArgs(!!st.is_stale)}'>查看结果</button>`:''}
        </div>
      </div>`);
      _applyPctBars(document.getElementById('disc-box'));
      if(done&&st.result){
        setTimeout(()=>showDiscoverResult(st.result, !!st.is_stale),100);
        return;
      }
      // 弹窗打开期间仍实时刷新进度条/阶段文案，终态自动收尾，不再静止
      window._discModalTimer=setInterval(async()=>{
        const t=await api('/system/products/discover/status');
        if(t.code!==0) return;
        const cur=t.data;
        if(!cur || !cur.phase){
          clearInterval(window._discModalTimer);window._discModalTimer=null;
          closeModal('disc');
          toast('自动发现任务已结束（服务可能已重启）','warn');
          return;
        }
        const ph=document.getElementById('disc-modal-phase');
        const bar=document.getElementById('disc-modal-bar');
        if(ph) ph.textContent=formatDiscPhase(cur);
        if(bar) bar.style.width=_discModalPct(cur)+'%';
        const logBody=document.getElementById(logId+'-body');
        if(logBody && cur.log_lines?.length){
          logBody.innerHTML=cur.log_lines.map(renderLogLine).join('');
          logBody.scrollTop=logBody.scrollHeight;
        }
        if(cur.phase==='done'||cur.phase==='cancelled'||cur.phase==='error'||!cur.active){
          clearInterval(window._discModalTimer);window._discModalTimer=null;
          if(cur.phase==='done'){
            showDiscoverResult(cur.result, !!cur.is_stale);
            try{localStorage.setItem('nsm_disc_status_update', String(Date.now()));}catch(e){}
          }else if(cur.phase==='cancelled'){
            toast('自动发现已取消','warn');closeModal('disc');
          }else if(cur.phase==='error'){
            toast('自动发现失败: '+(cur.result?.error_message||cur.result?.error||''),'error');closeModal('disc');
          }else{
            toast('自动发现任务已结束','warn');closeModal('disc');
          }
        }
      },2000);
    }
  });
}

// Floating modal shell
function _showModal(id){
  closeModal(id); // 防止重复创建
  // disc 弹窗用紫色主题(背景白+边框浅紫+紫色阴影)在浅蓝灰环境上才看得清
  // 其他 modal(pkgtype/pform)保持默认
  const boxClass = id === 'disc' ? 'modal-box-disc' : 'modal-box';
  document.getElementById('app').insertAdjacentHTML('beforeend',
    `<div class="overlay-1000" id="${id}-overlay" data-on-click="closeModal" data-self data-args='${_dataArgs(id)}'>`+
    `<div id="${id}-box" class="${boxClass}"></div>`+
    `</div>`);
}
function closeModal(id){
  if(id==='disc'&&window._discModalTimer){clearInterval(window._discModalTimer);window._discModalTimer=null;}
  const o=document.getElementById(id+'-overlay');
  const b=document.getElementById(id+'-box');
  if(o)o.remove();
  if(b)b.remove();
}
function modalBody(id,h){const b=document.getElementById(id+'-box');if(b)b.innerHTML=h;}
function modalFooter(id,btns){const b=document.getElementById(id+'-box');if(b){const existing=b.querySelector('.modal-ft');if(existing)existing.remove();b.insertAdjacentHTML('beforeend',`<div class="modal-ft">${btns}</div>`);}}

function _hlthClass(s){return{'正常':'text-success-text','异常':'text-danger','未知':'text-gray-muted'}[s]||'text-gray-muted';}
function _hlthLabel(s){return{'ok':'正常','error':'异常','unknown':'未知'}[s]||'未知';}

function fmtPkgTypes(v){
  if(!v) return '';
  let types = v;
  try { types = JSON.parse(v); } catch {}
  if (!types) return '';
  // 新格式: {types:[...], paths:[...], modes:{}}
  if (types.types) return _groupPkgTypes(types);
  // 旧格式: [...]
  if (Array.isArray(types)) return _fmtOldTypes(types);
  return '';
}

// 产品列表仅展示前 3 类 + 总数，完整清单在悬浮提示与「包类型设置」弹窗中查看
function fmtPkgTypeBrief(v){
  const full = fmtPkgTypes(v);
  if(!full) return '未设置';
  const parts = full.split(/,\s*/);
  return parts.length <= 3 ? full : parts.slice(0,3).join(', ') + ' 等 ' + parts.length + ' 类';
}
