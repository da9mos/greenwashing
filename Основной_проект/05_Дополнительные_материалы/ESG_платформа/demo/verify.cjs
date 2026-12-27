// Run with node verify.cjs [base URL] [screenshot folder] [full|small|safari].
// Exercise the form with an isolated job fixture, then browse the published catalogue.
const {chromium,webkit}=require('playwright')
const assert=require('node:assert/strict')
const fs=require('node:fs'), path=require('node:path')
const directory=require('./catalogue/companies.json')
const {mockRun}=require('./test-run.cjs')
const base=process.argv[2]||'http://127.0.0.1:19687/'
const out=process.argv[3]||path.resolve(__dirname,'../.impeccable/review')
const suite=process.argv[4]||'full'
const profiles=require('./catalogue/profiles.json')
const summary=require('./factors.cjs').snapshot()
const scores=Object.fromEntries(summary.rows.map(r=>[r.code,r.score]))
const errors=[]
const norm=str=>str.replace(/\s+/g,' ').trim()

// Also used by the live, offline, entry-stream and source-link checks.
// A progress percentage can straddle a stage or a countdown boundary.
// Check that all three readings admit at least one common millisecond.
const stages=['Поиск отчётов','Разбор документов','Выделение заявлений','Проверка фактов','Сводка по годам','Контроль качества','Расчёт индекса']
const duration=3850,msPerPercent=duration/100
function assertTick(tick,i){
 assert.equal(tick.stage,String(i))
 assert.equal(tick.label,'Этап '+i)
 assert.equal(tick.title,stages[i])
 assert.match(tick.time,/^Осталось 00:0[0-8]$/)
 const seconds=Number(tick.time.slice(-2))
 assert(Number.isInteger(tick.value)&&tick.value>=0&&tick.value<=100)
 assert.equal(tick.percent,tick.value+'%')
 const first=Math.max(Math.ceil(i*duration/stages.length),tick.value*msPerPercent,duration-seconds*1000)
 const until=Math.min(i===stages.length-1?duration+1:Math.ceil((i+1)*duration/stages.length),(tick.value+1)*msPerPercent,duration-(seconds-1)*1000)
 assert(first<until,'Inconsistent stage, countdown and progress: '+JSON.stringify(tick))
}

async function checkProgress(page,onTick){
 const ticks=[]
 for(let i=0;i<stages.length;i++){
   // Read in a single browser task, including the stage label and title.
   const handle=await page.waitForFunction(n=>{
     const el=document.querySelector('#pending')
     if(!el||el.hidden||!el.querySelector('#currentStep b')||Number(el.dataset.step)<n)return false
     return {
       stage:el.dataset.step,label:el.querySelector('#currentStep b').textContent,
       title:el.querySelector('#currentStep span')?.lastChild.textContent,
       time:el.querySelector('#time').textContent,value:el.querySelector('#progress').value,
       percent:el.querySelector('#pct').textContent,now:performance.now()
     }
   },i,{timeout:4500})
   const tick=await handle.jsonValue()
   await handle.dispose()
   assertTick(tick,i)
   if(i)assert(tick.value>ticks[i-1].value&&tick.time<=ticks[i-1].time,'Progress reversed')
   ticks.push(tick)
   if(onTick)await onTick(i)
 }
 const end=await page.waitForFunction(()=>{
   const bar=document.querySelector('#progress')
   return bar?.value===100&&{time:document.querySelector('#time').textContent,percent:document.querySelector('#pct').textContent,now:performance.now()}
 },null,{timeout:4500})
 const final=await end.jsonValue()
 await end.dispose()
 assert.equal(final.percent,'100%')
 assert.equal(final.time,'Осталось 00:00')
 // Compare the real clock with the observed first percentage, not navigation time.
 const measured=final.now-ticks[0].now+ticks[0].value*msPerPercent
 assert(Math.abs(measured-duration)<1000,'Unexpected countdown duration, got '+Math.round(measured)+' ms')
 return ticks
}

