import {createIcons,Package,Truck,ClipboardList,Route,ChartPie,Settings2,RefreshCw,Locate} from 'lucide'
import {base} from './map'
const $=s=>document.querySelector(s)
const icons=()=>createIcons({icons:{Package,Truck,ClipboardList,Route,ChartPie,Settings2,RefreshCw,Locate}})
const colors=Array.from({length:100},(_,i)=>['#1265ff','#00a78e','#ff8200','#913aff','#d94379','#147996','#a58d05','#4837bf','#e44534','#65a628','#219cde'][i%11])
const km=m=>(m/1000).toFixed(1)
const vColor=vid=>colors[(Math.max(1,vid)-1)%100]
let plan={
  vehicles:50,
  capacity:1000,
  mode:'straight',
  balanceMode:'off',
  balanceWeight:5,
  compactWeight:0,
  zoneMode:'soft',
  zonePenalty:50000,
  vehicleRules:[]
}
let data,selected=-1,zoom=1,x=450,y=270
let drawState=null // {type:'polygon'|'home', vehicleId:number, points:Array<[number,number]>}
const dialog=$('dialog'),city=$('#city')

function getRule(vid){
  return (plan.vehicleRules||[]).find(r=>r.vehicleId===vid)
}
function ensureRule(vid){
  if(!plan.vehicleRules) plan.vehicleRules=[]
  let r=getRule(vid)
  if(!r){
    r={vehicleId:vid,polygons:[],endPoint:null}
    plan.vehicleRules.push(r)
    plan.vehicleRules.sort((a,b)=>a.vehicleId-b.vehicleId)
  }
  return r
}
function svgPoint(evt){
  const pt=city.createSVGPoint()
  pt.x=evt.clientX
  pt.y=evt.clientY
  const p=pt.matrixTransform(city.getScreenCTM().inverse())
  return [
    Math.round(Math.max(0,Math.min(900,p.x))),
    Math.round(Math.max(0,Math.min(540,p.y)))
  ]
}
function pointInPolygon(pt,poly){
  if(!poly||poly.length<3) return false
  const [px,py]=pt
  let inside=false
  for(let i=0,j=poly.length-1;i<poly.length;j=i++){
    const [ax,ay]=poly[i],[bx,by]=poly[j]
    const cross=(px-ax)*(by-ay)-(py-ay)*(bx-ax)
    if(Math.abs(cross)<1e-7 && px>=Math.min(ax,bx)-1e-7 && px<=Math.max(ax,bx)+1e-7 && py>=Math.min(ay,by)-1e-7 && py<=Math.max(ay,by)+1e-7) return true
    if((ay>py)!==(by>py) && px<=ax+(py-ay)*(bx-ax)/(by-ay)+1e-7) inside=!inside
  }
  return inside
}
function pointInAnyPolygon(pt,polys){
  return polys.some(poly=>pointInPolygon(pt,poly))
}
function convexHull(pts){
  if(pts.length<3) return pts
  const s=[...pts].sort((a,b)=>a[0]-b[0]||a[1]-b[1])
  const cross=(o,a,b)=>(a[0]-o[0])*(b[1]-o[1])-(a[1]-o[1])*(b[0]-o[0])
  const lo=[],hi=[]
  for(const p of s){
    while(lo.length>=2 && cross(lo[lo.length-2],lo[lo.length-1],p)<=0) lo.pop()
    lo.push(p)
  }
  for(let i=s.length-1;i>=0;i--){
    const p=s[i]
    while(hi.length>=2 && cross(hi[hi.length-2],hi[hi.length-1],p)<=0) hi.pop()
    hi.push(p)
  }
  return lo.slice(0,-1).concat(hi.slice(0,-1))
}
function render(){
  const {routes,points,demands,metrics}=data
  const selectedRoute=selected>=0?routes[selected]:null
  const selVid=selectedRoute?(selectedRoute.vehicleId||selected+1):null
  const selRule=selVid?getRule(selVid):null
  const selPolys=selRule?.polygons?.filter(p=>p.length>=3)||[]
  let selIn=0,selOut=0
  if(selectedRoute && selPolys.length){
    for(const n of selectedRoute.path.slice(1,-1)){
      if(pointInAnyPolygon(points[n],selPolys)) selIn++
      else selOut++
    }
  }
  if(selected<0){
    $(".note").textContent="模拟地图 · 直线距离 · 点击路线查看往返与范围"
    $(".note").classList.remove("warn-note")
  }else if(selPolys.length){
    $(".note").innerHTML=`车辆 ${selVid} · 已设 ${selPolys.length} 个范围 · 范围内 <b>${selIn}</b> 单 · <b class="${selOut?'out-txt':''}">范围外 ${selOut} 单</b>${selectedRoute.endType==='home'?' · 终点回家':' · 终点回仓'}`
    $(".note").classList.toggle("warn-note",selOut>0)
  }else{
    $(".note").textContent=`车辆 ${selVid} · 实际配送范围（未限定多边形） · 圆点数字为配送顺序${selectedRoute.endType==='home'?' · 终点回家':' · 终点回仓'}`
    $(".note").classList.remove("warn-note")
  }
  const total=demands.reduce((a,b)=>a+b,0)
  $('#stats').innerHTML=[
    ['clipboard-list','订单总数',demands.length,'单'],
    ['truck','分配车辆',routes.length,'辆'],
    ['route','总配送里程',km(routes.reduce((s,r)=>s+r.meters,0)),'km'],
    ['chart-pie','平均装载率',Math.round(total/routes.length/plan.capacity*100),'%']
  ].map(([icon,label,n,u],i)=>`<div style="--c:${colors[[0,1,3,2][i]]}"><i data-lucide="${icon}"></i><div>${label}<br><b>${n}</b> ${u}</div></div>`).join('')

  const sub=$('#substats')
  if(metrics && (plan.balanceMode!=='off' || plan.compactWeight>0 || plan.vehicleRules.length)){
    const balLabel=plan.balanceMode==='fixed'?'均衡全部车辆':plan.balanceMode==='active'?'均衡出车车辆':'均衡已关闭'
    const zoneLabel=plan.zoneMode==='hard'?'硬限定':'软限定(允许溢出)'
    sub.hidden=false
    sub.innerHTML=[
      `<span>均衡策略<b>${balLabel}</b></span>`,
      `<span>载重极差<b>${metrics.loadRange} kg</b> (${metrics.minLoad}–${metrics.maxLoad})</span>`,
      `<span>标准差<b>${metrics.loadStd} kg</b></span>`,
      `<span>跨车交叉<b>${metrics.crossings ?? 0} 处</b></span>`,
      `<span>越界离群<b>${metrics.outlierOrders ?? 0} 单</b></span>`,
      `<span>区域策略<b>${zoneLabel}</b></span>`,
      `<span>跨区溢出<b>${metrics.outZoneOrders} 单</b></span>`,
      `<span>回家车辆<b>${metrics.homeVehicles} 辆</b></span>`
    ].join('')
  }else{
    sub.hidden=true
  }

  $('#list').innerHTML=routes.map((r,i)=>{
    const {path,load,meters}=r
    const vid=r.vehicleId||(i+1)
    const pct=Math.round(load/plan.capacity*100)
    const badges=[]
    if(r.endType==='home') badges.push('<span class="badge home">回家</span>')
    if(r.hasZone) badges.push('<span class="badge zone">限域</span>')
    if(r.outZoneCount>0) badges.push(`<span class="badge warn">溢出 ${r.outZoneCount}</span>`)
    return `<button class="card" style="--c:${vColor(vid)}" aria-pressed="${selected===i}"><div><i data-lucide="truck"></i><b>${locked.includes(vid)?'已锁定 ':''}车辆 ${String(vid).padStart(2,'0')}</b> ${badges.join(' ')}<strong>${km(meters)} km</strong></div>
    <div>装载率 <progress max="100" value="${pct}"></progress>${load} / ${plan.capacity} kg <b>${pct}%</b></div>
    <div>${path.length-2} 单 · 配送顺序 ${path.slice(1,selected===i?-1:4).map(n=>`<em>${n}</em>`).join(' → ')}${selected===i?"":" …"}</div></button>`
  }).join('')

  if(data.mode==='road') $(".note").textContent="© OpenStreetMap contributors · 路网里程 · 连线示意"
  if(maps.vendor && data.mode===maps.vendor) $(".note").textContent=maps.name+" · 上海模拟站点 · 驾车距离 · 连线示意"

  // Polygon overlays (configured zones + auto convex hull when selecting an unrestricted vehicle)
  const polysSvg=(plan.vehicleRules||[]).map(rule=>{
    const col=vColor(rule.vehicleId)
    const isFocus=selVid===rule.vehicleId
    const op=selected<0?.15:isFocus?.22:.03
    const strokeOp=selected<0?.7:isFocus?1:.12
    return (rule.polygons||[]).map((poly,pi)=>{
      if(!poly||poly.length<3) return ''
      const pts=poly.map(p=>p.join(',')).join(' ')
      const cx=poly.reduce((s,p)=>s+p[0],0)/poly.length
      const cy=poly.reduce((s,p)=>s+p[1],0)/poly.length
      return `<g pointer-events="none"><polygon points="${pts}" fill="${col}" fill-opacity="${op}" stroke="${col}" stroke-opacity="${strokeOp}" stroke-width="${isFocus?2.8:1.6}" stroke-dasharray="${isFocus?'none':'6 4'}"/>
      <text x="${cx}" y="${cy}" text-anchor="middle" font-size="${isFocus?12:11}" font-weight="700" fill="${col}" fill-opacity="${strokeOp}" stroke="white" stroke-width="3.5" paint-order="stroke">V${rule.vehicleId} 范围${rule.polygons.length>1?pi+1:''}</text></g>`
    }).join('')
  }).join('')

  let focusHullSvg=''
  if(selectedRoute && !selPolys.length){
    const stopPts=selectedRoute.path.slice(1,-1).map(n=>points[n])
    const hull=convexHull(stopPts)
    const col=vColor(selVid)
    if(hull.length>=3){
      const pts=hull.map(p=>p.join(',')).join(' ')
      const cx=hull.reduce((s,p)=>s+p[0],0)/hull.length
      const cy=hull.reduce((s,p)=>s+p[1],0)/hull.length
      focusHullSvg=`<g pointer-events="none"><polygon points="${pts}" fill="${col}" fill-opacity=".14" stroke="${col}" stroke-width="2.2" stroke-dasharray="7 4" stroke-linejoin="round"/>
      <text x="${cx}" y="${cy}" text-anchor="middle" font-size="11.5" font-weight="700" fill="${col}" stroke="white" stroke-width="3.5" paint-order="stroke">车辆 ${selVid} 配送范围</text></g>`
    }
  }

  // Routes SVG
  const routesSvg=routes.map((r,i)=>{
    const {path}=r
    const vid=r.vehicleId||(i+1)
    const col=vColor(vid)
    const focus=selected===i
    const stops=path.slice(1,-1)
    const rulePolys=focus?selPolys:[]
    return `<g data-id="${i}" opacity="${selected<0||focus?1:.06}">
    <polyline points="${(focus?path:stops).map(n=>points[n]).join(' ')}" stroke="${col}" stroke-width="${focus?3:2}" fill="none" stroke-linejoin="round"/>
    ${stops.map((n,j)=>{
      const isOut=focus && rulePolys.length>0 && !pointInAnyPolygon(points[n],rulePolys)
      const fill=isOut?'#e44534':col
      return `<g data-stop="${n}" data-out="${isOut?1:0}" transform="translate(${points[n]})">${isOut?`<circle r="10.5" fill="none" stroke="#e44534" stroke-width="1.8" stroke-dasharray="3 2"/>`:''}<circle r="${focus?7:3.2}" fill="${fill}" stroke="white" stroke-width="${isOut?1.5:.9}"/>${focus?`<text y="3" fill="white" font-size="8" font-weight="bold" text-anchor="middle">${j+1}</text>`:''}</g>`
    }).join('')}</g>`
  }).join('')

  // Home endpoint markers
  const homesSvg=(plan.vehicleRules||[]).filter(r=>r.endPoint).map(rule=>{
    const col=vColor(rule.vehicleId)
    const [hx,hy]=rule.endPoint
    const focus=selVid===rule.vehicleId
    return `<g transform="translate(${hx},${hy})" opacity="${selected<0||focus?1:.2}" pointer-events="none">
      <path d="M-9 7V-3L0 -10L9 -3V7Z" fill="${col}" stroke="white" stroke-width="1.6"/>
      <rect x="-19" y="8" width="38" height="15" rx="4" fill="${col}" stroke="white" stroke-width="1"/>
      <text y="19" font-size="9.5" font-weight="700" fill="white" text-anchor="middle">家 V${rule.vehicleId}</text>
    </g>`
  }).join('')

  // Active polygon drawing preview
  let draftSvg=''
  if(drawState && drawState.type==='polygon' && drawState.points.length){
    const col=vColor(drawState.vehicleId)
    const pstr=drawState.points.map(p=>p.join(',')).join(' ')
    draftSvg=`<g pointer-events="none">
      ${drawState.points.length>=3?`<polygon points="${pstr}" fill="${col}" fill-opacity=".2"/>`:''}
      <polyline points="${pstr}" stroke="${col}" stroke-width="2.2" fill="none" stroke-dasharray="5 3"/>
      ${drawState.points.map(p=>`<circle cx="${p[0]}" cy="${p[1]}" r="4.5" fill="white" stroke="${col}" stroke-width="2"/>`).join('')}
    </g>`
  }

  city.innerHTML=(data.mode==='straight'?base:'')+polysSvg+focusHullSvg+routesSvg+homesSvg+
  `<g transform="translate(${points[0]})" fill="#142f52" stroke="white" stroke-width="2"><path d="M-20 14V-9L0 -21L20 -9V14Z"/><path d="M-10 14V-4H10V14M-10 2H10M-10 8H10"/><rect x="-36" y="15" width="72" height="25" rx="6"/><text text-anchor="middle" y="32" font-size="14" fill="white" stroke="none">配送中心</text></g>`+
  draftSvg
  document.querySelectorAll('.card').forEach((el,i)=>el.onclick=()=>select(i))
  icons()
}
function select(i){
  selected=selected===i?-1:i
  render()
  if(selected>=0) $('.card[aria-pressed=true]')?.scrollIntoView({block:'nearest'})
}
function setDrawMode(state){
  drawState=state
  const bar=$('#draw-bar')
  if(!state){
    bar.hidden=true
    city.classList.remove('drawing')
    render()
    return
  }
  bar.hidden=false
  city.classList.add('drawing')
  if(state.type==='polygon'){
    $('#draw-label').textContent=`车辆 ${state.vehicleId} · 单击地图添加顶点（已选 ${state.points.length} 点）`
    $('#draw-undo').hidden=false
    $('#draw-finish').hidden=false
  }else{
    $('#draw-label').textContent=`车辆 ${state.vehicleId} · 单击地图设置回家终点`
    $('#draw-undo').hidden=true
    $('#draw-finish').hidden=true
  }
  render()
}
$('#draw-undo').onclick=()=>{
  if(drawState?.type==='polygon'){
    drawState.points.pop()
    $('#draw-label').textContent=`车辆 ${drawState.vehicleId} · 单击地图添加顶点（已选 ${drawState.points.length} 点）`
    render()
  }
}
$('#draw-finish').onclick=()=>{
  if(!drawState || drawState.type!=='polygon') return
  if(drawState.points.length<3){
    alert('请至少点击 3 个顶点再完成多边形。')
    return
  }
  const vid=drawState.vehicleId
  const r=ensureRule(vid)
  r.polygons.push(drawState.points.slice())
  setDrawMode(null)
  openConstraints()
}
$('#draw-cancel').onclick=()=>{
  setDrawMode(null)
  openConstraints()
}

