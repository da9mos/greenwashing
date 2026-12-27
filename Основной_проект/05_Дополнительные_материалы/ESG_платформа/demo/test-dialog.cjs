const scoreRows=require('./factors.cjs').snapshot().rows.filter(r=>r.score!==null)
const indexByCode=Object.fromEntries(scoreRows.map(r=>[r.code,r.score]))
// Change the viewport and test the same route that a shared report link uses.
const {simulateChatOutage,answered}=require('./verify.cjs')
const {chromium,webkit}=require('playwright')
const assert=require('node:assert/strict')
const path=require('node:path'),fs=require('node:fs')
const base=process.argv[2]||'http://127.0.0.1:19687/'
const out=process.argv[3]||path.join(process.cwd(),'screens')
fs.mkdirSync(out,{recursive:true})
async function run(browser,prefix,width,height){
 const mobile=width<800
 const page=await browser.newPage({viewport:{width,height},isMobile:mobile,hasTouch:mobile,locale:'ru-RU',serviceWorkers:'block'})
 const label=prefix+width, $=x=>page.locator(x)
 const click=x=>typeof x==='string'?click($(x)):mobile?x.tap():x.click()
 await simulateChatOutage(page)
 const errors=[]
 page.on('pageerror',e=>errors.push(e.message))
 page.setDefaultTimeout(15500)
 async function shot(name){
   await page.waitForTimeout(500)
   await page.screenshot({path:path.join(out,label+'-'+name+'.png')})
   for(const selector of ['#chatPage:not([hidden]) #chatWindow','#askForm:visible','#messages:visible','#catalogue-filters:visible','#answerMode:visible']){
    const overflow=await $(selector).evaluateAll(els=>els.some(e=>e.scrollWidth>e.clientWidth+2))
    assert(!overflow,label+' overflow '+selector+' '+name)
   }
   for(const el of ['#question:visible','#submitQ:visible']){
     if(!await $(el).count())continue
     const r=await $(el).boundingBox()
     assert(r.y>0&&r.y+r.height<=page.viewportSize().height+1&&r.x>0&&r.x+r.width<=width,label+' clipped '+name+' '+el)
   }
 }
 async function send(question){
   await $('#question').fill(question)
   await click('#submitQ')
   await answered(page)
 }
 async function backFromPDF(n){
   await $('#sheet').waitFor()
   assert.equal(await $('#pageNumber').inputValue(),String(n))
   assert.equal(await $('#readerBack').getAttribute('aria-label'),'К чату')
   await click('#readerBack')
   await $('#chatPage:not([hidden]) #chatWindow').waitFor()
   assert.equal(page.url(),base+'chat.html#CHMF')
 }
 try{
   const response=await page.goto(base+'?v=6#chat/CHMF',{waitUntil:'domcontentloaded'})
   assert(response.ok())
   await $('#chatPage:not([hidden]) #chatWindow').waitFor()
   await page.waitForFunction(()=>[...document.querySelectorAll('.chatBooks img')].every(i=>i.complete&&i.naturalWidth>0))
   await page.waitForTimeout(700)
   assert.equal(await $('.chatScore b').innerText(),indexByCode.CHMF)
   assert(!await $('.plush').getAttribute('src'),'premature main image')
   assert.equal(page.url(),base+'chat.html#CHMF')
   assert.equal(await $('#chatWindow').evaluate(el=>el.closest('dialog')===null),true)
   await shot('start')
   await click($('.chatBooks a').last())
   await backFromPDF(1)
   await click($('#prompts button').first())
   await answered(page)
   assert.match(await $('.answerOrigin').innerText(),/Готовый расчёт/)
   assert.equal(await $('.chatData:visible').count(),0)
   await click('.answerActions button[aria-expanded]')
   assert.equal(await $('.chatData:visible .chatBar').count(),5)
   assert.equal(await $('.plotTotal b').innerText(),indexByCode.CHMF)
   await shot('index')
   await click('#answerMode button:nth-child(2)')
   await send('Как проверили это заявление?')
   const last=$('.theirs').last()
   await last.locator('.chatData:visible').waitFor()
   assert.match(await last.innerText(),/0,59/)
   const target=last.locator('a[href="#pdf/CHMF-2025-io/90"]')
   await shot('case')
   const position=await $('#messages').evaluate(el=>el.scrollTop)
   await click(target)
   await backFromPDF(90)
   assert.equal(await $('.mine').count(),2)
   assert.equal(await $('#answerMode [aria-pressed=true]').innerText(),'С разбором')
   assert(Math.abs(await $('#messages').evaluate(el=>el.scrollTop)-position)<3,'lost scroll '+label)
   await send('Какая завтра погода?')
   assert.match(await $('#refusal').innerText(),/только/)
   assert.equal(await $('.mine').count(),2)
   await page.setViewportSize({width,height:385})
   await $('#question').focus()
   await shot('short')
   await page.setViewportSize({width,height})
   await click('#chatBack')
   await $('#report:visible').waitFor()
   assert.equal(new URL(page.url()).hash,'#CHMF')
   assert(!new URL(page.url()).pathname.endsWith('/chat.html'))
   await click('.talk')
   await $('#chatPage:visible').waitFor()
   assert.equal(page.url(),base+'chat.html#CHMF')
   assert.equal(await $('dialog[open]').count(),0)
   assert.equal(await $('#report').isVisible(),false)
   assert.equal(await $('.mine').count(),2)
   await page.goBack()
   await $('#report:visible').waitFor()
   assert.equal(await $('#pending').isVisible(),false)
   await page.goForward()
   await $('#chatPage:visible').waitFor()
   assert.equal(await $('.mine').count(),2)
   await click('#chatBack')
   await $('#report:visible').waitFor()
   await click('#again')
   await page.waitForFunction(()=>document.querySelector('.plush').naturalWidth>0)
   await click('#down')
   await page.waitForTimeout(950)
   const filter=$('#catalogue-filters button')
   for(const [n,count] of [[1,scoreRows.length],[2,30-scoreRows.length],[0,30]]){
     await click(filter.nth(n))
     assert.equal(await $('.co:visible').count(),count)
     if(n===1){
       assert.equal(await $('.co:visible .unscored').count(),0)
       assert.deepEqual(await $('#companies.riskList b').allInnerTexts(),scoreRows.map(r=>r.score))
       await shot('rated')
       await click('.co[data-code=CHMF]')
       await click('#profileBack')
       await $('#catalogue-title').waitFor()
       assert.equal(await $('.co:visible').count(),scoreRows.length)
     }
   }
   await shot('all')
   assert.deepEqual(errors,[])
   console.log('PASS',label,'direct, covers, both modes, reader 1/90, return, refusal, filters')
 }catch(e){
   console.log('FAIL',label,page.url(),errors)
   await page.screenshot({path:path.join(out,label+'-error.png')})
   throw e
 }finally{await page.close()}
}
;(async()=>{
 for(const [engine,prefix,viewports] of [[chromium,'cr',[[1440,900],[390,844],[320,568],[768,1024]]],[webkit,'wk',[[375,667],[1280,760]]]]){
   const browser=await engine.launch()
   try{
     const results=await Promise.allSettled(viewports.map(([w,h])=>run(browser,prefix,w,h)))
     for(const result of results)if(result.status==='rejected'){console.error(result.reason);process.exitCode=1}
   }finally{await browser.close()}
 }
})().catch(e=>{console.error(e);process.exitCode=1})
