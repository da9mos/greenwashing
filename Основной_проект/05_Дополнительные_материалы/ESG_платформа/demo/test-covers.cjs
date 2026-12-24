// Regression for empty shelves on slow networks. Run against preview.cjs + the PDF reader.
const {chromium,webkit}=require('playwright')
const assert=require('node:assert/strict')
const fs=require('node:fs'),path=require('node:path')
const library=require('./catalogue/library.json')
const base=process.argv[2]||'http://127.0.0.1:19686/'
const out=process.argv[3]
if(out)fs.mkdirSync(out,{recursive:true})
const years=['2025','2024','2023']
const shelf='.editions .bookCover'
async function check(browser,label,width,errors){
 const mobile=width<800
 const p=await browser.newPage({viewport:{width,height:1050},locale:'ru-RU',isMobile:mobile,hasTouch:mobile,serviceWorkers:'block',reducedMotion:'reduce'})
 const requests=[],failures=[]
 p.setDefaultTimeout(35000)
 p.on('pageerror',err=>failures.push(err.message))
 const books=p.locator(shelf)
 const tag=label+width
 const shot=async name=>{if(out)await p.locator('.editions').screenshot({path:path.join(out,tag+'-'+name+'.png')})}
 let release
 const held=new Promise(resolve=>{release=resolve})
 await p.route('**/covers/*.webp',async route=>{
   const name=route.request().url().split('/').pop()
   requests.push(name)
   await held
   if(errors&&(name.startsWith('NORN-2023-')||name.startsWith('NORN-2024-')&&!name.endsWith(library['NORN-2024-our'].cover+'.webp')))return route.abort()
   return route.continue()
 })
 const layout=()=>books.evaluateAll(nodes=>nodes.map(el=>{
   const {width,height,x,y}=el.getBoundingClientRect()
   return [width,height,x].map(Math.round)
 }))
 try{
   const resp=await p.goto(base+'#company/NORN',{waitUntil:'domcontentloaded',timeout:65000})
   assert.equal(resp.status(),200)
   await books.first().waitFor()
   // WebKit can defer document.fonts.ready until all images finish, including the held requests.
   if(label==='chromium')await p.evaluate(()=>document.fonts.ready)
   assert.deepEqual(await books.locator('.binding strong').allTextContents(),years)
   const before=await layout()
   assert(before.every(([w,h])=>w>45&&h>60))
   assert.equal(await books.locator('img.ready').count(),0)
   assert(await books.locator('.binding').first().isVisible())
   assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1),false)
   if(label==='chromium')await shot('waiting')
   release()
   await p.waitForFunction(errors=>document.querySelectorAll('.bookCover img.ready').length===(errors?2:3)&&(!errors||!document.querySelector('.bookCard:last-child img')),errors)
   assert.deepEqual(await layout(),before)
   assert.equal(requests.length,errors?5:3,requests.join(' '))
   for(const [i,y] of years.entries()){
     const key='NORN-'+y+'-our'
     const link=p.locator('a.original').nth(i)
     assert.equal(await link.getAttribute('href'),'./reports/'+key+'.pdf')
     assert.equal(await link.getAttribute('download'),'')
     if(errors&&i===2){
       assert(await books.nth(i).locator('.binding').isVisible())
       continue
     }
     const image=books.nth(i).locator('img')
     const url=await image.evaluate(async img=>{
       await img.decode()
       if(!img.naturalWidth||Number(getComputedStyle(img).opacity)!==1)throw Error('Unreadable thumbnail')
       return img.currentSrc
     })
     assert(url.startsWith(base+'covers/'+key+'-'),url)
     assert.equal(url.endsWith(library[key].cover+'.webp'),errors&&i===1)
   }
   await shot(errors?'fallback':'loaded')
   if(!errors){
     const size=await p.evaluate(()=>performance.getEntriesByType('resource').filter(e=>e.name.includes('/covers/')).reduce((s,e)=>s+e.encodedBodySize,0))
     assert(size<25000,'Cover payload '+size)
     const marker=await books.first().elementHandle()
     await p.locator('.readBook').first().click()
     await p.waitForFunction(()=>{const s=document.querySelector('#sheet');return s?.currentSrc.endsWith('/pages/NORN-2025-our/1.webp')&&s.complete&&s.naturalWidth>0&&!s.hidden})
     await p.locator('#readerBack').click()
     await books.first().waitFor()
     assert(await marker.evaluate(el=>el.isConnected))
     assert.equal(await books.locator('img.ready').count(),3)
     assert(!requests.some(n=>n.endsWith(library['NORN-2025-our'].cover+'.webp')))
   }
   assert.deepEqual(failures,[])
   console.log('PASS',tag,'stable layout, PDF links,',errors?'retry and double failure':'previews, full page and back')
 }finally{release();await p.close()}
}
;(async()=>{
 for(const engine of [chromium,webkit]){
   const browser=await engine.launch()
   try{
     await check(browser,engine.name(),engine===webkit?390:552,false)
     await check(browser,engine.name(),engine===webkit?320:1440,true)
   }finally{await browser.close()}
 }
})().catch(e=>{console.error(e);process.exitCode=1})
