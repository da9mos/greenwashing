const scoreRows=require('./factors.cjs').snapshot().rows.filter(r=>r.score!==null)
const indexByCode=Object.fromEntries(scoreRows.map(r=>[r.code,r.score]))
// No external API calls unless a public base URL and "live" are passed explicitly.
const {chromium,webkit}=require('playwright')
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict')
const base=process.argv[2]||'http://127.0.0.1:19686/', out=process.argv[3]
const live=process.argv[4]==='live'
if(live)assert.equal(base,'https://synapt.tech/esg/')
if(out)fs.mkdirSync(out,{recursive:true})
async function run(engine,width){
 const browser=await engine.launch()
 try{
  const phone=width<700
  const p=await browser.newPage({viewport:{width,height:width===320?568:844},isMobile:phone,hasTouch:phone,locale:'ru-RU',serviceWorkers:'block'})
  const errors=[],calls=[]
  const $=s=>p.locator(s)
  const click=async locator=>phone?locator.tap():locator.click()
  p.setDefaultTimeout(23000)
  p.on('pageerror',e=>errors.push(e.message))
  p.on('request',req=>{
    if(req.method()!=='POST')return
    assert.equal(req.url(),base+'api/chat')
    assert(!req.headers().authorization)
    const body=req.postDataJSON()
    assert.deepEqual(Object.keys(body).sort(),['code','context','mode','question'])
    calls.push(body)
  })
  let behavior='ok'
  if(!live)await p.route('**/api/chat',async route=>{
    await new Promise(r=>setTimeout(r,190))
    if(behavior==='fail')return route.fulfill({status:503,body:'unavailable'})
    const q=route.request().postDataJSON().question
    if(/погод/.test(q))return route.fulfill({json:{status:'unrelated'}})
    if(/индекс|сильнее|хватает|рассчитан/.test(q))return route.fulfill({json:{
      status:'answered',engine:'deepseek',answer:'Ответ модели по расчёту. Индекс риска равен '+indexByCode.CHMF+'.',sources:[{id:'S',pages:[]},{id:'F0',pages:[]}]
    }})
    const sources=behavior==='bad'?[{id:'P1',pages:[['GAZP-2023-our',100]]}]:
      [{id:'C0',pages:[['CHMF-2023-our',66],['CHMF-2025-io',90]]}]
    await route.fulfill({json:{status:'answered',engine:'deepseek',answer:'Вместо 0,48 фактическое значение составило 0,59.',sources}})
  })
  async function send(text){
    await $('#question').fill(text)
    await click($('#submitQ'))
  }
  async function ready(){
    await $('#chatWindow:not([aria-busy])').waitFor()
    assert.equal(await $('.thinking').count(),0)
    assert.doesNotMatch(await $('body').innerText(),/deep[ -]?seek|дип[ -]?с[ие]к/i)
    for(const sel of ['#chatWindow','#messages','#askForm']){
      assert(await $(sel).evaluate(e=>e.scrollWidth<=e.clientWidth+1),sel)
    }
  }
  if(!live)await p.addInitScript(()=>sessionStorage.setItem('esg-local-only','1'))
  await p.goto(base+'chat.html#CHMF')
  await $('#chatPage:not([hidden]) #chatWindow').waitFor()
  assert.equal(await $('#useAI,[role=switch],.cloudExplain,.cloudControl').count(),0)
  assert.match(await $('.chatHead').innerText(),/Чат по отчёту/)
  if(out){
    await p.waitForTimeout(720)
    await p.screenshot({path:path.join(out,'start-'+width+'.png')})
  }
  const question='Удалось ли Северстали достичь цели по частоте травм у сотрудников и подрядчиков к 2025 году?'
  await click($('#answerMode button').nth(1))
  await send(question)
  if(!live){
    assert(await $('#togglePrompts').isDisabled())
    assert(await $('#submitQ').isDisabled())
  }
  await ready()
  const last=$('.theirs').last()
  assert.equal(calls.length,1)
  assert.equal(calls[0].mode,'detail')
  assert.equal(calls[0].code,'CHMF')
  assert.deepEqual(calls[0].context,[])
  const answer=await last.innerText()
  assert.match(answer,/По материалам отчёта/)
  assert.match(answer,/0[.,]48/)
  assert.match(answer,/0[.,]59/)
  await p.waitForTimeout(500)
  if(out)await p.screenshot({path:path.join(out,'ai-'+width+'.png')})
  if(live)console.log('Public answer',answer.slice(0,600))
  await click(last.locator('a[href="#pdf/CHMF-2025-io/90"]'))
  await $('#sheet').waitFor()
  assert.equal(await $('#pageNumber').inputValue(),'90')
  await click($('#readerBack'))
  await $('#chatPage:not([hidden]) #chatWindow').waitFor()
  assert.equal(await last.innerText(),answer)
  if(!live){
   await send('И что это значит для рабочих?')
   await ready()
   assert.deepEqual(calls[1].context,['C0'])
   for(const [i,n] of [1,2,0,0].entries()){
     await click($('#togglePrompts'))
     const preset=$('#prompts button').nth(n)
     const q=await preset.innerText()
     await click(preset)
     await ready()
     assert.equal(calls.length,3+i)
     assert.equal(calls[2+i].question,q)
     assert.deepEqual(calls[2+i].context,[])
     assert.match(await last.innerText(),/Ответ модели/)
   }
   assert.equal(await last.locator('.chatBar').count(),5)
   await $('#question').fill('Почему такой индекс?')
   await $('#question').press('Enter')
   await ready()
   assert.match(await last.innerText(),/Ответ модели/)
   assert.equal(calls.length,7)
   await send('Почему такой индекс и какая погода?')
   await ready()
   assert.match(await $('#refusal').innerText(),/только/)
   await send('Моя почта name@example.org')
   assert.equal(calls.length,8)
   behavior='fail'
   await send('Почему такой индекс?')
   await ready()
   assert.match(await last.innerText(),/Готовый расчёт/)
   assert.match(await last.innerText(),new RegExp(indexByCode.CHMF))
   behavior='bad'
   await send('Расскажи о заборе воды в 2025 году на ЧерМК')
   await ready()
   assert.equal(await $('#messages a[href*="GAZP"]').count(),0)
   assert.match(await last.innerText(),/недоступен/)
   assert.equal(calls.length,10)
   behavior='ok'
   await click($('#chatBack'))
   await $('#report:visible').waitFor()
   await click($('.factor').first().locator('summary'))
   await click($('.factor [data-ask]').first())
   await ready()
   assert.deepEqual(calls[10].context,['F0'])
   assert.match(await last.innerText(),/Ответ модели/)
   await click($('#chatBack'))
   await $('#report:visible').waitFor()
   await click($('.case [data-ask]').last())
   await ready()
   assert.equal(calls.length,12)
   assert.deepEqual(calls[11].context,['C1'])
   assert.match(await last.innerText(),/По материалам отчёта/)
  }
  assert.deepEqual(errors,[])
  console.log('PASS',engine.name(),width,live?'DeepSeek + PDF return':'all prompts, repeat, context, fallback, isolation, PDF return')
 }finally{await browser.close()}
}
;(live?run(chromium,1440):Promise.all([run(chromium,1440),run(chromium,320),run(webkit,390)])).catch(e=>{console.error(e);process.exitCode=1})