async function checkHero(page){
 const img=page.locator('.hero .environment.ready img.plush')
 await img.waitFor({state:'visible',timeout:15000})
 await img.evaluate(el=>el.decode())
 await page.waitForFunction(()=>Number(getComputedStyle(document.querySelector('.letter.e')).opacity)>.98)
 assert.match(await img.getAttribute('src'),/plush-esg(-x?s)?\.webp$/)
 assert.equal(await page.locator('.environment .letter').count(),3)
 assert.equal(await page.locator('#examples,.scan,.heartLens,#welcome img,.hero .lead,.skipIntro,#skipRun').count(),0)
 assert(await page.locator('#search').evaluate(el=>Math.abs(el.getBoundingClientRect().left*2+el.offsetWidth-innerWidth)<2))
 assert.equal(await page.locator('.hero .claims-entry').count(),0)
 assert.equal(await page.locator('header nav,header button').count(),0)
 assert.equal(await page.locator('.catalogue .claims-entry').getAttribute('href'),'claims.html')
}

async function checkWelcome(page){
 const intro=page.locator('#welcome')
 await intro.waitFor({state:'visible'})
 const text=norm(await intro.textContent())
 assert.match(text,/Добро пожаловать/)
 assert.match(text,/Детектор гринвошинга/)
}

const guideScene=i=>'#guide article.scene[data-scene="'+i+'"]'
async function openGuide(page,mobile,trigger='#how'){
 const how=page.locator(trigger)
 if(mobile)await how.tap()
 else await how.click()
 await checkGuide(page)
}
async function checkGuide(page){
 await page.waitForFunction(()=>{
   const title=document.querySelector('#guideTitle')
   if(!title||document.querySelectorAll('#guide article.scene[data-scene]').length!==8)return false
   const b=title.getBoundingClientRect()
   return scrollY>0&&b.bottom>0&&b.top<innerHeight
 },null,{timeout:10000})
 assert.deepEqual(await page.locator('#guide article.scene').evaluateAll(els=>els.map(el=>el.dataset.scene)),['0','1','2','3','4','5','6','7'])
 assert.equal(await page.locator('#guide details.methodRow>summary').count(),8)
 assert.equal(await page.locator('#guide [data-jump]').count(),8)
 assert.equal(await page.locator('#guide #topSearch').count(),1)
}
async function jumpToScene(page,i,mobile){
 const button=page.locator('#guide [data-jump="'+i+'"]')
 if(mobile)await button.tap()
 else await button.click()
 const selector=guideScene(i)
 // Playwright's "visible" includes off-screen elements. Require the requested
 // scene, not a neighbour, across the middle of the viewport after scrolling.
 await page.waitForFunction(async s=>{
   const el=document.querySelector(s)
   if(!el)return false
   const before=el.getBoundingClientRect()
   if(before.top>innerHeight/2||before.bottom<innerHeight/2)return false
   await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))
   return Math.abs(el.getBoundingClientRect().top-before.top)<1
 },selector,{timeout:6000})
 const scene=page.locator(selector)
 assert.equal(await scene.locator('details.methodRow>summary').count(),1)
 return scene
}

// Never spend live API quota in the layout and fallback regression suite.
// test-ai.cjs covers successful model responses separately.
async function simulateChatOutage(page){
 await page.route('**/api/chat',route=>{
   const body=route.request().postDataJSON()
   const status=/погод/i.test(body.question)?'unrelated':'unavailable'
   return route.fulfill({json:{status}})
 })
}
async function answered(page){
 await page.locator('#chatWindow:not([aria-busy])').waitFor()
}
function checkCoverage(text){
 const summary=JSON.parse(fs.readFileSync(path.resolve(__dirname,'../../../04_Итоги_проверки/Реестры/Сводка.json'),'utf8'))
 const normalized=text.replace(/(\d)\s+(?=\d)/g,'$1')
 for(const phrase of [summary.claims+' заявлен',summary.reports+' отчёт',
     summary.interyear_comparisons+' межгодовых сопоставлений',
     Object.values(summary.goals).reduce((a,b)=>a+b,0)+' цел',summary.event_candidates+' существенных внешних событий']){
   assert(normalized.includes(phrase),'Missing coverage: '+phrase)
 }
}
module.exports={checkCoverage,simulateChatOutage,answered,assertTick,checkProgress,checkWelcome,checkHero,openGuide,checkGuide,jumpToScene,guideScene}

