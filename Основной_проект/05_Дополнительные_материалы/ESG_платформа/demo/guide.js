// Visual sequence adapted from the project presentation, with live links to the source pages.
const style=document.createElement('style')
style.textContent=styles
document.head.append(style)
const $=id=>document.getElementById(id)
const mark=code=>`<svg aria-hidden="true" class="seal"><use href="#logo${code}"/></svg>`
const icon=code=>`<svg aria-hidden="true" class="icon"><use href="#${code}"/></svg>`
const pdf=(path,label)=>`<a href="#pdf/${path}">${icon('doc')}${label}</a>`
const waves=Array.from({length:23},(_,i)=>`<path d="M40 ${210+i*9} C195 ${40+i*10} 319 ${354-i*10} 532 ${48+i*6}"/>`).join('')
const folder=`<div class="archive" aria-hidden="true">
<div class="folderBack"></div>
${['GAZP','RUAL','CHMF'].map((co,i)=>`<div class="leaf leaf${i}">${mark(co)}${i+2023}<i></i></div>`).join('')}
<div class="pocket"><svg viewBox="0 0 532 282" aria-hidden="true">
      <defs>
       <linearGradient id="coverInk" x1="0" y1="0" x2=".93" y2=".84">
        <stop stop-color="#30c47c"/><stop offset=".46" stop-color="#079260"/><stop offset="1" stop-color="#025144"/>
       </linearGradient>
       <linearGradient id="coverWire"><stop stop-color="#95fb9c" stop-opacity="0"/><stop offset=".7" stop-color="#a7ff9d"/><stop offset="1" stop-color="#ebff8d"/></linearGradient>
       <path id="pocketLine" d="M2 29Q2 3 30 3H187Q201 3 213 15L234 36Q242 44 259 44H502Q530 44 530 72V250Q530 280 501 280H31Q2 280 2 251Z"/>
       <clipPath id="pocketCut"><use href="#pocketLine"/></clipPath>
      </defs>
      <use href="#pocketLine" fill="url(#coverInk)" stroke="#42c489" stroke-width="2"/>
      <g clip-path="url(#pocketCut)" fill="none" stroke="url(#coverWire)" stroke-width="1.4" opacity=".75">${waves}</g>
      </svg><strong>ESG</strong></div></div>`
