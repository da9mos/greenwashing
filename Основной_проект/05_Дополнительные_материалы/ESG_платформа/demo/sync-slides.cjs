// node sync-slides.cjs <исходный автономный Сбер.html> <каталог со сборкой site/>
// Keep the source with its photographs and notes outside the public repository.
const fs=require('node:fs')
const path=require('node:path')
const assert=require('node:assert/strict')
const {chromium}=require('playwright')
const summary=require('./factors.cjs').snapshot()
const [source,dest]=process.argv.slice(2)
if(!source||!dest)throw Error('Нужны исходная презентация и каталог готовой сборки.')
const output=path.join(dest,'Сбер.html')
assert.notEqual(path.resolve(source),path.resolve(output))
assert.equal(fs.readFileSync(path.join(dest,'site',summary.src),'utf8').replace(/^\ufeff/,''),summary.source)
const catalogue=path.join(__dirname,'catalogue')
const library=require('./catalogue/library.json')
const firms=summary.rows.filter(r=>r.index!==null)
for(const r of firms){
 const {file}=require('./catalogue/companies.json').find(c=>c.code===r.code)
 const svg=file.endsWith('.svg')
 const bytes=fs.readFileSync(path.join(catalogue,svg?file:'web/'+r.code+'.webp'))
 r.image='data:image/'+(svg?'svg+xml':'webp')+';base64,'+bytes.toString('base64')
 r.docs=Object.keys(library).filter(k=>k.startsWith(r.code+'-')).length
}
async function main(){
 const browser=await chromium.launch()
 try{
  const page=await browser.newPage({offline:true})
  const html=await page.evaluate(({input,firms,total,quality})=>{
   // Parse without running the supplied document or loading its assets.
   const doc=new DOMParser().parseFromString(input,'text/html')
   const one=selector=>doc.querySelector(selector)
   const all=selector=>[...doc.querySelectorAll(selector)]
   const fmt=n=>n===null?'—':n.toFixed(3).replace('.',',')
   const ch=firms.find(r=>r.code==='CHMF')
   if(!ch||all('main>.slide').length!==16)throw Error('Проверьте шаблон и наличие оценки Северстали')
   const ratio=ch.factors[0]
   const [value,weight,contribution]=[fmt(ratio.value),Math.round(ratio.weight*100)+'%',fmt(ratio.contribution)]
   const text=(selector,value)=>{one(selector).textContent=value}
   const book='site/index.html'
   const fixUrl=url=>url.replace(/^https:\/\/synapt\.tech\/esg\/(claims\.html)?(?:\?[^#]*)?/,(_,file)=>file?'site/'+file:book)
   for(const a of all('a[href]'))a.setAttribute('href',fixUrl(a.getAttribute('href')))
   // A QR code for the deployed release must not redirect to an older score.
   one('.codeLink .qr').remove()
   const badge=doc.createElement('b')
   badge.textContent='E'
   one('.codeLink').prepend(badge)
   text('.resultcount small','89,3% · κ моделей = 0,8069')
   const sample=doc.createElement('p')
   sample.className='sampleCount'
   sample.textContent='В расчёт вошло '+total.toLocaleString('ru-RU')+' из 1 874 заявлений'
   one('.pilot .art').append(sample)
   const results=doc.createElement('div')
   results.className='qualityF1'
   results.innerHTML='<b>Macro-F1</b><span>Модели · 150<br>'+fmt(quality[150])+'</span><span>Люди · 80<br>'+fmt(quality[80])+'</span><span>Общие · 30<br>'+fmt(quality[30])+'</span>'
   one('.quality .art').append(results)
   text('.risk .score strong',ch.score)
   text('.risk .score small','Вариант E')
   all('.risk .fact').forEach((el,i)=>{
     const f=ch.factors[i]
     el.querySelector('b').textContent=fmt(f.value)
     el.setAttribute('aria-label',f.name+' '+fmt(f.value))
   })
   text('.rankBoard h2','Индекс у '+firms.length+' из 30')
   text('.readout strong',ch.score)
   text('.readout small','Место '+ch.rank+' из '+firms.length)
   one('.gauge').style.setProperty('--rotation',(180*ch.index-90)+'deg')
   const row=one('.firm')
   one('.rankBoard .rows').replaceChildren(...firms.map(f=>{
     const btn=row.cloneNode(true)
     btn.dataset.company=f.code
     btn.dataset.docs=f.docs
     btn.dataset.index=f.index
     btn.setAttribute('aria-label',f.rank+'. '+f.name+', индекс '+f.score)
     btn.setAttribute('aria-pressed',String(f.code===ch.code))
     btn.style.setProperty('--n',Math.min(f.rank,9))
     btn.style.setProperty('--track',f.index*100+'%')
     btn.querySelector('.order').textContent=f.rank
     btn.querySelector('.firm-name').textContent=f.name
     btn.querySelector('img').src=f.image
     btn.querySelector('b').textContent=f.score
     return btn
   }))
   const css=doc.createElement('style')
   css.textContent=`
   .rankBoard .rows{height:522px;overflow-y:auto;overscroll-behavior:contain;touch-action:pan-y;grid-template-rows:none;grid-auto-rows:55px;scrollbar-width:thin}
   .rankBoard .firm-name{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
   .codeLink>b{display:grid;place-items:center;background:#104b40;color:#acffbf;border-radius:16px;width:210px;height:210px;font-size:150px}
   .resultcount small{font-size:28px}
   .sampleCount{position:absolute;text-align:center;top:488px;width:100%;font-size:25px;color:#026849}
   .qualityF1{position:absolute;right:70px;top:590px;width:530px;display:flex;gap:16px;align-items:center;justify-content:space-between;font-size:20px;line-height:1.4;color:white}
   .qualityF1 span{text-align:center}.qualityF1 b{color:#aaff91}
   @media(max-aspect-ratio:9/10){
     .rankBoard .rows{height:calc(87% - max(59px,env(safe-area-inset-bottom) + 40px));grid-auto-rows:43px}
     .sampleCount{top:66%;font-size:17px}.pilot .claims-link{top:74%}
     .qualityF1{top:77%;right:16px;width:358px;gap:5px;font-size:14px}
     .quality .dots{width:227px}
     .resultcount small{font-size:18px}.codeLink>b{display:none}
   }
   @media(max-aspect-ratio:9/10) and (min-aspect-ratio:1/2){
    .quality .dots{width:160px}.qualityF1{top:76%}.sampleCount{top:68%}.pilot .claims-link{top:76%}
   }`
   doc.head.append(css)
   text('.answerHead span',ch.score)
   text('.conversation .query','Как учли срыв целей?')
   text('.answer p','Вклад расхождений по целям')
   one('.math').setAttribute('aria-label',value+' при весе '+weight+' даёт '+contribution)
   all('.conversation .math b').forEach((el,i)=>el.textContent=[value,weight,contribution][i])
   text('.conversation .math div:first-child span',ch.conflicts+' из '+(ch.conflicts+ch.confirmed))
   const notes=JSON.parse(one('#speaker-notes').textContent)
   const refs=JSON.parse(one('#references').textContent)
   notes[8]=`Согласие двух моделей — 134 из 150. Macro-F1 по модельному эталону — ${fmt(quality[150])}. На 80 строках с одной оценкой человека — ${fmt(quality[80])}. На 30 общих строках по большинству трёх оценок — ${fmt(quality[30])}. Для приёмки нужны две независимые разметки всех 150 заявлений.`
   refs[8].source='Согласие моделей и отдельная проверка людьми. Каппа относится только к моделям.'
   notes[9]='Вариант E учитывает противоречия и невыполненные цели с весами по 30%, класс D с весом 10%, внешние события и заверение по 15%. Класс D включает нехватку доказательств. Веса пересчитываются по доступным показателям. У «Северстали» индекс '+ch.score+'. Это повод проверить источники. По индексу нельзя судить о намерениях компании.'
   notes[11]='В реестре 1 874 записи из 92 отчётов 30 компаний. Для расчёта отобрали '+total+'. Остальные сохранены в первичном реестре. Каждую цитату можно открыть на исходной странице.'
   notes[13]='В выборке 30 компаний. Числовой индекс доступен для '+firms.length+' из них. Для остальных не хватает однозначных решений или показателей. Откройте любую строку с оценкой. У «Северстали» индекс '+ch.score+', место '+ch.rank+'. Список справа прокручивается.'
   refs[13].source='Вариант E по наблюдаемой медиане численности. Сводка 30 компаний.'
   notes[14]='У «Северстали» '+ch.conflicts+' расхождения по целям из '+(ch.conflicts+ch.confirmed)+' однозначных решений. Умножаем '+value+' на вес '+weight+' и получаем вклад '+contribution+'. По ссылке можно посмотреть остальные показатели и страницы отчётов. Просроченную цель отделяем от недостоверного сообщения о результате.'
   refs.forEach(ref=>{if(ref.url)ref.url=fixUrl(ref.url)})
   for(const [sel,obj] of [['#speaker-notes',notes],['#references',refs]])text(sel,JSON.stringify(obj).replaceAll('<','\\u003c'))
   return '<!doctype html>\n'+doc.documentElement.outerHTML
  },{input:fs.readFileSync(source,'utf8'),firms,total:summary.total,quality:summary.quality})
  fs.writeFileSync(output,html)
  console.log(firms.length,'indices, 16 slides,',output)
 }finally{await browser.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1})
