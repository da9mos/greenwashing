// Playwright fixture for the job endpoints. No external searches or paid APIs.
const {chromium,webkit}=require('playwright')
const assert=require('node:assert/strict')
const fs=require('node:fs'),path=require('node:path')
const id='af'.repeat(16)
const initial={id,status:'running',stage:0,progress:3,elapsed:0,message:'Ищем отчёты компании',reports:[],warnings:[],summary:null}
const url='https://example.org/annual.pdf'
const result={
 status:'done',stage:6,progress:100,elapsed:93,
 timings:{0:7.45,1:18.1,2:20.33,3:46.53,4:.20,5:0,6:.39},
 reports:[{title:'Отчёт об устойчивом развитии',year:2025,pages:198,url}],
 warnings:['По части заявлений недостаточно данных.','Два источника недоступны.','Для индекса нужно минимум три однозначно проверенных заявления и три доступных показателя.','Сверка за 2023 год не завершена.'],
 summary:{text_pages_reused:198,model_packets:2,model_ok:1,claims:10,confirmed:2,conflicts:1,declarations:2,open:5,score:null,reviewed:4,searches:21,documents:12,
  factors:[{name:'Доля противоречий',value:1/3},{name:'Сопоставимость данных',value:null}],
  items:[{year:2025,page:31,topic:'Экология',quote:'Выбросы снизились на 12% за год.',status:'Недостаточно данных',url}]}
}
async function mockRun(page){
 const fixture={names:[],reads:0,cancels:0,data:{},errors:[]}
 await page.route('**/api/run**',async route=>{
   const request=route.request()
   const endpoint=request.url().split('/api/run')[1]
   try{
     if(endpoint===''){
       assert.equal(request.method(),'POST')
       const {name}=request.postDataJSON()
       fixture.lastPayload=request.postDataJSON()
       fixture.names.push(name)
       fixture.name=name
       if(fixture.delay)await new Promise(r=>setTimeout(r,fixture.delay))
       if(fixture.rejected)return route.fulfill({status:fixture.rejected,json:{message:fixture.rejected===429?'Слишком много запусков. Повторите позже.':'Уточните название компании.'}})
     }else if(endpoint==='/'+id+'/cancel'){
       assert.equal(request.method(),'POST')
       assert.deepEqual(request.postDataJSON(),{})
       fixture.cancels++
       if(fixture.failedCancel)return route.fulfill({status:503,body:'offline'})
       return route.fulfill({json:{...initial,name:fixture.name,status:'cancelled'}})
     }else if(endpoint==='/'+id){
       assert.equal(request.method(),'GET')
       fixture.reads++
       if(fixture.outage)return route.fulfill({status:fixture.outage,body:'offline'})
     }else throw Error(endpoint)
     return route.fulfill({status:endpoint?200:202,json:{...initial,name:fixture.name,...fixture.data}})
   }catch(e){fixture.errors.push(String(e));await route.abort().catch(()=>{})}
 })
 return fixture
}
module.exports={mockRun}
async function test(engine,width,height){
 const browser=await engine.launch()
 const phone=width<600, label=engine.name()+'-'+width
 const base=process.argv[2]||'http://127.0.0.1:19686/'
 const out=process.argv[3]
 const page=await browser.newPage({viewport:{width,height},locale:'ru-RU',isMobile:phone,hasTouch:phone,reducedMotion:phone?'reduce':'no-preference',serviceWorkers:'block'})
 const $=s=>page.locator(s)
 const click=s=>phone?$(s).tap():$(s).click()
 const mock=await mockRun(page)
 const errors=mock.errors
 page.on('pageerror',e=>errors.push(e.message))
 page.setDefaultTimeout(11000)
 const capture=async (name,audit=false)=>{
   await page.evaluate(()=>document.fonts.ready)
   if(name==='initial'||name==='pending')await page.waitForTimeout(140)
   assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),label+' '+name)
   if(out){
     fs.mkdirSync(out,{recursive:true})
     await page.screenshot({path:path.join(out,label+'-'+name+'.png'),fullPage:true,animations:'disabled'})
   }
   if(audit){
     if(!await page.evaluate(()=>!!window.axe))await page.addScriptTag({path:require.resolve('axe-core/axe.min.js')})
     const violations=await page.evaluate(async ()=>(await axe.run({runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21a','wcag21aa']}})).violations.map(v=>[v.id,v.nodes.slice(0,3).map(n=>n.target)]))
     assert.deepEqual(violations,[],JSON.stringify(violations))
   }
 }
 const submit=async name=>{
   await $('#q').fill(name)
   if(phone)await click('.primary')
   else await $('#q').press('Enter')
 }
 const waitRun=()=>page.waitForURL('**/#run/'+id)
 try{
   await page.goto(base+'#home',{waitUntil:'domcontentloaded'})
   await submit('Сбербанк')
   await waitRun()
   await $('#pending[data-step="0"]').waitFor()
   assert.deepEqual(mock.names,['Сбербанк'])
   assert.equal(await $('#pending img,#pending svg,#skipRun').count(),0)
   assert.equal(await $('#runSteps li').count(),7)
   assert.equal(await $('#pct').innerText(),'3%')
   assert.equal(await $('#time').innerText(),'Прошло 00:00')
   await capture('initial',true)
   mock.data={stage:1,progress:17,elapsed:20,message:'Сверяем страницы отчётов'}
   await $('#pending[data-step="1"]').waitFor()
   assert.equal(await $('#pct').innerText(),'17%')
   mock.data={stage:2,progress:35,elapsed:84,message:'Выделяем заявления из отчётов компании'}
   await page.reload({waitUntil:'domcontentloaded'})
   await $('#pending[data-step="2"]').waitFor()
   assert.equal(mock.names.length,1)
   assert.equal(await $('#pct').innerText(),'35%')
   assert.equal(await $('#time').innerText(),'Прошло 01:24')
   await capture('pending',true)
   await click('#runSteps summary')
   assert.equal(await $('#runSteps [aria-current=step]').textContent(),'Выделение заявлений')
   await capture('stages')
   await click('#runSteps summary')
   for(const stage of [3,4,5,6]){
     const progress=[0,0,0,43,62,86,97][stage]
     mock.data={stage,progress,elapsed:85+stage,message:'Проверяем данные'}
     await $('#pending[data-step="'+stage+'"]').waitFor()
     const label=await $('#runSteps li').nth(stage).textContent()
     assert((await $('#currentStep').textContent()).includes(label))
     assert.equal(await $('#progress').getAttribute('value'),String(progress))
     assert.equal(await $('#pct').innerText(),progress+'%')
     assert.equal(await $('#runSteps .completed').count(),stage)
   }
   mock.outage=503
   await $('#loadingNote:not(:empty)').waitFor()
   assert.equal(await $('#pct').innerText(),'97%')
   mock.outage=0
   mock.data=result
   await $('#runTitle').waitFor()
   assert.equal(mock.names.length,1)
   assert.match(await $('#runReport').innerText(),/Индекс не рассчитан/)
   assert.match(await $('#runReport').innerText(),/0,333/)
   assert.match(await $('.runCoverage').innerText(),/198 стр. использован сверенный текст/)
   assert.equal(await $('#runFresh').count(),1)
   assert.match(await $('#runReport').innerText(),/Время проверки — 1 мин 33 с/)
   await click('.runTimings summary')
   assert.equal(await $('.runTimings li:visible').count(),7)
   assert.match(await $('.runTimings').innerText(),/46,53 с/)
   assert.match(await $('.runTimings').innerText(),/< 0,01 с/)
   await capture('timings')
   await click('.runTimings summary')
   assert.match(await $('#runReport').innerText(),/21 поисковый запрос, 12 прочитанных источников/)
   assert.equal(await $('.runWarnings > p').count(),2)
   assert.equal((await $('#runReport').textContent()).split('Для индекса нужно').length,2)
   assert.equal(await $('.runWarnings details p').isVisible(),false)
   await click('.runWarnings summary')
   assert.equal(await $('.runWarnings details p').isVisible(),true)
   await click('.runWarnings summary')
   assert.equal(await $('.runItems a').getAttribute('href'),url+'#page=31')
   assert.equal(await $('.runReports a').getAttribute('href'),url)
   assert.equal(await $('.runColumns dd').count(),6)
   await capture('result',true)
   for(const link of ['workbook','download']){
     const endpoint=await $('.runDownloads a[download][href$="/'+link+'"]').evaluate(el=>el.href)
     assert.equal(endpoint,new URL('api/run/'+id+'/'+link,base).href)
   }
   mock.data={...result,warnings:[],summary:{...result.summary,score:0,items:[{quote:'<b>Без разметки</b>',url:'javascript:alert(1)'}]}}
   await page.reload({waitUntil:'domcontentloaded'})
   await $('#runTitle').waitFor()
   assert.match(await $('#runReport').innerText(),/Индекс риска · 0,000/)
   assert.equal(await $('.runItems a,.runItems b').count(),0)
   assert.equal(mock.names.length,1)
   mock.data={...result,warnings:['Дневной лимит модели исчерпан.'],summary:{...result.summary,
     claims:61,reviewed:50,confirmed:0,conflicts:0,declarations:0,open:61}}
   await page.reload({waitUntil:'domcontentloaded'})
   await $('#rerunLimited').waitFor()
   const values=()=>$('.runColumns section:first-child dd').evaluateAll(els=>els.map(e=>+e.firstChild.nodeValue))
   assert.deepEqual(await values(),[0,0,0,50,11])
   assert.equal(mock.names.length,1)
   await capture('limited',true)
   mock.data={...result,reused_at:Date.now()/1000,summary:{...result.summary,score:.011,
     model_packets:4,model_cached:4,model_ok:4,model_complete:true,confirmed_tables:2,
     pending:1,unfinished:2,insufficient:2,items:[{...result.summary.items[0],statement:'Измерение за 2024 год',
     status:'Подтверждено',support:url+'#page=123',reason:'Сверка по таблицам.'}]}}
   await page.reload({waitUntil:'domcontentloaded'})
   await $('.runCoverage').waitFor()
   assert.deepEqual(await values(),[2,1,2,2,1,2])
   assert.match(await $('.runCoverage').innerText(),/PDF не изменились.+4 из 4/)
   assert.equal(await $('.runItems a').last().getAttribute('href'),url+'#page=123')
   await click('.runItems summary')
   assert.match(await $('.runItems details').innerText(),/Сверка по таблицам/)
   await capture('cached',true)
   const original=await $('#runTitle').innerText()
   mock.data={...result,summary:{...result.summary,text_pages_reused:0}}
   await click('#runFresh')
   await $('#runFresh').waitFor({state:'hidden'})
   await $('#runTitle').waitFor()
   assert.deepEqual(mock.lastPayload,{name:original,refresh:true})
   await click('#runHome')
   await $('#home').waitFor()
   mock.data={status:'queued',message:'Ожидаем свободное место',progress:0}
   await $('#q').fill('Севе')
   if(phone)await click('#matches [role=option]')
   else{await $('#q').press('ArrowDown');await $('#q').press('Enter')}
   await waitRun()
   assert.equal(mock.names.at(-1),'Северсталь')
   assert.equal(await $('#prior').getAttribute('href'),'#CHMF')
   assert.equal(await $('#currentStep').textContent(),'В очереди')
   await capture('queued')
   await click('#prior')
   await $('#pending:not(.liveRun)[data-step="0"]').waitFor()
   assert.equal(new URL(page.url()).hash,'#CHMF')
   await page.goBack()
   await $('#pending.liveRun #prior').waitFor()
   assert.equal(mock.names.length,3)
   mock.failedCancel=true
   await click('#cancel')
   await $('#loadingNote:not(:empty)').waitFor()
   assert.equal(await $('#cancel').isEnabled(),true)
   mock.failedCancel=false
   await click('#cancel')
   await $('#home').waitFor()
   assert.equal(mock.cancels,2)
   mock.data={status:'error',message:'Подходящих отчётов не найдено.'}
   await submit('А'.repeat(120))
   await $('#runEdit').waitFor()
   await capture('error',true)
   await click('#runEdit')
   assert.equal(await $('#q').inputValue(),'А'.repeat(120))
   mock.rejected=429
   await submit('Тестовый запрос')
   await $('#runRetry').waitFor()
   assert.match(await $('#runReport').innerText(),/Слишком много/)
   mock.rejected=null
   mock.data={}
   mock.delay=550
   await click('#runRetry')
   await click('#cancel')
   await $('#home').waitFor()
   assert.equal(mock.cancels,3)
   mock.delay=0
   await page.route('**/api/company',r=>r.fulfill({json:{status:'verified',name:'Банк из справочника'}}))
   await submit('1234567890')
   await waitRun()
   assert.equal(mock.names.at(-1),'Банк из справочника')
   mock.outage=404
   await page.reload({waitUntil:'domcontentloaded'})
   await $('#runEdit').waitFor()
   assert.match(await $('#runReport').innerText(),/ссылка неверна/)
   mock.outage=0
   mock.data={...result,summary:null,reports:[],warnings:[],timings:{0:1}}
   await click('#runEdit')
   await submit('ПАО «Северсталь»')
   await $('#runHome').waitFor()
   assert.equal(mock.names.at(-1),'Северсталь')
   assert.equal(await $('.runNav a').getAttribute('href'),'#CHMF')
   assert.equal(await $('.runColumns').count(),0)
   assert.equal(await $('.runTimings').count(),0)
   assert.match(await $('#runReport').innerText(),/Индекс не рассчитан/)
   await click('#runHome')
   await $('#home').waitFor()
   mock.data={...result,summary:{...result.summary,items:[]}}
   await submit('ЩЛЗ')
   await $('#runHome').waitFor()
   assert.equal(await $('.runNav a').getAttribute('href'),'#company/SHLZ')
   assert.equal(await $('.runItems').count(),0)
   assert.deepEqual(errors,[])
   console.log('PASS',label,'search, seven server stages, reload, retry, no score, zero, sources, download links, archives, cancel, INN, 404, axe')
 }catch(error){
   if(out)await page.screenshot({path:path.join(out,label+'-failure.png'),fullPage:true}).catch(()=>{})
   console.error(label,page.url(),errors)
   throw error
 }finally{await browser.close()}
}
if(require.main===module)Promise.all([test(chromium,1440,900),test(webkit,320,640)]).catch(e=>{console.error(e);process.exitCode=1})
