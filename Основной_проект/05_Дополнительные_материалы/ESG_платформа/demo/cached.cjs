const scoreRows=require('./factors.cjs').snapshot().rows.filter(r=>r.score!==null)
const indexByCode=Object.fromEntries(scoreRows.map(r=>[r.code,r.score]))
const {chromium}=require('playwright')
const assert=require('node:assert/strict')
const {checkProgress,openGuide,jumpToScene,checkCoverage}=require('./verify.cjs')
const base=process.argv[2]||'https://synapt.tech/esg/'
async function catalogueCheck(page,code,name,score){
 const $=s=>page.locator(s)
 await $('#welcome').waitFor({state:'hidden'})
 await $('#companies .co[data-code="'+code+'"]').tap()
 await $('#profileTitle').waitFor()
 assert.equal(await $('#profileTitle').innerText(),name)
 assert.equal(new URL(page.url()).hash,'#company/'+code)
 assert.equal(await $('#company .bookCard').count(),3)
 await $('#checkCompany').tap()
 await $('#pending[data-step]').waitFor()
 await checkProgress(page)
 await $('#score').waitFor({timeout:15000})
 assert.equal(await $('#score').innerText(),score)
 assert.equal(await $('video,audio,iframe,canvas').count(),0)
}
;(async()=>{
 const b=await chromium.launch()
 try{
  const c=await b.newContext({viewport:{width:390,height:844},isMobile:true,hasTouch:true})
  const p=await c.newPage()
  assert.equal((await p.goto(base,{waitUntil:'domcontentloaded'})).status(),200)
  await catalogueCheck(p,'CHMF','Северсталь',indexByCode.CHMF)
  await p.waitForFunction(()=>navigator.serviceWorker.controller!=null,null,{timeout:25000})
  const {keys,bundles}=await p.evaluate(async()=>{
    const names=(await caches.keys()).filter(name=>name.startsWith('sber-esg-assets-'))
    if(names.length!==1)throw Error('Expected one active release cache, got '+names.length)
    const cache=await caches.open(names[0])
    const bundles=[...new Set([...document.scripts].flatMap(s=>s.textContent.match(/(?:guide|library|marks|report)-[0-9a-f]{12}\.js/g)||[]))]
    const records=await cache.keys()
    for(const r of records){
      const hit=await cache.match(r)
      if(r.method!=='GET'||!hit?.ok)throw Error('Invalid cached response for '+r.url)
    }
    return {keys:records.map(r=>r.url),bundles}
  })
  assert.deepEqual(bundles.map(file=>file.split('-')[0]).sort(),['guide','library','marks','report'])
  assert.equal(keys.length,5)
  assert.deepEqual(keys.sort(),[base,...bundles.map(f=>new URL(f,base).href)].sort())
  console.log('Static assets in cache:',keys)
  // A stale local shell must never win over the canonical URL when online.
  const testPage=await c.newPage()
  const key=await p.evaluate(async()=> (await caches.keys()).find(k=>k.startsWith('sber-esg-assets-')))
  await p.evaluate(async({key,base})=>{
    const cache=await caches.open(key)
    await cache.put(base,new Response('old cached page',{headers:{'Content-Type':'text/html'}}))
  },{key,base})
  try{
    const online=await testPage.goto(base)
    assert(online.fromServiceWorker())
    await testPage.waitForSelector('.environment.ready .plush',{state:'attached',timeout:15000})
    assert.equal(await testPage.locator('header a:not(#brandHome),header button').count(),0)
    console.log('PASS canonical online entry with stale cache')
  }finally{
    await p.evaluate(async({key,base})=>{
      const cache=await caches.open(key)
      await cache.put(base,await fetch(base,{cache:'no-cache'}))
    },{key,base})
    await testPage.close()
  }
  const measurements=[]
  for(let i=0;i<5;i++){
   const page=await c.newPage()
   const cdp=await c.newCDPSession(page)
   await cdp.send('Network.enable')
   await cdp.send('Network.emulateNetworkConditions',{offline:false,latency:400,downloadThroughput:128*125,uploadThroughput:8000,connectionType:'cellular3g'})
   const resp=await page.goto(base+'?v=6',{timeout:75000})
   assert(resp.fromServiceWorker())
   await page.waitForSelector('#q')
   await page.waitForFunction(()=>['submit-ready','search-ready','first-contentful-paint'].every(k=>performance.getEntriesByName(k).length>0))
   const m=await page.evaluate(()=>({
    load:Math.round(performance.getEntriesByType('navigation')[0].loadEventEnd),
    submit:Math.round(performance.getEntriesByName('submit-ready')[0].startTime),
    ready:Math.round(performance.getEntriesByName('search-ready')[0].startTime),
    fcp:Math.round(performance.getEntriesByName('first-contentful-paint')[0].startTime)
   }))
   assert(Object.values(m).every(n=>Number.isFinite(n)&&n>=0),JSON.stringify(m))
   assert(m.submit<=m.ready)
   measurements.push(m)
   await page.close()
  }
  console.log('repeat runs 128/400',JSON.stringify(measurements))
  console.log('repeat median',Object.fromEntries(Object.keys(measurements[0]).map(k=>[k,measurements.map(m=>m[k]).sort((a,b)=>a-b)[2]])))
  await c.setOffline(true)
  const off=await c.newPage()
  const releases=[]
  off.on('response',r=>{if(r.fromServiceWorker())releases.push(r.url())})
  const resp=await off.goto(base)
  assert(resp.fromServiceWorker())
  await off.locator('#welcome').waitFor({state:'hidden'})
  await openGuide(off,true)
  const last=await jumpToScene(off,7,true)
  checkCoverage(await last.textContent())
  assert(releases.includes(new URL(bundles.find(f=>f.startsWith('guide-')),base).href),'The offline guide was not served by the active worker')
  await off.locator('#topSearch').tap()
  await off.waitForFunction(()=>scrollY<2)
  await catalogueCheck(off,'ROSN','Роснефть',indexByCode.ROSN)
  await off.locator('.talk').tap()
  await off.locator('#question').fill('Почему такой индекс?')
  await off.locator('#question').press('Enter')
  assert.match(await off.locator('.theirs').last().innerText(),new RegExp(indexByCode.ROSN))
  console.log('PASS five cached assets, offline guide → another company → seven stages → chat')
 } finally {await b.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
