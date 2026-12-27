// The output directory is the entire public release. No internal app data is served.
const fs = require('node:fs')
const path = require('node:path')
const {createHash}=require('node:crypto')
const {gzipSync}=require('node:zlib')
const {execFileSync}=require('node:child_process')
const assert = require('node:assert/strict')
const esbuild = require('esbuild')
const summary=require('./factors.cjs').snapshot()
const read = f => fs.readFileSync(path.join(__dirname, f),'utf8')
const output = path.resolve(process.argv[2] || path.join(__dirname,'dist'))
const portable=process.env.ESG_PORTABLE==='1'
const retained=process.env.ESG_RETAIN_CLAIMS_PAGE&&fs.readFileSync(process.env.ESG_RETAIN_CLAIMS_PAGE,'utf8')
const dataset=JSON.parse(retained?retained.match(/<script type="application\/json" id="dataset">([\s\S]*?)<\/script>/)[1]:execFileSync('python3',[path.join(__dirname,'claims_data.py')],{encoding:'utf8',maxBuffer:16*1024*1024}))
if(retained){
 assert(!portable,'Build portable claims from the source registry')
 assert.deepEqual(dataset.overview.quality,summary.quality,'Rebuild the claims page for this scorecard')
 assert.equal(dataset.overview.example.index,summary.rows.find(r=>r.code==='CHMF').index)
 assert(dataset.claims.every(c=>c.decision===summary.decisions[c.id]),'Stale claim decisions')
}
const publicJSON = value => JSON.stringify(value).replaceAll('<','\\u003c')
const notes = 'catalogue/'
const groups=JSON.parse(read(notes+'companies.json'))
const cases = JSON.parse(read(notes+'cases.json').replace('В пилоте смену срока','Смену срока').replace('В пилоте смену срока','Смену срока'))
const casePages=JSON.parse(read('catalogue/casePages.json'))
const library=JSON.parse(read('catalogue/library.json'))
assert.deepEqual(new Set(Object.values(cases).flat().map(item=>item.id)),new Set(Object.keys(casePages)))
for(const [code,items] of Object.entries(cases))for(const item of items){
 item.links=casePages[item.id]
 assert(item.links.length>=1)
 item.ref='Страницы PDF. '+item.links.map(([stem,n])=>{
   assert(stem.startsWith(code+'-')&&Number.isInteger(n)&&n>0&&n<=library[stem].pages)
   return stem.split('-')[1]+' г., с. '+n
 }).join(' · ')
 if(['TATN-2023-013','CHMF-2023-011'].includes(item.id))item.status='Исходная цель не достигнута'
 if(item.id==='NORN-2025-006')item.reason='Ориентир по повторному использованию воды составляет не менее 80%. В 2025 году доля достигла 80,1%. В расчёте выполнения целей этот результат остаётся промежуточным.'
 if(item.id==='SIBR-2024-008')item.reason='В отчёте за 2024 год компания указала срок до 2029 года, в следующем — 2030 год. Смена срока не доказывает срыв цели.'
}
const meta = {
 GAZP:['Газпром','gazprom','Нефть и газ','BBB'],
 CHMF:['Северсталь','severstal','Металлургия','A'],
 SIBR:['СИБУР','sibur','Нефтехимия','BBB'],
 LKOH:['ЛУКОЙЛ','lukoil','Нефть и газ','A'],
 NORN:['Норникель','norilsk','Металлургия','A'],
 PHOR:['ФосАгро','phosagro','Удобрения','AA'],
 ROSN:['Роснефть','rosneft','Нефть и газ','BB'],
 RUAL:['РУСАЛ','rusal','Металлургия','A'],
 TATN:['Татнефть','tatneft','Нефть и газ','AA']
}
const rows=summary.rows.filter(r=>r.score!==null)
for(const r of rows){
 r.raex=meta[r.code]?.[3]||null
 r.cases=cases[r.code]||[]
 assert(r.cases.every(c=>c.id.startsWith(r.code+'-') && c.url.startsWith('https://github.com/da9mos/greenwashing/blob/188603036f')))
}
const example=summary.rows.find(r=>r.code==='CHMF')
Object.assign(dataset.overview,{rated:rows.length,analysed:summary.total,example,quality:summary.quality})
assert.deepEqual(new Set(dataset.claims.map(c=>c.id)),new Set(Object.keys(summary.decisions)))
for(const c of dataset.claims)c.decision=summary.decisions[c.id]
for(const r of summary.rows){
 const claims=dataset.claims.filter(c=>c.code===r.code&&c.decision!=='excluded')
 const count=label=>claims.filter(c=>c.decision===label).length
 assert.deepEqual([claims.length,count('supported'),count('missed'),count('contradicted'),count('declarative')],
                  [r.total,r.confirmed,r.missed,r.facts,r.declarations],r.code)
}

