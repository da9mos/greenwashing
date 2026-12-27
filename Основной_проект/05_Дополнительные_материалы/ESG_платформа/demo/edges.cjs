// Validate each result and each company with sources but without a score.
const {chromium}=require('playwright')
const assert=require('node:assert/strict'), fs=require('node:fs'), path=require('node:path')
const {openGuide,jumpToScene,checkProgress,simulateChatOutage,answered}=require('./verify.cjs')
const base=process.argv[2]||'http://127.0.0.1:19687/'
const snapshot=require('./factors.cjs').snapshot()
const expected=Object.fromEntries(snapshot.rows.filter(r=>r.score!==null).map(r=>[r.code,r.score]))
const {createHash}=require('node:crypto')
const library=require('./catalogue/library.json')
const profiles=require('./catalogue/profiles.json')
const registry=require('../data/registry.json')
const catalogue=require('./catalogue/companies.json')
const fields=Object.fromEntries(snapshot.rows.map(r=>[r.code,r]))
const rank=Object.keys(expected)
const fmt=n=>n.toFixed(3).replace('.',',')
const suffix={ОУР:'our',ЭО:'eo',ИО:'io',ГО:'go'}
function reportFiles(code){
 return registry.filter(r=>r.company_id===code).map(r=>{
   assert(suffix[r.report_type],r.report_id)
   assert.equal(r.report_id,[code,r.year,r.report_type].join('-'))
   return [code,r.year,suffix[r.report_type]].join('-')
 }).sort()
}
function checkNetwork(requests){
 const plasma='https://cdn-app.sberdevices.ru/shared-static/0.0.0/fonts/'
 const allowed=/^(?:(?:report|marks|library|guide)-[a-f0-9]{12}\.js|sw\.js|(?:art|covers)\/[\w.-]+\.webp|fonts\/[\w.-]+\.woff2|reports\/[A-Z]{4}-20\d\d-(?:our|eo|io|go)\.pdf|pages\/[A-Z]{4}-20\d\d-(?:our|eo|io|go)\/[1-9]\d*(?:-hd)?\.webp)?$/
 for(const [method,url] of requests){
   if(method==='POST'&&url===base+'api/chat')continue
   assert.equal(method,'GET')
   if(/^data:image\/webp;base64,[A-Za-z0-9+/]+=*$/.test(url))continue
   if(url.startsWith(plasma)){
     assert.match(new URL(url).pathname,/\/[\w.-]+\.woff2$/i)
     continue
   }
   assert(url.startsWith(base),url)
   assert.match(url.slice(base.length).split('?')[0],allowed,url)
 }
 assert(requests.some(([,url])=>url.startsWith(base+'marks-')),'No company marks loaded')
}
function capture(p){
 const errors=[],requests=[]
 p.on('request',r=>requests.push([r.method(),r.url()]))
 p.on('pageerror',e=>errors.push(e.message))
 p.on('response',r=>{if(r.status()>=400)errors.push(r.status()+' '+r.url())})
 p.setDefaultTimeout(18000)
 return {errors,requests}
}
async function check(b,code,i){
 const context=await b.newContext({serviceWorkers:'block',viewport:{width:[375,390,430,360,768,1366,1024,1536,1920][i%9],height:830},reducedMotion:'reduce',isMobile:i<4,hasTouch:i<4,locale:'ru-RU'})
 const p=await context.newPage(), $=s=>p.locator(s)
 await simulateChatOutage(p)
 const {errors,requests}=capture(p)
 const axe=async name=>{
   if(!await p.evaluate(()=>!!window.axe))await p.addScriptTag({path:require.resolve('axe-core/axe.min.js')})
   const problems=await p.evaluate(async()=> (await axe.run({runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21a','wcag21aa']}})).violations.map(v=>[v.id,v.nodes.slice(0,3).map(n=>[n.target,n.failureSummary])]))
   if(problems.length){console.error('axe',code,name,JSON.stringify(problems));errors.push('axe '+name)}
   else console.log('axe',code,name,'0 violations')
 }
 try{
   assert.equal((await p.goto(base)).status(),200)
   assert.equal(await $('.co').count(),30)
   assert.equal(await $('.co .unscored').count(),30-rank.length)
   await $('#welcome').waitFor({state:'hidden'})
   assert.equal(await $('.skipIntro,#skipRun').count(),0)
   if(i===0){
     await axe('start')
     await openGuide(p,true)
     const scene=await jumpToScene(p,6,true)
     const details=scene.locator('details.methodRow')
     if(!await details.evaluate(el=>el.open))await details.locator('summary').tap()
     assert(await details.evaluate(el=>el.open))
     await axe('methodology')
     assert.equal(requests.filter(([,url])=>url.startsWith(base+'guide-')).length,1)
     await $('#topSearch').tap()
     await p.waitForFunction(()=>scrollY<2)
   }
   const fault=i===0&&['127.0.0.1','localhost'].includes(new URL(base).hostname)
   let aborted=false
   if(fault)await p.route('**/report-*.js',r=>{aborted=true;return r.abort('failed')},{times:1})
   await $('#companies .co[data-code="'+code+'"]').click()
   await $('#checkCompany').click()
   await $('#progress').waitFor({state:'visible'})
   await $('#pending[data-step]').waitFor()
   assert.equal(await $('#how').isVisible(),false)
   await checkProgress(p,step=>i===1&&step===1?axe('timer'):undefined)
   if(fault){
     await $('#retry').waitFor({state:'visible'})
     assert(aborted)
     assert.match(await $('#loadingNote').innerText(),/подключени|соединени/)
     await $('#retry').tap()
   }
   await $('#score').waitFor({state:'visible'})
   assert.equal(await $('#companyTitle').innerText(),catalogue.find(x=>x.code===code).name)
   assert.equal(await $('#score').innerText(),expected[code])
   assert.equal(await $('.factor').count(),5)
   assert.equal(await $('.case').count(),require('./catalogue/cases.json')[code]?.length||0)
   assert.equal(await $('#progress').evaluate(p=>p.value),100)
   assert.equal(await $('#pct').textContent(),'100%')
   assert.equal(await $('#showRank b').innerText(),(rank.indexOf(code)+1)+' из '+rank.length)
   assert.deepEqual(await $('#ranking li button').evaluateAll(bs=>bs.map(b=>b.dataset.code)),rank)
   assert.deepEqual(await $('#ranking li b').allTextContents(),rank.map(k=>expected[k]))
   assert.equal(await $('#ranking [aria-current=true]').getAttribute('data-code'),code)
   const row=fields[code], total=row.total, counts=[row.confirmed,row.missed,row.facts,row.declarations]
   assert.equal(await $('.coverage h2 span').innerText(),String(total))
   assert.deepEqual(await $('.coverage dt').allTextContents(),['Подтверждено','Цель не достигнута','Факт опровергнут','Класс D'])
   assert.deepEqual(await $('.coverage dd').evaluateAll(els=>els.map(e=>[+e.firstChild.nodeValue,e.querySelector('span').innerText])),counts.map(n=>[n,String(+(100*n/total).toFixed(1)).replace('.',',')+'%']))
   const values=row.factors.map(f=>f.value)
   const active=row.factors.filter(f=>f.value!==null)
   assert.equal(fmt(active.reduce((sum,x)=>sum+x.contribution,0)),expected[code])
   if(i===0||i===5)await axe('dashboard')
   if(i===1){
     await $('#showRank').tap()
     await axe('ranking')
     await $('#ranking .square').tap()
   }
   await $('.talk').click()
   await p.waitForFunction(()=>[...document.querySelectorAll('.chatBooks img')].every(img=>img.complete&&img.naturalWidth>0))
   const years=[...new Set(reportFiles(code).map(k=>k.split('-')[1]))]
   assert.equal(await $('.chatBooks img').count(),years.length)
   assert.equal(await $('.chatScore b').innerText(),expected[code])
   assert.equal(await $('.chatScore span').innerText(),(rank.indexOf(code)+1)+'-е место из '+rank.length)
   for(const year of years){
     const anchor=$('.chatBooks a[href^="#pdf/'+code+'-'+year+'-"]')
     assert.equal(await anchor.count(),1)
   }
   if(i===0)await axe('chat start')
   await $('#answerMode button').last().click()
   await $('#prompts button').first().click();await answered(p)
   assert.equal(await $('.chatBar').count(),active.length)
   assert.equal(await $('.plotTotal b').innerText(),expected[code])
   if(i===1)await axe('chat calculation')
   await $('#answerMode button').first().click()
   await $('#chatBack').click();await $('#report:visible').waitFor()
   for(let f=0;f<5;f++){
     const detail=$('.factor').nth(f)
     await detail.locator('summary').click()
     const name=await detail.locator('summary span').first().innerText()
     const v=values[f], answer=detail.locator('.math')
     assert.equal(await detail.locator('summary b').innerText(),v===null?'Нет данных':fmt(v))
     assert((await answer.locator('p').innerText()).length>15)
     assert.equal(await answer.locator('a').getAttribute('href'),'./'+snapshot.src)
     if(v===null)assert.equal(await answer.locator('.parts').count(),0)
     else {
       const parts=await answer.locator('.parts b').allTextContents()
       assert.equal(parts.length,3)
       assert(parts[0].includes(fmt(v)),parts[0])
       assert.deepEqual(parts.slice(1),[String(+(100*row.factors[f].weight).toFixed(1)).replace('.',',')+'%',fmt(row.factors[f].contribution)])
     }
     await detail.locator('[data-ask]').click();await answered(p)
     assert((await $('.theirs').last().innerText()).includes(name),name)
     assert.equal(await $('.theirs').last().locator('a').getAttribute('href'),await answer.locator('a').getAttribute('href'))
     if(i===0&&f===0)await axe('chat')
     await $('#chatBack').click();await $('#report:visible').waitFor()
     await detail.locator('summary').click()
   }
   const oldCount=await $('.mine').count()
   await $('.talk').click()
   await $('#question').fill('Погода, '.repeat(40))
   await $('#question').press('Enter');await answered(p)
   assert.equal(await $('.mine').count(),oldCount)
   assert.match(await $('#refusal').innerText(),/только/)
   await $('#question').fill('Какой рейтинг у компании?')
   await $('#question').press('Enter');await answered(p)
   assert.match(await $('.theirs').last().innerText(),/RAEX/)
   assert.equal(await $('#refusal').innerText(),'')
   await $('#chatBack').click();await $('#report:visible').waitFor()
   assert(await p.evaluate(()=>document.documentElement.scrollWidth-innerWidth<=1))
   checkNetwork(requests)
   assert.equal(await $('canvas,audio,video,iframe').count(),0)
   assert.equal(requests.filter(([,url])=>url.includes('/report-')).length,fault?2:1)
   assert.deepEqual(errors,[])
   console.log('PASS',code,expected[code],requests.length+' requests',fault?'recovered from simulated report failure':'')
 }catch(e){e.message=code+' '+e.message;throw e}finally{await context.close()}
}
async function profileChecks(browser){
 const p=await browser.newPage({reducedMotion:'reduce',viewport:{width:390,height:844},isMobile:true,hasTouch:true,serviceWorkers:'block'})
 const $=s=>p.locator(s),{errors,requests}=capture(p)
 try{
   assert.equal((await p.goto(base)).status(),200)
   assert.equal(registry.length,92)
   assert.equal(catalogue.length,30)
   const results=new Set()
   let unscored=0
   for(const c of catalogue){
     await $('#companies .co[data-code="'+c.code+'"]').tap()
     await $('#company').waitFor()
     assert.equal(await $('#profileTitle').innerText(),c.name)
     assert.equal(new URL(p.url()).hash,'#company/'+c.code)
     assert.equal(await $('#how').isVisible(),false)
     await $('#company .bookCard .readBook').first().waitFor()
     const about=profiles[c.code].about
     assert((await $('#company').innerText()).replace(/\s+/g,' ').includes(about.replace(/\s+/g,' ')),c.code+' profile')
     assert.equal(await $('#company .reason').isVisible(),false)
     const cards=$('#company .bookCard')
     const expectedFiles=reportFiles(c.code)
     assert.equal(await cards.count(),expectedFiles.length)
     const links=await cards.evaluateAll(nodes=>Promise.all(nodes.map(async n=>{
       const originals=n.querySelectorAll('a.original'),reads=n.querySelectorAll('a.readBook')
       const img=reads[0]?.querySelector('img')
       if(!img||!originals[0]?.hasAttribute('download'))throw Error('Missing book cover or download')
       await img.decode()
       return [originals.length,reads.length,originals[0].href,reads[0].href,img.currentSrc,n.querySelector('.bookMeta').innerText]
     })))
     const pdfs=[]
     for(const [n,m,original,reader,cover,meta] of links){
       assert.equal(n,1)
       assert.equal(m,1)
       assert(original&&reader)
       const file=new URL(original).pathname.split('/').pop().replace(/\.pdf$/,'')
       assert.equal(original,new URL('reports/'+file+'.pdf',base).href)
       assert.equal(reader,new URL('#pdf/'+file+'/1',base).href)
       const thumb=fs.readFileSync(path.join(__dirname,'catalogue/thumbs',file+'-'+library[file].cover+'.webp'))
       const version=createHash('sha256').update(thumb).digest('hex').slice(0,10)
       assert.equal(cover,new URL('covers/'+file+'-'+version+'.webp',base).href)
       assert(meta.includes(file.split('-')[1])&&meta.replace(/\s+/g,' ').includes(library[file].pages+' стр.'),meta)
       assert(!results.has(file),'Duplicate report '+file)
       pdfs.push(file)
       results.add(file)
     }
     assert.deepEqual(pdfs.sort(),expectedFiles)
     assert.equal(await $('#checkCompany').isEnabled(),true)
     if(!expected[c.code]){
       await $('#checkCompany').tap()
       await $('#company .reason').waitFor()
       assert.match(await $('#company .reason').innerText(),/Индекс\s+не\s+рассчитан/)
       assert.equal(await $('#profileTitle').innerText(),c.name)
       assert.equal(await $('#score').count(),0)
       assert.equal(await cards.count(),expectedFiles.length)
       unscored++
     }
     assert(await p.evaluate(()=>document.documentElement.scrollWidth-innerWidth<=1))
     await $('#profileBack').tap()
     await $('#home').waitFor()
     assert.equal(await $('#q').inputValue(),'')
   }
   assert.equal(results.size,92)
   assert.equal(unscored,30-rank.length)
   const first=catalogue.find(c=>!expected[c.code])
   await p.goto(base+'#'+first.code)
   await $('#company .reason').waitFor()
   assert.match(await $('#company .reason').innerText(),/Индекс\s+не\s+рассчитан/)
   assert.equal(await $('#profileTitle').innerText(),first.name)
   await $('#profileBack').tap()
   await $('#home').waitFor()
   assert.equal(await $('canvas,audio,video,iframe').count(),0)
   checkNetwork(requests)
   assert(requests.some(([,url])=>url.startsWith(base+'library-')))
   assert(!requests.some(([,url])=>/\/api\/|\/report-|\/reports\/|\/pages\//.test(url)),'Profile views should not request full reports')
   assert.deepEqual(errors,[])
   console.log('PASS 30 profiles, all score omissions, 92 covers, 92 PDF and 92 reader links checked against registry')
 }finally{await p.close()}
}
;(async()=>{
 const b=await chromium.launch()
 try{
  const runs=await Promise.allSettled([...Object.keys(expected).map((code,i)=>check(b,code,i)),profileChecks(b)])
  for(const r of runs)if(r.status==='rejected'){console.error(r.reason.stack.slice(0,640));process.exitCode=1}
 }finally{await b.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
