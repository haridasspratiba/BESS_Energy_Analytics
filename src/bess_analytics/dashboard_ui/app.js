'use strict';
const $=s=>document.querySelector(s), el=id=>document.getElementById(id), ok=n=>typeof n==='number'&&Number.isFinite(n);
const fmt=(n,d=1)=>ok(n)?n.toLocaleString('en-US',{minimumFractionDigits:d,maximumFractionDigits:d}):'—', pct=(x,n=1)=>ok(x)?fmt(x,n)+'%':'—';
const esc=s=>String(s??'').replaceAll('&','&amp;').replaceAll('"','&quot;').replaceAll('<','&lt;').replaceAll('>','&gt;');
const vals=(a,k)=>a.map(x=>typeof k==='function'?k(x):x[k]).filter(ok),sum=(a,k)=>{let v=vals(a,k);return v.length?v.reduce((x,y)=>x+y,0):null};
const avg=(a,k)=>{let v=vals(a,k);return v.length?sum(v,x=>x)/v.length:null};
function median(v){v=v.filter(ok).sort((x,y)=>x-y);return v.length?(v[(v.length-1)>>1]+v[v.length>>1])/2:null}
const ratio=(a,b)=>ok(a)&&ok(b)&&b!==0?100*a/b:null,uniq=a=>[...new Set(a)].sort(),group=(a,k)=>a.reduce((r,x)=>{(r[x[k]]??=[]).push(x);return r},{});
const paths=[
'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
'M3 3h18v18H3z M9 3v18 M15 3v18 M3 9h18 M3 15h18',
'M3 5h18v3H3z M3 11h13v3H3z M3 17h8v3H3z',
'M2 12h5l3-9 4 18 3-9h5',
'M3 6h16v12H3z M22 10v4 M6 12h3l2-3 2 6 2-3h1',
'M3 7h18l-4-4 M21 17H3l4 4 M17 11l4-4 M7 13l-4 4',
'M12 2l9 4v6q0 6-9 10-9-4-9-10V6z M8 12l3 3 5-6',
'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0 M15 15l6 6',
'M12 3v17m-6-6 6 6 6-6','M12 21V4m-6 6 6-6 6 6','M5 12h14m-6-6 6 6-6 6',
'M3 5h18v16H3z M3 10h18 M8 3v4 M16 3v4','M12 2a10 10 0 1 1 0 20 10 10 0 1 1 0-20 M12 11v6 M12 7v.5',
'M5 21h14v-7H5z M5 9V3h14v6 M5 17H2V9h20v8h-3'];
const icon=i=>`<svg aria-hidden="true" class="ico" width="18" height="18" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.75" fill="none" stroke-linecap="round" stroke-linejoin="round"><path d="${paths[i]}"/></svg>`;
const names=['Station overview','Enclosure energy','Energy rankings','Dispatch & power','Battery health','Metering & cycles','Data quality','Investigate'];
const blue='#405dda',teal='#00897f',orange='#ba6218';
let d, map, days, page=0, token=0, tables=[], traces=[], cache=new Map(), dayIndex={}, state={period:'',asset:'',block:'',pcs:'',q:'',mode:'Discharge',scale:'Absolute kWh',search:'',direction:'charge',scenario:'measured',date:'',meter:'enclosure_vi_minus_bus_vi',side:'',issue:'',layer:'',input:'',win:'Full day',minute:0,compare:'SOC',case:''};
const S=state;
async function unzip(b){const bytes=Uint8Array.fromBase64?Uint8Array.fromBase64(b):Uint8Array.from(atob(b),s=>s.charCodeAt(0));return new Response(new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip')))}
async function series(id,layer){
 if(!cache.has(id)){const data=new Float32Array(await (await unzip(d.series[id])).arrayBuffer()),n=d.clock.length;
 cache.set(id,Object.fromEntries(d.fields[layer].map((k,i)=>[k,data.subarray(i*n,(i+1)*n)])))}
 return cache.get(id)
}
const tag=(x,c='')=>`<span class="tag ${c}">${esc(x)}</span>`,sub=x=>`<p class="sub">${x}</p>`,note=x=>`<div class="note">${x}</div>`;
const card=(a,b,c,i=3,u='')=>`<div class="card"><div class="label">${icon(i)}${a}</div><strong>${b} <small>${u}</small></strong><small>${c}</small></div>`;
const panel=(title,body,desc='',extra='')=>`<section class="panel"><div class="row"><h2>${title}</h2>${extra}</div>${desc?sub(desc):''}${body}</section>`;
const grid=(a,b,cls='')=>`<div class="grid ${cls}">${a}${b}</div>`;
const dateLabel=k=>new Date(k+'T12:00:00').toLocaleDateString('en-US',{month:'short',day:'numeric'});
const dot=(color,label)=>`<span><i class="dot" style="background:${color}"></i>${label}</span>`;
const legend=(...items)=>`<div class="legend">${items.map(t=>'<span>'+t+'</span>').join('')}</div>`;
const link=(label,id,day='',dest=7)=>`<button class="link" data-go="${dest}" data-id="${esc(id)}" data-day="${day}">${esc(label)}</button>`;
const select=(field,label,options,all='')=>`<label>${label}<select id="${field}" data-field="${field}">${(all?[['',all],...options]:options).map(item=>{let [v,t]=Array.isArray(item)?item:[item,item];return `<option value="${esc(v)}" ${S[field]===v?'selected':''}>${esc(t)}</option>`}).join('')}</select></label>`;
const dateSel=()=>select('date','Operating day',days.map(k=>[k,dateLabel(k)])),periodSel=()=>select('period','Operating day',days.map(k=>[k,dateLabel(k)]),'All recorded days');
const search=(key,txt)=>`<label>Search<input type="search" id="${key}" data-search="${key}" placeholder="${txt}" value="${esc(S[key])}"></label>`;
const tools=(...args)=>`<div class="tools">${args.join('')}<button data-reset>Reset</button></div>`;
function assetFilters(full=false){
 let units=d.map.filter(x=>!S.block||x.block_id===S.block),byPCS=units.filter(x=>!S.pcs||x.pcs_id===S.pcs);
 return select('block','Block',uniq(d.map.map(x=>x.block_id)),full?'':'All blocks')+
 select('pcs','Inverter (PCS)',uniq(units.map(x=>x.pcs_id)),full?'':'All inverters')+
 (full?select('input','DC input',uniq(byPCS.map(x=>x.dc_input_id)))+select('asset','Enclosure',byPCS.filter(x=>x.dc_input_id===S.input).map(x=>x.enclosure_id)): '')
}
const csv=(label,rows)=>`<button class="csv" data-csv="${tables.push({label,rows})-1}" ${rows.length?'':'disabled'}>${icon(8)}CSV</button>`;
function download(i){
 let {label,rows}=tables[i],keys=Object.keys(rows[0]),cell=v=>{let text=v??'';if(typeof text==='string'&&/^[=+@-]/.test(text))text="'"+text;return '"'+String(text).replaceAll('"','""')+'"'};
 let a=document.createElement('a');a.download=label+'.csv';a.href=URL.createObjectURL(new Blob(['\ufeff'+[keys,...rows.map(r=>keys.map(k=>r[k]))].map(arr=>arr.map(cell).join(',')).join('\r\n')],{type:'text/csv'}));a.click();setTimeout(()=>URL.revokeObjectURL(a.href),2000)
}
function table(rows,cols,limit=Infinity){
 if(!rows.length)return '<p class="empty">No matching records. Try another selection.</p>';
 return `<div class="scroll"><table><thead><tr>${cols.map(([t])=>'<th>'+t+'</th>').join('')}</tr></thead><tbody>${rows.slice(0,limit).map(r=>'<tr>'+cols.map(([t,k,n])=>`<td ${n==='wrap'?'class="wrap"':''}>${typeof k==='function'?k(r):typeof n==='number'?fmt(r[k],n):esc(r[k]??'—')}</td>`).join('')+'</tr>').join('')}</tbody></table></div>`+(rows.length>limit?sub(`Showing ${limit} of ${rows.length}. Download CSV for all matches.`):'')
}
const tick=(x,y,t,anchor='middle',cls='')=>`<text x="${x}" y="${y}" text-anchor="${anchor}" class="${cls}">${esc(t)}</text>`;
function bars(labels,series,colors=[blue,teal],dec=0,max=null){
 const w=590,h=221,y=185,m=max||Math.max(1,...series.flat().filter(ok))*1.08,slot=535/labels.length,bw=Math.min(34,slot/(series.length+1));
 let svg='';
 for(let i=0;i<=4;i++){let yy=y-40*i;svg+=`<path d="M49 ${yy}H586" stroke="#e5ebf2"/>`+tick(42,yy+4,fmt(m*i/4,0),'end')}
 labels.forEach((l,i)=>{let x=49+slot*(i+.5);svg+=tick(x,210,l);series.forEach((arr,j)=>{let v=arr[i],height=ok(v)?160*v/m:0,xx=x+(j-series.length/2)*(bw+4)+2;
 svg+=`<rect x="${xx}" y="${y-height}" width="${bw}" height="${height}" rx="3" fill="${colors[j]}"><title>${l} · ${fmt(v,3)}</title></rect>`+tick(xx+bw/2,y-height-7,ok(v)&&v>0&&v<1?'<1':fmt(v,dec),'middle','val')})});
 return `<svg class="chart" viewBox="0 0 ${w} ${h}">${svg}</svg>`
}
function trend(points,dates){
 let y=v=>86-(v-70)*2.4;
 return `<svg class="chart" viewBox="0 0 360 112">${[80,90,100].map(v=>`<path d="M35 ${y(v)}H340" stroke="#dfe6ef"/>`+tick(30,y(v)+3,v,'end')).join('')}${points.map((v,i)=>{let x=53+i*68;return (ok(v)?`<path d="M${x} 86V${y(v)}" stroke="#b4e5df" stroke-width="5"/><circle cx="${x}" cy="${y(v)}" r="4" fill="${teal}"/>`:'')+tick(x,ok(v)?y(v)-9:50,pct(v),'middle','val')+tick(x,105,dateLabel(dates[i]))}).join('')}</svg>`
}
function heat(v,max,text,tip,attrs,partial=false){
 const q=ok(v)?Math.max(0,Math.min(1,v/(max||1))):0;
 let colors=['#edf5fa','#dbeaf8','#bdd9f6','#94bef0','#639de0','#3b77c0','#27589c','#143874'],bg=colors[Math.min(7,Math.floor(q*8))];
 return `<td class="heat ${!ok(v)?'na':''}" style="${ok(v)?'background:'+bg+';color:'+(q>=.625?'white':'#112945'):''}"><button data-tip="${esc(tip)}" ${attrs}>${ok(v)?(partial?'◐ ':'')+text:'—'}</button></td>`
}
function matrix(ids,dates,fn,label){
 return `<div class="scroll" style="max-height:590px"><table><thead><tr><th>${label}</th>${dates.map(k=>`<th style="text-align:center">${dateLabel(k)}</th>`).join('')}</tr></thead><tbody>${ids.map(id=>`<tr><td>${link(id,id)}</td>${dates.map(k=>fn(id,k)).join('')}</tr>`).join('')}</tbody></table></div>`
}
function stats(day){
 let within=x=>!day||x.operating_day===day, e=d.energy.filter(within), raw=d.quality_daily.filter(within),c=d.pcs_capability_daily.filter(within),t=d.station.filter(within).filter(x=>Math.abs(x.cmd)>20000&&ok(x.actual));
 let ch=sum(e,'charge_mwh'),ds=sum(e,'discharge_mwh'),a=sum(e,'valid'),n=sum(e,'observed_minutes');
 return {day:day||'All observed',charge_mwh:ch,discharge_mwh:ds,throughput_mwh:ok(ch)&&ok(ds)?ch+ds:null,raw_pct:ratio(sum(raw,'present'),sum(raw,'cells')),coverage_pct:ratio(a,n),capability_pct:avg(c,'mean_pct'),delivery_pct:ratio(sum(t,x=>x.actual*Math.sign(x.cmd)),sum(t,x=>Math.abs(x.cmd))),qualified_minutes:t.length,usable:a,expected:n,shortfall_mwh:sum(d.dispatch_daily.filter(within),'shortfall_mwh')}
}
function overview(){
 let a=stats(S.period),all=days.map(stats),rows=all.filter(x=>!S.period||x.day===S.period),caps=d.fleet_capability;
 let calendar='',date=new Date(days[0]+'T12:00Z');
 while(date.toISOString().slice(0,10)<=days.at(-1)){
 let k=date.toISOString().slice(0,10),title=dateLabel(k);
 calendar+=days.includes(k)?`<button class="${k===S.period?'on':''}" data-period="${k}">${title}</button>`:`<span title="No observation">${title}</span>`;date.setUTCDate(date.getUTCDate()+1)}
 const focus=d.cases.find(x=>x.category==='operation'),cell=d.cases.find(x=>x.category==='condition'),loss=d.dispatch_daily.at(-1),rank=d.robustness_matrix.find(x=>x.direction==='charge'&&x.scenario==='measured'&&x.position===5),parent=focus.case;
 const action=(n,title,body,go,id='')=>`<button class="action" data-go="${go}" data-id="${id}">${tag(n,'blue')}<span><b>${title}</b><small>${body}</small></span>${icon(10)}</button>`;
 const bottom=d.robustness_matrix.filter(x=>x.direction==='discharge'&&x.scenario==='measured'&&x.position<=5&&map[x.asset_id].pcs_id===parent);
 let sections=`<div class="cards">${card('Charged',fmt(a.charge_mwh),'Into enclosures',8,'MWh')}${card('Discharged',fmt(a.discharge_mwh),'From enclosures',9,'MWh')}${card('Throughput',fmt(a.throughput_mwh),'Charge + discharge',5,'MWh')}${card('Dispatch delivery',pct(a.delivery_pct,2),fmt(a.qualified_minutes,0)+' station minutes · >20 MW',3)}</div>`;
 sections+=grid(panel('Daily energy',legend(dot(blue,'Charged'),dot(teal,'Discharged'),'MWh · enclosure DC')+bars(rows.map(x=>dateLabel(x.day)),[rows.map(x=>x.charge_mwh),rows.map(x=>x.discharge_mwh)],undefined,0,Math.ceil(Math.max(...all.flatMap(x=>[x.charge_mwh,x.discharge_mwh]))/200)*200)+`<div class="row">${sub('Observed days only · no gap filling')}${link('Explore enclosures →','',S.period,1)}</div>`,'',csv('station_overview',rows)),
 panel('Where to start',action('01','Review '+parent+' as a group',`${bottom.length} of the five lowest discharge totals share this inverter. Check the common restriction.`,7,parent)+action('02','Review '+dateLabel(loss.operating_day)+' dispatch',`${fmt(loss.shortfall_mwh)} MWh of positive shortfall. Compare commands with low state of charge.`,3)+action('03','Check '+cell.case+' cell readings',`${fmt(d.cell_watchlist.find(x=>x.asset_id===cell.case).conditional_p95_mv,0)} mV spread at the 95th percentile under comparable load.`,4,cell.case),'Full-period priorities · select a finding'),'mainGrid');
 sections+=grid(panel('Evidence coverage',`<div class="split" style="margin:13px 0"><div><small>Raw readings present</small><h2>${pct(a.raw_pct,3)}</h2></div><div><small>Usable energy minutes</small><h2>${pct(a.coverage_pct,3)}</h2></div></div>${sub(fmt(a.usable,0)+' of '+fmt(a.expected,0)+' enclosure-minutes support the energy totals.')}<div class="cal">${calendar}</div>${sub('Select a day to focus the overview. Stripes mark dates without exports.')}
`,'',link('Data quality →','',S.period,6)),panel('Reported capability',trend(caps.map(x=>x.mean),days),'Equal weight per inverter · all observed days',tag(pct(a.capability_pct,2)+' selected')),'mainGrid');
 let highlights=d.watchlist.filter(x=>x.category==='PCS restriction').slice(0,5);
 return sections+panel('Priority investigations',table(highlights,[['Inverter',r=>link(r.asset_id,r.asset_id)],['Children','affected'],['Restricted min','minutes',0],['Longest run · min','longest',0],['Evidence','confidence'],['Review score','priority',1],['Action',r=>link('Inspect →',r.asset_id)]]),'Full period · ranked by severity, persistence, affected units, impact and sample size. Only runs of at least five minutes count.',csv('inverter_priorities',highlights))
}
function enclosures(){
 let col=S.mode==='Charge'?'charge_mwh':'discharge_mwh',dates=S.period?[S.period]:days,rows=d.energy.filter(x=>dates.includes(x.operating_day));
 let baselines={};for(let k of dates)for(let n of [4,6])baselines[k+n]=median(rows.filter(x=>x.operating_day===k&&x.pcs_size===n&&x.valid).map(x=>x[col]*1000/x.valid));
 let unit=S.scale==='Absolute kWh'?'kWh':S.scale==='Per usable minute'?'kWh/min':'% of peer median';
 rows=rows.map(x=>{let info=map[x.asset_id],rate=x.valid?x[col]*1000/x.valid:null;return {...x,block:info.block_id,pcs:info.pcs_id,unit,display_value:unit==='kWh'?(ok(x[col])?x[col]*1000:null):unit==='kWh/min'?rate:ratio(rate,baselines[x.operating_day+x.pcs_size])}});
 let max=Math.max(...vals(rows,'display_value')),selected=rows.filter(x=>(!S.block||x.block===S.block)&&(!S.pcs||x.pcs===S.pcs)&&x.asset_id.toLowerCase().includes(S.search.toLowerCase().trim()));
 let by=group(selected,'asset_id'),ids=Object.keys(by).filter(k=>!S.q||by[k].some(x=>x.quality_status===S.q)).sort((a,b)=>map[a].pcs_id.localeCompare(map[b].pcs_id)||a.localeCompare(b));
 let shown=ids.flatMap(k=>by[k]);
 let cells=ids.map(id=>`<tr><td>${link(id,id)}</td><td>${map[id].block_id}</td><td>${link(map[id].pcs_id,map[id].pcs_id)}</td>${dates.map(k=>{
 let r=by[id].find(x=>x.operating_day===k),v=r.display_value,txt=ok(v)&&v>0&&v<.01?'&lt;0.01':fmt(v,2);
 return heat(v,max,txt,`${id} · ${dateLabel(k)} · ${r.quality_status}\n${S.mode} ${fmt(v,4)} ${unit}\n${fmt(r.charge_mwh,5)} MWh in · ${fmt(r.discharge_mwh,5)} MWh out\n${r.valid} usable minutes · ${pct(r.coverage_pct,2)}\n${map[id].dc_input_id} · Select to investigate`,`data-id="${id}" data-go="7" data-day="${k}"`,r.quality_status==='partial')}).join('')}</tr>`).join('');
 return tools(periodSel(),assetFilters(),select('mode','Energy',['Discharge','Charge']),select('scale','Compare',['Absolute kWh','Per usable minute','Peer relative']),select('q','Has any day',['complete','partial','unknown'],'Any quality'),search('search','Enclosure ID'))+
 panel(S.mode+' · '+unit,legend(dot('#dbeaf8','Low'),dot('#27589c','High · '+fmt(max,2)),'◐ Partial','— Unknown','0.00 Measured zero')+
 (ids.length?`<div class="scroll" style="max-height:530px"><table><thead><tr><th>Enclosure</th><th>Block</th><th>PCS</th>${dates.map(k=>`<th style="text-align:center">${dateLabel(k)}</th>`).join('')}</tr></thead><tbody>${cells}</tbody></table></div>`:sub('No enclosures match. Clear a filter.')),
 `${ids.length} enclosures × ${dates.length} days · ${shown.filter(x=>!x.valid).length} unknown · ${shown.filter(x=>x.quality_status==='partial').length} partial. Select a cell to inspect its minute readings.`,csv('enclosure_energy',shown))+
 (S.scale!=='Absolute kWh'?note('Per-minute rates use eligible observations only. Peer values compare rates with the daily median for the same inverter size. Missing periods remain unknown.'):'')+
 panel('Daily energy table',table(shown,[['Enclosure',r=>link(r.asset_id,r.asset_id,r.operating_day)],['Day','operating_day'],['Charge · kWh',r=>ok(r.charge_mwh)?fmt(r.charge_mwh*1000,3):'—'],['Discharge · kWh','discharge_kwh',3],['Usable min','valid'],['Coverage',r=>pct(r.coverage_pct,2)],['Status','quality_status']]))
}
function rankings(){
 let r=d.robustness_matrix,base=r.filter(a=>a.scenario==='measured'),row=S.asset;
 function rankbar(dir){
 let a=base.filter(x=>x.direction===dir&&x.lowest_five).sort((x,y)=>x.position-y.position)
   .map(x=>({...x,...d[dir+'_peers'].find(y=>y.enclosure_id===x.asset_id)})),m=a.at(-1).value;
 return panel('Lowest '+dir,a.map(x=>`<div class="rank"><div class="row"><b>${x.position}. ${link(x.asset_id,x.asset_id,'',2)}</b><b>${fmt(x.value*1000,3)} kWh</b></div><div class="bar"><i style="width:${100*x.value/m}%;background:${dir==='charge'?blue:teal}"></i></div><div class="row"><small>${map[x.asset_id].pcs_id} · ${pct(x.coverage_pct,2)} coverage</small><small>Peer median · ${fmt(x.peer_median_kwh,1)} kWh · ${fmt(x.peer_count,0)} peers</small></div></div>`).join(''),'Measured enclosure DC · select an ID',csv('lowest_'+dir,a))
 }
 let data=r.filter(x=>x.asset_id===row&&x.direction===S.direction),pos=vals(data.filter(x=>x.scenario.startsWith('omit_')),'position'),rate=data.find(x=>x.scenario==='per_usable_minute'),baseRow=data.find(x=>x.scenario==='measured');
 return note('Peer medians use each enclosure’s exact usable minutes. Peers must belong to another inverter of the same size and have readings for every one of those minutes. Rankings still use measured energy.')+grid(rankbar('charge'),rankbar('discharge'))+panel('How stable is the rank?',
 `<div class="tools">${select('asset','Enclosure',Object.keys(map))}${select('direction','Rank by',['charge','discharge'])}${link('Inspect minute data →',row)}</div>`+
 note(`<b>${row}</b> ranks ${baseRow.position} on measured totals and ${rate.position} per usable minute. Omitting one day at a time gives ranks ${Math.min(...pos)}–${Math.max(...pos)}. Coverage is ${pct(rate.coverage_pct,2)}. Comparisons cannot recover missed peaks.`)+
 table(data,[['Scenario',x=>x.scenario.replaceAll('_',' ')],['Position','position'],['Rank change','change'],['Value','value',5],['Units','unit'],['Coverage',x=>pct(x.coverage_pct,2)],['Support','confidence']]),'Rank 1 is the lowest. Complete-only comparisons use a smaller pool. Peers share the same inverter size.',csv('rank_sensitivity',data))+casePanel(row)
}
function casePanel(id){
 let info=map[id],cases=d.cases.filter(c=>c.case===id||c.case===info?.pcs_id||c.affected.includes(id));
 let watch=d.watchlist.filter(x=>[id,info?.pcs_id,info?.bcpc_id].includes(x.asset_id));
 let full=d.full_capability.filter(x=>x.asset_id===id||x.asset_id===info?.pcs_id);
 return (full.length?panel('Discharge at full reported capability · '+esc(full[0].asset_id),
 table(full,[['Day','operating_day'],['Matched min','matched_minutes',0],['Below peers · min','below_peer_minutes',0],['Median kW','actual_median_kw',0],['Peer median kW','peer_median_kw',0]]),
 'Command ≥50%. At least five other same-size inverters at the same minute, all at 100% reported capability. Command and SOC each within five percentage points. A blank indicates insufficient evidence.',csv('full_capability',full)):'')+
 panel('Review evidence',cases.map(c=>`<div class="note"><b>${esc(c.case)} · ${esc(c.category)}</b><p>${esc(c.observation)}</p><p style="margin-top:7px">${esc(c.hypothesis)} Confidence is ${esc(c.confidence)}.</p><p><b>Next check</b> · ${esc(c.next_check)}</p></div>`).join('')+
 (!cases.length?sub('No case-specific hypothesis recorded. Compare matched peers and check measurement coverage before attributing a cause.'):'')+
 table(watch,[['Equipment','asset_id'],['Rule','category'],['Minutes','minutes',0],['Longest · min','longest',0],['Sample support','confidence'],['Priority','priority',1]]),'Full observation period · screening evidence only',csv('related_watchlist',watch))
}
function timeline(labels,data,colors,flags=[],height=94){
 const index=traces.push({labels,data,colors,flags,height})-1;
 return `<div class="track"><div><small>${labels}</small><b id="read${index}"></b><small id="bounds${index}"></small></div><canvas aria-label="${esc(labels)}" id="trace${index}" style="height:${height}px"></canvas></div>`
}
function scrub(){
 return `<div class="row"><b id="clock"></b><span id="flag"></span></div><input id="scrub" aria-label="Inspect minute" type="range" min="0" max="${dayIndex[S.date].length-1}" value="${S.minute}">`
}
function draw(){
 if(!traces.length||!el('trace0'))return;
 let n=traces[0].data[0].length;
 traces.forEach((t,j)=>{
 let c=el('trace'+j),w=c.clientWidth,h=t.height,ctx=c.getContext('2d'),values=t.data.flat().filter(ok),lo=Math.min(0,...values),hi=Math.max(0,...values);
 if(hi===lo)hi=lo+1;
 let y=v=>h-6-(h-12)*(v-lo)/(hi-lo),x=i=>i*w/(n-1);
 c.width=w*2;c.height=h*2;ctx.scale(2,2);
 el('bounds'+j).textContent=values.length?fmt(Math.min(...values),1)+' to '+fmt(Math.max(...values),1):'No readings';
 t.flags.forEach((v,i)=>{if(v){ctx.fillStyle=v;ctx.fillRect(x(i),0,Math.max(1,w/n),h)}});
 ctx.strokeStyle='#d8e2ed';ctx.beginPath();ctx.moveTo(0,y(0));ctx.lineTo(w,y(0));ctx.stroke();
 t.data.forEach((a,k)=>{ctx.strokeStyle=t.colors[k];ctx.lineWidth=1.5;ctx.setLineDash(k?[4,2]:[]);ctx.beginPath();let drawing=false;
 a.forEach((v,i)=>{if(!ok(v)){drawing=false;return}if(!drawing)ctx.moveTo(x(i),y(v));else ctx.lineTo(x(i),y(v));drawing=true});ctx.stroke()});
 ctx.setLineDash([]);ctx.fillStyle='#12243e';ctx.fillRect(x(S.minute),0,1.4,h);
 el('read'+j).textContent=t.data.map(a=>fmt(a[S.minute],1)).join(' / ');
 c.onpointermove=ev=>{if(ev.pointerType==='mouse')move(Math.round(ev.offsetX*(n-1)/w))};
 c.onclick=ev=>move(Math.round(ev.offsetX*(n-1)/w))
 });
 el('clock').textContent=d.clock[dayIndex[S.date][S.minute]]+' · minute end';
 el('scrub').value=S.minute;el('scrub').oninput=e=>move(+e.target.value);
 el('flag').textContent=traces[0].messages?.[S.minute]||''
}
function move(i){S.minute=Math.max(0,Math.min(dayIndex[S.date].length-1,i));requestAnimationFrame(draw)}
function hist(values,step,bins,unit){
 let v=values.filter(ok),counts=Array(bins).fill(0);v.forEach(x=>counts[Math.min(bins-1,Math.floor(x/step))]++);
 return bars(counts.map((_,i)=>i===bins-1?i*step+'+':i*step+'–'+(i+1)*step),[counts],[blue])+sub(unit+' · '+fmt(v.length,0)+' valid observations')
}
function dispatch(){
 let a=d.station.filter(x=>x.operating_day===S.date),day=d.dispatch_daily.find(x=>x.operating_day===S.date),c=d.fleet_capability.find(x=>x.operating_day===S.date);
 let flags=a.map(x=>x.mismatch?'#feebcd':!ok(x.actual)||!ok(x.cmd)?'#e0e7ef':null);
 let chart=timeline('Actual / command · MW',[a.map(x=>ok(x.actual)?x.actual/1000:null),a.map(x=>ok(x.cmd)?x.cmd/1000:null)],[blue,orange],flags,160)+timeline('SOC / capability · %',[a.map(x=>x.soc),a.map(x=>x.cap)],[teal,blue],flags);
 traces[0].messages=a.map(x=>x.mismatch?'Mismatch above 5 MW':!ok(x.cmd)||!ok(x.actual)?'Incomplete pair':'');
 let mat=group(d.pcs_capability_daily,'asset_id'),ids=Object.keys(mat).filter(x=>!S.block||x.startsWith(S.block));
 let ev=d.dispatch_mismatch.filter(x=>x.sustained&&x.end>=S.date+' 00:01'&&x.start<=nextDay(S.date)+' 00:00:00');
 let cap=d.pcs_capability_daily.filter(x=>ids.includes(x.asset_id)&&x.operating_day===S.date).sort((a,b)=>b.restricted_minutes-a.restricted_minutes);
 let directional=d.dispatch_direction,reg=d.restrictions.filter(x=>ids.includes(x.asset_id)&&x.end>=S.date+' 00:01'&&x.start<=nextDay(S.date)+' 00:00:00');
 return tools(dateSel())+`<div class="cards">${card('Delivery',pct(day?.delivery_pct,2),fmt(day?.minutes,0)+' matched minutes')}${card('Positive shortfall',fmt(day?.shortfall_mwh,2),'Operational estimate',5,'MWh')}${card('Opposite sign',fmt(day?.opposite,0),fmt(day?.opposite_within_1mw,0)+' within 1 MW of zero',9,'min')}${card('Capability',pct(c.mean,2),c.count+' reporting inverters',4)}</div>`+
 panel('Dispatch at the station',legend(dot(blue,'Actual'),dot(orange,'Command · dashed'),dot(teal,'Station SOC'),dot(blue,'Capability · dashed'),dot('#fbd8a1','Mismatch'),dot('#e0e7ef','Missing'))+scrub()+chart+axis()+
 table(ev,[['Start',x=>`<button class="link" data-jump="${x.start}">${x.start}</button>`],['End','end'],['Duration · min','minutes']]),
 'Move across either chart or select a sustained event. Positive power is discharge. External active power setpoints are compared with measured station active power at matched timestamps. Before ramp, response-time and approved operating exclusions. Tracking requires |command| > 20 MW. Shading marks absolute error above 5 MW.',csv('station_minutes',a))+
 grid(panel('Delivery by direction',legend(dot(blue,'Charge'),dot(teal,'Discharge'))+bars(days.map(dateLabel),['charge','discharge'].map(dir=>days.map(k=>directional.find(x=>x.direction===dir&&x.operating_day===k)?.delivery_pct)),undefined,1,110)+sub('Percent of requested energy · — no qualifying samples'),'All observed days',csv('directional_delivery',directional)),
 panel('Absolute tracking error',hist(a.filter(x=>Math.abs(x.cmd)>20000&&ok(x.actual)).map(x=>Math.abs(x.actual-x.cmd)/1000),5,6,'MW bins · minute counts'),'Selected day · matched requests over 20 MW'))+
 panel('Inverter capability',tools(select('block','Block',uniq(d.map.map(x=>x.block_id)),'All blocks'))+
 legend(dot('#edf5fa','0%'),dot('#143874','100%'),'— Unknown · select a cell for details')+
 matrix(ids,days,(id,k)=>{let x=mat[id].find(y=>y.operating_day===k);return heat(x.mean_pct,100,pct(x.mean_pct),id+' · '+dateLabel(k)+' · '+x.valid+' valid minutes · '+x.restricted_minutes+' restricted',`data-go="7" data-id="${id}" data-day="${k}"`,x.unknown_minutes>0)},'PCS'),
 'Reported values are a capability proxy. No contractual availability is inferred.')+
 panel('Restriction duration · '+dateLabel(S.date),table(cap,[['PCS',r=>link(r.asset_id,r.asset_id,S.date)],['Reported',r=>pct(r.mean_pct)],['Zero min','zero_minutes'],['Partial min','partial_minutes'],['Unknown min','unknown_minutes'],['Deficit · pp h','deficit_pp_hours',1]])+
 table(reg,[['PCS','asset_id'],['Start','start'],['End','end'],['Full event min','minutes'],['Recovery seen',x=>x.recovered?'Yes':'No']]),'Events overlapping the selected day · durations include the full observed event.',csv('restriction_events',reg))
}
const nextDay=k=>new Date(Date.parse(k)+86400000).toISOString().slice(0,10);
const axis=()=>'<div class="axis"><span>00:01</span><span>06:00</span><span>12:00</span><span>18:00</span><span>24:00</span></div>';

async function telemetry(){
 let m=map[S.asset], [e,p,b]=await Promise.all([series(S.asset,'enclosure'),series(m.pcs_id,'pcs'),series(m.bcpc_id,'bcpc')]);
 let indexes=dayIndex[S.date],scale=median(d.pcs_scale.filter(x=>x.asset_id!==m.pcs_id).map(x=>x.inferred_kw_per_pp));
 return indexes.map(i=>{let row={minute_end:d.clock[i],enclosure:S.asset,pcs:m.pcs_id,controller:m.bcpc_id};
 for(let source of [e,p,b])for(let k in source)row[k]=ok(source[k][i])?source[k][i]:null;
 row.inferred_command_kw=ok(row.pcs_ac_setpoint)&&ok(scale)?row.pcs_ac_setpoint*scale:null;
 row.spread_mv=ok(row.cell_spread_v)?row.cell_spread_v*1000:null;
 row.share_pct=ok(row.current_share)?row.current_share*100:null;
 row.restricted=ok(row.pcs_capability)?row.pcs_capability<100:null;
 row.spread_review=ok(row.spread_mv)&&row.spread_mv>40&&row.enclosure_soc>=20&&row.enclosure_soc<=80&&Math.abs(row.enclosure_current)>100;
 row.invalid_energy=!ok(row.power_kw);
 return row})
}
function scatter(rows,key){
 let valid=rows.filter(x=>ok(x[key])&&ok(x.spread_mv)),xMax=key==='enclosure_soc'?100:Math.ceil(Math.max(1,...valid.map(x=>Math.abs(x[key])))/100)*100;
 let maxY=Math.ceil(Math.max(1,...vals(valid,'spread_mv'))/50)*50;
 let svg='';
 for(let i=0;i<5;i++)svg+=`<path d="M48 ${183-i*40}H575" stroke="#e2e9f2"/>`+tick(42,187-i*40,fmt(i*maxY/4,0),'end')+tick(48+i*130,203,fmt(i*xMax/4,0));
 for(let r of valid){let v=Math.abs(r[key]);svg+=`<circle cx="${48+520*v/xMax}" cy="${183-160*r.spread_mv/maxY}" r="2.5" opacity=".62" fill="${r.spread_review?orange:blue}"><title>${r.minute_end} · ${fmt(v)} / ${fmt(r.spread_mv)} mV</title></circle>`}
 return `<svg class="chart" viewBox="0 0 590 213">${svg}</svg>`+sub(valid.length+' paired minutes · orange marks the 40 mV screen at 20–80% SOC and |current| > 100 A.')
}
async function equipment(health){
 let m=map[S.asset],day=S.date,rows=await telemetry(),daily=d.energy.find(x=>x.asset_id===S.asset&&x.operating_day===day),f=rows.map(x=>x.invalid_energy?'#dce4ef':x.spread_review?'#fed8bc':x.restricted?'#eee7ff':null);
 function track(text,fields,h=70){return timeline(text,fields.map(k=>rows.map(x=>x[k])),[blue,teal],f,h)}
 let filters=tools(dateSel(),assetFilters(true)),scope=`Station / ${m.block_id} / ${m.pcs_id} / ${m.dc_input_id.split('-').at(-1)} / ${S.asset}`;
 let heads=`<div class="cards">${card('Discharged',fmt(daily.discharge_kwh,2),pct(daily.coverage_pct)+' coverage',9,'kWh')}${card('SOC swing',fmt(daily.soc_swing_pp),daily.soc_minutes+' SOC minutes',4,'pp')}${card('Reported strings',fmt(d.strings_daily.find(x=>x.asset_id===m.bcpc_id&&x.operating_day===day)?.mean_closed,1),'Day mean · '+m.inferred_strings_bcpc+' inferred nominal',1)}${card('Spread flags',fmt(rows.filter(x=>x.spread_review).length,0),vals(rows,'spread_mv').length+' valid cell pairs',3,'min')}</div>`;
 let signals=health?track('Closed strings',['closed_strings'])+track('Current share · %',['share_pct'])+track('Charge limits 1 / 2 · A',['module_1_charge_limit','module_2_charge_limit'])+track('Discharge limits 1 / 2 · A',['module_1_discharge_limit','module_2_discharge_limit']):
 track('PCS actual / inferred request · kW',['pcs_ac_power','inferred_command_kw'],95)+track('Enclosure DC · kW',['power_kw'])+track('Capability · %',['pcs_capability'])+track('Enclosure / PCS SOC · %',['enclosure_soc','pcs_soc'])+track('Current / raw · A',['enclosure_current','raw_enclosure_current'])+track('DC voltage · V',['voltage_v'])+track('Charge limits 1 / 2 · A',['module_1_charge_limit','module_2_charge_limit'])+track('Discharge limits 1 / 2 · A',['module_1_discharge_limit','module_2_discharge_limit'])+track('Closed strings',['closed_strings'])+track('Cell spread · mV',['spread_mv']);
 traces[0].messages=rows.map(x=>[x.invalid_energy?'Energy unavailable':'',x.restricted?'PCS restricted':'',x.spread_review?'Cell spread review':''].filter(Boolean).join(' · '));
 const chart=panel(health?'String and limit detail':'Synchronized minute readings',legend(dot(blue,'First series'),dot(teal,'Second · dashed'),dot('#dce4ef','Energy unavailable'),dot('#fed8bc','Spread screen'),dot('#eee7ff','Restriction'))+scrub()+signals+axis()+
 sub('Shading prioritizes unavailable energy, then high spread, then restriction. Gaps mean no usable reading. Module-to-input mapping is unconfirmed. Local request scaling is inferred using the median scale of other inverters.'),scope,csv(S.asset+'_'+day,rows));
 if(!health){
 let events=d.events.filter(x=>[S.asset,m.pcs_id,m.bcpc_id].includes(x.case)&&x.end>=day+' 00:01'&&x.start<=nextDay(day)+' 00:00:00');
 return filters+heads+chart+casePanel(S.asset)+panel('Evidence windows',table(events,[['Start',x=>`<button class="link" data-jump="${x.start}">${x.start}</button>`],['End','end'],['Evidence','event'],['Impact','observed_impact','wrap']]),'Windows overlapping the selected day. Use a start time to position the cursor.',csv('evidence_windows',events))
 }
 let data=d.energy.filter(x=>x.operating_day===day),soc=d.soc_screen.filter(x=>x.operating_day===day&&map[x.asset_id].pcs_id===m.pcs_id);
 let sharing=d.sharing.filter(x=>x.operating_day===day&&map[x.asset_id].bcpc_id===m.bcpc_id);
 let side=d.input_1_minus_2.find(x=>x.operating_day===day&&x.asset_id===m.pcs_id);
 return filters+heads+grid(panel('Cell spread · mV',scatter(rows,S.compare==='SOC'?'enclosure_soc':'enclosure_current'),S.asset+' · '+dateLabel(day),select('compare','Horizontal axis',['SOC','Absolute current (A)'])),
 panel('Daily SOC swing',hist(vals(data,'soc_swing_pp'),20,5,'Percentage point bins · enclosures'),'Station fleet · '+dateLabel(day)))+
 panel('Voltage spread watchlist',table(d.cell_watchlist,[['Enclosure',x=>link(x.asset_id,x.asset_id,day,4)],['P95 · mV','conditional_p95_mv',2],['Loaded min','conditional_minutes'],['Days >40 mV','conditional_high_days'],['Peer flag rate',x=>pct(d.anomaly_scores.find(y=>y.asset_id===x.asset_id)?.reference_score,2)],['All-load P95 · mV','p95_mv',2]]),'Full period · SOC 20–80% and |current| above 100 A. Peer rates require 60 comparable minutes. Screen for investigation only.',csv('cell_spread',d.cell_watchlist))+
 panel('SOC compared with siblings',table(soc,[['Enclosure',x=>link(x.asset_id,x.asset_id,day,4)],['Min %',x=>fmt(data.find(y=>x.asset_id===y.asset_id).soc_min)],['Max %',x=>fmt(data.find(y=>x.asset_id===y.asset_id).soc_max)],['Median %','median',1],['Mean input peer gap · pp','mean_abs_peer_gap',2],['Max gap · pp','largest_peer_gap',1]]),m.pcs_id+' · '+dateLabel(day),csv('soc_peers',soc))+
 chart+panel('Current sharing',table(sharing,[['Enclosure','asset_id'],['Direction','direction'],['Parent','parent'],['Closed','closed'],['Minutes','minutes'],['Mean share',x=>pct(x.mean_share*100,2)],['Equal',x=>pct(x.equal*100,2)],['Longest deviation · min','longest']]),
 m.bcpc_id+' · loaded, direction-consistent minutes only',csv('current_sharing',sharing))+
 panel('Input 1 minus input 2',table([side],[['PCS','asset_id'],['Δ V','voltage_v',2],['Δ A / enclosure','amps_each',2],['Δ kW / enclosure','logged_kw_each',2],['Δ net kWh / enclosure','net_kwh_each',2],['Pairs','power_pairs']]),dateLabel(day)+' · current and power normalized by enclosure count')+casePanel(S.asset)
}
function metering(){
 const labels={enclosure_vi_minus_bus_vi:'Enclosure DC − bus DC',bus_vi_minus_logged_dc:'Bus DC − logged DC',pcs_ac_minus_dc:'Inverter AC − logged DC',sum_ac_minus_station:'Sum of inverter AC − station',enclosure_minus_bus:'Enclosure current − bus current'};
 let rows=d.meter_residuals.filter(x=>x.boundary===S.meter&&(!S.period||x.operating_day===S.period)&&(!S.side||x.mode===S.side)&&(!S.pcs||x.asset_id.split('-')[0]===S.pcs)&&(!S.block||x.asset_id.startsWith(S.block)));
 let pairs=sum(rows,'pairs'),unit=S.meter==='enclosure_minus_bus'?'A':'kW';
 let match=d.cycles.filter(x=>x.matched),alt=d.cycle_sensitivity.filter(x=>x.matched&&x.extra_minutes>0);
 let comparison=match.map(x=>{let range=alt.filter(y=>y.start===x.start).map(x=>x.observed_ratio_pct);return card(x.start.slice(0,10),pct(x.observed_ratio_pct,2),range.length?'Later endpoints · '+pct(Math.min(...range),2)+' to '+pct(Math.max(...range),2):'No later match',5)});
 return tools(periodSel(),select('meter','Left minus right',Object.entries(labels)),select('side','Mode',['charge','discharge','idle','unknown'],'All modes'),S.meter==='sum_ac_minus_station'?'':assetFilters())+
 panel('Matched meter differences',note(d.meter_windows.filter(x=>x.screen==='downstream'&&(x.warning||x.boundary.includes('station'))).map(x=>x.warning?fmt(x.to_over_from_pct,2)+'% · '+x.warning:x.direction+' · '+x.included_minutes+'/'+x.reference_minutes+' station minutes ('+pct(x.coverage_pct,2)+') with all PCS simultaneously present. Matched subset only.').join('<br>'))+note(`<b>${fmt(pairs,0)} matched pairs</b> · ${pct(ratio(pairs,sum(rows,'minutes')),2)} of selected observations. ${unit==='kW'?'Signed difference '+fmt(sum(rows,'signed_mwh'),3)+' MWh. ':''}Boundary differences can include conversion, auxiliary use and calibration.`)+
 table(rows,[['Meter',r=>link(r.asset_id,r.asset_id,r.operating_day)],['Day','operating_day'],['Mode','mode'],['Pairs','pairs'],['Coverage',x=>pct(x.coverage_pct)],['Mean |error| · '+unit,'mae',2],['Median ratio','median_ratio',4],['Ratio IQR','ratio_iqr',4],['Δ MWh','signed_mwh',3]]),labels[S.meter]+' · ratios exclude idle operation. IQR measures variation in the middle half.',csv('meter_residuals',rows))+
 panel('Exploratory station energy ratios',`<div class="cards" style="margin-top:16px">${comparison.join('')}</div>`+
 table(d.cycles,[['Start','start'],['End','end'],['Minutes','minutes'],['Start %','start_soc',2],['Peak %','peak_soc',2],['End %','end_soc',2],['Complete',x=>x.complete?'Yes':'No'],['In · MWh','charge_mwh',2],['Out · MWh','discharge_mwh',2],['Ratio',x=>pct(x.observed_ratio_pct,2)]])+
 note('Use interval endings after the starting SOC through the final SOC. Timezone unconfirmed. Only complete station windows with at least a 50-point SOC rise and endpoints within one point qualify. Blank ratios fail a check. Extending a window can add standby consumption. The ranges reflect endpoint sensitivity, not statistical uncertainty or certified efficiency.'),
 'Full period · discharge divided by charge at the same station meter',csv('cycle_sensitivity',d.cycle_sensitivity))+
 panel('Charge and discharge segments',table(d.episodes,[['Start','start'],['End','end'],['Mode','mode'],['Minutes','minutes'],['Mean kW','mean_kw',1],['First SOC','first_soc',1],['Last SOC','last_soc',1]]),'Full period · ±20 MW selection band',csv('station_episodes',d.episodes))
}
function quality(){
 let a=stats(S.period),rows=d.quality_daily.filter(x=>(!S.period||x.operating_day===S.period)&&(!S.layer||x.layer===S.layer)&&x.asset_id.toLowerCase().includes(S.issue.toLowerCase()));
 let dates=S.period?[S.period]:days,by=group(rows,'asset_id'),ids=Object.keys(by).sort((x,y)=>sum(by[y],r=>r.cells-r.present)-sum(by[x],r=>r.cells-r.present));
 let issues=d.issues.filter(x=>(!S.period||x.end>=S.period+' 00:01'&&x.start<=nextDay(S.period)+' 00:00:00')&&x.asset.toLowerCase().includes(S.issue.toLowerCase())&&ids.includes(x.asset));
 return tools(periodSel(),select('layer','Equipment level',['enclosure','pcs','bcpc','station'],'All equipment'),search('issue','Asset ID'))+
 `<div class="cards">${card('Raw completeness',pct(a.raw_pct,3),'All signal cells · station',6)}${card('Energy coverage',pct(a.coverage_pct,3),'All enclosure-minutes',4)}${card('Quarantined',fmt(sum(rows,'invalid'),0),'Selected signal cells',6)}${card('Corrections',fmt(sum(rows,'corrected'),0),'Selected current readings',5)}</div>`+
 panel('Missing signal cells',legend(dot('#edf5fa','0%'),dot('#143874','100%'),'Selected group · '+fmt(sum(rows,'sentinel'),0)+' sentinel readings · '+fmt(sum(rows,'flat'),0)+' repeated readings')+
 (ids.length?matrix(ids,dates,(id,k)=>{let x=by[id].find(y=>y.operating_day===k);return heat(100-x.present_pct,100,pct(100-x.present_pct,2),`${id} · ${dateLabel(k)}\n${x.cells-x.present} missing of ${x.cells} cells\n${x.invalid} invalid · ${x.corrected} corrected`,`data-go="7" data-id="${id}" data-day="${k}"`)},'Asset'):sub('No matching equipment.')),
 'Darker cells have more missing readings. Exact repeats of at least an hour can be normal for status signals.',csv('quality_daily',rows))+
 panel('Issue register',table(issues,[['Asset',x=>link(x.asset,x.asset,x.start.slice(0,10))],['Rule','rule'],['Start','start'],['End','end'],['Minutes','duration_minutes'],['Signal','signal'],['Treatment','treatment','wrap'],['Check','recommended_check','wrap']],250),
 'Events can overlap. Selected dates include the full intersecting interval.',csv('quality_issues',issues))+
 panel('Processing record',`<p class="note">Gold build · ${esc(d.run.status)} · ${fmt(d.run.seconds,2)} seconds · ${esc(d.run.time)}<br>Snapshot · ${esc(d.snapshot)}<br>Last captured tests · ${esc(d.tests?.result||'Unavailable')} · ${esc(d.tests?.report||'')}</p>`+
 table(d.quality_daily.filter(x=>x.corrected>0),[['Corrected asset',r=>link(r.asset_id,r.asset_id,r.operating_day)],['Day','operating_day'],['Sign changes','corrected'],['Usable min','valid_minutes']]),'Full snapshot · select a corrected asset to compare raw and normalized current. Run duration measures processing time only.')
}

function choose(id){
 let m=map[id]||d.map.find(x=>[x.pcs_id,x.dc_input_id,x.bcpc_id].includes(id))||d.map[0];
 Object.assign(S,{asset:m.enclosure_id,block:m.block_id,pcs:m.pcs_id,input:m.dc_input_id})
}
function reset(){
 Object.assign(S,{period:'',date:days.at(-1),minute:Math.floor(dayIndex[days.at(-1)].length*.73),direction:'charge',q:'',mode:'Discharge',scale:'Absolute kWh',search:'',meter:'enclosure_vi_minus_bus_vi',side:'',issue:'',layer:'',compare:'SOC'});
 choose(page===4?d.cell_watchlist[0].asset_id:page===7?d.cases[0].case:d.robustness_matrix.find(x=>x.direction==='charge'&&x.scenario==='measured'&&x.position===5).asset_id);
 if(![4,7].includes(page))S.block=S.pcs=''
}
function go(n,id,day){
 page=id===d.stationId?3:n;reset();
 if(id&&id!==d.stationId)choose(id);
 if(page===7&&id&&map[S.asset]&&!day){let worst=d.pcs_capability_daily.filter(x=>x.asset_id===map[S.asset].pcs_id).sort((a,b)=>b.zero_minutes-a.zero_minutes)[0];if(worst)S.date=worst.operating_day}
 if(days.includes(day)){S.date=day;S.period=day}
 if(page===3){let longest=d.dispatch_mismatch.filter(x=>x.start.startsWith(S.date)).sort((a,b)=>b.minutes-a.minutes)[0];
 if(longest)S.minute=Math.max(0,dayIndex[S.date].findIndex(i=>d.clock[i]===longest.start.slice(0,16)))}
 window.scrollTo(0,0);render()
}
async function render(focus=''){
 const current=++token;tables=[];traces=[];el('tooltip').hidden=true;
 const labels=['Energy and reporting coverage across the observed exports','Measured enclosure DC energy · positive power is discharge','Compare low measured totals with opportunity and peer rankings','Station meter · external request compared with delivery','Battery utilization and condition indicators','Compare like-for-like observations at each meter boundary','Measurement reliability and processing history','Follow one enclosure through the equipment hierarchy'];
 el('nav').innerHTML=names.map((x,i)=>(i===0?'<label>Overview</label>':i===3?'<label>Performance</label>':i===6?'<label>Assurance</label>':'')+`<button data-go="${i}" class="${page===i?'on':''}">${icon(i)}${x}</button>`).join('');
 el('header').innerHTML=`<div class="crumb"><span class="muted">Battery storage</span>　 /　 <b>${names[page]}</b></div><div class="actions">${tag('Offline snapshot')}<button data-guide>${icon(12)} Guide</button><button data-print>${icon(13)} Print</button></div>`;
 let body=await [overview,enclosures,rankings,dispatch,()=>equipment(true),metering,quality,()=>equipment(false)][page]();
 if(current!==token)return;
 el('view').innerHTML=`<div class="heading"><div><h1>${names[page]}</h1>${sub(labels[page])}</div><div class="actions">${page===0?periodSel()+`<button class="primary" data-brief>Leadership brief ${icon(10)}</button>`:tag(days.length+' days · '+days[0].slice(0,4),'gray')}</div></div>${body}<footer>${dateLabel(days[0])} – ${dateLabel(days.at(-1))}, ${days[0].slice(0,4)} · ${days.length} recorded days only · Source timezone unconfirmed · Private data</footer>`;
 if(focus){let x=el(focus);x.focus({preventScroll:true});x.setSelectionRange(x.value.length,x.value.length)}
 draw()
}
document.addEventListener('change',e=>{
 let key=e.target.dataset.field;if(!key)return;
 S[key]=e.target.value;
 if(key==='block'||key==='pcs'||key==='input'){
 if(key==='block')S.pcs='';
 if([4,7].includes(page))choose(d.map.find(m=>m.block_id===S.block&&(!S.pcs||m.pcs_id===S.pcs)&&(key!=='input'||m.dc_input_id===S.input)).enclosure_id)
 }
 if(key==='asset'&&[4,7].includes(page))choose(S.asset);
 if(key==='date')S.minute=Math.min(S.minute,dayIndex[S.date].length-1);
 if(key==='meter'&&S.meter==='sum_ac_minus_station')S.block=S.pcs='';
 render()
});
document.addEventListener('input',e=>{let k=e.target.dataset.search;if(k){S[k]=e.target.value;render(k)}});
document.addEventListener('click',e=>{
 const btn=e.target.closest('button');if(!btn)return;let x=btn.dataset;
 if(x.go!==undefined){if(+x.go===2&&page===2){S.asset=x.id;S.direction=btn.closest('.panel').querySelector('h2').textContent.includes('discharge')?'discharge':'charge';render().then(()=>el('asset').scrollIntoView({block:'center'}));return}
 go(+x.go,x.id,x.day)}
 if(x.reset!==undefined){reset();render()}
 if(x.period){S.period=S.period===x.period?'':x.period;render()}
 if(x.csv!==undefined)download(+x.csv);
 if(x.print!==undefined)window.print();
 if(x.jump){move(dayIndex[S.date].findIndex(i=>d.clock[i]===x.jump.slice(0,16)));el('scrub').scrollIntoView({block:'center'})}
 if(x.brief!==undefined)briefing();
 if(x.guide!==undefined){el('modal').innerHTML=`<div class="row"><h2>Reading this station</h2><button data-close>Close</button></div>
 <p><b>Start with the decision.</b> The overview shows measured enclosure DC energy and station dispatch separately. Use the priority list to inspect shared restrictions before reviewing individual batteries.</p>
 <p><b>Check coverage.</b> Raw completeness counts all source signal cells. Energy coverage counts enclosure-minutes with usable current and voltage. Gray or — means unknown. A half circle marks partial data. Missing dates are outside the sample.</p>
 <p><b>Track delivery.</b> For requests above 20 MW in magnitude, sum actual power in the requested direction and divide by total absolute request. Shortfall counts only positive deficits. Neither is a financial or contractual assessment.</p>
 <p><b>Understand the hierarchy.</b> PCS means power conversion system. SOC means state of charge. One PCS serves two DC inputs. Wiring and current polarity are inferred. Coverage and confidence describe evidence, not fault probability.</p>
 <p><b>Inspect the evidence.</b> Select an equipment ID to open its measurements. Use the time slider or move across a chart. Times close the preceding minute. The last reading belongs to the previous operating day.</p>
 <p><b>Keep private.</b> Embedded minute readings are rounded to 32-bit precision for display. KPI tables retain the source calculations. Exported CSV files include the current selection for their panel.</p>`;el('modal').showModal()}
 if(x.close!==undefined){el('modal').close();el('modal').replaceChildren()}
});
document.addEventListener('pointermove',e=>{
 let x=e.target.closest('[data-tip]'),tip=el('tooltip');tip.hidden=!x;
 if(x){tip.textContent=x.dataset.tip;tip.style.left=Math.max(4,Math.min(innerWidth-tip.offsetWidth-10,e.clientX+16))+'px';tip.style.top=Math.max(4,Math.min(innerHeight-tip.offsetHeight-10,e.clientY+15))+'px'}
});
window.addEventListener('resize',()=>draw());
function error(e){el('view').innerHTML='<h1>Unable to display the snapshot</h1><p>'+esc(e.message||String(e))+'</p>';console.error(e)}
window.addEventListener('unhandledrejection',e=>error(e.reason));
async function boot(){
 const blob=el('payload');d=await (await unzip(blob.textContent)).json();blob.remove();
 days=d.dates;map=Object.fromEntries(d.map.map(x=>[x.enclosure_id,x]));
 days.forEach(k=>dayIndex[k]=[]);d.day.forEach((k,i)=>dayIndex[k].push(i));
 let station=await series(d.station,'station');
 d.stationId=d.station;
 d.station=Array.from(d.clock,(time,i)=>({time,operating_day:d.day[i],cmd:d.tracking[i][0],actual:d.tracking[i][1],soc:station.station_soc[i],cap:d.cap[i],mismatch:d.mismatch[i]}));
 el('sidefoot').innerHTML=`<b>${icon(11)} ${days.length} observed days</b>${dateLabel(days[0])} – ${dateLabel(days.at(-1))}, ${days[0].slice(0,4)}<br>${d.map.length} enclosures · ${uniq(d.map.map(x=>x.pcs_id)).length} PCS`;
 go(0)
}
boot().catch(error);


function briefing(){
 const a=stats(S.period),prior=days.indexOf(S.period)-1,prev=prior>=0?stats(days[prior]):null;
 const dates=S.period?[S.period]:days,monthly=dates.map(stats);
 const windowRows=d.dispatch_mismatch.filter(x=>x.sustained).map(x=>{
 let minutes=d.station.filter(y=>dates.includes(y.operating_day)&&y.time>=x.start.slice(0,16)&&y.time<=x.end.slice(0,16));
 return {minutes,start:minutes[0]?.time,end:minutes.at(-1)?.time,total:sum(minutes,y=>Math.max(0,Math.abs(y.cmd)-Math.sign(y.cmd)*y.actual)/60000)}
 }).filter(x=>x.minutes.length).sort((x,y)=>y.total-x.total);
 let top=windowRows[0],cap=d.pcs_capability_daily.filter(x=>dates.includes(x.operating_day));
 let exposure=Object.entries(group(cap,'asset_id')).map(([id,g])=>({id,minutes:sum(g,'restricted_minutes'),hours:sum(g,'deficit_pp_hours')})).sort((a,b)=>b.hours-a.hours)[0];
 let children=d.map.filter(x=>x.pcs_id===exposure.id).length;
 let excluded=d.energy.filter(x=>dates.includes(x.operating_day)&&x.quality_status==='unknown').length;
 let html=`<div class="row"><span class="eyebrow">BESS · Operations brief · Private</span><div class="actions"><button data-print>Print / PDF</button><button data-close>Close</button></div></div>
 <h1>${S.period?dateLabel(S.period):'Station performance'} · ${days[0].slice(0,4)}</h1>
 ${sub(dates.map(dateLabel).join('  /  ')+' · Recorded dates only')}
 <div class="note"><b>${fmt(a.discharge_mwh,2)} MWh discharged</b> across ${d.map.length} enclosures. Measured charge was ${fmt(a.charge_mwh,2)} MWh. The station delivered ${pct(a.delivery_pct,2)} of directional requests above 20 MW over ${fmt(a.qualified_minutes,0)} matched minutes.</div>
 ${prev?`<p>Compared with ${dateLabel(days[prior])}, the previous observed day, discharge changed by ${fmt(a.discharge_mwh-prev.discharge_mwh,2)} MWh and delivery by ${fmt(a.delivery_pct-prev.delivery_pct,2)} percentage points. Operating conditions may differ.</p>`:''}
 <h2>What needs a decision?</h2>
 ${top?`<p><b>Controls · Review the largest sustained gap.</b> From ${top.start} to ${top.start.slice(0,10)===top.end.slice(0,10)?top.end.slice(11):top.end}, ${top.minutes.length} minutes accounted for ${fmt(top.total,2)} MWh of the ${fmt(a.shortfall_mwh,2)} MWh positive shortfall (${pct(ratio(top.total,a.shortfall_mwh))}). Station state of charge moved from ${pct(top.minutes[0].soc)} to ${pct(top.minutes.at(-1).soc)}. Check command acknowledgements and SOC thresholds before attributing cause.</p>`:'<p>No sustained mismatch in this selection.</p>'}
 <p><b>Operations · Check ${exposure.id}.</b> Counting all recorded restrictions, this inverter had the largest cumulative capability deficit, with ${fmt(exposure.minutes,0)} minutes below 100% and ${children} downstream enclosures. Compare its reported limits with the operating plan before escalating individual batteries.</p>
 <p><b>Data · Qualify the comparison.</b> ${pct(a.raw_pct,3)} of raw readings were present and ${pct(a.coverage_pct,3)} of enclosure-minutes were usable. ${excluded} enclosure-days had no usable energy. Compare rankings per usable minute before deciding which equipment to inspect.</p>
 ${table(monthly,[['Day','day'],['In · MWh','charge_mwh',2],['Out · MWh','discharge_mwh',2],['Coverage',x=>pct(x.coverage_pct,2)],['Delivery',x=>pct(x.delivery_pct,2)]])}
 <p class="muted">Energy uses the enclosure DC boundary. Dispatch uses the station meter. Capability is reported, and shortfall is an operational estimate. These measures do not establish revenue loss, contractual availability or cycle efficiency.</p>`;
 el('modal').innerHTML=html;el('modal').showModal()
}
