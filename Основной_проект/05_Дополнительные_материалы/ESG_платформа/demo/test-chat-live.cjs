// Explicit opt-in. Runs 12 real questions, each consumes one short-chat attempt.
const assert=require('node:assert/strict')
const fs=require('node:fs'),path=require('node:path')
const {chromium}=require('playwright')
const base='https://synapt.tech/esg/'
const vendor=/deep[ -]?seek|дип[ -]?с[ие]к/i
const companies=fs.readFileSync(path.join(__dirname,'catalogue','Сводка_9_компаний.csv'),'utf8')
  .trim().split(/\r?\n/).slice(1).map(line=>line.split(';'))
async function main(){
 assert.equal(process.argv[2],'live','Use live to authorize the 12 public requests')
 assert.equal(companies.length,9)
 const browser=await chromium.launch()
 const times=[],errors=[]
 try{
  async function open(row){
   const p=await browser.newPage({locale:'ru-RU',viewport:{width:1366,height:768}})
   const code=row[0],posts=[]
   p.on('pageerror',e=>errors.push(e.message))
   p.on('request',r=>{if(r.method()==='POST')posts.push(r)})
   await p.goto(base+'chat.html#'+code,{waitUntil:'domcontentloaded',timeout:60000})
   await p.locator('#chatPage:not([hidden]) #chatWindow').waitFor({timeout:50000})
   const score=Number(row[17]).toFixed(3).replace('.',',')
   assert.equal(await p.locator('.chatScore b').innerText(),score)
   async function ask(n){
    const count=posts.length
    if(count&&n>=0)await p.locator('#togglePrompts').click()
    if(n===-1)await p.locator('#question').fill('Почему такой индекс?')
    const response=p.waitForResponse(r=>r.url()===base+'api/chat'&&r.request().method()==='POST')
    const start=performance.now()
    if(n===-1)await p.locator('#question').press('Enter')
    else await p.locator('#prompts button').nth(n).click()
    const res=await response
    assert.equal(res.status(),200)
    const result=await res.json()
    await p.locator('#chatWindow:not([aria-busy])').waitFor()
    const t=Math.round(performance.now()-start)
    times.push(t)
    const timing=res.request().timing()
    console.log(code,n,'new connection ms',Math.round(Math.max(0,timing.connectEnd-timing.connectStart)),t+'ms',result.status,result.answer?.slice(0,185))
    assert.equal(posts.length,count+1)
    assert.equal(posts[count].postDataJSON().code,code)
    assert.doesNotMatch(JSON.stringify(result),vendor)
    assert.doesNotMatch(await p.locator('body').innerText(),vendor)
    assert.equal(result.status,'answered')
    assert.ok(result.sources.length>0)
    assert.ok((await p.locator('.theirs').last().innerText()).includes(result.answer))
    if(n<=0)assert.ok(result.answer.replaceAll('.',',').includes(score),'Expected '+score)
    if(n===2)assert.ok(result.answer.includes(row[5]))
    if(n===1)assert.ok(result.sources.some(s=>/^F/.test(s.id)))
   }
   return {ask,code}
  }
  const sessions=[]
  for(const rows of [companies.slice(0,6),companies.slice(6)]){
    const batch=await Promise.all(rows.map(open))
    sessions.push(...batch)
    const attempts=await Promise.allSettled(batch.map(s=>s.ask(0)))
    for(const a of attempts)if(a.status==='rejected')errors.push(a.reason.message)
  }
  for(const n of [-1,1,2])await sessions.find(s=>s.code==='GAZP').ask(n)
  times.sort((a,b)=>a-b)
  console.log('questions',times.length,'median ms',(times[5]+times[6])/2,'max ms',Math.max(...times))
  assert.deepEqual(errors,[])
  assert.equal(times.length,12)
 }finally{await browser.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1})
