// Probe the register without a search job, chat call or full PDF download.
const {chromium}=require('playwright')
const assert=require('node:assert/strict')
const base=process.argv[2]||'http://127.0.0.1:19686/'
const out=process.argv[3]
;(async()=>{
 const b=await chromium.launch()
 try{
  const p=await b.newPage({viewport:{width:390,height:844},isMobile:true,hasTouch:true,locale:'ru-RU',serviceWorkers:'block'})
  const errors=[],pages=[]
  p.on('pageerror',e=>errors.push(e.message))
  p.on('request',r=>{if(/\/(pages|reports)\//.test(r.url()))pages.push(r.url())})
  p.setDefaultTimeout(40000)
  await p.goto(base+'claims.html',{waitUntil:'domcontentloaded',timeout:75000})
  const $=sel=>p.locator(sel)
  assert(!pages.length)
  const items=[
    ['KMAZ-2024-002','KMAZ-2024-our/49','Цитата'],
    ['GAZP-2023-ОУР-600d04a180ddcd','GAZP-2023-our/3','Фрагмент источника'],
    ['SGZH-2023-014','SGZH-2023-io/149','Повторы цитаты'],
    ['MVDK-2023-010','MVDK-2023-go/91','Цитата'],
  ]
  const ink='#ink:not([hidden]) i'
  for(const [i,[id,key,caption]] of items.entries()){
   if(i===3){await $('#benchmarkLink').tap();await p.waitForFunction(()=>document.getElementById('title').innerText.includes('Эталон'))}
   await $('#query').fill(id)
   await $('#items summary').first().tap()
   const source=$('details[open] a').first()
   await source.evaluate(el=>el.addEventListener('click',()=>{window.started=performance.now()},{capture:true,once:true}))
   await source.tap()
   await $(ink).first().waitFor()
   await p.waitForFunction(key=>{const sheet=document.getElementById('sheet');return sheet.complete&&sheet.currentSrc.endsWith('/pages/'+key+'.webp')&&sheet.naturalWidth>0},key)
   const elapsed=await p.evaluate(()=>Math.round(performance.now()-window.started))
   assert((await $('#findQuote').textContent()).includes(caption))
   const inView=await $(ink).first().evaluate(el=>{
     const box=el.getBoundingClientRect(),area=document.querySelector('.pageStage').getBoundingClientRect()
     return box.right>area.left&&box.left<area.right&&box.bottom>area.top&&box.top<area.bottom
   })
   assert(inView,id+' first highlighted line not in view')
   if(out)await p.screenshot({path:out+'-'+i+'.png'})
   console.log('PASS',key,elapsed,'ms after click,',await $(ink).count(),'rectangles')
   if(i===1){
     await p.reload({waitUntil:'domcontentloaded'})
     await $(ink).first().waitFor()
   }
   await $('#readerBack').tap()
   await $('details[open]').first().waitFor()
   assert.equal(await $('#query').inputValue(),id)
  }
  assert(pages.every(path=>path.includes('/pages/')))
  assert.deepEqual(errors,[])
  console.log('PASS reload, back, no full PDF, requests',pages.length)
 }finally{await b.close()}
})().catch(err=>{console.error(err);process.exitCode=1})