const min = (str,loader='js')=>esbuild.transformSync(str,{loader,minify:true,target:'es2020',charset:'utf8',legalComments:'none'}).code.trim()
const bytes=f=>fs.readFileSync(path.join(__dirname,f))
const id=b=>createHash('sha256').update(b).digest('hex').slice(0,12)
const pictures={},thumbs={}
// Bind each thumbnail to the exact source cover. A changed report requires regeneration.
for(const [stem,item] of Object.entries(library)){
 const cover=bytes('catalogue/covers/'+stem+'.webp')
 assert(cover.toString('ascii',8,12)==='WEBP'&&id(cover).startsWith(item.cover))
 const thumb=bytes('catalogue/thumbs/'+stem+'-'+item.cover+'.webp')
 assert(thumb.toString('ascii',8,12)==='WEBP'&&thumb.length<cover.length)
 thumbs[stem]=id(thumb).slice(0,10)
 pictures['covers/'+stem+'-'+item.cover+'.webp']=cover
 pictures['covers/'+stem+'-'+thumbs[stem]+'.webp']=thumb
}
// Only resolve cover URLs here. The three thumbnails load when the chat opens.
for(const row of rows){
 row.books=[2023,2024,2025].map(year=>{
   const stem=Object.keys(library).find(k=>k.startsWith(`${row.code}-${year}-`))
   return stem&&[stem,thumbs[stem]]
 }).filter(Boolean)
 row.documentCount=Object.keys(library).filter(k=>k.startsWith(row.code+"-")).length
}
const data=JSON.stringify(rows).replaceAll('<','\\u003c')
const js = min(`(()=>{const rows=${data},styles=${JSON.stringify(min(read('report.css')+'\n'+read('chat-ui.css'),'css'))};\n${read('chat.js')}\n${read('chat-ai.js')}\n${read('chat-ui.js')}\n${read('report.js')}\n})()`)
const {optimize}=require('svgo')
function compactMark(original,code){
 const sampled=original.replace(/<linearGradient[^>]*>[\s\S]*?<\/linearGradient>/g,g=>{
   let n=0
   const length=g.match(/<stop /g).length
   const gap=Math.max(1,Math.floor(length/4))
   return g.replace(/<stop [^>]*\/>/g,stop=>n++%gap===0||n===length?stop:'')
 })
 return optimize(sampled,{floatPrecision:2,plugins:['preset-default',{name:'prefixIds',params:{prefix:code}}]}).data
}
const registry=JSON.parse(read('../data/registry.json'))
assert.equal(registry.length,92);assert.equal(groups.length,30)
assert.deepEqual(new Set(groups.map(c=>c.code)),new Set(registry.map(r=>r.company_id)))
const rank=Object.keys(meta)
groups.sort((a,b)=>(rank.indexOf(a.code)+1||100)-(rank.indexOf(b.code)+1||100))
const profiles=JSON.parse(read('catalogue/profiles.json'))
const suffix={'ОУР':'our','ИО':'io','ЭО':'eo','ГО':'go'}
const titles={'ОУР':'Отчёт об устойчивом развитии','ИО':'Годовой отчёт','ЭО':'Экологический отчёт','ГО':'Годовой отчёт'}
function title(r){
 const {company_id:c,report_type:t,year:y}=r
 if(c==='GAZP'&&t==='ОУР')return 'Отчёт о социальной деятельности'
 if(c==='CHMF')return y==='2023'?'Единый отчёт':'Интегрированный отчёт'
 if(t==='ИО'){
   if(c==='SIBR'||c==='IRKN'&&y==='2023'||c==='TATN'&&y!=='2025')return 'Интегрированный годовой отчёт'
   if(c==='PHOR')return 'Интегрированный отчёт'
   if(c==='RUAL')return 'Единый отчёт'
   if(c==='PLZL')return 'Годовой обзор'
 }
 return titles[t]
}
const documents={}
assert.equal(Object.keys(profiles).length,30)
assert.equal(Object.keys(library).length,92)
const directory=groups.map(({code,name,aliases})=>{
 const profile=profiles[code]
 const source=registry.find(r=>r.report_id===profile.source&&r.company_id===code)
 assert(profile.about.length>=40&&profile.page>0&&profile.page<=source.physical_pages)
 const docs=registry.filter(r=>r.company_id===code).map(r=>{
   const stem=code+'-'+r.year+'-'+suffix[r.report_type]
   const item=library[stem]
   assert(item&&item.pages===r.physical_pages&&item.size>10000)
   return {key:stem,year:r.year,pages:item.pages,mb:Number((item.size/1048576).toFixed(1)),w:item.w,h:item.h,title:title(r),version:item.cover,thumb:thumbs[stem]}
 }).sort((a,b)=>b.year-a.year||a.title.localeCompare(b.title,'ru'))
 const result=summary.rows.find(r=>r.code===code)
 documents[code]={about:profile.about,docs,reason:result.reason}
 assert(docs.length>=2&&docs.length<=4)
 return [code,name,aliases,result.score,result.rank]
})
assert.equal(Object.keys(pictures).length,2*registry.length)
const bookScript=min(`(()=>{const books=${JSON.stringify(documents).replaceAll('<','\\u003c')},styles=${JSON.stringify(min(read('library.css'),'css'))};\n${read('library.js')}\n})()`)
const symbols=groups.map(({code,file})=>{
 const p='catalogue/'+file
 let body,viewBox='0 0 18 18'
 if(file.endsWith('.png')){
  assert.equal(bytes(p).readUInt32BE(0),0x89504e47)
  const optimized=bytes('catalogue/web/'+code+'.webp')
  assert.equal(optimized.toString('ascii',8,12),'WEBP')
  body=`<image width="18" height="18" href="data:image/webp;base64,${optimized.toString('base64')}"/>`
 }else{
  const svg=compactMark(read(p),code)
  viewBox=svg.match(/viewBox="([^"]+)"/)?.[1]||viewBox
  body=svg.match(/<svg[^>]*>([\s\S]*?)<\/svg>/)[1]
  assert(!/<(?:script|foreignObject|image|style)|\bon\w+=|href=(?!["']#)|url\((?!#)/i.test(body),code)
 }
 return `<symbol id="logo${code}" viewBox="${viewBox}">${body}</symbol>`
}).join('')
const sprite='document.getElementById("symbols").innerHTML='+JSON.stringify(symbols)

const brandSvg=read('art/sber.svg')
const paths=brandSvg.match(/<path\b[^>]+\/>/g)
assert.equal(paths.length,13)
const defs=brandSvg.match(/<defs>[\s\S]*?<\/defs>/)[0]
const lettering=paths.slice(0,4).join('').replace(/fill:rgb\(.*?\);/g,'fill:currentColor;')
const brand=optimize(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 171 48">${defs}${paths.slice(6).join('')}${paths[5]}${lettering}</svg>`,{floatPrecision:2,plugins:['preset-default',{name:'prefixIds',params:{prefix:'sb'}}]}).data.replace(/<svg\b[^>]*>/,'<symbol id="wordmark" viewBox="0 0 171 48">').replace('</svg>','</symbol>')
const figures=Object.fromEntries(summary.rows.map(r=>{
 const docs=documents[r.code].docs
 return [r.code,[docs.length,docs.reduce((n,d)=>n+d.pages,0),r.total,r.confirmed,r.conflicts,r.open,r.score]]
}))
assert.equal(Object.values(figures).reduce((n,f)=>n+f[0],0),92)
assert.equal(Object.values(figures).reduce((n,f)=>n+f[1],0),14731)
// Optional, private full-text index. Never write it into a public build.
if(process.env.ESG_CHAT_INDEX){
 const target=path.resolve(process.env.ESG_CHAT_INDEX)
 assert(![output,path.resolve(__dirname,'dist')].some(root=>target.startsWith(root+path.sep)))
 const claims=dataset.claims.filter(c=>rows.some(r=>r.code===c.code))
 assert.equal(new Set(claims.map(c=>c.code)).size,rows.length)
 execFileSync('python3',[path.join(__dirname,'../company_api/build_index.py'),target],{
   input:JSON.stringify({rows,claims,library}),stdio:['pipe','inherit','inherit']
 })
}
// A rect belongs to a specific quotation on a specific physical page.
const highlights=JSON.parse(read('catalogue/highlights.json'))
for(const row of [...dataset.claims,...dataset.benchmark]){
 const digest=createHash('sha256').update(row.pdf+'\n'+row.quote).digest('hex').slice(0,16)
 const ink=highlights[digest]
 assert(ink&&[1,2,3,4].includes(ink[0])&&ink.length>1,'Regenerate highlights for '+row.id)
 for(const [x,y,w,h] of ink.slice(1))assert([x,y,w,h].every(Number.isInteger)&&x>=0&&y>=0&&w>0&&h>0&&x+w<=10000&&y+h<=10000,row.id)
 row.ink=ink
}
// Examples always use the public register's exact quotation and PDF location.
const samples=['SVEZ-2023-016','KMAZ-2024-002','MTLR-2025-013'].map((id,i)=>{
 const row=dataset.claims.find(c=>c.id===id)
 assert(row?.quote && row.pdf.startsWith('./#pdf/') && row.kind===['обязательство','результат','декларация'][i],id)
 return {kind:row.kind,company:row.company,year:row.year,quote:row.quote,ink:row.ink,hash:row.pdf.slice(2),code:id.split('-')[0]}
})
const scenes=min(`(()=>{const overview=${publicJSON(dataset.overview)},samples=${publicJSON(samples)},styles=${JSON.stringify(min(read('guide.css'),'css'))};\n${read('guide.js')}\n})()`)
const files={guide:`guide-${id(scenes)}.js`,report:`report-${id(js)}.js`,marks:`marks-${id(sprite)}.js`,library:`library-${id(bookScript)}.js`}
const css=read('index.css')
const html=read('index.html').replace('/* WELCOME_CSS */',()=>min(read('welcome.css'),'css'))
 .replace('/* BOOK_SCRIPT */',JSON.stringify(files.library))
 .replace('/* FIRST_INPUT */',()=>min('(()=>{'+read('first-input.js')+'\n})()'))
 .replace('/* DETAIL_CSS */',()=>min(read('detail.css'),'css'))
 .replace('/* PENDING_CSS */',()=>min(read('progress.css')+'\n'+read('run.css'),'css'))
 .replace('/* ENTRY_CSS */',()=>min(css,'css'))
 .replace('<!-- BRAND -->',()=>brand)
 .replace('/* ENTRY_JS */',()=>min('(()=>{const files='+JSON.stringify(files)+',directory='+JSON.stringify(directory).replaceAll('<','\\u003c')+';\n'+read('entry.js')+'\n})()'))
 .replace('/* TIMER_JS */',()=>min('(()=>{const figures='+JSON.stringify(figures)+',overview='+publicJSON(dataset.overview)+';'+read('run.js')+'\n'+read('search.js')+'\n})()'))
 .replace(/>\s+</g,'><')
fs.mkdirSync(output,{recursive:true})
fs.writeFileSync(path.join(output,summary.src),'\ufeff'+summary.source)
const release=id(html+read('sw.js'))
const sw=min(`(()=>{const files=${JSON.stringify(files)},release="${release}";${read('sw.js')}\n})()`)
if(!retained&&!portable)for(const [code,info] of Object.entries(dataset.journals)){
 assert(/^[A-Z]{4}$/.test(code))
 const content=publicJSON(info)
 const name='journal-'+code+'-'+id(content)+'.json'
 fs.writeFileSync(path.join(output,name),content)
 dataset.journals[code]=name
}
const readerSymbols=html.match(/<symbol id="(?:next|arrow|getPdf|goOut|plusSign|minusSign)"[^>]*>.*?<\/symbol>/g)
assert.equal(readerSymbols.length,6)
// Keep geometry out of the register's initial response. Fetch only the selected report.
if(!retained){
 const byBook=new Map()
 for(const type of ['claims','benchmark'])for(const row of dataset[type]){
   const key=row.pdf.split('/')[2]
   if(!byBook.has(key))byBook.set(key,{})
   byBook.get(key)[type+'/'+row.id]=row.ink
   delete row.ink
 }
 dataset.lines={}
 for(const [key,records] of byBook){
   if(portable){dataset.lines[key]=records;continue}
   const json=publicJSON(records)
   const name='lines-'+id(json)+'.json'
   fs.writeFileSync(path.join(output,name),json)
   dataset.lines[key]=name
 }
}
const claimsPage=retained||read('claims.html').replace('/* CLAIMS_DATA */',()=>publicJSON(dataset))
 .replace('<!-- BRAND -->',()=>brand)
 .replace('<!-- READER_SYMBOLS -->',()=>readerSymbols.join('').replaceAll('id="','id="book-'))
 .replace('/* LIBRARY_JS */',files.library)
 .replace('/* FONTS */',()=>html.match(/<style id="sberFonts"[^>]*>([\s\S]*?)<\/style>/)[1])
 .replace('/* CLAIMS_CSS */',()=>min(read('claims.css'),'css'))
 .replace('/* CLAIMS_JS */',()=>min(read('claims.js')))
for(const [name,value] of [['index.html',html],['chat.html',html.replace('<title>Сбер · Детектор гринвошинга</title>',`<title>Сбер · Чат по отчёту</title><link rel="preload" as="script" href="${files.report}" fetchpriority="high">`)],[files.report,js],[files.marks,sprite],[files.library,bookScript],[files.guide,scenes],['claims.html',claimsPage],['sw.js',sw]]){
 assert.doesNotMatch(value,/deep[ -]?seek|дип[ -]?с[ие]к/i,'Provider name in '+name)
 fs.writeFileSync(path.join(output,name),value)
 console.log(name,Buffer.byteLength(value),'bytes, gzip',gzipSync(value).length,'sha256',createHash('sha256').update(value).digest('hex'))
}
for(const key of ['plush-esg','plush-esg-s','plush-esg-xs','field','gazprom-page']){
 const asset='art/'+key+'.webp'
 pictures[asset]=bytes(asset)
}
for(const [name,data] of Object.entries(pictures)){
 fs.mkdirSync(path.dirname(path.join(output,name)),{recursive:true})
 fs.writeFileSync(path.join(output,name),data)
}
console.log(`Checked 30 companies, 92 reports, ${summary.total} scored claims, ${summary.count} indices.`)
