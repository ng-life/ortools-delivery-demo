import {createIcons,Package,Truck,ClipboardList,Route,ChartPie,Settings2,RefreshCw,Locate} from 'lucide'
import {base} from './map'
const $=s=>document.querySelector(s)
const icons=()=>createIcons({icons:{Package,Truck,ClipboardList,Route,ChartPie,Settings2,RefreshCw,Locate}})
const colors=Array.from({length:100},(_,i)=>['#1265ff','#00a78e','#ff8200','#913aff','#d94379','#147996','#a58d05','#4837bf','#e44534','#65a628','#219cde'][i%11])
const km=m=>(m/1000).toFixed(1)
let plan={vehicles:50,capacity:1000},data,selected=-1,zoom=1,x=450,y=270
const dialog=$('dialog'),city=$('#city')
function render(){
 $(".note").textContent=selected<0?"模拟地图 · 直线距离 · 点击路线查看往返":"车辆 "+(selected+1)+" · 圆点数字为配送顺序"
 const {routes,points,demands}=data
 const total=demands.reduce((a,b)=>a+b)
 $('#stats').innerHTML=[
 ['clipboard-list','订单总数',demands.length,'单'],
 ['truck','分配车辆',routes.length,'辆'],
 ['route','总配送里程',km(routes.reduce((s,r)=>s+r.meters,0)),'km'],
 ['chart-pie','平均装载率',Math.round(total/routes.length/plan.capacity*100),'%']
 ].map(([icon,label,n,u],i)=>`<div style="--c:${colors[[0,1,3,2][i]]}"><i data-lucide="${icon}"></i><div>${label}<br><b>${n}</b> ${u}</div></div>`).join('')
 $('#list').innerHTML=routes.map(({path,load,meters},i)=>{
 const pct=Math.round(load/plan.capacity*100)
 return `<button class="card" style="--c:${colors[i]}" aria-pressed="${selected===i}"><div><i data-lucide="truck"></i><b>${locked.includes(i+1)?'已锁定 ':''}车辆 ${String(i+1).padStart(2,'0')}</b><strong>${km(meters)} km</strong></div>
 <div>装载率 <progress max="100" value="${pct}"></progress>${load} / ${plan.capacity} kg <b>${pct}%</b></div>
 <div>${path.length-2} 单 · 配送顺序 ${path.slice(1,selected===i?-1:4).map(n=>`<em>${n}</em>`).join(' → ')}${selected===i?"":" …"}</div></button>`
 }).join('')

 if(data.mode==='road') $(".note").textContent="© OpenStreetMap contributors · 路网里程 · 连线示意"
 if(maps.vendor && data.mode===maps.vendor) $(".note").textContent=maps.name+" · 上海模拟站点 · 驾车距离 · 连线示意"
 city.innerHTML=(data.mode==='straight'?base:'')+routes.map(({path},i)=>{
 const focus=selected===i
 const stops=path.slice(1,-1)
 return `<g data-id="${i}" opacity="${selected<0||focus?1:.06}">
 <polyline points="${(focus?path:stops).map(n=>points[n]).join(' ')}" stroke="${colors[i]}" stroke-width="${focus?3:2}" fill="none" stroke-linejoin="round"/>
 ${stops.map((n,j)=>`<g data-stop="${n}" transform="translate(${points[n]})"><circle r="${focus?7:3.2}" fill="${colors[i]}" stroke="white" stroke-width=".9"/>${focus?`<text y="3" fill="white" font-size="8" font-weight="bold" text-anchor="middle">${j+1}</text>`:''}</g>`).join('')}</g>`
 }).join('')+
 `<g transform="translate(${points[0]})" fill="#142f52" stroke="white" stroke-width="2"><path d="M-20 14V-9L0 -21L20 -9V14Z"/><path d="M-10 14V-4H10V14M-10 2H10M-10 8H10"/><rect x="-36" y="15" width="72" height="25" rx="6"/><text text-anchor="middle" y="32" font-size="14" fill="white" stroke="none">配送中心</text></g>`
 document.querySelectorAll('.card').forEach((el,i)=>el.onclick=()=>select(i))
 icons()
}
function select(i){
 selected=selected===i?-1:i
 render()
 if(selected>=0) $('.card[aria-pressed=true]').scrollIntoView({block:'nearest'})
}
city.onclick=e=>{
 const g=e.target.closest('[data-id]')
 select(g?+g.dataset.id:-1)
}
city.onpointermove=e=>{
 const n=e.target.closest('[data-stop]')?.dataset.stop
 $('#tip').hidden=!n
 if(n) $('#tip').textContent=`车辆 ${+e.target.closest("[data-id]").dataset.id+1} · 订单 ${n} · ${data.demands[n-1]} kg`
}
city.onpointerleave=()=>$('#tip').hidden=true
function view(z){
 zoom=Math.max(1,Math.min(4,z))
 const w=450/zoom,h=270/zoom
 x=Math.min(900-w,Math.max(w,x))
 y=Math.min(540-h,Math.max(h,y))
 city.setAttribute('viewBox',[x-w,y-h,w*2,h*2].join(' '))
}
city.onpointerdown=e=>{
 if(zoom===1)return
 const scale=city.getScreenCTM().a
 city.onmousemove=m=>{if(m.buttons){x-=m.movementX/scale;y-=m.movementY/city.getScreenCTM().d;view(zoom)}}
}
city.onpointerup=()=>city.onmousemove=null
$('#plus').onclick=()=>view(zoom*1.4)
$('#minus').onclick=()=>view(zoom/1.4)
$('#reset').onclick=()=>view(1)
$('#all').onclick=$('#home').onclick=()=>{view(1);if(data)select(-1)}
let locked=[]
function dispatch(){
 $('dialog h2').textContent='动态调度'
 $('#fields').innerHTML=`
 <label class="wide">锁定已出发车辆（编号用逗号分隔）<input id="locked" placeholder="例如 1,3,5" value="${locked.join(',')}"></label>
 <label class="wide">新订单重量 (kg) · 留空仅优化未锁定车辆<input id="weight" type="number" min="1" max="${plan.capacity}"></label>
 ${data.mode!=='straight'?'<small class="wide">新订单使用下一个预生成站点。</small>':
 '<label>横坐标 (0–900)<input id="x" type="number" required min="0" max="900" value="320"></label><label>纵坐标 (0–540)<input id="y" type="number" required min="0" max="540" value="185"></label>'}
 <small class="wide">已新增 ${plan.demands.length-1500} / 100 单。锁定车辆的路线保持不变。</small>`
 $('p').textContent=''
 dialog.showModal()
 $('form').onsubmit=e=>{
   e.preventDefault()
   const ids=$('#locked').value.split(/[,， ]+/).filter(Boolean).map(Number)
   if(ids.some(n=>!Number.isInteger(n)||n<1||n>data.routes.length)){
     $('p').textContent='请检查车辆编号'
     return
   }
   const weight=Number($('#weight').value)||null
   const point=weight && data.mode==='straight'?[+$('#x').value,+$('#y').value]:null
   solve(plan,{paths:data.routes.map(r=>r.path),locked:ids,weight,point})
 }
}
$('#dispatch').onclick=dispatch
function edit(orders){
 $('dialog h2').textContent=orders?'订单管理':'参数设置'
 const field=(name,value,max)=>`<label>${name}<input type="number" required min="1" max="${max}" value="${value}"></label>`
 $('#fields').innerHTML=orders?plan.demands.map((d,i)=>field('订单 '+(i+1)+' (kg)',d,5000)).join(''):field('可用车辆 (辆)',plan.vehicles,100)+field('单车载重 (kg)',plan.capacity,5000)
 if(!orders){
   $('#fields').insertAdjacentHTML('beforeend','<label>距离模式<select><option value="straight">模拟直线</option><option value="road">OSM 道路</option></select></label>')
   if(maps.vendor) $('select').add(new Option(maps.name+'驾车',maps.vendor))
   $('#fields').insertAdjacentHTML('beforeend','<small class="wide"></small>')
   const hint=$('#fields .wide')
   $('select').onchange=()=>hint.textContent=!maps.vendor?'高德、百度、腾讯可在后端配置 MAP_PROVIDER 和 MAP_KEY。':$('select').value===maps.vendor?'上海模拟站点 · 按厂商配额计费，首次使用前将确认计算规模。':''
   $('select').value=plan.mode||'straight'
   $('select').onchange()
 }
 $('p').textContent='' 
 dialog.showModal()
 $('form').onsubmit=e=>{
 e.preventDefault()
 const values=Array.from(document.querySelectorAll('#fields input'),el=>el.valueAsNumber)
 if(!orders && plan.demands?.length>1500 && $('select').value!==data.mode){
   $('p').textContent='已有新增站点，请刷新恢复默认订单后再切换地图。'
   return
 }
 solve({...plan,...(orders?{demands:values}:{mode:$('select').value,vehicles:values[0],capacity:values[1]})})
 }
}
$('#orders').onclick=()=>edit(true)
$('#settings').onclick=()=>edit(false)
$('#close').onclick=()=>dialog.close()
$('#run').onclick=()=>solve(plan)
let maps={}
async function prepare(size){
 const request=async confirm=>{
   const res=await fetch('/api/maps/prepare',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({vendor:maps.vendor,size,confirm})})
   const state=await res.json()
   if(!res.ok) throw Error(state.detail||'获取距离矩阵失败')
   return state
 }
 let state=await request(false)
 if(!state.remaining) return true
 if(!confirm(maps.name+'驾车矩阵还需计算 '+state.remaining.toLocaleString()+' 个有向点对。批次可能含重复或自身点对，可能产生费用并耗时数小时。确认已核对额度和缓存许可，继续？'))return false
 let paused=false
 const pause=document.createElement('button')
 pause.type='button'
 pause.textContent='暂停'
 pause.onclick=()=>{paused=true;pause.textContent='正在暂停…'}
 $('p').after(pause)
 dialog.oncancel=e=>{e.preventDefault();pause.click()}
 try{
   while(state.remaining && !paused){
     $('p').textContent='已计算 '+(state.total-state.remaining).toLocaleString()+' / '+state.total.toLocaleString()+' 对，保持页面打开'
     state=await request(true)
   }
   $('p').textContent=paused?'已暂停，重新提交可续算。':'矩阵已就绪，正在规划…'
   return !paused
 }finally{
   pause.remove()
   dialog.oncancel=null
 }
}
async function solve(next,change=null){
 if(!change && locked.length && !confirm('全量重算将解除车辆锁定，是否继续？'))return
 const status=$('#state')
 status.classList.remove('failed')
 status.textContent='正在规划…'
 document.querySelectorAll('button').forEach(b=>b.disabled=true)
 try{
 if(maps.vendor && next.mode===maps.vendor){
   const size=1+(next.demands?.length||1500)+(change?.weight?1:0)
   if(size>1601)throw Error('最多新增 100 单')
   if(!await prepare(size)){status.textContent='保留原方案';return}
 }
 const res=await fetch(change?'/api/dispatch':'/api/solve',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({...next,...change})})
 const result=await res.json()
 if(!res.ok)throw Error(typeof result.detail==='string'?result.detail:'请检查参数')
 data=result
 plan={...next,demands:data.demands,extra:data.extra||next.extra||[]}
 locked=change?.locked||[]
 selected=change?.weight?data.routes.findIndex(r=>r.path.includes(data.demands.length)):-1
 render()
 if(selected>=0) $('.card[aria-pressed=true]').scrollIntoView({block:'nearest'})
 else $("#list").scrollTop=0
 view(1)
 dialog.close()
 status.innerHTML='<span>●</span> OR-Tools 在线 · '+data.seconds+' 秒'
 }catch(e){
 status.classList.add('failed')
 status.textContent='规划失败，请重试'
 if(dialog.open)$('p').textContent=e.message
 }finally{
 document.querySelectorAll('button').forEach(b=>b.disabled=false)
 $('#orders').disabled=!data
 $('#dispatch').disabled=!data
 }
}
icons()
fetch('/api/maps').then(r=>r.json()).then(config=>{maps=config}).catch(()=>{})
solve(plan)