city.onclick=e=>{
  if(drawState){
    const pt=svgPoint(e)
    if(drawState.type==='home'){
      const r=ensureRule(drawState.vehicleId)
      r.endPoint=pt
      setDrawMode(null)
      openConstraints()
    }else{
      drawState.points.push(pt)
      $('#draw-label').textContent=`车辆 ${drawState.vehicleId} · 单击地图添加顶点（已选 ${drawState.points.length} 点）`
      render()
    }
    return
  }
  const g=e.target.closest('[data-id]')
  select(g?+g.dataset.id:-1)
}
city.onpointermove=e=>{
  if(drawState){$('#tip').hidden=true;return}
  const stopEl=e.target.closest('[data-stop]')
  const n=stopEl?.dataset.stop
  $('#tip').hidden=!n
  if(n){
    const idx=+e.target.closest("[data-id]").dataset.id
    const vid=data.routes[idx]?.vehicleId||(idx+1)
    const isOut=stopEl.dataset.out==='1'
    $('#tip').textContent=`车辆 ${vid} · 订单 ${n} · ${data.demands[n-1]} kg${isOut?' · ⚠ 范围外':''}`
  }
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
  if(zoom===1 || drawState)return
  const scale=city.getScreenCTM().a
  city.onmousemove=m=>{if(m.buttons){x-=m.movementX/scale;y-=m.movementY/city.getScreenCTM().d;view(zoom)}}
}
city.onpointerup=()=>city.onmousemove=null
$('#plus').onclick=()=>view(zoom*1.4)
$('#minus').onclick=()=>view(zoom/1.4)
$('#reset').onclick=()=>view(1)
$('#all').onclick=$('#home').onclick=()=>{view(1);if(data)select(-1)}
let locked=[]

