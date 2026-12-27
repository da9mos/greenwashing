const scoreRows=require('./factors.cjs').snapshot().rows.filter(r=>r.score!==null)
const indexByCode=Object.fromEntries(scoreRows.map(r=>[r.code,r.score]))
// Test the URLs people share, including restore from a methodology citation.
const {chromium,webkit}=require('playwright')
const assert=require('node:assert/strict')
const {join}=require('node:path')
const {checkProgress,checkHero,openGuide,jumpToScene,guideScene}=require('./verify.cjs')
const base=process.argv[2]||'https://synapt.tech/esg/'
const map=require('./catalogue/casePages.json')
async function test(engine,width,height){
 const browser=await engine.launch()
 try{
  const phone=width<500
  const p=await browser.newPage({viewport:{width,height},isMobile:phone,hasTouch:phone,locale:'ru'})
  const activate=loc=>phone?loc.tap():loc.click()
  const errors=[]
  p.on('pageerror',e=>errors.push(e.message))
  p.on('response',r=>{if(r.status()>=400)errors.push(r.status()+' '+r.url())})
  p.setDefaultTimeout(23000)
  const show=async href=>{
   const r=await p.goto(href,{waitUntil:'domcontentloaded'})
   if(r)assert.equal(r.status(),200)
   await p.locator('#welcome').waitFor({state:'hidden'})
  }
  const openPage=async suffix=>p.waitForFunction(s=>{
   const img=document.querySelector('#sheet')
   return img?.currentSrc.endsWith(s)&&img.naturalWidth>0&&img.complete&&!img.hidden
  },suffix)
  await show(base+'?v=6')
  await checkHero(p)
  await p.evaluate(()=>document.fonts.ready)
  console.log(width,'fonts',await p.evaluate(()=>[...document.fonts].map(f=>[f.family,f.status])))
  if(process.argv[3])await p.screenshot({path:join(process.argv[3],'published-'+width+'.png')})
  await openGuide(p,phone)
  const scene=await jumpToScene(p,6,phone)
  const detail=scene.locator('details.methodRow')
  if(!await detail.evaluate(el=>el.open))await activate(detail.locator('summary'))
  assert(await detail.evaluate(el=>el.open))
  for(const value of ['0,48','0,59',indexByCode.CHMF])assert((await scene.innerText()).includes(value),value)
  // A long, expanded example must bring its citations into view on a phone.
  if(phone)await p.waitForFunction(sel=>{
    const part=document.querySelector(sel)
    const head=part.querySelector('summary').getBoundingClientRect()
    const links=part.querySelector('.references').getBoundingClientRect()
    return head.top>=document.querySelector('.guideBar').offsetHeight-1&&links.bottom<=innerHeight+1
  },guideScene(6),{timeout:4500})
  const references=map['CHMF-2023-011']
  assert.deepEqual(references,[['CHMF-2023-our',66],['CHMF-2025-io',90]])
  for(const [stem,n] of references){
    const hash='#pdf/'+stem+'/'+n
    const link=scene.locator('a[href="'+hash+'"]').first()
    await activate(link)
    await openPage('/pages/'+stem+'/'+n+'.webp')
    assert.equal(new URL(p.url()).hash,hash)
    assert.equal(await p.locator('#pageNumber').inputValue(),String(n))
    assert.equal(await p.locator('#openPdf').evaluate(a=>a.href),new URL('reports/'+stem+'.pdf#page='+n,base).href)
    assert.equal(await p.locator('#pageError').isVisible(),false)
    await activate(p.locator('#readerBack'))
    await p.waitForSelector('#home')
    await p.waitForFunction(sel=>{
      const el=document.querySelector(sel)
      if(!el||!scrollY)return false
      const b=el.getBoundingClientRect()
      return b.bottom>0&&b.top<innerHeight
    },guideScene(6))
    assert(await detail.evaluate(el=>el.open),'Returning to the methodology must preserve the expanded details')
    assert(await link.isVisible())
  }
  await show(base+'#method/6')
  await p.waitForFunction(sel=>{
    const b=document.querySelector(sel)?.getBoundingClientRect()
    return b&&b.top<innerHeight/2&&b.bottom>innerHeight/2
  },guideScene(6),{timeout:10000})
  const final=await jumpToScene(p,7,phone)
  const last=final.locator('details.methodRow')
  if(!await last.evaluate(el=>el.open))await activate(last.locator('summary'))
  await activate(final.locator('a[href="#CHMF"]').first())
  await p.locator('#pending #progress').waitFor()
  assert.equal(await p.locator('#pendingCompany span').innerText(),'Северсталь')
  assert(await p.locator('#progress').evaluate(el=>el.value<100))
  assert.equal(await p.locator('#skipRun').count(),0)
  await checkProgress(p)
  await p.locator('#score').waitFor()
  assert.equal(await p.locator('#score').innerText(),indexByCode.CHMF)
  assert.equal(await p.locator('#progress').evaluate(el=>el.value),100)
  assert.equal(await p.locator('#pct').textContent(),'100%')
  assert.equal(await p.locator('#time').textContent(),'Осталось 00:00')
  await show(base+'#company/CHMF')
  await p.waitForSelector('#company #profileTitle')
  assert.equal(await p.locator('.readBook').count(),3)
  await show(base+'#pdf/CHMF-2025-io/90')
  await openPage('/CHMF-2025-io/90.webp')
  assert.match(await p.locator('#openPdf').getAttribute('href'),/CHMF-2025-io\.pdf#page=90$/)
  await p.reload()
  await openPage('/CHMF-2025-io/90.webp')
  await p.click('#readerBack')
  await p.waitForSelector('#profileTitle')
  await p.click('#profileBack')
  await p.waitForSelector('.co[data-code=CHMF]')
  await p.click('#brandHome')
  await p.waitForSelector('#q')
  assert.deepEqual(errors,[])
  console.log('PASS',engine.name(),width,'welcome, branded hero, methodology, links to original claims and actuals, #method/6, seven steps to index, shared URLs, reload, back')
 }finally{await browser.close()}
}
;(async()=>{await test(chromium,1440,820);await test(webkit,390,844)})().catch(err=>{console.error(err);process.exitCode=1})
