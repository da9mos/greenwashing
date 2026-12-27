const scoreRows=require('./factors.cjs').snapshot().rows.filter(r=>r.score!==null)
const indexByCode=Object.fromEntries(scoreRows.map(r=>[r.code,r.score]))
// Hold the real HTML immediately after the search script, before the job UI exists.
const fs=require('node:fs'), path=require('node:path'), http=require('node:http')
const {chromium}=require('playwright'), assert=require('node:assert/strict')
const {checkProgress,checkWelcome,checkGuide,jumpToScene}=require('./verify.cjs')
const {mockRun}=require('./test-run.cjs')
const dir=process.argv[2]||path.join(__dirname,'dist')
const read=name=>fs.readFileSync(path.join(dir,name))
const html=read('index.html').toString()
function endOfScript(mark){
 const offset=html.indexOf(mark)
 const end=html.indexOf('</script>',offset)
 assert(offset>0 && end>offset,'Missing script ending at '+mark)
 return end+'</script>'.length
}
const first=endOfScript('submit-ready'), cut=endOfScript('search-ready')
assert(first<cut && first<html.indexOf('id="companies"') && html.indexOf('id="pending"')>cut)
const assets=new Set(html.match(/(?:report|marks|library|guide)-[a-f0-9]{12}\.js/g))
const report=[...assets].find(k=>k.startsWith('report-'))
assert.deepEqual([...assets].map(name=>name.split('-')[0]).sort(),['guide','library','marks','report'])
for(const name of assets)assert(fs.statSync(path.join(dir,name)).size>0,'Missing bundle '+name)
assert.doesNotMatch(html,/<(?:canvas|audio|video|iframe)\b|\.mp4\b/i)
const extra=/^(?:(?:art|covers)\/[\w.-]+\.webp|fonts\/[\w.-]+\.woff2|reports\/[A-Z]{4}-20\d\d-(?:our|eo|io|go)\.pdf)$/
const mime={js:'application/javascript; charset=utf-8',webp:'image/webp',woff2:'font/woff2',pdf:'application/pdf'}

async function early(browser,method) {
 let release, resume, fetches=0, guideFetches=0
 const earliest=method==='before-catalogue'||method==='before-guide'
 const server=http.createServer((req,res)=>{
   const name=req.url.split('?')[0].slice(1)
   if(assets.has(name)||extra.test(name)){
     if(!fs.existsSync(path.join(dir,name)))return res.writeHead(404).end()
     if(name===report)fetches++
     if(name.startsWith('guide-'))guideFetches++
     return res.writeHead(200,{'Content-Type':mime[name.split('.').pop()]}).end(read(name))
   }
   if(req.url!=='/')return res.writeHead(404).end()
   res.writeHead(200,{'Content-Type':'text/html; charset=utf-8'})
   if(earliest){
     res.write(html.slice(0,first))
     resume=()=>res.write(html.slice(first,cut))
   }else res.write(html.slice(0,cut))
   release=()=>{res.end(html.slice(cut));release=null}
 })
 const page=await browser.newPage({viewport:{width:390,height:844},isMobile:true,hasTouch:true})
 const job=await mockRun(page)
 const errors=[]
 page.on('pageerror',e=>errors.push(e.message))
 page.on('response',r=>{if(r.status()>=400)errors.push(r.status()+' '+r.url())})
 page.on('request',r=>{if(!r.url().includes('/api/run')&&(r.method()!=='GET'||r.resourceType()==='media'))errors.push(r.method()+' '+r.url())})
 page.setDefaultTimeout(14500)
 const $=s=>page.locator(s)
 try{
   await new Promise((resolve,reject)=>server.once('error',reject).listen(0,'127.0.0.1',resolve))
   const url='http://127.0.0.1:'+server.address().port+'/'
   const resp=await page.goto(url,{waitUntil:'commit'})
   assert.equal(resp.status(),200)
   if(earliest){
     await page.waitForFunction(()=>performance.getEntriesByName('submit-ready').length)
     assert.equal(await $('#companies').count(),0)
     await checkWelcome(page)
     await $('#welcome').tap()
     assert(await $('#welcome').isVisible())
     await $('#welcome').waitFor({state:'hidden'})
     if(method==='before-guide'){
       assert.equal(await $('#how').count(),0)
       assert.equal(guideFetches,0)
     }else{
       await $('#q').fill('Северсталь')
       await $('.primary').tap()
       assert.match(await $('#hint').innerText(),/Открываем/)
     }
     assert.equal(fetches,0)
     resume()
   }
   await page.waitForFunction(()=>performance.getEntriesByName('search-ready').length)
   assert.equal(await $('#pending').count(),0)
   assert.equal(await $('.co').count(),30)
   if(method==='before-guide'){
     assert.equal(await $('#guide').count(),0)
     await $('#how').tap()
     assert.equal(guideFetches,0)
     release()
     await checkGuide(page)
     await jumpToScene(page,6,true)
     assert.equal(guideFetches,1)
     assert.equal(fetches,0)
     await $('#topSearch').tap()
     await page.waitForFunction(()=>scrollY<2)
     assert.deepEqual(errors,[])
     console.log('PASS early guide tap, eight scenes, one guide request, no report')
     return
   }
   if(!earliest){
     await $('#welcome').waitFor({state:'hidden'})
     assert.equal(fetches,0)
     await $('#q').fill('Севе')
     assert.equal(await $('#matches [role=option]:visible').count(),1)
     assert.equal(await $('#matches [role=option]').innerText(),'Северсталь')
     if(method==='enter')await $('#q').fill('ПАО «Северсталь»')
     if(method==='enter')await $('#q').press('Enter')
     else await $('#matches [role=option]').tap()
   }
   assert.equal(fetches,0)
   assert.deepEqual(job.names,[])
   assert.match(await $('#hint').innerText(),/Открываем/)
   assert.equal(await $('#pending').count(),0)
   assert.equal(await page.evaluate(()=>document.readyState),'loading')
   release()
   await $('#progress').waitFor()
   assert.equal(await $('canvas,video,audio,iframe').count(),0)
   await $('#pending[data-step]').waitFor()
   assert.equal(await $('#pendingCompany span').innerText(),'Северсталь')
   await $('#prior').waitFor()
   await page.waitForURL('**/#run/*')
   assert.deepEqual(job.names,['Северсталь'])
   assert.deepEqual(job.errors,[])
   await $('#prior').tap()
   await $('#pending:not(.liveRun)').waitFor()
   await checkProgress(page)
   await $('#score').waitFor()
   assert.equal(await $('#score').innerText(),indexByCode.CHMF)
   assert.equal(await $('#progress').evaluate(el=>el.value),100)
   assert.equal(fetches,1)
   assert.equal(page.url(),url+'#CHMF')
   await $('#again').tap()
   await $('#q').waitFor()
   assert.equal(page.url(),url)
   assert.deepEqual(errors,[])
   console.log('PASS early',method,'before HTML end, one job, archive, seven stages, index, back')
 }finally{
   release?.()
   await page.close()
   server.close()
   server.closeAllConnections?.()
 }
}
;(async()=>{
 const browser=await chromium.launch()
 try{
   const runs=await Promise.allSettled(['enter','suggestion','before-catalogue','before-guide'].map(m=>early(browser,m)))
   for(const r of runs)if(r.status==='rejected')throw r.reason
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
