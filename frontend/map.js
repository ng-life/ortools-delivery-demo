// A deterministic, fictional street network.
let seed=83
const rand=()=> (seed=seed*16807%2147483647)/2147483647
let blocks=''
for(let i=-300;i<1250;i+=46){
 for(let j=-300;j<950;j+=32){
 const w=10+rand()*20
 for(const [x,width] of [[i,w],[i+w+2,41-w]])
 blocks+=`<rect x="${x}" y="${j}" width="${width}" height="29" rx="2" fill="${rand()<.055?'#ccedc0':rand()<.5?'#eceeec':'#e6e9ea'}"/>`
 }
}
const roads=['M-20 138 Q130 56 280 110 T650 92 L940 25','M-20 355 L150 280 Q211 258 372 272 T920 201','M120 -20 L265 278 L314 560','M380 -10 Q494 190 450 270 T510 560','M680 -10 L680 160 Q670 270 577 340 L610 570','M-20 450 Q200 368 400 443 T940 360','M810 -10 L850 240 L810 560','M42 0 Q130 290 32 550']
export const base=`<defs><g id="blocks">${blocks}</g><clipPath id="east"><path d="M350 0H900V540H490Z"/></clipPath></defs>
<rect width="900" height="540" fill="white"/><use href="#blocks" transform="rotate(-22 250 220)"/><g clip-path="url(#east)"><rect width="900" height="540" fill="white"/><use href="#blocks" transform="rotate(12 630 260)"/></g>
<path fill="#bce5ae" d="M0 0H194Q194 40 125 52T47 216L0 236ZM0 404Q84 370 90 476T224 540H0ZM900 540H712Q806 478 848 431T900 430Z"/>
<path fill="#a4daf9" d="M36 297Q8 249 63 222T100 270Q95 293 118 312T78 358T36 297"/>
<path d="M275 570 C485 500 350 380 580 346 S750 250 945 241" fill="none" stroke="#a0dafa" stroke-width="32"/>
${roads.map(d=>['white','#f4d496','#fff4d8'].map((c,i)=>`<path d="${d}" fill="none" stroke="${c}" stroke-width="${[8,5,3][i]}"/>`).join('')).join('')}
<g font-size="15" fill="#727f89" stroke="white" stroke-width="4" paint-order="stroke">${[[70,54,'云山公园'],[257,139,'拱墅区'],[343,262,'市中心'],[676,162,'钱塘区'],[518,245,'上城区'],[155,270,'西湖区'],[458,475,'滨江区'],[680,376,'萧山区'],[53,279,'西湖'],[399,66,'城北新区']].map(([x,y,t])=>`<text x="${x}" y="${y}">${t}</text>`).join('')}</g><text fill="#358bc7" transform="translate(602 349) rotate(-13)">钱 塘 江</text>`
