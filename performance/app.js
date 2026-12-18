'use strict';
const [{extra:E,records,days,fleet:F,insights,activity,register},traces,analysis]=
 JSON.parse(document.getElementById('snapshot').textContent);
const inventory=new Map(records.map(c=>[c.id,c]));
function benchmark(cells, key){
 const usable=cells.filter(c=>c.pool!=null);
 if(!usable.length)return {count:0,typical:null,delta:null};
 const target=usable[0], totals=[], field=key==='charge'?0:1;
 for(const [id,unit] of inventory){
  if(unit.pcs===target.pcs||unit.size!==target.size)continue;
  let total=0;
  for(const c of usable){
   const pair=analysis.pools[c.pool][id];
   if(!pair){total=null;break}
   total+=pair[field];
  }
  if(total!==null)totals.push(total);
 }
 const typical=median(totals);
 return {count:totals.length,typical,delta:typical>0?100*(sum(usable,key)/typical-1):null};
}
const $=id=>document.getElementById(id);
const num=(v,n=2)=>v==null||!Number.isFinite(v)?'—':v!==0&&Math.abs(v)<10**-n?(v<0?'−':'')+'<'+(10**-n).toFixed(n):v.toLocaleString('en-US',{minimumFractionDigits:n,maximumFractionDigits:n});
const pct=v=>v==null?'—':num(v)+'%';
const date=d=>new Date(d+'T12:00:00Z').toLocaleDateString('en-US',{month:'short',day:'numeric',timeZone:'UTC'});
const esc=v=>String(v).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;');
const values=(rs,k)=>rs.map(c=>c[k]).filter(Number.isFinite);
const sum=(rs,k)=>{const vs=values(rs,k);return vs.length?vs.reduce((a,b)=>a+b,0):null};
const mean=(rs,k)=>{const vs=values(rs,k);return vs.length?sum(rs,k)/vs.length:null};
const hours=(rs,k)=>{const minutes=sum(rs,k);return minutes==null?null:minutes/60};
const unique=(rs,k)=>[...new Set(rs.map(r=>r[k]))];
$('inventory').textContent=unique(records,'pcs').length+' PCS units · '+unique(records,'id').length+' enclosures · '+days.length+' observed days · '+(1+(Date.parse(days.at(-1))-Date.parse(days[0]))/86400000-days.length)+' unobserved · '+days[0].slice(0,4);
const median=a=>{a=a.filter(Number.isFinite).sort((a,b)=>a-b);return a.length?(a[Math.floor(a.length/2)]+a[Math.floor((a.length-1)/2)])/2:null};
const mwh=v=>v==null?'—':num(v/1000);
const config={responsive:true,displaylogo:false,displayModeBar:'hover'};
const groups=(rs,k)=>{const m=new Map();for(const r of rs){if(!m.has(r[k]))m.set(r[k],[]);m.get(r[k]).push(r)}return m};
const related=(c,id)=>[c.id,c.pcs,c.bc,c.input].includes(id);
for(const d of days){
 const complete=records.filter(c=>c.day===d&&c.status==='complete');
 const base=median(values(complete,'discharge'));
 for(const c of records.filter(c=>c.day===d)){
  const match=benchmark([c],'discharge'), charging=benchmark([c],'charge');
  c.baseline=base;c.peer=match.typical;c.peerDelta=match.delta;c.peerCount=match.count;
  c.chargePeer=charging.typical;c.chargeDelta=charging.delta;
  c.delta=c.status==='complete'&&base>0?100*(c.discharge-base)/base:null;
 }
}
let selected=[...days],rows=[],observed=[],offset=0,mode='discharge',expanded=false;
const choices=(id,label,items)=>$(id).replaceChildren(new Option(label,''),...items.map(x=>new Option(x,x)));
choices('block','All blocks',unique(records,'block'));
function pcs(){choices('pcs','All PCS',unique(records.filter(c=>!$('block').value||c.block===$('block').value),'pcs'))}
pcs();
function dates(){
 $('calendar').replaceChildren();
 const span=[];
 for(let t=Date.parse(days[0]);t<=Date.parse(days.at(-1));t+=86400000)span.push(new Date(t).toISOString().slice(0,10));
 for(const d of ['',...span]){
  const b=document.createElement('button');b.textContent=d?date(d):'All';
  if(d&&!days.includes(d)){b.textContent=String(+d.slice(-2));b.disabled=true;b.title=date(d)+' · Unobserved';b.setAttribute('aria-label',b.title);$('calendar').append(b);continue}
  b.setAttribute('aria-pressed',d?selected.includes(d):selected.length===days.length);
  b.onclick=()=>{selected=!d?[...days]:selected.length===days.length?[d]:selected.includes(d)?selected.length===1?[...days]:selected.filter(x=>x!==d):[...selected,d].sort();dates();refresh()};
  $('calendar').append(b);
 }
}
function aggregate(rs,scope=selected){
 const source=groups(records.filter(c=>scope.includes(c.day)),'id');
 return [...groups(rs,'id')].map(([id,cells])=>({
  id,pcs:cells[0].pcs,byDay:new Map(cells.map(c=>[c.day,c])),
  included:cells.map(c=>c.day).sort().join(' | '),
  charge:sum(cells,'charge'),discharge:sum(cells,'discharge'),throughput:sum(cells,'throughput'),
  coverage:100*sum(cells,'valid')/(1440*cells.length),
  sourceCoverage:100*sum(source.get(id),'valid')/(1440*scope.length)
 }));
}
const ascending=k=>(a,b)=>(a[k]??Infinity)-(b[k]??Infinity)||a.id.localeCompare(b.id);
function refresh(){
 const query=$('search').value.trim().toLowerCase(),filter=$('filter').value;
 observed=records.filter(c=>selected.includes(c.day)&&(!$('block').value||c.block===$('block').value)&&(!$('pcs').value||c.pcs===$('pcs').value)&&[c.id,c.pcs,c.input,c.bc].some(x=>x.toLowerCase().includes(query))&&
 (!filter||filter==='low'||c.status===filter||filter==='flag'&&insights.some(([i])=>related(c,i))));
 rows=aggregate(observed);
 if(filter==='low'){
  rows=rows.filter(r=>r.discharge!=null).sort(ascending('discharge')).slice(0,5);
  observed=observed.filter(c=>rows.some(r=>r.id===c.id));
 }
 rows.sort(ascending($('sort').value||'id'));
 offset=0;summary();render();ranks();
}
const tiles=items=>items.map(([k,v])=>'<div><small>'+k+'</small><b>'+v+'</b></div>').join('');
const ink='#17354a',teal='#087b63',ocean='#3079b8',paper='rgba(0,0,0,0)';
const compact={displayModeBar:false,responsive:true,staticPlot:true};
function base(h){
 return {height:h,margin:{l:0,r:0,t:0,b:0},font:{family:'system-ui',size:13,color:ink},paper_bgcolor:paper,plot_bgcolor:paper,showlegend:false};
}
function numberPlot(id,value,suffix,color,precision=2,size=28){
 const el=$(id),valid=Number.isFinite(value);
 const tiny=valid&&value>0&&value<10**-precision;
 const label=valid?num(value,precision)+suffix:'—';
 el.setAttribute('aria-label',label);
 const number={font:{size,color},valueformat:',.'+precision+'f',suffix, prefix:tiny?'<':''};
 const traces=valid?[{type:'indicator',mode:'number',align:'left',value:tiny?10**-precision:value,number}]:[];
 const layout=base(el.clientHeight||44);
 if(!valid)Object.assign(layout,{xaxis:{visible:false},yaxis:{visible:false},annotations:[{xref:'paper',yref:'paper',x:0,y:.5,text:'—',showarrow:false,font:{size:21}}]});
 Plotly.react(el,traces,layout,compact);
}
function stripPlot(id,parts,colors,h,gap=false){
 const total=parts.reduce((a,b)=>a+b,0)||1;
 const traces=parts.map((v,i)=>({type:'bar',orientation:'h',x:[v],y:[''],marker:{color:colors[i],line:{width:gap?2:0,color:'#103347'}}}));
 $(id).style.height=Math.max(10,h)+'px';
 Plotly.react(id,traces,{...base(Math.max(10,h)),barmode:'stack',bargap:0,xaxis:{visible:false,range:[0,total]},yaxis:{visible:false}},compact);
}
function meter(id,v,color,h=10){stripPlot(id,[v??0,100-(v??0)],[color,'#e6eef2'],h)}
function pairs(id,rows){
 const labels=rows.map(r=>r[0]),data=rows.map(r=>'<b>'+r[1]+'</b>');
 const backgrounds=rows.map((_,i)=>i%2?'#f3f7f9':'#ffffff');
 Plotly.react(id,[{type:'table',columnwidth:[59,41],header:{values:['',''],height:1,fill:{color:'white'},line:{width:0}},
 cells:{values:[labels,data],align:['left','right'],height:35,fill:{color:[backgrounds,backgrounds]},line:{width:0},font:{size:12,color:['#466173',ink]}}}],base(182),compact);
}
function secondary(){
 const controllers=[...new Map(observed.map(c=>[c.bc+c.day,c])).values()];
 const inputs=[...new Map(observed.map(c=>[c.input+c.day,c])).values()];
 const charge=sum(observed,'charge'),discharge=sum(observed,'discharge'),total=sum(observed,'throughput');
 numberPlot('flowTotal',total==null?null:total/1000,' MWh',ink,2,26);
 $('flowTotal').title='Energy throughput';
 stripPlot('flowSplit',[charge??0,discharge??0],[ocean,teal],10);
 $('flowIn').textContent='Charge '+mwh(charge);
 $('flowOut').textContent='Discharge '+mwh(discharge);
 const min=Math.min(...values(observed,'min')),max=Math.max(...values(observed,'max'));
 const below=unique(observed.filter(c=>c.delta!=null&&c.delta<0),'id').length;
 const eligible=unique(observed.filter(c=>c.delta!=null),'id').length;
 pairs('batteryMetrics',[
 ['State of charge',Number.isFinite(min)?num(min,1)+'–'+num(max,1)+'%':'—'],
 ['Mean daily swing',observed.length?num(mean(observed,'swing'))+' pp':'—'],
 ['Mean connected share',pct(mean(controllers,'strings'))],
 ['Median DC error',pct(median(values(inputs,'dc')))],
 ['Below median ≥1 day',eligible?below+' / '+eligible:'—']]);
 numberPlot('delivered',F.delivery,'% delivered',teal,2,25);
 meter('deliveryBar',F.delivery,teal);
 pairs('fleetMetrics',[
 ['Dispatch shortfall',num(F.shortfall)+' MWh'],
 ['Raw completeness',pct(F.raw)],
 ['Any zero capability',F.zero+' / '+unique(records,'pcs').length+' PCS'],
 ['Partial capability',num(F.partial,0)+' PCS-min'],
 ['Median cell P95',num(F.spread,1)+' mV']]);
}
$('extra').ontoggle=()=>{if($('extra').open)secondary()};
function rankPlot(el,list,key,color){
 const container=$(el);
 if(!list.length){if($(el+'Plot'))Plotly.purge(el+'Plot');container.textContent='No eligible totals';return}
 if(!$(el+'Plot'))container.innerHTML='<div class="rankChart" id="'+el+'Plot"></div><div class="rankIDs"></div>';
 const chart=$(el+'Plot'),ids=container.lastElementChild;
 ids.replaceChildren();
 const values=list.map(r=>r[key]/1000),y=list.map((r,i)=>i);
 const notes=[];
 list.forEach((r,i)=>{
  const b=document.createElement('button');b.textContent=r.id;b.onclick=()=>focusAsset(r.id);b.title='Locate '+r.id;ids.append(b);
  const note={xref:'paper',yref:'y',y:i,showarrow:false,xanchor:'right',font:{size:12,color:ink}};
  notes.push({...note,x:1,xshift:76,text:num(values[i],4)},{...note,x:1,xshift:143,text:pct(r.coverage),font:{size:11,color:r.coverage<100?'#975304':'#466173'}});
 });
 const trace={type:'bar',x:values,y,orientation:'h',customdata:list.map(r=>[r.id,r.coverage,r.sourceCoverage,r.included]),marker:{color},hovertemplate:'%{customdata[0]} · %{x:.4f} MWh<br>Displayed %{customdata[1]:.2f}% · Selected dates %{customdata[2]:.2f}%<br>%{customdata[3]}<extra></extra>'};
 Plotly.react(chart,[trace],{...base(35*list.length),annotations:notes,bargap:.57,margin:{l:81,r:146,t:0,b:0},xaxis:{visible:false,range:[0,Math.max(.000001,...values)],fixedrange:true},yaxis:{range:[list.length-.5,-.5],visible:false,fixedrange:true}},{displayModeBar:false,responsive:true});
 chart.removeAllListeners('plotly_click');chart.on('plotly_click',e=>focusAsset(e.points[0].customdata[0]));
}

