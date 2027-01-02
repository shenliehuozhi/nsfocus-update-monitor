// 经典脚本，无构建；按 index.html 中的顺序加载，跨文件共享全局作用域。
// 统一线性图标：引用 index.html 顶部 SVG sprite（.ico 类在 app.css）
function icon(name, cls){
  return '<svg class="ico' + (cls ? ' ' + cls : '') + '" aria-hidden="true"><use href="#i-' + String(name).replace(/[^a-z0-9-]/gi, '') + '"></use></svg>';
}
// 站点基础地址（绿盟更新站域名）：由服务端写入 <meta name="vendor-base-url">，
// 系统配置改域名后刷新即生效；所有拼接官网链接的地方统一走 vendorBase()/vendorHost()。
function vendorBase(){
  const m=document.querySelector('meta[name="vendor-base-url"]');
  const v=m&&m.content?m.content.trim():'';
  return (v||'https://update.nsfocus.com').replace(/\/+$/,'');
}
function vendorHost(){
  try{return new URL(vendorBase()).host||'update.nsfocus.com';}catch(e){return 'update.nsfocus.com';}
}
const API='/api';
// 会话凭证在 HttpOnly Cookie 里，JS 不保存 token；localStorage 仅用于兼容升级前
// 已登录的旧标签页（/auth/me 成功后由 bootstrap 清掉）。
let T=localStorage.getItem('token'),U=null;
let _authExpired=false,_currentPage=null,_navSeq=0;
// 页面渲染代际：await 之后写 #app 前必须校验，迟到的响应不能覆盖用户已切到的页面
function navStale(seq){return seq!==_navSeq;}

// CSRF 双提交：Cookie 鉴权的非安全方法必须回传服务端下发的 nsm_csrf
function _csrfToken(){
  const m=document.cookie.match(/(?:^|;\s*)nsm_csrf=([^;]*)/);
  return m?decodeURIComponent(m[1]):'';
}
function _authHeaders(extra){
  const h={'Content-Type':'application/json',...(extra||{})};
  if(T)h['Authorization']='Bearer '+T;
  const c=_csrfToken();
  if(c)h['X-CSRF-Token']=c;
  return h;
}

// 401 统一出口：token 过期/被吊销时所有页面都只是静默空数据，必须主动回登录页。
// 只处理「本来已登录」的情况：凭证在 HttpOnly Cookie 里，不能再用 T 判断。
function _handleUnauthorized(){
  if(!U||_authExpired)return;
  _authExpired=true;
  _clearAllTimers();
  T=null;U=null;localStorage.removeItem('token');
  toast('登录已过期，请重新登录','error');
  renderLogin();
}

 function api(path,opts={}){
  return fetch(API+path,{...opts,headers:_authHeaders(),credentials:'same-origin'}).then(r=>{
    if(r.status===401&&path!=='/auth/login'){
      _handleUnauthorized();
      return {code:401,message:'登录已过期'};
    }
    if(!r.ok){
      // Try to parse server's JSON error message first
      return r.json().catch(()=>({})).then(body=>{
        return Promise.reject({code:r.status,message:body.message||`服务器错误 ${r.status}`});
      });
    }
    return r.json();
  }).catch(e=>{console.error('API error:',e);return {code:-1,message:e.message||'网络错误'};});
}

// 统一三段式空态：线性图标 + 一句说明（这是什么/为什么空）+ 下一步主行动
function emptyStateHtml(iconName, title, desc, actionHtml=''){
  return `<div class="empty-state">
    <div class="empty-state-icon">${icon(iconName||'info')}</div>
    <div class="empty-state-title">${escHtml(title)}</div>
    <div class="empty-state-desc">${escHtml(desc)}</div>
    ${actionHtml||''}
  </div>`;
}

