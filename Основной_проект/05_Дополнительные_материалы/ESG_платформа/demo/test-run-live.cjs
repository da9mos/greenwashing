// With a #run/{id} link, all methods except GET are blocked in the browser.
// node test-run-live.cjs '<URL>#run/<id>' [screenshot folder]
// With an explicit company name, submits one job to the selected server.
// node test-run-live.cjs <base URL> '<company name>' [--cancel]
const assert=require('node:assert/strict')
const {chromium,webkit}=require('playwright')
const fs=require('node:fs'),path=require('node:path')
const {execFileSync}=require('node:child_process')
const [address,arg,mode]=process.argv.slice(2)
assert(address,'Specify URL with #run/<id> for a read-only check, or base URL and company name for a new job.')
const target=new URL(address)
const existing=target.hash.match(/^#run\/([a-f0-9]{32})$/)?.[1]
assert(existing? !mode : !target.hash&&arg&&(!mode||mode==='--cancel'),'Invalid arguments')
assert(target.pathname.endsWith('/')&&/^https?:$/.test(target.protocol))
const base=target.origin+target.pathname
const out=existing?arg:null
if(out)fs.mkdirSync(out,{recursive:true})
async function verify(engine,width,height){
 const browser=await engine.launch()
 const mobile=width<600,label=engine.name()+'-'+width
 try{
   const page=await browser.newPage({locale:'ru-RU',serviceWorkers:'block',viewport:{width,height},isMobile:mobile,hasTouch:mobile})
   const errors=[],posts=[]
   const $=s=>page.locator(s)
   const capture=async (name,fullPage=false)=>{
     await page.evaluate(()=>document.fonts.ready)
     assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),label+' '+name)
     if(out)await page.screenshot({path:path.join(out,label+'-'+name+'.png'),fullPage})
   }
   page.on('pageerror',e=>errors.push(e.message))
   page.on('request',req=>{if(req.method()==='POST'&&req.url()===base+'api/run')posts.push(req.postDataJSON())})
   let jobId=existing
   if(existing){
     await page.route('**/*',route=>{
       if(route.request().method()==='GET')return route.continue()
       errors.push('Unexpected request method '+route.request().method())
       return route.abort()
     })
   }else{
     await page.goto(address,{waitUntil:'domcontentloaded'})
     await $('#welcome').waitFor({state:'hidden'})
     await $('#q').fill(arg)
     const start=page.waitForResponse(r=>r.url()===base+'api/run'&&r.request().method()==='POST')
     await $('#q').press('Enter')
     const response=await start
     assert([200,202].includes(response.status()),'Start HTTP '+response.status())
     jobId=(await response.json()).id
     assert.match(jobId,/^[a-f0-9]{32}$/)
     console.log('Job ID',jobId)
     await page.waitForURL('**/#run/'+jobId)
   }
   const api=base+'api/run/'+jobId
   if(mode==='--cancel'){
     const cancelled=page.waitForResponse(r=>r.url()===api+'/cancel'&&r.request().method()==='POST')
     await $('#cancel').click()
     assert.equal((await (await cancelled).json()).status,'cancelled')
     await $('#home').waitFor()
   }else{
     const responses=[]
     page.on('response',response=>{if(response.url()===api&&response.ok())responses.push(response)})
     const ready=page.waitForResponse(r=>r.url()===api&&r.request().method()==='GET')
     if(existing)await page.goto(address,{waitUntil:'domcontentloaded'})
     else await page.reload({waitUntil:'domcontentloaded'})
     const status=await ready
     assert(status.ok(),'Job read HTTP '+status.status())
     const first=await status.json()
     assert.equal(first.id,jobId)
     if(['queued','running'].includes(first.status)){
       assert.equal(await $('#runSteps li').count(),7)
       await capture('progress')
     }
     await $('#runTitle').waitFor({timeout:1800000})
     const latest=await responses.at(-1).json()
     const text=await $('#runReport').innerText()
     assert.equal(latest.status,'done',text.slice(0,320))
     assert.equal(await $('#runTitle').innerText(),latest.name)
     assert.equal(await $('.runReports li').count(),latest.reports.length)
     if(latest.timings&&Object.keys(latest.timings).length===7){
       await $('.runTimings summary').click()
       assert.equal(await $('.runTimings li:visible').count(),7)
       await capture('timings')
       await $('.runTimings summary').click()
       await page.evaluate(()=>window.scrollTo(0,0))
     }
     if(latest.summary){
       const summary=latest.summary,value=summary.score
       assert(text.includes(Number.isFinite(value)?value.toFixed(3).replace('.',','):'Индекс не рассчитан'))
       assert.equal(await $('.runItems article').count(),summary.items.length)
       const counts=await $('.runColumns section:first-child dd').evaluateAll(els=>els.map(e=>+e.firstChild.nodeValue))
       assert.deepEqual(counts.slice(0,3),[summary.confirmed,summary.conflicts,summary.declarations])
       assert.equal(counts.slice(3).reduce((a,b)=>a+b,0),summary.open)
       assert.equal(counts.reduce((a,b)=>a+b,0),summary.claims)
       if(summary.confirmed_tables){
         assert(text.includes('Независимого подтверждения'))
         assert(await $('.runItems a').filter({hasText:'Источник проверки'}).count()>0)
         await $('.runItems details summary').first().click()
         await capture('evidence')
         await $('.runItems details summary').first().click()
       }
       const complete=await $('#runReport').textContent()
       for(const warning of latest.warnings||[])assert(complete.includes(warning))
       if(Number.isFinite(latest.elapsed))assert(text.includes('Время проверки'))
       if(Number.isFinite(summary.searches))assert(text.includes(summary.searches+' поисков'))
       if(Number.isFinite(summary.documents))assert(text.includes(summary.documents+' прочитан'))
       console.log(label,'claims',summary.claims,'reviewed',summary.reviewed,'score',summary.score)
     }
     await capture('result')
     await capture('full',true)
     if(!mobile)for(const link of ['workbook','download']){
       const selector='.runDownloads [href$="/'+link+'"]'
       const download=page.waitForEvent('download')
       await $(selector).click()
       const file=await download
       assert.equal(file.url(),api+'/'+link)
       assert.equal(await file.failure(),null)
       const targetPath=await file.path()
       execFileSync('python3',['-B','-c',[
         'import sys, zipfile',
         'with zipfile.ZipFile(sys.argv[1]) as archive:',
         '    assert archive.namelist() and archive.testzip() is None',
         "    if sys.argv[2] == 'workbook': assert 'xl/workbook.xml' in archive.namelist()"
       ].join('\n'),targetPath,link])
       console.log(link,fs.statSync(targetPath).size,'bytes')
     }
     await $('#runHome').click()
     await $('#home').waitFor()
   }
   assert.equal(posts.length,existing?0:1)
   assert.deepEqual(errors,[])
   console.log('PASS',label,mode||'result',posts.length,'POST')
 }finally{await browser.close()}
}
;(async()=>{
 await verify(chromium,1440,900)
 if(existing)await verify(webkit,320,640)
})().catch(error=>{console.error(error);process.exitCode=1})