function summary(){
 const n=observed.length;
 const sourceRows=rows.length?mean(rows,'sourceCoverage'):null;
 $('coverageNote').textContent='Coverage of displayed observations: '+pct(n?100*sum(observed,'valid')/(1440*n):null)+' · Coverage across selected dates: '+pct(sourceRows)+' before quality filters for the same equipment.';
 const cards=[['Energy charged',mwh(sum(observed,'charge')),'Enclosure DC'],['Energy discharged',mwh(sum(observed,'discharge')),'Enclosure DC'],['Displayed coverage',pct(n?100*sum(observed,'valid')/(1440*n):null),'Displayed observations'],['Mean PCS capability',pct(F.cap),'Reported · full period'],['Throughput',mwh(sum(observed,'throughput')),'Enclosure DC'],['Raw completeness',pct(F.raw),'All signals · full period']];
 const active=[$('block').value,$('pcs').value,$('search').value.trim(),$('filter').value?$('filter').selectedOptions[0].text:''].filter(Boolean);
 $('selection').textContent=[rows.length+(rows.length===1?' enclosure':' enclosures'),selected.length===days.length?'All observed days':selected.map(date).join(', '),...active].join(' · ');
 const filtered=n!==records.length;
 $('selection').hidden=!filtered;
 $('daily').querySelector('h2 small').textContent=filtered?'· selection, MWh':'· MWh';
 const raw=[sum(observed,'charge'),sum(observed,'discharge'),n?100*sum(observed,'valid')/(1440*n):null,F.cap,sum(observed,'throughput'),F.raw];
 if(!$('metric0'))$('cards').innerHTML=cards.map((_,i)=>'<article><label></label><div class="metric" id="metric'+i+'"></div>'+(i<2||i===4?'':'<div class="miniBar" id="meter'+i+'"></div>')+'<small></small></article>').join('');
 cards.forEach(([k,v,h],i)=>{
  const a=$('metric'+i).parentElement;
  a.querySelector('label').textContent=k;
  a.querySelector('small').textContent=h+(filtered&&(i<3||i===4)?' · selection':'');
  const energyCard=i<2||i===4; numberPlot('metric'+i,energyCard&&raw[i]!=null?raw[i]/1000:raw[i],energyCard?' MWh':'%',i===0?'#1f64a6':i===1?'#007358':'#123447',2,23);
  if(!energyCard)meter('meter'+i,raw[i],i===2?'#068666':'#305b78',6);
 });
 if($('extra').open)secondary();
 const counts=['complete','partial','unknown'].map(s=>[s,observed.filter(c=>c.status===s).length]);
 const shades=['#087b63','#e7a438','#8e9ca5'];
 $('quality').innerHTML=counts.map(([s,k],i)=>'<span><i style="background:'+shades[i]+'"></i><b>'+num(k,0)+'</b>'+s+' · '+pct(n?100*k/n:null)+'</span>').join('')+'<b>'+num(n,0)+' total</b>';
 stripPlot('strip',counts.map(([,k])=>k),shades,10);
 const ix=activity.findIndex(([a,b,label])=>label==='Charging');
 $('context').hidden=ix<0||!selected.includes(days[ix]);
 if(ix>=0){
  const [a,b,label,start,end]=activity[ix];
  $('context').textContent=date(days[ix])+' · Charging dominated. Station state of charge rose from '+pct(start)+' to '+pct(end)+'.';
 }
 const series=['charge','discharge'].map((k,i)=>{
  const y=selected.map(d=>{const t=sum(observed.filter(c=>c.day===d),k);return t==null?null:t/1000});
  return {type:'bar',name:k,x:selected.map(date),y,text:y.map(v=>num(v)),textposition:'outside',cliponaxis:false,marker:{color:i?'#088362':'#337bc0'},hovertemplate:'%{x} · '+k+'<br>%{text} MWh<extra></extra>'}
 });
 $('activity').parentElement.hidden=!observed.some(c=>c.valid>0);
 $('noenergy').hidden=!$('activity').parentElement.hidden;
 if($('noenergy').hidden)Plotly.react('activity',series,{height:123,margin:{t:20,l:45,r:8,b:24},showlegend:false,bargap:.34,bargroupgap:.08,yaxis:{rangemode:'tozero',nticks:4,gridcolor:'#e5ecee',fixedrange:true},xaxis:{type:'category',fixedrange:true},font:{family:'system-ui',size:11,color:'#294653'}},{responsive:true,displayModeBar:false});
 $('export').disabled=!n;
}
const green=['#f4fbf4','#d8f4da','#b4e8c6','#83dbae','#53c58f','#29aa76','#10845d','#006947','#004a36','#002d24'];
const blue=['#f6faff','#deefff','#bfdefc','#92c7f5','#6ab3e8','#4297d4','#2276bc','#165996','#0f4276','#082650'];
const diverge=['#9b440b','#d57316','#ffba58','#ffe3aa','#f5f6f4','#a5e6cf','#4bbd9e','#0a826f','#00483d'];
const relative=[-100,-10,-5,-3,-1,1,3,5,10];
const metrics={
 discharge:['Discharge · kWh',[0,100,2000,2400,2550,2700],['#eff9ef','#c7ebcd','#82d4ae','#37b08b','#087456','#004532']],
 charge:['Charge · kWh',[0,100,1500,2200,2500,2800],['#f1f7ff','#cfe6fb','#84bce7','#4396d3','#195995','#0a305e']],
 throughput:['Throughput · kWh',[0,1000,2300,3500,4700,5300],['#f3fbff','#c5e5ed','#85c9d7','#3ba4ba','#186481','#073a54']],
 coverage:['Usable intervals · %',[0,10,25,50,75,90,95,98,99,100],green,'Coverage measures the share of minutes with valid current and DC voltage.'],
 peerDelta:['Peer deviation · %',relative,diverge,'Daily discharge compared with other same-size inverters over exactly the same usable minutes. Partial days are included. A zero or unavailable peer median leaves the percentage blank.'],
 delta:['Relative discharge · %',relative,diverge,'Difference from the daily fleet median. Only complete observations enter the comparison. Gray partials are excluded. A low value alone does not establish underperformance.'],
 swing:['SOC swing · pp',[0,5,10,20,30,40,50,60,75,90],blue,'Daily SOC maximum minus minimum, in percentage points.'],
 spread:['Cell spread · mV',[0,10,15,20,25,30,35,40,50,100],blue,'Daily P95 at 20–80% SOC and |current| above 100 A. Gray indicates no qualifying sample.'],
 strings:['Connected strings · %',[0,10,25,50,75,90,95,98,99,100],green,'Mean controller count as a percentage of inferred nominal. Shared by enclosures on the same input.'],
 sharing:['Current share · pp',relative,diverge,'Deviation from equal input share. Check string counts in the drawer before interpreting differences.'],
 dc:['DC error · %',[0,1,2,3,4,5,6,8,10,20],blue,'Input-level absolute reconciliation error between summed enclosure and bus power. See definitions below.']
};
function scale(){
 const [title,bands,palette,description]=metrics[mode];
 $('unit').textContent=title.split(' · ').at(-1);
 $('guideTitle').textContent=title;
 $('low').textContent=['delta','peerDelta'].includes(mode)?'Below median':mode==='sharing'?'Below equal share':'Low';
 $('high').textContent=['delta','peerDelta'].includes(mode)?'Above median':mode==='sharing'?'Above equal share':'High';
 $('ramp').innerHTML=palette.map(color=>'<i style="background:'+color+'"></i>').join('');
 $('explain').textContent=description||'Values are measured in kWh. The color scale stays fixed across all dates and filters. Low energy can reflect the operating schedule.';
 const low=bands[0],high=Math.max(bands.at(-1)+1,...values(records,mode)),color=[];
 $('scale').innerHTML=bands.map((v,i)=>{
  color.push([(v-low)/(high-low),palette[i]],[((bands[i+1]??high)-low)/(high-low),palette[i]]);
  const range=i===bands.length-1?(v===100&&title.endsWith('%')?'100':'≥ '+num(v,0)):num(v,0)+' – &lt;'+num(bands[i+1],0);
  return '<span><i style="background:'+palette[i]+'"></i>'+range+'</span>';
 }).join('');
 return {colorscale:color,zmin:low,zmax:high};
}
function hover(c){
 if(!c)return c===null?'':'Filtered out';
 const energy=v=>v==null?'Unknown':num(v,2)+' kWh';
 const status=c.status==='unknown'?'Unknown energy':c.status==='complete'?'Complete':'Partial'+(c.invalid?' · invalid intervals excluded':'');
 return '<b>'+c.id+'</b> · '+date(c.day)+', '+c.day.slice(0,4)+' · '+c.pcs+
  '<br>Charge '+energy(c.charge)+' · Discharge '+energy(c.discharge)+
  '<br>Throughput '+energy(c.throughput)+'<br>Coverage '+pct(c.coverage)+' · '+status+'<br>SOC range '+num(c.min,1)+'–'+num(c.max,1)+'%'+
  '<br>SOC swing '+num(c.swing,1)+' pp · Strings / inferred nominal '+num(c.closed,1)+' / '+c.nominal+
  '<br>Conditional P95 '+num(c.spread,1)+' mV'+
  '<br>Discharge vs '+(mode==='delta'?'fleet '+pct(c.delta):'peers '+pct(c.peerDelta))+
  '<br>Matched discharge median '+num(c.peer)+' kWh · '+c.peerCount+' peers'+
  '<br><b>Click to investigate</b>';
}
function render(){
 document.querySelectorAll('[data-view]').forEach(b=>b.setAttribute('aria-pressed',mode===b.dataset.view));
 $('advanced').value=[...$('advanced').options].some(o=>o.value===mode)?mode:'';
 $('advanced').classList.toggle('active',!!$('advanced').value);
 const colors=scale(),limit=+$('size').value||records.length,page=rows.slice(offset,offset+limit);
 $('prev').disabled=!offset;$('next').disabled=offset+limit>=rows.length;
 $('scope').textContent=rows.length?(offset+1)+'–'+(offset+page.length)+' of '+rows.length+(rows.length===1?' enclosure · ':' enclosures · ')+num(observed.length,0)+' observations':'No observations';
 $('heat').hidden=!page.length;$('empty').hidden=!!page.length;
 if(!page.length){Plotly.purge('heat');return;}
 const y=[],labels=[],cells=[],shapes=[];
 let last;
 for(const r of page){
  if(!last||last!==r.pcs){
   const j=y.length;
   y.push('Group '+j);labels.push('<b>'+r.pcs.slice(0,2)+' · '+r.pcs+'</b>');cells.push(selected.map(()=>null));
   shapes.push({type:'rect',xref:'paper',x0:0,x1:1,y0:j-.5,y1:j+.5,fillcolor:'#eff4f6',line:{width:0},layer:'below'});
   last=r.pcs;
  }
  y.push(r.id);labels.push(r.id+'  ');
  cells.push(selected.map(d=>r.byDay.get(d)));
 }
 const matrix=fn=>cells.map(row=>row.map(fn));
 cells.forEach((row,j)=>row.forEach((c,i)=>{
  if(c===undefined||c?.status==='partial')shapes.push({type:'rect',x0:i-.49,x1:i+.49,y0:j-.47,y1:j+.47,fillcolor:c?'rgba(0,0,0,0)':'white',line:{color:'#d58a00',width:c?2:0}});
 }));
 const trace={type:'heatmap',x:selected,y,z:matrix(c=>c?.[mode]??null),...colors,showscale:false,xgap:3,ygap:3,
 text:matrix(c=>!c?(c===null?'':'Filtered'):(c[mode]==null?(c.status==='unknown'?'Unknown':['delta','peerDelta'].includes(mode)?'Excluded':'—'):(['charge','discharge','throughput'].includes(mode)&&c[mode]>0&&c[mode]<.05?'&lt;0.05':num(c[mode],mode==='coverage'?2:1)))+
 (c.status==='partial'?(mode==='coverage'?'':' · '+num(c.coverage,1)+'%')+(c.invalid?' †':''):'')),
 texttemplate:'%{text}',textfont:{size:12},hoverinfo:'text',hovertext:matrix(hover),hoverongaps:true};
 const tick=selected.map(d=>{
  const label=activity[days.indexOf(d)][2];
  return '<b>'+date(d)+'</b> · '+(label==='Both'?'Charge + discharge':label);
 });
 Plotly.newPlot('heat',[trace],{height:Math.max(191,45+y.length*30),margin:{l:120,r:8,t:36,b:Math.max(9,155-y.length*30)},plot_bgcolor:'#dce2e7',shapes,
 hoverlabel:{bgcolor:'#102e3a',font:{color:'white',size:12},align:'left'},
 xaxis:{type:'category',side:'top',tickvals:selected,ticktext:tick,showgrid:false,ticks:'',tickangle:0},
 yaxis:{type:'category',range:[y.length-.5,-.5],tickvals:y,ticktext:labels,showgrid:false,ticks:''},
 font:{family:'system-ui',size:12,color:'#183746'}},config);
 $('heat').on('plotly_click',ev=>{
  const p=ev.points[0],c=cells[y.indexOf(p.y)]?.[selected.indexOf(p.x)];
  if(c){Plotly.Fx.unhover('heat');investigate(c)}
 });
}
function focusAsset(id,reset=false){
 if(reset){clear();dates()}
 $('search').value=id;refresh();$('matrix').scrollIntoView();
}
function ranks(){
 const positions=[], comparisons=[];
 const eligible=rows.filter(r=>r.charge!=null&&(!$('robust').checked||(r.sourceCoverage===100&&r.byDay.size===selected.length)));
 const periods=unique(eligible,'included');
 const comparable=periods.length===1;

 for(const [key,el,color] of [['charge','rankC','#337bc0'],['discharge','rankD','#088362']]){
  const list=(comparable?[...eligible]:[]).sort(ascending(key)).slice(0,5);
  positions.push(...list);
  list.forEach((r,i)=>{
   const cells=[...r.byDay.values()], match=benchmark(cells,key);
   comparisons.push([key,i+1,r.id,sum(cells,'valid'),r[key],match.count,match.typical,match.delta,r.included,r.coverage,r.sourceCoverage]);
  });
  rankPlot(el,list,key,color);
 }
 const columns=['Direction','Rank','Enclosure','Usable min','Measured kWh','Peers','Median kWh','Difference %','Included dates','Displayed %','Selected dates %'];
 $('peerTable').innerHTML=comparisons.length?peerTable(columns,comparisons.map(
  ([k,i,id,n,v,count,ref,gap,dates,visible,source])=>[k,i,id,num(n,0),num(v),count,num(ref),pct(gap),dates,pct(visible),pct(source)])):'No measured energy in this selection.';
 $('peerExport').disabled=!comparisons.length;
 $('peerExport').onclick=()=>download('matched_energy',[['Selected dates',...columns],...comparisons.map(r=>[selected.join(' | '),...r])]);
 const full=observed.length===records.length;
 $('rankSummary').textContent=periods.length>1?'Rankings paused. The filter includes different dates for different enclosures. Select one date or reset the quality filter.':!comparable?'No eligible totals for this selection.':($('robust').checked?'Complete across selected dates':full?'Full period':'Selection')+' · '+positions.length+' positions across '+unique(positions,'id').length+' enclosures and '+unique(positions,'pcs').length+' PCS units · Included dates: '+periods[0];
}
function findings(){
 const show=expanded?insights:insights.slice(0,5);
 $('insights').innerHTML=show.map(([id,f,a,o,i])=>'<tr><td><button>'+esc(id)+'</button></td><td><details><summary>'+esc(o)+'</summary><p>'+esc(f)+'</p><p>'+esc(i)+'</p></details></td><td>'+esc(a)+'</td></tr>').join('');
 $('insights').querySelectorAll('button').forEach(b=>b.onclick=()=>focusAsset(b.textContent,true));
 $('more').textContent=expanded?'Show fewer':'View all ('+insights.length+')';
}
function priority(){
 const bottom=aggregate(records,days).filter(r=>r.discharge!=null).sort(ascending('discharge')).slice(0,5);
 const [parent,units]=[...groups(bottom,'pcs')].sort((a,b)=>b[1].length-a[1].length)[0];
 $('focusTitle').textContent='Check inverter '+parent;
 stripPlot('segments',bottom.map(()=>1),bottom.map(r=>r.pcs===parent?'#ffc36f':'#3f6072'),10,true);
 $('focusText').textContent=units.length+' of the '+bottom.length+' lowest-discharge enclosures share this inverter.';
 $('focusAction').textContent='Review enclosures →';
 $('focusAction').onclick=()=>{mode='discharge';focusAsset(parent,true)};
}
$('methodsOpen').onclick=()=>$('methods').showModal();
$('methodsClose').onclick=()=>$('methods').close();
priority();
async function unpack(id,day){
 const bytes=Uint8Array.from(atob(traces[id][days.indexOf(day)]),ch=>ch.charCodeAt(0));
 const stream=new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'));
 const packed=new Uint8Array(await new Response(stream).arrayBuffer());
 const raw=new Uint8Array(packed.length);
 for(let j=0;j<8;j++)for(let i=0;i<raw.length/8;i++)raw[8*i+j]=packed[j*raw.length/8+i];
 const a=new Float64Array(raw.buffer);
 return Array.from({length:a.length/1440},(_,i)=>Array.from(a.slice(i*1440,i*1440+1440),v=>Number.isFinite(v)?v:null));
}
let ticket=0;
async function investigate(c){
 const token=++ticket;
 $('who').textContent=c.id+' · '+date(c.day)+', '+c.day.slice(0,4);
 $('where').textContent='Block '+c.block+' / '+c.pcs+' / '+c.input+' / '+c.bc;
 $('facts').innerHTML=tiles([['Discharge · kWh',num(c.discharge)],['Charge · kWh',num(c.charge)],['Valid intervals',num(c.valid,0)+' / 1,440'],['Mean reported capability',pct(c.cap)],['Restricted minutes',num(c.restricted,0)],['Peer discharge median · kWh',num(c.peer)],['Peer charge median · kWh',num(c.chargePeer)],['Eligible peers',num(c.peerCount,0)],['Discharge vs peers',pct(c.peerDelta)]]);
 const flags=insights.filter(([id])=>related(c,id));
 const action=flags.length?flags.map(x=>x[2]).join(' '):c.status==='partial'?'Review current and voltage gaps before comparing totals.':'Compare dispatch, available SOC and parent capability.';
 $('note').innerHTML='<b>Data quality</b> · '+(c.status==='unknown'?'No usable current and voltage pair. Check the interval evidence before inferring equipment status.':c.status==='partial'?'Partial coverage, '+(1440-c.valid)+' unusable minutes ('+c.invalid+' invalid).':'Complete energy coverage.')+
 (c.restricted?'<br><b>PCS restriction</b> · Reported capability below 100% for '+num(c.restricted,0)+' minutes. Cause unconfirmed.':'')+
 flags.filter(x=>c.status!=='unknown'||x[3]!=='Missing voltage').map(x=>'<br><b>Period finding</b> · '+esc(x[1])).join('')+'<br><b>Next check</b> · '+esc(action);
 $('electrical').innerHTML=tiles([['DC throughput · kWh',num(c.throughput)],['Daily fleet discharge median · kWh',num(c.baseline)],['Fleet deviation',pct(c.delta)],['Same-size group',c.size+' enclosures / PCS'],['SOC min – max',num(c.min,1)+' – '+num(c.max,1)+'%'],['Daily SOC range',num(c.swing,1)+' pp'],['Current coverage',pct(100*c.currentMinutes/1440)],['Usable DC voltage',pct(100*c.voltageMinutes/1440)],['Input DC error',pct(c.dc)],['Mean connected / inferred nominal',num(c.closed)+' / '+c.nominal],['Share deviation',c.sharing==null?'—':num(c.sharing)+' pp'],['P95 · qualifying minutes',c.spread==null?'Unavailable':num(c.spread,1)+' mV · '+c.samples]]);
 $('drawer').querySelectorAll('details').forEach(d=>d.open=false);
 $('detail').ontoggle=null;
 for(const id of ['gaps','trends']){Plotly.purge($(id));$(id).replaceChildren()}
 $('drawer').showModal();$('drawer').scrollTop=0;$('trends').textContent='Reading local traces…';
 try{
 const ids=records.filter(x=>x.input===c.input&&x.day===c.day&&x.id!==c.id).map(x=>x.id);
 const [[amps,soc,spread],[volts,present],[cap],[strings],...siblings]=await Promise.all([c.id,c.input,c.pcs,c.bc,...ids].map(id=>unpack(id,c.day)));
 if(token!==ticket)return;
 const power=amps.map((a,i)=>a==null||volts[i]==null?null:a*volts[i]/1000);
 const share=amps.map((a,i)=>{
  const aa=[a,...siblings.map(s=>s[0][i])];
  if(aa.some(x=>x==null||x===0))return null;
  const total=aa.reduce((a,b)=>a+b,0);
  if(Math.abs(total)<50||aa.some(x=>x*total<0))return null;
  return 100*(a/total-1/aa.length);
 });
 const full=share.filter((x,i)=>x!=null&&strings[i]===c.nominal);
 const reduced=share.filter((x,i)=>x!=null&&strings[i]!=null&&strings[i]<c.nominal);
 const stat=arr=>arr.length?num(arr.reduce((a,b)=>a+b,0)/arr.length)+' pp ('+arr.length+' min)':'No eligible minutes';
 $('sharingNote').textContent='Mean current share vs equal split · Inferred full count ('+c.nominal+'): '+stat(full)+'. Below nominal: '+stat(reduced)+'. A controller deficit cannot be assigned to a specific enclosure.';
 const ranges=[];
 const gaps=power.map((v,i)=>{
  if(v!==null)return 0;
  const why=[amps[i]==null?'Missing current':'',volts[i]==null?(present[i]?'Invalid voltage':'Missing voltage'):''].filter(Boolean).join(' + ');
  const prev=ranges.at(-1);
  if(prev&&prev.why===why&&prev.end===i-1)prev.end=i;else ranges.push({why,start:i,end:i});
  return present[i]&&volts[i]==null?2:1;
 });
 const minute=i=>String(Math.floor((i+1)/60)).padStart(2,'0')+':'+String((i+1)%60).padStart(2,'0');
 $('exclusions').innerHTML='<p>Matched peers cover every usable minute on other PCS units with '+c.size+' enclosures. Relative discharge uses the full fleet of complete observations.</p>'+
 (c.polarity?'<p>Validated polarity correction applied to current.</p>':'')+(c.voltageReview?'<p>Voltage assignment flagged for review.</p>':'')+
 '<h3>Excluded energy intervals · '+(1440-c.valid)+' minutes</h3>'+ranges.map(r=>'<p>'+minute(r.start)+' – '+minute(r.end)+' · '+r.why+' · '+(r.end-r.start+1)+' min</p>').join('');
 const main=[['Power · kW',power,'#007257'],['Current · A',amps,'#1f629f'],['DC voltage · V',volts,'#72509b'],['SOC · %',soc,'#2766b2'],['PCS capability · %',cap,'#a36004']];
 const extra=[['Connected strings',strings,'#22665c'],['Current share gap · pp',share,'#236289'],['Cell spread · mV',spread,'#805394'],['Energy exclusion · 1 missing, 2 invalid',gaps,'#b14f0d']];
 const x=amps.map((_,i)=>i),times=x.map(minute);
 let syncing=false;
 async function plot(id,items,range){
  const n=items.length,layout={height:98*n+44,margin:{t:24,b:32,l:56,r:18},showlegend:false,hovermode:'x unified',annotations:[],font:{family:'system-ui',size:11}};
  const series=items.map(([name,y,color],j)=>{
   const k=j?j+1:'',top=1-j/n,has=y.some(Number.isFinite);
   layout['xaxis'+k]={domain:[0,1],anchor:'y'+k,matches:j?'x':undefined,showticklabels:j===n-1,tickvals:[0,359,719,1079,1439],ticktext:['00:01','06:00','12:00','18:00','24:00'],range,gridcolor:'#e9eff2'};
   layout['yaxis'+k]={domain:[top-.73/n,top],anchor:'x'+k,nticks:3,zeroline:false,showticklabels:has,gridcolor:'#e9eff2',fixedrange:true};
   layout.annotations.push({xref:'paper',yref:'paper',x:0,y:top,xanchor:'left',yanchor:'bottom',showarrow:false,text:'<b>'+name+'</b>'+(has?'':' · No valid samples')});
   return {type:'scatter',mode:'lines',name,x,y,xaxis:'x'+k,yaxis:'y'+k,customdata:times,hovertemplate:'%{customdata} · %{y:.2f}<extra>'+name+'</extra>',line:{color,width:1.4,shape:items===main&&j===4||items===extra&&(j===0||j===3)?'hv':'linear'},connectgaps:false};
  });
  $(id).replaceChildren();
  await Plotly.newPlot(id,series,layout,config);
  $(id).on('plotly_relayout',async ev=>{
   const other=id==='trends'?'gaps':'trends';
   if(syncing||!$(other).data||!Object.keys(ev).some(k=>k.startsWith('xaxis')))return;
   syncing=true;
   try{await Plotly.relayout(other,{'xaxis.range':$(id)._fullLayout.xaxis.range.slice()})}finally{syncing=false}
  });
 }
 await plot('trends',main,[0,1439]);
 const expand=()=>{if($('detail').open&&!$('gaps').data)plot('gaps',extra,$('trends')._fullLayout.xaxis.range.slice())};
 $('detail').ontoggle=expand;expand();
 }catch(e){$('trends').textContent='Unable to read local traces. Use a browser supporting gzip streams.';console.error(e)}
}
function download(name,lines){
 const csv=lines.map(row=>row.map(x=>'"'+String(x??'').replaceAll('"','""')+'"').join(',')).join('\r\n');
 const url=URL.createObjectURL(new Blob([csv],{type:'text/csv;charset=utf-8'}));
 const link=document.createElement('a');link.href=url;link.download=name+'.csv';link.click();setTimeout(()=>URL.revokeObjectURL(url),2000);
}
function exportData(rs,name){
 const columns={id:'enclosure_id',day:'date',block:'block_id',pcs:'inverter_id',input:'dc_input_id',bc:'bcpc_id',charge:'charged_energy_kwh',discharge:'discharged_energy_kwh',throughput:'throughput_kwh',coverage:'coverage_pct',status:'quality_status',valid:'valid_intervals',invalid:'invalid_minutes',min:'soc_min_pct',max:'soc_max_pct',swing:'soc_swing_pp',cap:'pcs_capability_pct',restricted:'restricted_minutes',strings:'connected_pct',closed:'mean_strings',nominal:'nominal_strings',spread:'conditional_p95_mv',samples:'conditional_minutes',delta:'fleet_deviation_pct',sharing:'sharing_pp',dc:'dc_error_pct',baseline:'fleet_median_kwh',peer:'same_size_median_kwh',peerDelta:'same_size_deviation_pct',peerCount:'matched_peer_count',chargePeer:'matched_charge_median_kwh',chargeDelta:'charge_deviation_pct'};
 const scope=name==='BESS_daily'?days:selected;
 const assets=new Map(aggregate(rs,scope).map(r=>[r.id,r]));
 download(name,[[...Object.values(columns),'included_dates','displayed_coverage_pct','selected_source_coverage_pct','selected_dates'],...rs.map(c=>{
 const r=assets.get(c.id);return [...Object.keys(columns).map(k=>c[k]),r.included,r.coverage,r.sourceCoverage,scope.join(' | ')];
 })]);
}
const regHead=['Asset','Signal','Rule','Start','End','Count','Treatment'];
const levels=['high','review','context'],levelNames=['High','Review','Context'],levelColors=['#9b4528','#cb8517','#487e97'];
const ruleNames={step_change:'Step change',setpoint_scale:'Setpoint scale',missing_run:'Missing readings',soc_direction:'SOC direction',enclosure_residual:'Enclosure mismatch',negative_voltage:'Negative voltage',strings_below:'Low string count',flat_dynamic:'Flat signal',zero_voltage:'Zero voltage',vi_residual:'Power mismatch',cell_zero:'Zero cell voltage',cell_range:'Cell voltage range',cell_order:'Cell order',cell_code:'Cell code',voltage_label:'Voltage mapping',current_limit:'Current limit',limit_code:'Limit code',stopped_current:'Stopped current',stopped_dc:'Stopped DC'};
const nice=s=>s.replaceAll('_',' ').replace(/\b(ac|dc|pcs|soc|bcpc)\b/g,a=>a.toUpperCase()).replace(/^./,x=>x.toUpperCase());
let events=register,shown=0,level='',pageSize=8;
const stats=[['Missing readings',F.missing,'#334e67'],['Quarantined',F.invalid,'#955314'],['Currents corrected',F.corrected,teal],['Possible sentinels',F.sentinel,'#735599']];
$('auditSummary').innerHTML=stats.map(([k],i)=>'<div class="auditItem"><label>'+k+'</label><div id="stat'+i+'" class="auditNumber"></div></div>').join('');
const polar=insights.filter(([id])=>E.polarity.some(r=>r[0]===id));
$('polarityName').textContent=polar.map(r=>r[0]).join(', ')+' · Current polarity corrected';
$('correction').textContent=polar.map(([,f,a])=>f+' '+a).join(' ');
const ruleList=[...new Set(register.map(r=>r[2]))].sort();
$('rule').replaceChildren(new Option('All event types',''),...ruleList.map(x=>new Option(ruleNames[x]||nice(x),x)));
function audit(){
 const q=$('regsearch').value.trim().toLowerCase().replaceAll('_',' ');
 const matches=register.filter(r=>(!$('rule').value||r[2]===$('rule').value)&&(!q||[r[0],nice(r[1]),nice(r[2]),ruleNames[r[2]]].join(' ').toLowerCase().includes(q)));
 const counts=levels.map(k=>matches.filter(r=>r[7]===k).length);
 stripPlot('eventMix',counts,levelColors,9);
 $('levels').replaceChildren();
 ['',...levels].forEach((v,i)=>{
  const b=document.createElement('button');b.setAttribute('aria-pressed',level===v);
  b.innerHTML=i?'<i class="key" style="background:'+levelColors[i-1]+'"></i>'+levelNames[i-1]+' '+num(counts[i-1],0):'All '+num(matches.length,0);
  b.onclick=()=>{level=v;shown=0;audit()};$('levels').append(b);
 });
 events=matches.filter(r=>!level||r[7]===level);
 $('regcount').textContent=events.length?(shown+1)+'–'+Math.min(shown+pageSize,events.length)+' of '+num(events.length,0)+' events':'No matching events';
 $('regmore').disabled=shown+pageSize>=events.length;$('regprev').disabled=!shown;$('regcsv').disabled=!events.length;
 $('register').hidden=!events.length;
 if(!events.length)return;
 const page=events.slice(shown,shown+pageSize);
 const short=t=>date(t.slice(0,10))+' · '+t.slice(11,16);
 const columns=page.map(([asset,signal,rule,start,end,count,treatment,severity])=>[
 '<b>'+nice(severity)+'</b>',asset,nice(signal),ruleNames[rule]||nice(rule),short(start),short(end),num(count,0),nice(treatment)]);
 const heads=['Priority','Asset','Signal','Event','Start','End','Readings','Treatment'];
 const shades=page.map((_,i)=>i%2?'#f3f7fa':'#fff');
 const trace={type:'table',columnwidth:[74,86,180,143,105,105,75,175],
 header:{values:heads.map(h=>'<b>'+h+'</b>'),height:32,align:'left',fill:{color:'#18394c'},font:{color:'white',size:12},line:{width:0}},
 cells:{values:heads.map((_,i)=>columns.map(row=>row[i])),height:41,align:'left',fill:{color:heads.map((_,i)=>i?shades:page.map(r=>({high:'#ffede5',review:'#fff4db',context:'#e8f4fa'})[r[7]]))},font:{size:12,color:ink},line:{width:0}}};
 Plotly.react('regTable',[trace],base(35+41*page.length),compact);
}
$('audit').ontoggle=()=>{if($('audit').open){stats.forEach(([,v,color],i)=>numberPlot('stat'+i,v,'',color,0,25));audit()}};
$('regsearch').oninput=$('rule').onchange=()=>{shown=0;level='';audit()};
$('regmore').onclick=()=>{shown+=pageSize;audit()};$('regprev').onclick=()=>{shown-=pageSize;audit()};
$('regcsv').onclick=()=>download('BESS_events',[regHead,...events.map(r=>r.slice(0,7))]);
$('export').onclick=()=>exportData(observed,'BESS_selection');$('allcsv').onclick=()=>exportData(records,'BESS_daily');
function clear(){selected=[...days];for(const id of ['block','filter','sort','search'])$(id).value='';pcs();$('robust').checked=false}
$('reset').onclick=()=>{clear();mode='discharge';$('moreFilters').open=false;dates();refresh()};
$('block').onchange=()=>{pcs();refresh()};
$('search').oninput=$('pcs').onchange=$('filter').onchange=$('sort').onchange=refresh;
$('robust').onchange=ranks;
$('scaleOpen').onclick=()=>$('guide').showModal();
$('guideClose').onclick=()=>$('guide').close();
function showPage(){render();$('matrix').scrollIntoView({block:'start'})}
$('size').onchange=()=>{offset=0;showPage()};
$('next').onclick=()=>{offset+=+$('size').value;showPage()};
$('prev').onclick=()=>{offset-=+$('size').value;showPage()};
$('close').onclick=()=>$('drawer').close();
$('more').onclick=()=>{expanded=!expanded;findings()};
document.querySelectorAll('[data-view]').forEach(b=>b.onclick=()=>{mode=b.dataset.view;render()});
$('advanced').onchange=()=>{mode=$('advanced').value||'discharge';render()};
function tab(id,heads,body,h=33){
 const shades=body.map((_,i)=>i%2?'#f1f6f8':'#fff');
 const trace={type:'table',header:{values:heads,height:34,fill:{color:'#174052'},font:{color:'white',size:12},line:{width:0}},
 cells:{values:heads.map((_,i)=>body.map(r=>r[i])),height:h,fill:{color:heads.map(()=>shades)},line:{width:0},font:{size:12,color:ink}}};
 Plotly.react(id,[trace],base(40+body.length*h),compact);
}
const pcsIds=unique(records,'pcs'),blocks=unique(records,'block');
function setOptions(id,items,dates=false){
 $(id).replaceChildren(...items.map(x=>new Option(dates?date(x):x,x)));
}
function graph(id,traces,h=240,opts={}){
 Plotly.react(id,traces,{...base(h),showlegend:traces.length>1,legend:{orientation:'h',y:1.24,font:{size:11}},margin:{l:58,r:24,t:48,b:38},yaxis:{gridcolor:'#e1e8eb'},...opts},config);
}
function minuteGraph(id,series,unit){
 const x=Array.from({length:1440},(_,i)=>String(Math.floor((i+1)/60)).padStart(2,'0')+':'+String((i+1)%60).padStart(2,'0'));
 graph(id,series.map(([name,y],i)=>({name,x,y,type:'scatter',mode:'lines',line:{color:[teal,ocean,'#ae630b','#735399'][i],width:1.5},hovertemplate:'%{x} · %{y:.2f} '+unit+'<extra>'+name+'</extra>'})),252,{hovermode:'x unified',xaxis:{type:'category',tickvals:[0,359,719,1079,1439],ticktext:['00:01','06:00','12:00','18:00','24:00']},yaxis:{title:{text:unit,font:{size:11}}}});
}
async function stationPlot(id,d){
 const [actual,request]=await unpack('station',d);
 const mw=a=>a.map(v=>v==null?null:v/1000);
 minuteGraph(id,[['Requested',mw(request)],['Actual',mw(actual)]],'MW');
}
function capMap(){
 const ids=pcsIds.filter(x=>x.startsWith($('capBlock').value));
 const z=ids.map(p=>days.map(d=>records.find(c=>c.pcs===p&&c.day===d).cap));
 graph('pcsMap',[{type:'heatmap',x:days.map(date),y:ids,z,text:z.map(r=>r.map(v=>pct(v))),texttemplate:'%{text}',zmin:0,zmax:100,xgap:2,ygap:2,showscale:false,colorscale:[[0,'#ffce82'],[.6,'#f2f6fb'],[1,teal]],hovertemplate:'%{y} · %{x} · %{text}<extra></extra>'}],340,{margin:{l:88,r:12,t:36,b:8},yaxis:{autorange:'reversed',dtick:1},xaxis:{side:'top',type:'category'}});
 $('pcsMap').removeAllListeners('plotly_click');
 $('pcsMap').on('plotly_click',ev=>{const a=ev.points[0];restriction(a.y,days[days.map(date).indexOf(a.x)])});
 restriction(ids[0],days[0]);
}
async function restriction(p,d){
 const [cap]=await unpack(p,d);
 const c=records.find(r=>r.pcs===p&&r.day===d);
 minuteGraph('restriction',[[p+' · '+date(d),cap]],'%');
 $('restrictionText').textContent=p+' · '+date(d)+' · '+num(c.zero,0)+' min at zero · '+num(c.partial,0)+' min at partial capability · '+num(cap.filter(x=>x==null).length,0)+' unobserved minutes';
}
function dispatchPage(){
 const x=days.map(date);
 graph('dailyCap',[['Mean capability',E.cap],['Dispatch delivery',E.dispatch.map(r=>r[0])]].map(([name,y],i)=>({x,y,name,type:'bar',marker:{color:i?teal:ocean},text:y.map(v=>num(v,2)),textposition:'outside',textfont:{size:10},hovertemplate:'%{x} · %{y:.2f}%<extra>'+name+'</extra>'})),245,{yaxis:{range:[0,113],tickvals:[0,25,50,75,100]}});
 tab('tracking',['Date','MAE · MW','Shortfall · MWh'],E.dispatch.map((r,i)=>[x[i],num(r[1]/1000),num(r[2])]),40);
 $('directionNote').textContent=E.directions.map(r=>nice(r.direction)+' · '+pct(r.delivery_pct)+' delivered, '+num(r.mae_mw)+' MW MAE, '+num(r.shortfall_mwh)+' MWh positive shortfall.').join(' ')+ ' '+E.reverse.filter(r=>r[1]).map(([d,n,small])=>date(d)+' · '+n+' opposite-sign minutes, '+small+' within 1 MW of zero.').join(' ');
 const k=E.capability;
 $('capNote').textContent='Overlapping PCS-minutes · zero '+num(k.zero_minutes,0)+' · partial '+num(k.partial_minutes,0)+' · missing '+num(k.unknown_minutes,0)+' · deficit '+num(k.deficit_pp_hours,1)+' percentage-point hours. Zero can occur during normal operation. A return to 100% does not prove maintenance restoration.';
 stationPlot('power',$('stationDay').value);capMap();
}
function balance(){
 const p=$('healthPCS').value;
 tab('imbalance',['Date','Δ kWh / unit','Strings · input 1','Strings · input 2','Restricted min · 1 / 2'],days.map(d=>{
 const r=[1,2].map(i=>records.find(c=>c.input===p+'-BESS'+i&&c.day===d));
 return [date(d),num(E.imbalance.find(a=>a[0]===p&&a[1]===d)[2]),...r.map(c=>pct(c.strings)),r.map(c=>num(c.deficit,0)).join(' / ')]}));
}
function healthPage(){
 $('watchSample').textContent=E.watch.map(([id,v,n])=>id+' · '+num(v,1)+' mV ('+num(n,0)+' min)').join('  |  ');
 const set=[...E.watch,['Fleet median',F.spread]];
 graph('watch',[{type:'bar',orientation:'h',y:set.map(a=>a[0]),x:set.map(a=>a[1]),text:set.map(a=>num(a[1],1)),textposition:'outside',marker:{color:set.map((_,i)=>i===0?'#b66f10':i===4?teal:ocean)}}],245,{margin:{l:100,r:26,t:12,b:30},yaxis:{autorange:'reversed'},xaxis:{range:[0,set[0][1]*1.24]}});
 tab('dwell',['Date','Mean swing · pp','≤10% · h / %','≥90% · h / %'],days.map(d=>{
 const r=records.filter(c=>c.day===d);
 return [date(d),num(mean(r,'swing')),num(hours(r,'lowSOC'),1)+' / '+pct(E.exposure.find(x=>x.operating_day===d).low_pct),num(hours(r,'highSOC'),1)+' / '+pct(E.exposure.find(x=>x.operating_day===d).high_pct)]}),40);
 balance();
}
function profilePage(){
 tab('profile',['Expected','Missing','Duplicates','Gapped signals','Constant signals','Cell conflicts'],[E.profile.map(v=>num(v,0))],42);

 $('pipeline').innerHTML='<p>Snapshot site checks · '+esc(E.checks)+'. Historical interval times cannot establish ingestion latency. Stable statuses can be legitimate. Review frozen signals separately.</p>'+
 E.polarity.map(([id,n,r,before])=>'<p>'+id+' · Signed current correlation to loaded siblings changed from '+num(before,4)+' to '+num(r,4)+' after reversal ('+num(n,0)+' minutes).</p>').join('')+
 E.sensitivity.map(([id,j,n,a,b,c,d])=>'<p>'+id+' input '+j+' · Swapping inferred voltage changes charge by '+num(c-a,3)+' MWh and discharge by '+num(d-b,3)+' MWh over '+num(n,0)+' matched enclosure-minutes.</p>').join('')+
 '<p>Mapping inferred from electrical evidence. Confirm with wiring records. Hold suspect 65,535 A codes and invalid cell pairs out of affected diagnostics. Days without exports remain unobserved.</p>';
}
setOptions('stationDay',days,true);setOptions('capBlock',blocks);setOptions('healthPCS',pcsIds);
$('stationDay').onchange=()=>stationPlot('power',$('stationDay').value);
$('capBlock').onchange=capMap;$('healthPCS').onchange=balance;
for(const [id,fn] of Object.entries({operations:dispatchPage,health:healthPage,profileBox:profilePage})){
 $(id).ontoggle=()=>{if($(id).open)fn()};
}
document.querySelectorAll('.jump a').forEach(a=>a.onclick=()=>{const target=$(a.hash.slice(1));if(target.tagName==='DETAILS')target.open=true});

