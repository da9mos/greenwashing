// Explicit live integration test. Starts two separate company analyses and cancels a duplicate.
const {chromium}=require('playwright')
const assert=require('node:assert/strict')
const fs=require('node:fs'),path=require('node:path')
const [base,out]=process.argv.slice(2)
assert(base?.endsWith('/')&&out,'Usage: node test-concurrent.cjs <site/> <private output directory>')
const names=['Сбербанк','Яндекс','сбер']
async function main(){
 const browser=await chromium.launch()
 const errors=[]
 try{
   fs.mkdirSync(out,{recursive:true})
   const tabs=await Promise.all(names.map(async(name,i)=>{
     const page=await browser.newPage({serviceWorkers:'block',locale:'ru-RU',viewport:i===2?{width:390,height:844}:{width:1280,height:800}})
     page.on('pageerror',err=>errors.push(err.message))
     await page.goto(base,{waitUntil:'domcontentloaded'})
     await page.locator('#welcome').waitFor({state:'hidden'})
     await page.locator('#q').fill(name)
     const ms=await page.evaluate(()=>performance.getEntriesByName('welcome-dismissed')[0].startTime-performance.getEntriesByName('submit-ready')[0].startTime)
     console.log(i,'intro',Math.round(ms))
     return page
   }))
   const started=Date.now()
   const ids=await Promise.all(tabs.map(async(page,i)=>{
     const posted=page.waitForResponse(r=>r.url()===base+'api/run'&&r.request().method()==='POST')
     await page.locator('#q').press('Enter')
     const response=await posted
     assert.deepEqual(response.request().postDataJSON(),{name:names[i]})
     assert.equal(response.status(),202)
     const {id}=await response.json()
     await page.waitForURL('**/#run/'+id)
     return id
   }))
   assert.equal(new Set(ids).size,3)
   fs.writeFileSync(path.join(out,'ids.json'),JSON.stringify(ids))
   async function state(i){
     const response=await tabs[i].request.get(base+'api/run/'+ids[i])
     assert(response.ok())
     const data=await response.json()
     assert.equal(data.id,ids[i])
     assert.equal(data.name,names[i])
     return data
   }
   const parallel=await Promise.all(ids.map((_,i)=>state(i)))
   console.log('initial',parallel.map(d=>[d.status,d.stage,d.progress]))
   const cancelled=tabs[0].waitForResponse(r=>r.url().endsWith(ids[0]+'/cancel'))
   await tabs[0].locator('#cancel').click()
   assert.equal((await (await cancelled).json()).status,'cancelled')
   await Promise.all([1,2].map(async i=>{
     const p=tabs[i]
     await p.locator('#runReport').waitFor({timeout:360000})
     const data=await state(i)
     console.log(i,data.status,data.elapsed,data.reused,data.reports.reduce((n,r)=>n+r.pages,0),data.summary?.claims,data.timings,'UI seconds',(Date.now()-started)/1000)
     assert.equal(data.status,'done',data.message)
     assert.equal(await p.locator('#runTitle').innerText(),names[i])
     assert.equal(await p.locator('.runReports li').count(),data.reports.length)
     assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1))
     for(const [route,ext] of [['workbook','xlsx'],['download','zip']]){
       const download=p.waitForEvent('download')
       await p.locator('.runDownloads a[href$="/'+route+'"]').click()
       await (await download).saveAs(path.join(out,i+'.'+ext))
     }
     await p.screenshot({path:path.join(out,i+'.png')})
   }))
   assert.equal((await state(0)).status,'cancelled')
   assert.deepEqual(errors,[])
   console.log('PASS')
 }finally{await browser.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1})
