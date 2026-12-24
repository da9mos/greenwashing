// Run after test-concurrent.cjs with two completed jobs that reused PDF text.
// Both actions are real, opt-in full reruns and may consume document budget.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict')
const {chromium}=require('playwright')
const [prior,out,mode]=process.argv.slice(2)
const base='https://synapt.tech/esg/'
async function main(){
 assert.equal(mode,'live','Pass the previous and new output folders and live')
 assert.notEqual(path.resolve(prior),path.resolve(out))
 const ids=JSON.parse(fs.readFileSync(path.join(prior,'ids.json'),'utf8'))
 fs.mkdirSync(out,{recursive:true})
 const browser=await chromium.launch()
 try{
  const pages=await Promise.all([1,2].map(async i=>{
   assert.match(ids[i],/^[a-f0-9]{32}$/)
   const p=await browser.newPage({locale:'ru-RU'})
   p.setDefaultTimeout(60000)
   await p.goto(base+'#run/'+ids[i],{waitUntil:'domcontentloaded'})
   await p.locator('#runFresh').waitFor()
   return {p,i,name:await p.locator('#runTitle').innerText()}
  }))
  const results=await Promise.all(pages.map(async({p,i,name})=>{
   const response=p.waitForResponse(r=>r.url()===base+'api/run'&&r.request().method()==='POST')
   await p.locator('#runFresh').click()
   const res=await response
   assert.deepEqual(res.request().postDataJSON(),{name,refresh:true})
   assert.equal(res.status(),202)
   const {id}=await res.json()
   assert.notEqual(id,ids[i])
   await p.waitForURL('**/#run/'+id)
   await p.locator('#runTitle').waitFor({timeout:360000})
   const state=await (await p.request.get(base+'api/run/'+id)).json()
   assert.equal(state.status,'done',state.message)
   assert.equal(state.name,name)
   assert.equal(state.refresh,true)
   assert.ok(!state.reused)
   assert.equal(state.summary.text_pages_reused,0)
   assert.equal(Object.keys(state.timings).length,7)
   assert.doesNotMatch(await p.locator('#runReport').innerText(),/deep[ -]?seek|дип[ -]?с[ие]к/i)
   console.log(name,state.elapsed,state.timings,state.summary.claims,'rows',state.summary.text_pages_reused,'reused pages')
   for(const [route,ext] of [['workbook','xlsx'],['download','zip']]){
    const download=p.waitForEvent('download')
    await p.locator('.runDownloads a[href$="/'+route+'"]').click()
    await (await download).saveAs(path.join(out,i+'.'+ext))
   }
   return id
  }))
  fs.writeFileSync(path.join(out,'ids.json'),JSON.stringify([null,...results]))
  console.log('PASS two independent full document reruns')
 }finally{await browser.close()}
}
main().catch(error=>{console.error(error);process.exitCode=1})