const pages=`<div class="papers" aria-hidden="true"><div class="paper pdfPage"><img data-img="gazprom-page" alt=""><b>PDF</b></div>
${icon('arrow')}<div class="paper mdPage"><b>M↓</b><i></i><i></i><i></i><span>${icon('tick')}</span></div></div>`
const clues=[
 'Компания указывает, что и когда планирует сделать. Итог ищем в следующих отчётах.',
 'Чтобы проверить снижение, сравним водозабор за 2023 и 2024 годы.',
 'Компания назвала приоритет. Целевого значения и срока в этой фразе нет.'
]
const examples=`<div class="extract">
 <div class="sheets">
  <div id="excerpt" aria-live="polite" aria-atomic="true"></div>
 </div>
 <div class="kinds" role="group" aria-label="Тип заявления">${samples.map((sample,i)=>`<button data-kind="${i}" aria-pressed="${i===0}" aria-controls="excerpt">${sample.kind[0].toUpperCase()+sample.kind.slice(1)}</button>`).join('')}</div>
</div>`
const gas=`<div class="gas">
<div class="gasTitle">${mark('GAZP')} Использование попутного газа</div>
<svg viewBox="0 0 560 275" role="img" aria-label="В 2023 году 94,7%, в 2024 году 96,1%, в 2025 году 96,5%. Цель — не менее 95%.">
<defs><linearGradient id="areaGas" x2="0" y2="1"><stop stop-color="#4bd490" stop-opacity=".48"/><stop offset="1" stop-color="#41c48a" stop-opacity="0"/></linearGradient></defs>
<path d="M71 206L279 94L485 62V236H71Z" fill="url(#areaGas)"/>
<path d="M18 182H542M71 206V229M279 94V229M485 62V229" stroke="#839693" stroke-width="2" stroke-dasharray="6 6"/>
<text x="413" y="215" font-size="23">Цель ≥ 95%</text>
<path pathLength="1" class="trend" d="M71 206L279 94L485 62" fill="none" stroke="#008453" stroke-width="6"/>
${[[71,206,'94,7'],[279,94,'96,1'],[485,62,'96,5']].map(([x,y,value],i)=>`<g text-anchor="middle" style="--i:${i}">
<circle cx="${x}" cy="${y}" r="10" stroke="white" stroke-width="4" fill="${i?'#008453':'#f79b2e'}"/>
<text x="${x}" y="${y-22}" font-size="34" font-weight="600" fill="${i===2?'#008453':'#141d20'}">${value}%</text>
<text x="${x}" y="262" font-size="23">${i+2023}</text></g>`).join('')}</svg>
<div class="field"><img alt="" data-img="field"><strong>+1,5 п. п.</strong>к цели в 2025 году</div></div>`
const table=`<div class="annual">
<div class="sheetYear">${mark('GAZP')}<b>2023</b>2024 <span>2025</span></div>
<div class="compared"><div><b>761</b>проверка<br>по всей группе</div>${icon('searchIcon')}<div><b>1</b>предписание<br>для предприятия</div></div>
<div class="caution">Недостаточно данных</div></div>`
const percentage=(100*overview.agreed/overview.tested).toFixed(1).replace('.',',')
const matrix=`<div class="matrix" role="img" aria-label="Совпало ${overview.agreed} оценок из ${overview.tested}"><div class="agreed"><b>${overview.agreed}</b> из ${overview.tested}</div><div class="dots">${Array.from({length:overview.tested},(_,i)=>`<i style="--i:${Math.floor(i/5)}"></i>`).join('')}</div></div>`
const factors=[['Противоречия','0,500'],['Декларации','0,054'],['Невыполненные цели','0,400'],['Внешние события','0,400'],['Заверение','0,000']]
const index=`<div class="converge">
<div class="scores">${factors.map(([label,n],i)=>`<div style="--i:${i}">${label}<b>${n}</b></div>`).join('')}</div>
<svg class="branches" viewBox="0 0 120 350" preserveAspectRatio="none" aria-hidden="true">${factors.map((_,i)=>`<path pathLength="1" d="M0 ${35+i*70}C67 ${35+i*70} 43 175 120 175"/>`).join('')}</svg>
<div class="resultDisc"><div>${mark('CHMF')} Северсталь</div><b>0,271</b>Индекс риска</div></div>`
const [insufficient,partial,declarations,other]=overview.groups
const totals=[[other,'Другие статусы','#9bf581'],[partial,'Частичная проверка','#ff997c'],[declarations,'Декларации','#ffda86'],[insufficient,'Мало данных','#b9d2ca']]
let topY=72
const flows=totals.map(([n,_,color],i)=>{
 const h=198*n/overview.claims,y=topY,to=[31,117,199,273][i]
 topY+=h+4
 return `<linearGradient id="flow${i}"><stop stop-color="${color}" stop-opacity=".27"/><stop offset="1" stop-color="${color}"/></linearGradient><path fill="url(#flow${i})" d="M0 ${y} C121 ${y} 119 ${to} 240 ${to}v${h} C119 ${to+h} 121 ${y+h} 0 ${y+h}Z"/>`
}).join('')
const outcome=`<div class="outcome"><div><b>${overview.claims}</b>заявлений</div><svg aria-hidden="true" viewBox="0 0 240 425" preserveAspectRatio="none">${flows}</svg><div class="streams">${totals.map(([n,label,color],i)=>`<div style="--i:${i}"><b style="color:${color}">${n}</b>${label}</div>`).join('')}</div></div>`
const scenes=[
 ['Поиск <em>отчётов</em>',
  'За 2023–2025 годы нашли <b>92 отчёта</b> по 30 российским компаниям. В этих документах 14 731 страница.',
  'Какие документы вошли в расчёт?',
  'На сайтах компаний собираем годовые, экологические, интегрированные отчёты и отчёты об устойчивом развитии. Сверяем организацию и год на обложке, исключаем дубли. Для пилотного индекса использовали 28 отчётов девяти компаний. Все 92 документа доступны в разделе «Компании».',folder,'',false],
 ['Перевод PDF <br><em>в Markdown</em>',
  'Переносим текст и таблицы из отчёта в формат, который можно проверить построчно. У каждого фрагмента остаётся номер страницы в PDF.',
  'Как проверяем перенос?',
  'Распознанный текст сверяем с оригиналом. Особенно важны заголовки таблиц, единицы измерения и сноски. В отчёте «Газпрома» число 761 относится ко всей группе. Без этого уточнения смысл меняется.',pages,pdf('GAZP-2023-eo/38','Газпром · 2023 · с. 38'),false],
 ['Выделение <em>заявлений</em>',
  'Сохраняем цитату из отчёта, тему, период и номер страницы. Определяем тип заявления.',
  'Чем отличаются три типа?',
  'Обязательство описывает план, результат сообщает о том, что уже произошло, а декларация выражает принцип или намерение. Отчёт читаем по четыре страницы за раз. Достоверность проверяем отдельно на следующем этапе.',examples,'<a class="explore" href="claims.html">Все заявления '+icon('arrow')+'</a>',true],
 ['Проверка <em>фактов</em>',
  '«Газпром» поставил цель использовать не менее 95% попутного нефтяного газа. В 2025 году компания указала <b>96,5%</b>. Это на 1,5 процентного пункта выше цели.',
  'С чем сравниваем цифры?',
  'Сначала проверяем, совпадают ли период, предприятия и единицы измерения. Сопоставляем отчёты за разные годы и ищем подтверждение во внешних источниках. Здесь график показывает данные самой компании. В 2023 году до цели не хватало 0,3 процентного пункта.',gas,pdf('GAZP-2025-our/121','Газпром · 2025 · с. 121'),false],
 ['Годовые <em>таблицы</em>',
  'Сводим результаты по годам. В 2023 году «Газпром» указал <b>761 проверку</b> по всей группе. В судебном деле нашли одно предписание для предприятия в Салавате.',
  'Почему число не подтверждено?',
  'В деле № А07-40790/2023 речь идёт о предписании № 135-В от 28 сентября 2023 года. Один документ об одном предприятии не позволяет проверить общее число проверок группы. Такое заявление остаётся открытым и не учитывается как противоречие.',table,pdf('GAZP-2023-eo/38','Газпром · 2023 · с. 38'),false],
 ['Контроль <em>качества</em>',
  `Две модели проверили <b>${overview.tested} из ${overview.tested}</b> заявлений эталона. До арбитража оценки совпали по ${overview.agreed} строкам из ${overview.tested} (${percentage}%).`,
  'Что показывает совпадение оценок?',
  'Совпадение показывает согласие моделей. Точность требует независимой экспертной разметки. В тесте среднее значение F1 по классам составило 0,6996. Если отнести нерешённые случаи к декларациям, оно вырастет до 0,8869. В основной проверке такие случаи сохраняем отдельно.',matrix,'<a class="explore" href="claims.html#benchmark">Открыть эталон</a>',true],
 ['Индекс <em>риска</em>',
  'У «Северстали» пять показателей с равным весом. Больше всего к индексу добавили противоречия — <b>0,100</b>. По двум из четырёх заявлений с однозначной оценкой факты разошлись с отчётом.',
  'Как рассчитали индекс?',
  'Складываем значения пяти показателей и делим на пять.<span class="equation">(2/4 + 2/37 + 2/5 + 2/5 + 0) / 5 ≈ 0,271</span>Для расчёта нужны хотя бы три показателя и три заявления с однозначной оценкой. Один из примеров невыполненной цели — частота травм у сотрудников и подрядчиков. Цель на 2025 год составляла 0,48 на миллион человеко-часов, фактическое значение — 0,59. Превышение составило 0,11.',index,pdf('CHMF-2023-our/66','Цель · с. 66')+pdf('CHMF-2025-io/90','Факт · с. 90'),true],
 ['Итоги <em>проверки</em>',
  `В реестре <b>${overview.claims} заявления</b> из ${overview.reports} отчётов. Внешний поиск проведён по всем строкам. В карточках доступны запросы и ссылки на документы.`,
  'Какие данные доступны?',
  `В корпусе ${overview.comparisons} межгодовых сопоставлений, ${overview.goals} цель и ${overview.events} существенных внешних событий. Если источники не позволяют проверить показатель, в реестре указано, каких данных не хватает.`,outcome,'<a class="explore" href="claims.html">Открыть все заявления</a> <a class="explore" href="#CHMF">Разбор «Северстали»</a>',true]
]
$('chapters').innerHTML=scenes.map(([title],i)=>`<button data-jump="${i}" aria-label="${i<7?'Этап '+i+'. ':''}${title.replace(/<br>/g,' ').replace(/<\/?em>/g,'')}">${i===7?'Итоги':i}</button>`).join('')
$('story').innerHTML=scenes.map(([title,intro,more,body,art,refs,dark],i)=>`
<article class="scene ${dark?'ink':'cream'}" data-scene="${i}" tabindex="-1" aria-labelledby="st${i}">
 <div class="frame wrap">
   <h3 id="st${i}"><span>${title}</span></h3>
   <div class="graphic">${art}</div>
   <div class="script">
    <p>${intro}</p>
    <details class="methodRow"><summary>${more}${icon('plusSign')}</summary><p>${body}</p></details>
    ${refs?`<div class="references">${refs}</div>`:''}
   </div>
 </div>
</article>`).join('')
const steps=[...$('story').children],buttons=[...$('chapters').children]
const types=[...$('story').querySelectorAll('[data-kind]')]
// All three excerpts contribute to grid sizing. Their controls stay put
// while the selected quote, explanation and original report change.
const extracts=samples.map(({code,company,year,hash,quote,ink},i)=>{
 const citation=document.createElement('blockquote')
 citation.textContent=quote
 const note=document.createElement('p')
 note.textContent=clues[i]
 const source=document.createElement('a')
 source.href=hash
 source.citation={stem:hash.split("/")[1],page:+hash.split("/")[2],ink}
 source.innerHTML=mark(code)+'<span></span>'+icon('goOut')
 source.querySelector('span').textContent=company+' · '+year+' · с. '+hash.split('/').pop()
 $('excerpt').append(citation,note,source)
 return [citation,note,source]
})
function selectExample(i){
 types.forEach((b,j)=>{
   b.setAttribute('aria-pressed',String(i===j))
   for(const node of extracts[j])node.classList.toggle('inactive',i!==j)
 })
}
types.forEach((b,i)=>b.onclick=()=>selectExample(i))
selectExample(0)
const reduced=matchMedia('(prefers-reduced-motion:reduce)')
function go(i,smooth=true){
 const el=steps[i]
 if(!el)return
 el.scrollIntoView({block:'start',behavior:smooth&&!reduced.matches?'smooth':'instant'})
}
$('chapters').onclick=e=>{
 const button=e.target.closest('button')
 if(!button)return
 const i=+button.dataset.jump
 history.replaceState({...history.state,y:undefined},'','#method/'+i)
 go(i)
}
let last,queued
function update(){
 queued=false
 if($('home').hidden)return
 let index=0
 for(const el of steps)if(el.getBoundingClientRect().top<innerHeight*.46)index=+el.dataset.scene
 if(index===last)return
 buttons[last]?.removeAttribute('aria-current')
 buttons[index].setAttribute('aria-current','step')
 last=index
}
function scrollEvent(){if(!queued){queued=true;requestAnimationFrame(update)}}
addEventListener('scroll',scrollEvent,{passive:true})
addEventListener('resize',scrollEvent)
update()
// Keep the expanded answer and its source links visible, even when the
// native <details> anchor moves during a change in the centred layout.
for(const el of steps){
 const detail=el.querySelector('details')
 detail.addEventListener('toggle',()=>{
   if($('home').hidden)return
   const head=detail.querySelector('summary').getBoundingClientRect()
   if(head.bottom<0||head.top>innerHeight)return
   const bar=$('guide').querySelector('.guideBar').offsetHeight
   const rect=el.getBoundingClientRect()
   const inset=head.top-bar-12
   const offset=detail.open
      ?Math.min(inset,Math.max(0,rect.top-bar,rect.bottom-innerHeight))
      :Math.min(rect.top-bar,Math.max(inset,0))
   if(Math.abs(offset)>2)scrollBy({top:offset,behavior:reduced.matches?'instant':'smooth'})
 })
}
const stage=new IntersectionObserver(entries=>{
 for(const entry of entries)if(entry.isIntersecting){
   entry.target.classList.add('in')
   stage.unobserve(entry.target)
 }
},{threshold:.16})
for(const el of steps)stage.observe(el)
const images=new IntersectionObserver(entries=>{
 for(const entry of entries)if(entry.isIntersecting){
   const img=entry.target
   img.src='./art/'+img.dataset.img+'.webp'
   images.unobserve(img)
 }
},{rootMargin:'65% 0px'})
for(const img of $('story').querySelectorAll('img[data-img]'))images.observe(img)
window.esgGuide={go}
