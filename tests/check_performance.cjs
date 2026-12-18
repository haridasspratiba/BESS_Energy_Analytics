// Optional offline browser test against a locally built private report.
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const { pathToFileURL } = require('node:url');
const path = require('node:path');

(async () => {
 const browser = await chromium.launch({headless:true});
 try {
  const page = await browser.newPage({viewport:{width:1440,height:960}});
  const errors = [];
  page.on('pageerror',e=>{console.error(e);errors.push(e.message)});
  await page.route(/^https?:/,r=>{errors.push(r.request().url());return r.abort()});
  page.setDefaultTimeout(12000);
  await page.goto(pathToFileURL(path.resolve(process.argv[2])).href);
  await page.waitForSelector('#peerTable tbody tr');
  const actual = await page.evaluate(()=>({
    days:days.length, count:records.length,
    rankings:[...document.querySelectorAll('#peerTable tbody tr')].length,
    partial:records.find(c=>c.status==='partial'&&c.peer>0),
    unknown:records.filter(c=>c.status==='unknown').every(c=>c.peer===null&&c.peerDelta===null),
    bad:records.filter(c=>c.peerCount&&(!Number.isFinite(c.peer)||!Number.isFinite(c.chargePeer))).length
  }));
  assert(actual.unknown && !actual.bad && actual.partial && actual.rankings===10);
  const folder=process.argv[3];
  async function save(id,name){
   const [file]=await Promise.all([page.waitForEvent('download'),page.click('#'+id)]);
   assert((await file.failure())===null);
   if(folder)await file.saveAs(path.join(folder,name));
  }
  await save('peerExport','browser_peers.csv');
  await save('allcsv','browser_daily.csv');
  await page.selectOption('#advanced','peerDelta');
  await page.selectOption('#size','0');
  for(const key of await page.evaluate(()=>Object.keys(metrics))){
   await page.evaluate(k=>{mode=k;render()},key);
   const mismatch=await page.evaluate(k=>{
    const {x,y,z}=document.getElementById('heat').data[0];
    const units=new Map(y.map((v,i)=>[v,i]));
    return records.filter(c=>z[units.get(c.id)][x.indexOf(c.day)]!==(c[k]??null)).length;
   },key);
   assert.equal(mismatch,0,key);
  }
  await page.selectOption('#size','20');
  await page.selectOption('#advanced','peerDelta');
  for(const id of ['extra','operations','health','meters','bench','audit','profileBox']){
   await page.locator('#'+id+' > summary').click();
   await page.waitForSelector('#'+id+' .plot-container');
  }
  await page.waitForSelector('#limits .plot-container');
  await page.waitForSelector('#restriction .plot-container');
  await page.waitForSelector('#cycles .plot-container');
  assert(await page.evaluate(()=>[...document.querySelectorAll('a[href^="#"]')].every(a=>document.getElementById(a.hash.slice(1)))));
  await page.click('#methodsOpen');
  await page.click('#methodsClose');
  await page.evaluate(()=>document.querySelectorAll('details[open]').forEach(el=>el.open=false));
  await page.fill('#search',actual.partial.id);
  await page.waitForFunction(()=>mode==='peerDelta' && rows.length===1);
  await page.locator('#matrix').scrollIntoViewIfNeeded();
  await page.evaluate(()=>document.getElementById('matrix').scrollIntoView());
  await page.waitForTimeout(400);
  const box=await page.locator('#heat .nsewdrag').first().boundingBox();
  const pos=await page.evaluate(d=>days.indexOf(d),actual.partial.day);
  await page.mouse.click(box.x+box.width*(pos+.5)/actual.days,box.y+box.height*.75);
  await page.waitForSelector('#drawer[open]');
  await page.waitForSelector('#trends .plot-container');
  assert((await page.innerText('#facts')).includes('Eligible peers'));
  await page.click('#close');
  await page.click('#reset');
  await page.locator('#calendar button:not([disabled])').nth(1).click();
  await page.waitForFunction(()=>selected.length===1);
  await save('peerExport','browser_day.csv');
  await page.locator('#calendar button:not([disabled])').nth(3).click();
  await page.waitForFunction(()=>selected.length===2);
  await save('peerExport','browser_subset.csv');
  await page.click('#reset');
  await page.check('#robust');
  await save('peerExport','browser_complete.csv');
  await page.click('#reset');
  await page.click('#moreFilters summary');
  await page.selectOption('#filter','unknown');
  assert(await page.isDisabled('#peerExport'));
  await page.click('#reset');
  await page.click('#moreFilters summary');
  await page.selectOption('#advanced','peerDelta');
  await page.evaluate(()=>document.getElementById('matrix').scrollIntoView());
  await page.waitForTimeout(400);
  if(folder)await page.screenshot({path:path.join(folder,'heatmap.png')});
  await page.evaluate(()=>document.getElementById('peerTable').scrollIntoView());
  if(folder)await page.screenshot({path:path.join(folder,'comparison.png')});
  await page.setViewportSize({width:390,height:844});
  await page.waitForTimeout(350);
  const overflow=await page.evaluate(()=>document.documentElement.scrollWidth-innerWidth);
  assert.equal(overflow,0,'Mobile page overflow');
  assert.deepEqual(errors,[]);
  console.log('Verified',actual.count,'cells, filter and day selections, rankings, peer CSVs, drilldown, traces and offline execution.');
 } finally { await browser.close() }
})().catch(e=>{console.error(e);process.exitCode=1});