async function walk(browser,width,height,engine='cr',code='CHMF'){
 const label=engine+width, mobile=width<700
 const context=await browser.newContext({serviceWorkers:'block',viewport:{width,height},isMobile:mobile,hasTouch:mobile,deviceScaleFactor:1,locale:'ru-RU'})
 const page=await context.newPage()
 await simulateChatOutage(page)
 const job=await mockRun(page)
 const failures=[]
 page.on('pageerror',e=>failures.push(e.message))
 page.on('response',r=>{if(r.status()>=400)failures.push(r.status()+' '+r.url())})
 page.on('request',r=>{if(r.method()==='POST'&&r.url()===base+'api/chat'||r.url().startsWith(base+'api/run'))return;if(r.method()!=='GET'||r.resourceType()==='media'||r.url().includes('/api/'))failures.push(r.method()+' '+r.url())})
 page.setDefaultTimeout(8500)
 const $=s=>page.locator(s)
 const act=loc=>mobile?loc.tap():loc.click()
 const click=s=>act($(s))
 const wait=s=>$(s).waitFor({state:'visible'})
 const shot=async(name,fullPage=true)=>{
   await page.waitForTimeout(110)
   assert.equal(await $('audio,video,canvas,iframe').count(),0)
   const over=await page.evaluate(()=>document.documentElement.scrollWidth-innerWidth)
   assert(over<=1,name+' overflows by '+over+' px')
   await page.screenshot({path:path.join(out,label+'-'+name+'.png'),fullPage,animations:'disabled'})
 }
 const fit=async selector=>{
   const box=await $(selector).boundingBox()
   const viewport=page.viewportSize()
   assert(box && box.x>=-1 && box.x+box.width<=viewport.width+1 && box.y>=-1 && box.y+box.height<=viewport.height+1,selector+' outside viewport: '+JSON.stringify(box))
 }
 const toTop=async()=>{
   await page.evaluate(()=>window.scrollTo({top:0,left:0,behavior:'instant'}))
   await page.waitForFunction(()=>scrollY<2)
 }
 const profile=async key=>{
   const company=directory.find(c=>c.code===key)
   await click('#companies .co[data-code='+key+']')
   await wait('#company #profileTitle')
   await wait('#company #checkCompany')
   await $('#company .bookCard a.readBook').first().waitFor()
   assert.equal(new URL(page.url()).hash,'#company/'+key)
   assert.equal(await $('#profileTitle').innerText(),company.name)
   assert(norm(await $('#company').innerText()).includes(norm(profiles[key].about)))
   assert.equal(await $('#company .reason').isVisible(),false)
   assert.equal(await $('#how').isVisible(),false)
 }
 const backToList=async code=>{
   await click('#profileBack')
   await wait('#home')
   assert.equal(page.url(),base)
   assert.equal(await $('#companies .co:visible').count(),30)
   await page.waitForFunction(key=>{
     const card=document.querySelector('#companies .co[data-code="'+key+'"]')
     if(!card)return false
     const box=card.getBoundingClientRect()
     return box.bottom>0 && box.top<innerHeight
   },code)
 }
 const reader=async()=>{
   const id='CHMF-2025-io'
   const card=$('#company .bookCard').filter({has:$('a.readBook[href$="#pdf/'+id+'/1"]')})
   assert.equal(await card.count(),1)
   const pdf=new URL('reports/'+id+'.pdf',base)
   assert.equal(await card.locator('a.original').evaluate(a=>a.href),pdf.href)
   await act(card.locator('a.readBook'))
   await wait('#reader')
   const pageAt=async (n,hd=false)=>{
     // A cover may be visible first. Only count a decoded page in the matching document.
     const src=new URL('pages/'+id+'/'+n+(hd?'-hd':'')+'.webp',base).href
     await page.waitForFunction(src=>{
       const img=document.querySelector('#sheet')
       return !!(img && !img.hidden && img.complete && img.naturalWidth && img.naturalHeight && img.currentSrc===src)
     },src,{timeout:22000})
     await $('#sheet').evaluate(img=>img.decode())
     assert.equal(new URL(page.url()).hash,'#pdf/'+id+'/'+n)
     assert.equal(await $('#pageNumber').inputValue(),String(n))
     assert.equal(await $('#openPdf').evaluate(a=>a.href),pdf.href+'#page='+n)
     assert.equal(await $('#prevPage').isDisabled(),n===1)
     assert.equal(await $('#pageError').isVisible(),false)
     assert.equal(await $('#how').isVisible(),false)
   }
   await pageAt(1)
   for(const id of ['#openPdf','#downloadPdf']){
     const dest=new URL(await $(id).evaluate(a=>a.href))
     dest.hash=''
     assert.equal(dest.href,pdf.href)
   }
   assert.equal(await $('#openPdf').getAttribute('target'),'_blank')
   assert(await $('#downloadPdf').evaluate(a=>a.hasAttribute('download')))
   await shot('reader',false)
   await click('#nextPage')
   await pageAt(2)
   await click('#prevPage')
   await pageAt(1)
   await $('#pageNumber').fill('3')
   await $('#pageNumber').press('Enter')
   await pageAt(3)
   const before=(await $('#sheet').boundingBox()).width
   await click('#zoomIn')
   await page.waitForFunction(w=>document.querySelector('#sheet').getBoundingClientRect().width>w+1,before)
   await pageAt(3,true)
   assert.equal(await $('#zoomFit').innerText(),'150%')
   await shot('zoom',false)
   await click('#zoomOut')
   await page.waitForFunction(w=>document.querySelector('#sheet').getBoundingClientRect().width<=w+1,before)
   assert.equal(await $('#zoomFit').innerText(),'100%')
   await click('#readerBack')
   await wait('#company #profileTitle')
   assert.equal(new URL(page.url()).hash,'#company/CHMF')
   assert.equal(await $('#profileTitle').innerText(),'Северсталь')
 }
 const chatClose=async()=>{await click('#chatBack');await wait('#report')}
 const send=async (text,byButton=false)=>{
   await $('#question').fill(text)
   assert(await $('#submitQ').isEnabled())
   if(byButton)await click('#submitQ')
   else await $('#question').press('Enter')
   await answered(page)
 }
 const last=async()=>{await answered(page);return norm(await $('#messages .theirs p').last().innerText())}
 try{
   const r=await page.goto(base,{waitUntil:'domcontentloaded'})
   assert.equal(r.status(),200)
   await wait('#q')
   assert.equal(await $('canvas,video,audio,iframe').count(),0)
   if(suite==='full'&&engine==='cr'&&width===390){
     await checkWelcome(page)
     assert.equal(await $('.skipIntro').count(),0)
     await $('#welcome').tap()
     await page.keyboard.press('Escape')
     await page.mouse.wheel(0,480)
     await page.waitForTimeout(100)
     assert.equal(await page.evaluate(()=>scrollY),0)
     assert(await $('#welcome').isVisible())
     const start=await $('#welcome').evaluate(el=>Math.min(...el.getAnimations({subtree:true}).map(a=>a.startTime).filter(Number.isFinite)))
     assert(Number.isFinite(start),'Missing welcome animation')
     await $('#welcome').waitFor({state:'hidden'})
     const elapsed=(await page.evaluate(()=>performance.now()))-start
     assert(elapsed>=1450&&elapsed<3000,'Welcome was visible for '+Math.round(elapsed)+' ms')
   }else await page.keyboard.press('Escape')
   await $('#welcome').waitFor({state:'hidden'})
   await checkHero(page)
   const sizes=await page.evaluate(()=>['body','.hero h1','.catalogue h2','#q'].map(s=>parseFloat(getComputedStyle(document.querySelector(s)).fontSize)))
   assert(sizes[1]>=sizes[0]*1.5&&sizes[2]>=sizes[0]*1.25&&sizes[3]>=16,'font sizes '+sizes)
   await fit('#q')
   await fit('#search .primary')
   await shot('home',false)
   if(suite!=='small'){
     await openGuide(page,mobile)
     assert.equal(await $('#guide a[href="#CHMF"]').first().evaluate(a=>a.closest('article.scene')?.dataset.scene),'7')
     for(let i=0;i<8;i++){
       const scene=await jumpToScene(page,i,mobile)
       const item=scene.locator('details.methodRow'),summary=item.locator('summary')
       if(!await item.evaluate(d=>d.open))await act(summary)
       assert(await item.evaluate(d=>d.open))
       const title=norm(await summary.innerText())
       assert(title.length>0)
       assert(norm(await item.innerText()).length>title.length+20,title+' has no explanation')
       const text=norm(await scene.innerText())
       if(i===0){
         assert.match(text,/\b92\b/)
         assert.match(text,/\b30\b/)
       }
       if(i===6){
         for(const n of ['0,48','0,59',scores.CHMF])assert(text.includes(n),'Missing '+n+' in '+text)
         for(const hash of ['#pdf/CHMF-2023-our/66','#pdf/CHMF-2025-io/90']){
           assert(await scene.locator('a[href="'+hash+'"]').first().isVisible(),'Missing '+hash)
         }
       }
       if(i===7){
         checkCoverage(text)
         assert(await scene.locator('a[href="claims.html"]').isVisible())
         assert(await scene.locator('a[href="#CHMF"]').first().isVisible())
       }
       if([0,6,7].includes(i)||(engine==='cr'&&[390,1440].includes(width)))await shot(i?'method-'+i:'method',false)
       await act(summary)
       assert.equal(await item.evaluate(d=>d.open),false)
     }
     await fit('#topSearch')
     await click('#topSearch')
     await page.waitForFunction(()=>scrollY<2)
   }else{
     // In the light version marks load only on search or near the catalogue.
     await click('#down')
     await page.waitForFunction(()=>{
       const b=document.querySelector('#catalogue-title').getBoundingClientRect()
       return b.top>=0&&b.top<innerHeight/3
     })
   }
   await page.waitForFunction(()=>document.querySelectorAll('#symbols symbol').length===30)
   const cards=await $('#companies .co').evaluateAll(items=>items.map(c=>({
     code:c.dataset.code,profile:c.getAttribute('href'),label:c.getAttribute('aria-label'),unscored:!!c.querySelector('.unscored'),
     href:c.querySelector('use').getAttribute('href'),icon:c.querySelector('use').getBBox().width,
     height:c.getBoundingClientRect().height
   })))
   assert.equal(cards.length,30)
   assert.equal(new Set(cards.map(c=>c.code)).size,30)
   assert.equal(cards.filter(c=>c.unscored).length,30-summary.count)
   for(const c of cards){
     const ref=directory.find(x=>x.code===c.code)
     assert.equal(c.label,ref.name+(c.unscored?', без индекса':''))
     assert.equal(c.profile,'#company/'+c.code)
     assert.equal(c.href,'#logo'+c.code)
     assert(c.icon>0&&c.height>=44,'Missing mark or small touch target '+c.code)
   }
   if(suite==='small'){
     await shot('catalogue',false)
     if([360,768,1280].includes(width)){
       await openGuide(page,mobile,'#moreGuide')
       await jumpToScene(page,7,mobile)
       await fit('#topSearch')
       await shot('method-end',false)
     }
     assert.deepEqual(failures,[])
     console.log('PASS',label,'hero, 30 logos, coverage, font sizes',sizes.join('/'))
     return
   }
   await click('#search .primary')
   assert.match(await $('#hint').innerText(),/Введите/)
   assert.equal(await $('#q').getAttribute('aria-invalid'),'true')
   await $('#q').fill('123')
   await $('#q').press('Enter')
   assert.match(await $('#hint').innerText(),/ИНН/)
   await shot('empty',false)
   await click('#reset')
   assert.equal(await $('#q').inputValue(),'')
   await $('#q').fill('Севе')
   assert.equal(await $('#matches [role=option]:visible').count(),1)
   assert.equal(await $('#q').getAttribute('aria-expanded'),'true')
   await shot('suggestion',false)
   if(mobile)await click('#matches [role=option]')
   else{
     await $('#q').press('ArrowDown')
     assert.equal(await $('#q').getAttribute('aria-activedescendant'),'choice-0')
     assert.equal(await $('#matches [aria-selected=true]').innerText(),'Северсталь')
     await $('#q').press('Enter')
   }
   await wait('#progress')
   assert.equal(await $('#pendingCompany span').innerText(),'Северсталь')
   await click('#cancel')
   await wait('#home')
   assert.deepEqual(job.names,['Северсталь'])
   assert.equal(job.cancels,1)
   assert.deepEqual(job.errors,[])
   assert.equal(await $('#q').inputValue(),'')
   await click('#down')
   await page.waitForFunction(()=>document.getElementById('catalogue-title').getBoundingClientRect().top<innerHeight/2)
   await page.waitForTimeout(320)
   await shot('catalogue',false)
   await profile('SHLZ')
   assert.equal(await $('#company .bookCard').count(),2)
   await shot('profile',false)
   await click('#checkCompany')
   await wait('#company .reason')
   assert.match(await $('#company .reason').innerText(),/Индекс\s+не\s+рассчитан/)
   assert.equal(await $('#company .bookCard .original').count(),2)
   assert.equal(await $('#score').count(),0)
   await shot('unscored')
   await backToList('SHLZ')
   if(code==='CHMF'){
     await profile(code)
     assert.equal(await $('#company .bookCard').count(),3)
     await shot('books')
     await reader()
     await backToList(code)
   }
   await toTop()
   const name=directory.find(x=>x.code===code).name
   await profile(code)
   await click('#checkCompany')
   await wait('#progress')
   assert.equal(await $('#how').isVisible(),false)
   const t0=Date.now()
   assert.equal(await $('#pendingCompany span').innerText(),name)
   assert.equal(page.url(),base+'#'+code)
   assert.equal(await $('#skipRun').count(),0)
   const ticks=await checkProgress(page,async i=>{
     await fit('#progress')
     assert.equal(await $('#pending img').count(),0)
     await fit('#cancel')
     if(i===1)await shot('timer',false)
     if(i===6)await shot('timer-score',false)
   })
   await wait('#companyTitle')
   const elapsed=Date.now()-t0
   assert.equal(await $('#how').isVisible(),false)
   assert.equal(await $('#companyTitle').innerText(),name)
   assert.equal(await $('#score').innerText(),scores[code])
   assert.equal(await $('.factor').count(),5)
   assert.equal(await $('.coverage dt').count(),4)
   assert.match(await $('.externalRating').innerText(),/RAEX/)
   await shot('result')
   if(code==='CHMF'){
     await click('.case a[href="#pdf/CHMF-2025-io/90"]')
     await page.waitForFunction(()=>document.querySelector('#sheet')?.currentSrc.endsWith('/CHMF-2025-io/90.webp')&&document.querySelector('#sheet').naturalWidth>0,null,{timeout:22500})
     await click('#readerBack')
     await wait('#companyTitle')
     assert.equal(await $('#score').innerText(),scores[code])
     assert.equal(await $('#pending').isVisible(),false)
   }
   await click('#showRank')
   assert.equal(await $('#ranking li').count(),summary.count)
   assert.equal(await $('#ranking .selected strong').innerText(),name)
   assert.equal(await $('#ranking .selected b').innerText(),scores[code])
   await shot('ranking',false)
   await click('#ranking .square')
   for(let i=0;i<5;i++){
     const selector='.factor:nth-of-type('+(i+1)+')'
     await click(selector+' summary')
     await wait(selector+' .math')
     assert((await $(selector+' .math').innerText()).length>40)
     assert.equal(await $(selector+' .math a').getAttribute('href'),'./'+summary.src)
     if(i===0){
       await shot('detail',false)
       await fit(selector)
     }
     await click(selector+' summary')
   }
   await click('.calc summary')
   assert((await $('.formula').innerText()).includes(scores[code]))
   await click('.calc summary')
   await click('.talk')
   await wait('#chatWindow')
   assert.equal(page.url(),base+'chat.html#'+code)
   assert.equal(await $('dialog[open]').count(),0)
   assert.equal(await $('#prompts button').count(),3)
   assert.equal(await $('#submitQ').isDisabled(),true)
   await shot('chat-start',false)
   for(const [i,pattern] of [new RegExp(scores[code]),/Вклад в индекс/,/Класс D/].entries()){
     if(i)await click('#togglePrompts')
     await act($('#prompts button').nth(i))
     assert.equal(await $('.mine').count(),i+1)
     assert.match(await last(),pattern)
     assert.equal(await $('.theirs a').last().getAttribute('href'),'./'+summary.src)
   }
   await chatClose()
   await click('.factor:first-of-type summary')
   await click('.factor:first-of-type [data-ask]')
   await wait('#question')
   assert.match(await last(),/Противоречия/)
   if(code==='CHMF'){
     await send('Почему именно 50%?')
     assert.match(await last(),/2\s*\/\s*4.*50%/)
     await send('А каков вклад в индекс?',true)
     assert.match(await last(),/30%.*0,150/)
   }
   await chatClose()
   await act($('.case [data-ask]').last())
   assert.match(await last(),code==='CHMF'?/30,3%/:/2025/)
   assert.equal(await $('.theirs a').last().getAttribute('href'),await $('.case .sources a').last().getAttribute('href'))
   await chatClose()
   await click('.talk')
   await send('Почему такой индекс?',true)
   assert((await last()).includes(scores[code]))
   const before=await $('#messages').innerText()
   for(const q of ['Какая погода завтра?','Почему такой индекс и какая погода?']){
     await send(q)
     await wait('#refusal')
     assert.match(await $('#refusal').innerText(),/только/)
     assert.equal(await $('#question').getAttribute('aria-invalid'),'true')
     assert.equal(before,await $('#messages').innerText())
   }
   await shot('chat',false)
   assert(await $('#messages').evaluate(el=>el.scrollHeight-el.scrollTop-el.clientHeight<3),'chat scrolled away from latest answer')
   await $('#messages').evaluate(el=>el.scrollTop=0)
   await click('#jump')
   assert(await $('#messages').evaluate(el=>el.scrollHeight-el.scrollTop-el.clientHeight<3))
   if(mobile){
     await page.setViewportSize({width,height:450})
     await $('#question').focus()
     await page.waitForFunction(()=>document.querySelector('#chatWindow').getBoundingClientRect().height<=innerHeight+1)
     await fit('#question')
     await fit('#submitQ')
     await page.waitForFunction(()=>{const el=document.querySelector('#messages');return el.scrollHeight-el.scrollTop-el.clientHeight<3})
     await shot('chat-short',false)
     await page.setViewportSize({width,height})
   }
   await chatClose()
   await click('#again')
   await wait('#home')
   assert.equal(await $('.co:visible').count(),30)
   assert.equal(await $('#q').inputValue(),'')
   assert.deepEqual(failures,[])
   console.log('PASS',label,code,scores[code],'elapsed',elapsed,'ms, seven steps',ticks.map(t=>t.value).join('/'),'then 100%')
 }catch(e){
   errors.push(label+' '+e.message.split('\n')[0]+' '+failures.join(','))
   console.error(label,e.stack.slice(0,600),failures)
   await page.screenshot({path:path.join(out,label+'-error.png')}).catch(()=>{})
 }finally{await context.close()}
}
async function deepLink(browser){
 const p=await browser.newPage({viewport:{width:390,height:844},locale:'ru-RU',isMobile:true,hasTouch:true})
 try{
   await simulateChatOutage(p)
   p.setDefaultTimeout(14500)
   const r=await p.goto(base+'#CHMF')
   assert.equal(r.status(),200)
   await p.waitForSelector('#progress')
   await p.waitForSelector('#score')
   assert.equal(await p.locator('#score').innerText(),scores.CHMF)
   await p.locator('.talk').tap()
   await p.locator('#question').fill('Почему по выбросам недостаточно данных?')
   await p.locator('#question').press('Enter')
   await answered(p)
   assert.match(await p.locator('#messages').innerText(),/30,3%/)
   await p.locator('#chatBack').tap()
   await p.locator('#again').tap()
   await p.waitForSelector('#q')
   assert.equal(p.url(),base)
   console.log('PASS #CHMF, timer, Variant E, emissions, back')
 }finally{await p.close()}
}
if(require.main===module)(async()=>{
 fs.mkdirSync(out,{recursive:true})
 const browser=await chromium.launch()
 try{
   if(suite==='small')await Promise.all([320,360,375,430,700,768,914,1024,1280,1920].map(w=>walk(browser,w,860)))
   else {
     const flows=[walk(browser,1440,900),walk(browser,390,844)]
     if(suite==='full')flows.push(deepLink(browser),walk(browser,320,640,'cr','ROSN'),walk(browser,1024,768,'cr','ROSN'))
     const runs=await Promise.allSettled(flows)
     for(const r of runs)if(r.status==='rejected')errors.push(r.reason.stack)
   }
 }finally{await browser.close()}
 if(suite==='full'||suite==='safari'){
   const safari=await webkit.launch()
   try{await walk(safari,390,844,'wk')}finally{await safari.close()}
 }
 if(errors.length)throw Error(errors.join('\n'))
 console.log('PASS',base,suite)
})().catch(e=>{console.error(e);process.exitCode=1})