function peerTable(columns,rows){
 const cells=(tag,items)=>'<tr>'+items.map(v=>'<'+tag+'>'+esc(v)+'</'+tag+'>').join('')+'</tr>';
 return '<table><thead>'+cells('th',columns)+'</thead><tbody>'+rows.map(row=>cells('td',row)).join('')+'</tbody></table>';
}
function powerReview(){
 const {strict,context}=analysis, id=strict[0].asset_id;
 const qualified=strict.filter(r=>r.matched_minutes>0);
 const summary=qualified.map(r=>date(r.operating_day)+' · Below the peer median in '+r.below_peer_minutes+
  ' of '+r.matched_minutes+' matched minutes. Median output '+num(r.actual_median_kw,2)+' kW vs '+
  num(r.peer_median_kw,2)+' kW'+(r.below_median_pct==null?'': ' ('+pct(Math.abs(r.below_median_pct))+
  (r.below_median_pct>=0?' lower).':' higher).'))).join(' ');
 $('matchNote').textContent=id+' · '+(summary||'No qualifying minutes.')+' Only qualifying minutes are compared. Check operating limits, alarms, dispatch restrictions and maintenance records.';
 $('matchTable').innerHTML=peerTable(['Day','Matched min','Below peers · min','Median kW','Peer median kW'],
  strict.map(r=>[date(r.operating_day),r.matched_minutes,num(r.below_peer_minutes,0),num(r.actual_median_kw),num(r.peer_median_kw)]));
 $('matchContext').textContent='Target command ≥50%. At least five configuration-matched peers at the same minute. Equal enclosure counts do not establish equal nameplate ratings. All report 100% capability. Command and SOC each match within five percentage points. '+
  (context.minutes?'Separately, '+context.days.map(date).join(' and ')+' had '+context.minutes+' command-only comparisons at '+pct(context.capability)+' average reported capability. These are operating context only.':'');
}
powerReview();dates();findings();refresh();