function toast(m,s='success',ms=4000){
  // 限制堆叠：最多同时 3 条，新提示到达时先收起最早的，避免遮挡画面
  const old=document.querySelectorAll('.toast');
  for(let i=0;i<old.length-2;i++){if(old[i]._toastClose)old[i]._toastClose();else old[i].remove();}
  const e=document.createElement('div');e.className=`toast toast-${s}`;
  const txt=document.createElement('span');txt.className='toast-msg';txt.textContent=m;
  const x=document.createElement('button');x.type='button';x.className='toast-close';x.setAttribute('aria-label','关闭提示');x.textContent='×';
  let timer=null;
  const close=()=>{if(timer)clearTimeout(timer);e.remove();};
  e._toastClose=close;
  x.addEventListener('click',close);
  e.appendChild(txt);e.appendChild(x);
  document.body.appendChild(e);
  timer=setTimeout(close,ms);
}

function escHtml(s){
  return String(s||'').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

// 动态进度条宽度: CSP 的 style-src 不放行内联 style 属性，CSSOM(el.style)不受限制。
// 模板只写 data-pct="42"，渲染完成后调用本函数一次性写入宽度。
function _applyPctBars(root){
  if(!root||!root.querySelectorAll)return;
  root.querySelectorAll('[data-pct]').forEach(el=>{
    el.style.width=el.getAttribute('data-pct')+'%';
  });
}

// data-args 的 JSON 必须走 HTML 属性转义（escHtml），不能用 escAttr：
// escAttr 会给 ' 和 \\ 加反斜杠，破坏 JSON.parse。
function _dataArgs(){
  return escHtml(JSON.stringify(Array.prototype.slice.call(arguments)));
}

// ── 事件委托（CSP：模板里不再写内联 on*）──────────────────────────────
// 写法：data-on-click="fn" data-args='[...]'
// 参数占位符：$el（当前元素）、$event、$value（el.value）、$checked（el.checked）。
// 修饰：data-stop 阻止冒泡，data-self 仅 e.target===元素自身时触发，
//       data-key 限定按键，data-prevent 等价内联的 return false。
// 从目标向上逐层执行，data-stop 后停止，等价于原生内联处理器的冒泡语义。
function _actArg(v,el,ev){
  if(v==='$el')return el;
  if(v==='$event')return ev;
  if(v==='$value')return el.value;
  if(v==='$checked')return el.checked;
  return v;
}
function _actRun(el,ev){
  if(el.hasAttribute('data-stop'))ev.stopPropagation();
  if(el.hasAttribute('data-self')&&ev.target!==el)return;
  if(el.hasAttribute('data-key')&&ev.key!==el.getAttribute('data-key'))return;
  const name=el.getAttribute('data-on-'+ev.type);
  if(!name)return;
  if(!/^[A-Za-z_$][\w$]*$/.test(name)){console.error('非法动作名:',name);return;}
  const fn=window[name];
  if(typeof fn!=='function'){console.error('缺少动作函数:',name);return;}
  let args=[];
  const raw=el.getAttribute('data-args');
  if(raw){
    try{args=JSON.parse(raw).map(v=>_actArg(v,el,ev));}
    catch(err){console.error('data-args 解析失败:',el,err);return;}
  }
  if(el.hasAttribute('data-prevent'))ev.preventDefault();
  fn.apply(el,args);
}
['click','change','input','keydown'].forEach(type=>{
  document.addEventListener(type,ev=>{
    if(!ev.target||!ev.target.closest)return;
    for(let el=ev.target;el&&el!==document;el=el.parentElement){
      if(el.hasAttribute&&(el.hasAttribute('data-on-'+type)||el.hasAttribute('data-stop'))){
        _actRun(el,ev);
        if(ev.cancelBubble)break;
      }
    }
  });
});

// ESC 关闭最上层弹窗（下拉展开时由 _dd.pop 分支优先处理并阻止冒泡）
document.addEventListener('keydown', e => {
  if(e.key !== 'Escape') return;
  const disc=document.getElementById('_discConfirmBox-overlay');
  if(disc){ if(typeof closeDiscConfirm==='function')closeDiscConfirm(); else disc.remove(); return; }
  const modals=[...document.querySelectorAll('.overlay-1000,.modal-overlay,.overlay-998,.confirm-modal.active,#chModalWrap,#cModalWrap')]
    .filter(el=>getComputedStyle(el).display!=='none');
  const top=modals[modals.length-1];
  if(!top) return;
  if(top.getAttribute('data-on-click')==='closeModal' && typeof closeModal==='function'){
    let id='';try{id=JSON.parse(top.getAttribute('data-args')||'[]')[0]||'';}catch(_){}
    if(id){closeModal(id);return;}
  }
  top.remove();
});

// 常用小动作（复杂内联表达式的等价实现）
function _noop(){}
function _removeById(id){const el=document.getElementById(id);if(el)el.remove();}
function _clearHtmlById(id){const el=document.getElementById(id);if(el)el.innerHTML='';}
function _showById(id){const el=document.getElementById(id);if(el)el.classList.remove('hidden');}
function _hideById(id){const el=document.getElementById(id);if(el)el.classList.add('hidden');}
function _setDisplay(id,show){const el=document.getElementById(id);if(el)el.classList.toggle('hidden',!show);}
function _removeSelf(){this.remove();}
function _removeClosestId(){const el=this.closest('[id]');if(el)el.remove();}
function _removeClosest(sel){const el=this.closest(sel);if(el)el.remove();}
function _removeParent(){if(this.parentElement)this.parentElement.remove();}
function _toggleClass(cls){this.classList.toggle(cls);}
function _toggleByIdClass(id,cls){const el=document.getElementById(id);if(el)el.classList.toggle(cls);}
function _setBlock(id,show){const el=document.getElementById(id);if(el)el.classList.toggle('hidden',!show);}
function _showPicker(){if(this.showPicker)this.showPicker();}
function _menuShowPwd(){showPwdModal();closeUserMenu();}
function _menuLogout(){logout();closeUserMenu();}

function _confirmRun(id,ctr){
  const b=this;b.disabled=true;b.textContent='处理中...';
  const box=document.getElementById(id);if(box)box.remove();
  const fn=window._confirmCBs[ctr];
  if(fn){delete window._confirmCBs[ctr];fn();}
}
function _discConfirmRun(ctr){
  const b=this;b.disabled=true;b.textContent='处理中...';
  closeDiscConfirm();
  const fn=window._confirmCBs[ctr];
  if(fn){delete window._confirmCBs[ctr];fn();}
}

// confirmAct(msg, asyncFn, icon, okLabel, isWarning, bodyHtml, tone)
// - icon: SVG sprite 名（如 'trash' / 'check' / 'alert' / 'refresh' / 'send'），也兼容旧 emoji
// - tone: 'primary'（默认，蓝）| 'success'（绿）| 'warn'（橙）| 'danger'（红）；isWarning=true 时默认 danger
// 语义约定：删除/清空/丢弃/危险设置 → danger；启用/确认类 → success；会中断或需谨慎 → warn；其余 → primary
window._confirmCBs = {};
window._confirmCtr = 0;
function confirmAct(msg, asyncFn, iconName='alert', okLabel='确认', isWarning=false, bodyHtml='', tone='') {
  const id = '_confirmBox';
  const existing = document.getElementById(id);
  if (existing) existing.remove();
  const ctr = window._confirmCtr++;
  window._confirmCBs[ctr] = asyncFn;
  const toneCls = tone || (isWarning ? 'danger' : 'primary');
  const iconHtml = /^[a-z0-9_-]+$/i.test(String(iconName||'')) ? icon(iconName) : String(iconName||'');
  const overlay = document.createElement('div');
  overlay.className = 'confirm-modal active';
  overlay.id = id;
  // 防双击/防重复触发:
  // 1) 第一次 onclick 同步 disable 确认按钮 + 改文字,阻止第二次 click 触达 callback
  //    (浏览器对 disabled button 不触发 click event)
  // 2) 同步 delete window._confirmCBs[ctr],即使 disabled 没生效,第二次 onclick
  //    进来 fn 也是 undefined,if(fn) 不进 → callback 只调 1 次
  // 3) overlay.remove() 在 callback 执行前同步完成 → DOM 移除,后续点击无元素可点
  overlay.innerHTML = `<div class="confirm-box tone-${toneCls}">
    <div class="confirm-icon">${iconHtml}</div>
    <div class="confirm-title">${msg}</div>
    ${bodyHtml}
    <div class="confirm-btns">
      <button type="button" class="confirm-btn-cancel" data-on-click="_removeById" data-args='${_dataArgs(id)}'>取消</button>
      <button type="button" class="confirm-btn-ok${isWarning?' warning':''}" data-on-click="_confirmRun" data-args='${_dataArgs(id, ctr)}'>${okLabel}</button>
    </div>
  </div>`;
  overlay.addEventListener('click', (e) => { if (e.target === overlay) overlay.remove(); });
  document.body.appendChild(overlay);
  overlay.querySelector('.confirm-btn-cancel').focus();
}

// discConfirmAct() — 跟 confirmAct() 同语义,但用 _showModal 弹窗(580px 紫边框),
// 跟手动添加弹窗视觉一致。两个弹窗都"产品管理"操作的入口,放一起合理。
// icon/title/bodyHtml 参数语义跟 confirmAct 一样。
function discConfirmAct(msg, asyncFn, iconName='search', okLabel='确认', bodyHtml='', tone='primary') {
  const id = '_discConfirmBox';
  const existing = document.getElementById(id);
  if (existing) existing.remove();
  const ctr = window._confirmCtr++;
  window._confirmCBs[ctr] = asyncFn;
  const iconHtml = /^[a-z0-9_-]+$/i.test(String(iconName||'')) ? icon(iconName) : String(iconName||'');
  // 复用 _showModal 的 disc 主题样式
  document.getElementById('app').insertAdjacentHTML('beforeend',
    `<div class="overlay-1000" id="${id}-overlay" data-on-click="closeDiscConfirm" data-self>
       <div class="confirm-card-purple" id="${id}-box">
         <div class="confirm-head">
           <div class="dialog-icon tone-${tone}">${iconHtml}</div>
           <div class="flex-1">
             <div class="dialog-title">${msg}</div>
           </div>
           <div class="dialog-x" data-on-click="closeDiscConfirm">×</div>
         </div>
         ${bodyHtml}
         <div class="confirm-actions">
           <button type="button" class="btn btn-cancel-flat" data-on-click="closeDiscConfirm">取消</button>
           <button type="button" class="btn btn-purple-flat" data-on-click="_discConfirmRun" data-args='${_dataArgs(ctr)}'>${okLabel}</button>
         </div>
       </div>
     </div>`);
}
function closeDiscConfirm(){
  const o=document.getElementById('_discConfirmBox-overlay');
  const b=document.getElementById('_discConfirmBox-box');
  if(o)o.remove();
  if(b)b.remove();
}

// ── Login Background Rotation ──
const _bgImages=['wallhaven-6d1336_compressed.jpg','wallhaven-85w8xj_compressed.jpg','wallhaven-eyqeyl_compressed.jpg'];
let _bgIdx=0,_bgTimer=null;
function _startBgRotation(){
  if(_bgTimer)return;
  document.body.style.backgroundImage='url(/static/'+_bgImages[0]+')';
  _bgTimer=setInterval(()=>{_bgIdx=(_bgIdx+1)%_bgImages.length;document.body.style.backgroundImage='url(/static/'+_bgImages[_bgIdx]+')';},5000);
}
function _stopBgRotation(){if(_bgTimer){clearInterval(_bgTimer);_bgTimer=null;}}

// ── Auth ──
function renderLogin(){
  document.body.className='login-bg';
  _startBgRotation();
  document.getElementById('header').classList.add('hidden');
  document.getElementById('app').innerHTML=`<div class="center-screen">
    <div class="ta-center">
      <div class="big-icon">${icon('shield')}</div>
      <div class="center-text-lg">绿盟升级监控</div>
      <button class="btn btn-primary btn-wide-lg" data-on-click="showLoginForm">登录系统</button>
    </div>
  </div>`;
}

function showLoginForm(){
  document.getElementById('app').innerHTML=`<div class="login-box card"><div class="card-bd"><h2>${icon('shield')}绿盟升级监控</h2><div class="form-group"><label>用户名</label><input id="lu" placeholder="admin" autofocus></div><div class="form-group"><label>密码</label><input id="lp" type="password" data-on-keydown="doLogin" data-key="Enter"></div><button class="btn btn-primary w-full-center" data-on-click="doLogin">登录</button></div></div>`;
  document.getElementById('lu').focus();
}
async function doLogin(){
  const r=await api('/auth/login',{method:'POST',body:JSON.stringify({username:document.getElementById('lu').value,password:document.getElementById('lp').value})});
  if(r.code===0){_authExpired=false;T=null;localStorage.removeItem('token');U=r.data.user;_stopBgRotation();document.body.className='';document.body.style.backgroundImage='';document.getElementById('unameText').textContent=U.username;document.getElementById('header').classList.remove('hidden');showPage('observability');_refreshVersionBadge();}else toast(r.message,'error');
}
function _clearPageTimers(page){
  if(typeof closeEventsCenterModal==='function')closeEventsCenterModal();
  if(typeof closeCveModal==='function')closeCveModal();
  if(page==='logs'){
    if(_logTimer){clearInterval(_logTimer);_logTimer=null;}
    if(typeof _stopDebugTimer==='function')_stopDebugTimer();
    if(typeof _stopEventsPageTimer==='function')_stopEventsPageTimer();
  }else if(page==='observability'){
    if(window._obsTimer){clearInterval(window._obsTimer);window._obsTimer=null;}
  }
}
function _clearAllTimers(){
  _clearPageTimers('logs');_clearPageTimers('observability');
  if(window._eventsCenterModalTimer){clearInterval(window._eventsCenterModalTimer);window._eventsCenterModalTimer=null;}
  if(_collectPollTimer){clearInterval(_collectPollTimer);_collectPollTimer=null;}
  if(_collectBannerPollTimer){clearInterval(_collectBannerPollTimer);_collectBannerPollTimer=null;}
  if(_collectBannerHideTimer){clearTimeout(_collectBannerHideTimer);_collectBannerHideTimer=null;}
  _collectRunning=false;
  if(_singleCollTimer){clearInterval(_singleCollTimer);_singleCollTimer=null;}
  if(window._discTimer){clearInterval(window._discTimer);window._discTimer=null;}
  if(window._discModalTimer){clearInterval(window._discModalTimer);window._discModalTimer=null;}
  window._discBannerHidden=false;
  if(_banTimer){clearInterval(_banTimer);_banTimer=null;}
  if(typeof stopProductsPolls==='function')stopProductsPolls();
  _stopBgRotation();
}
function logout(){
  api('/auth/logout',{method:'POST'}).catch(()=>{});
  _clearAllTimers();_currentPage=null;
  T=null;U=null;localStorage.removeItem('token');renderLogin();
}

// ── User dropdown menu (header right corner) ─────────────
function toggleUserMenu(e){
  e && e.stopPropagation();
  const dd = document.getElementById('userDropdown');
  if(!dd) return;
  dd.classList.toggle('hidden');
}
function closeUserMenu(){
  const dd = document.getElementById('userDropdown');
  if(dd) dd.classList.add('hidden');
}
// Click outside the user menu closes it
document.addEventListener('click', (e) => {
  const menu = document.getElementById('userMenu');
  const dd = document.getElementById('userDropdown');
  if(!menu || !dd) return;
  if(dd.classList.contains('hidden')) return;
  if(!menu.contains(e.target)) dd.classList.add('hidden');
});

// 全局浮窗 tooltip: 追加到 body, 避开祖先 overflow:hidden 裁切
let _tipEl=null;
function _showTip(target){
  if(!target.dataset.tip){_hideTip();return;}
  if(!_tipEl){_tipEl=document.createElement('div');_tipEl.style.cssText='position:fixed;background:#1a2332;color:#fff;padding:8px 12px;border-radius:6px;font-size:12px;white-space:pre-wrap;word-break:break-word;max-width:min(720px,92vw);min-width:min(240px,92vw);z-index:99999;box-shadow:0 4px 12px rgba(0,0,0,.25);line-height:1.6;pointer-events:none;opacity:0;transition:opacity .15s';document.body.appendChild(_tipEl);}
  _tipEl.textContent=target.dataset.tip;
  const r=target.getBoundingClientRect();
  // 按实际尺寸定位：默认在下方，空间不够翻到上方，左右贴边时回调
  const tipH=_tipEl.offsetHeight;
  const tipW=_tipEl.offsetWidth;
  let top=r.bottom+6;
  if(top+tipH>window.innerHeight-8)top=Math.max(8,r.top-tipH-6);
  let left=r.left;
  if(left+tipW>window.innerWidth-8)left=window.innerWidth-tipW-8;
  if(left<8)left=8;
  _tipEl.style.top=top+'px';
  _tipEl.style.left=left+'px';
  _tipEl.style.opacity='1';
}
function _hideTip(){if(_tipEl)_tipEl.style.opacity='0';}
document.addEventListener('mouseover',e=>{const t=e.target.closest('.pill-tip,.tp,[data-tip]');if(t){if(!t.contains(e.relatedTarget))_showTip(t);}else _hideTip();});
document.addEventListener('mouseout',e=>{const t=e.target.closest('.pill-tip,.tp,[data-tip]');if(!t)return;const to=e.relatedTarget&&e.relatedTarget.closest?e.relatedTarget.closest('.pill-tip,.tp,[data-tip]'):null;if(!to)_hideTip();});

/* ── 自定义下拉浮层(渐进增强) ──────────────────────────────────────────
   原生 <select class="dd"> 的选项列表由系统绘制, 无法跟随全站圆角/主色。这里只替换
   指针展开的那一层: select 本身仍在 DOM 里持有 value, 选中后照常派发
   change, 所以内联 onchange / 键盘操作 / 表单语义全部保持原样。
   触屏设备不接管(系统 popup 在移动端更好用)。 */
const _dd = { sel: null, pop: null, idx: -1 };
const _ddTouch = () => matchMedia('(pointer: coarse)').matches;

function ddClose(){
  if(_dd.pop){ _dd.pop.remove(); _dd.pop = null; }
  _dd.sel = null; _dd.idx = -1;
}

function _ddMark(){
  if(!_dd.pop) return;
  [..._dd.pop.children].forEach((d, i) => d.classList.toggle('active', i === _dd.idx));
}

function ddOpen(sel){
  ddClose();
  const items = [...sel.options];
  if(!items.length) return;
  const pop = document.createElement('div');
  pop.className = 'dd-pop';
  pop.setAttribute('role', 'listbox');
  const cur = sel.selectedIndex;
  items.forEach((o, i) => {
    const d = document.createElement('div');
    d.className = 'dd-opt' + (i === cur ? ' on' : '') + (o.disabled ? ' off' : '');
    d.setAttribute('role', 'option');
    d.setAttribute('aria-selected', i === cur ? 'true' : 'false');
    d.dataset.i = i;
    d.textContent = o.text;
    pop.appendChild(d);
  });
  document.body.appendChild(pop);
  const r = sel.getBoundingClientRect();
  const w = Math.max(Math.round(r.width), 132);
  pop.style.minWidth = w + 'px';
  // 浮层按选项内容自适应宽度,定位要按实际宽度夹紧,否则长产品名会溢出屏幕
  const pw = Math.max(pop.offsetWidth, w);
  const h = pop.offsetHeight;
  const below = r.bottom + 4;
  const above = r.top - h - 4;
  pop.style.top = (below + h > innerHeight - 8 && above > 8 ? above : below) + 'px';
  pop.style.left = Math.max(8, Math.min(r.left, innerWidth - pw - 8)) + 'px';
  _dd.sel = sel; _dd.pop = pop; _dd.idx = Math.max(cur, 0);
  _ddMark();
  const on = pop.querySelector('.dd-opt.on') || pop.firstChild;
  on.scrollIntoView({ block: 'nearest' });
}

function ddPick(i){
  const sel = _dd.sel, o = sel && sel.options[i];
  if(!sel || !o || o.disabled) return;
  const changed = sel.value !== o.value;
  sel.value = o.value;
  ddClose();
  if(sel.isConnected) sel.focus();
  if(changed && sel.isConnected) sel.dispatchEvent(new Event('change', { bubbles: true }));
}

document.addEventListener('mousedown', e => {
  const t = e.target;
  if(!t || !t.closest || e.button !== 0) return;
  if(t.closest('.dd-opt')){ e.preventDefault(); return; }   // 选中放到 click 里, 拖出选项再松手就不选
  const sel = t.closest('select.dd');
  if(sel && (sel.disabled || sel.multiple || sel.size > 1)) return;   // 禁用/列表式不接管
  if(_dd.pop && !t.closest('.dd-pop')){
    const same = sel === _dd.sel;   // 点同一个控件 = 收起
    ddClose();
    if(same) return;
  }
  if(!sel || _ddTouch()) return;
  e.preventDefault();              // 关掉系统 popup
  sel.focus();
  ddOpen(sel);
}, true);

document.addEventListener('click', e => {
  const t = e.target;
  const opt = t && t.closest && t.closest('.dd-opt');
  if(opt){ e.preventDefault(); ddPick(+opt.dataset.i); }
});

document.addEventListener('keydown', e => {
  if(!_dd.pop) return;             // 未展开时键盘完全交给原生 select
  if(e.key === 'Escape'){ e.preventDefault(); e.stopImmediatePropagation(); const s = _dd.sel; ddClose(); if(s && s.isConnected) s.focus(); }
  else if(e.key === 'ArrowDown'){ e.preventDefault(); _dd.idx = Math.min(_dd.idx + 1, _dd.pop.children.length - 1); _ddMark(); }
  else if(e.key === 'ArrowUp'){ e.preventDefault(); _dd.idx = Math.max(_dd.idx - 1, 0); _ddMark(); }
  else if(e.key === 'Enter' || e.key === ' '){ e.preventDefault(); ddPick(_dd.idx); }
  else if(e.key === 'Tab') ddClose();
});

addEventListener('scroll', e => { if(_dd.pop && !_dd.pop.contains(e.target)) ddClose(); }, true);
addEventListener('resize', ddClose);

// 页面函数多为 async：异常只落在 Promise 里时用户只会看到「点击没反应」。
// 统一在这里暴露——控制台留栈，界面给一条可读提示（401 已由 api() 单独处理）。
function _pageRenderError(page,err){
  console.error(`[page] ${page} 渲染失败:`,err);
  if(_authExpired)return;
  // v41: 切页骨架若仍挂在 DOM 上，说明页面主体从未渲染成功（接口慢/失败时
  // 页面函数在首个 await 处中断）。原地换成错误卡片+重试入口，不要让骨架永远「正在加载」。
  const sk=document.getElementById('pageSkeleton');
  if(sk){
    sk.innerHTML=`<div class="card-hd">${icon('alert')}页面加载失败</div><div class="card-bd"><div class="empty">${escHtml(String((err&&err.message)||err||'未知错误'))}</div><div class="ta-center mb12"><button class="btn btn-primary btn-sm" data-on-click="_retryPage" data-args='${_dataArgs(page)}'>↻ 重试</button></div></div>`;
    sk.removeAttribute('id');
  }
  toast(`页面加载失败：${(err&&err.message)||err}`,'error');
}
function _retryPage(p){showPage(p);}
function showPage(n){
  // 全局 tooltip 挂在 body 上；行被切页移除时 mouseout 不会触发，需主动收起
  _hideTip();
  if(typeof closeTplPreview==='function')closeTplPreview();
  document.querySelectorAll('.nav a').forEach(a=>a.classList.remove('active'));
  const l=document.querySelector(`.nav a[data-page="${n}"]`);if(l)l.classList.add('active');
  // 页面级轮询只在该页存活：切走即停，避免离开后仍每 N 秒请求并写已卸载的 DOM
  _clearPageTimers(_currentPage);
  _currentPage=n;_navSeq++;
  const pages={sessions,channels,subscriptions,customers,data:dataPage,history,settings,products,logs,observability,tools:toolsPage};
  if(pages[n]){
    // v41: 切页瞬间先渲染加载骨架。多数页面函数要先 await 接口才写 DOM，
    // 不先给骨架的话，接口慢或失败时旧页面会一直停留，看起来像「切了菜单没反应」。
    // 同步渲染的页面（仪表盘/工具/采集数据占位）会在同一帧内覆盖骨架，不会闪烁。
    document.getElementById('app').innerHTML=`<div class="card" id="pageSkeleton"><div class="card-bd"><div class="empty">⏳ 正在加载…</div></div></div>`;
    try{
      const p=pages[n]();
      if(p&&typeof p.catch==='function')p.catch(e=>_pageRenderError(n,e));
    }catch(e){_pageRenderError(n,e);}
  }
  // 切页全局状态探针：采集进度 banner + pending disc 角标 + 会话凭证异常角标。
  // 连续切页 4s 内复用上次结果,减少冗余往返；采集/发现进行中则每次都查。
  const _navProbeNow=Date.now();
  if(!window._lastNavProbe||_navProbeNow-window._lastNavProbe>4000||_collectRunning||window._pendingDiscResult){
    window._lastNavProbe=_navProbeNow;
    if(typeof refreshSessionNavBadge==='function')refreshSessionNavBadge();
    api('/system/collect/progress').then(pr=>{
      const p = pr?.data?.progress || {};
      if (p.phase && p.active) {
        startCollectBannerPoll();
      }
    }).catch(()=>{});
    api('/system/products/discover/status').then(s=>{
      if(s.code===0 && s.data?.phase==='done' && s.data?.result && !s.data?.active){
        if(!window._pendingDiscResult){
          window._pendingDiscResult=s.data.result;
          window._pendingDiscStale=!!s.data.is_stale;
          updateNavPendingBadge();
        }
      }else if(window._pendingDiscResult && s.data?.active){
        // 正在发现中(后续会再写 _pendingDiscResult),保持现有状态
      }
    }).catch(()=>{});
  }
  // 会话凭证异常角标：不切页时也能及时发现心跳过期/污染
  if(!window._sessionBadgeTimer){
    window._sessionBadgeTimer=setInterval(()=>{
      if(_authExpired){clearInterval(window._sessionBadgeTimer);window._sessionBadgeTimer=null;return;}
      if(typeof refreshSessionNavBadge==='function')refreshSessionNavBadge();
    },60000);
  }
}

function typeCN(t){const m={sys:'系统',rule:'规则',nti:'威胁情报',av:'病毒库',apprule:'应用规则',url:'URL',wcs:'恶意站点',judge:'研判',geo:'地理库',interface:'接口',special:'特殊',other:'其他',merge:'合并',client:'客户端',av_stream:'流式病毒库',test:'测试'};return m[t]||t;}