function openConstraints(){
  dialog.classList.add('wide-dialog')
  $('dialog h2').textContent='车辆约束（区域 / 终点 / 均衡）'
  const rules=plan.vehicleRules||[]
  const ruleRows=rules.length?rules.map(r=>`
    <div class="rule-row" data-vid="${r.vehicleId}">
      <div class="rule-head"><span class="rule-dot" style="background:${vColor(r.vehicleId)}"></span>车辆 ${r.vehicleId}</div>
      <div class="rule-actions">
        <button type="button" data-act="draw-poly" data-vid="${r.vehicleId}">＋画多边形</button>
        ${r.polygons?.length?`<button type="button" data-act="clear-poly" data-vid="${r.vehicleId}">清空区域</button>`:''}
        <button type="button" data-act="pick-home" data-vid="${r.vehicleId}">点选回家</button>
        ${r.endPoint?`<button type="button" data-act="clear-home" data-vid="${r.vehicleId}">改回仓</button>`:''}
        <button type="button" data-act="del" data-vid="${r.vehicleId}">删除</button>
      </div>
      <div class="rule-meta">
        <span>区域：${r.polygons?.length?`${r.polygons.length} 个多边形`:'不限'}</span>
        <span>终点：${r.endPoint?`回家 (${r.endPoint[0]}, ${r.endPoint[1]})`:'默认回仓'}</span>
      </div>
    </div>`).join(''):'<small class="wide">暂未添加单车约束。默认全部车辆不限范围且返回配送中心。</small>'

  $('#fields').innerHTML=`
    <label>装载均衡模式
      <select id="bal-mode">
        <option value="off">关闭（仅最短里程）</option>
        <option value="active">仅均衡出车车辆（少出车优先）</option>
        <option value="fixed">均衡全部可用车辆（固定出车数）</option>
      </select>
    </label>
    <label>均衡权重（0–100，越大越均衡）
      <input id="bal-weight" type="number" min="0" max="100" step="0.5" value="${plan.balanceWeight ?? 5}">
    </label>
    <label>区域范围策略
      <select id="zone-mode">
        <option value="soft">软限定（优先本区，不足允许溢出）</option>
        <option value="hard">硬限定（严格不出区）</option>
      </select>
    </label>
    <label>跨区溢出惩罚（米）
      <input id="zone-pen" type="number" min="0" max="1000000" step="1000" value="${plan.zonePenalty ?? 50000}">
    </label>
    <label class="wide">区域防交叉权重（0–50，越大越紧凑不交叉，建议 2–10）
      <input id="compact-weight" type="number" min="0" max="50" step="0.5" value="${plan.compactWeight ?? 0}">
    </label>
    <div class="wide" style="display:flex;justify-content:space-between;align-items:center;border-top:1px solid #e6ebf2;padding-top:12px">
      <strong>单车范围与终点规则</strong>
      <div class="rule-add">
        <input id="add-vid" type="number" min="1" max="${plan.vehicles}" value="${Math.min(plan.vehicles,rules.length+1)}" aria-label="车辆编号">
        <button type="button" id="add-rule">添加车辆</button>
      </div>
    </div>
    ${data?.mode!=='straight'?'<small class="wide" style="color:#c13131">提示：自定义多边形与回家终点当前仅支持「模拟直线」模式。</small>':''}
    <div class="wide rule-list">${ruleRows}</div>
  `
  $('#bal-mode').value=plan.balanceMode||'off'
  $('#zone-mode').value=plan.zoneMode||'soft'
  $('p').textContent=''
  if(!dialog.open) dialog.showModal()

  $('#add-rule').onclick=()=>{
    const vid=parseInt($('#add-vid').value,10)
    if(!Number.isInteger(vid)||vid<1||vid>plan.vehicles){
      $('p').textContent=`车辆编号需在 1–${plan.vehicles} 之间`
      return
    }
    ensureRule(vid)
    openConstraints()
  }
  $('#fields').querySelectorAll('[data-act]').forEach(btn=>{
    btn.onclick=()=>{
      const vid=+btn.dataset.vid
      const act=btn.dataset.act
      if(act==='del'){
        plan.vehicleRules=plan.vehicleRules.filter(r=>r.vehicleId!==vid)
        openConstraints()
      }else if(act==='clear-poly'){
        const r=getRule(vid);if(r) r.polygons=[]
        openConstraints()
      }else if(act==='clear-home'){
        const r=getRule(vid);if(r) r.endPoint=null
        openConstraints()
      }else if(act==='draw-poly'){
        syncConstraintFields()
        dialog.close()
        setDrawMode({type:'polygon',vehicleId:vid,points:[]})
      }else if(act==='pick-home'){
        syncConstraintFields()
        dialog.close()
        setDrawMode({type:'home',vehicleId:vid,points:[]})
      }
    }
  })
  $('form').onsubmit=e=>{
    e.preventDefault()
    syncConstraintFields()
    solve({...plan})
  }
}
function syncConstraintFields(){
  const bm=$('#bal-mode')
  if(!bm) return
  plan.balanceMode=bm.value
  plan.balanceWeight=Number($('#bal-weight').value)||0
  plan.compactWeight=Number($('#compact-weight').value)||0
  plan.zoneMode=$('#zone-mode').value
  plan.zonePenalty=Number($('#zone-pen').value)||0
}
$('#constraints').onclick=openConstraints

function dispatch(){
  dialog.classList.remove('wide-dialog')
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
    const sortedPaths=[...data.routes]
      .sort((a,b)=>(a.vehicleId||0)-(b.vehicleId||0))
      .map(r=>r.path)
    solve(plan,{paths:sortedPaths,locked:ids,weight,point})
  }
}
$('#dispatch').onclick=dispatch
function edit(orders){
  dialog.classList.remove('wide-dialog')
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
    if(selected>=0) $('.card[aria-pressed=true]')?.scrollIntoView({block:'nearest'})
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
    $('#constraints').disabled=!data
  }
}
icons()
fetch('/api/maps').then(r=>r.json()).then(config=>{maps=config}).catch(()=>{})
solve(plan)
