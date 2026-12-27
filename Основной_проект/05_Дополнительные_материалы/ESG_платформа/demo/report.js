// Loaded once, on demand. rows and styles come from build.cjs.
const style = document.createElement('style')
style.textContent=styles
document.head.append(style)
const $=id=>document.getElementById(id)
const fmt=n=>n.toFixed(3).replace('.',',')
const ext=(url,caption)=>`<a target="_blank" rel="noopener noreferrer" href="${url}">${caption}<svg aria-hidden="true" class="icon external"><use href="#arrow"/></svg></a>`
const icon=id=>`<svg aria-hidden="true" class="icon"><use href="#${id}"/></svg>`
const logo=code=>`<svg class="logo" aria-hidden="true"><use href="#logo${code}"/></svg>`
const summaryFolder='./'
const raexUrl='https://raexpert.eu/media/uploads/rankings/ESG_Ranking_01.12.2023_eng_WLqo0mq.pdf'
const closeBtn=`<button type="button" class="square" aria-label="Закрыть" autofocus>${icon('close')}</button>`
const ask=(i,txt='Обсудить в чате')=>`<button data-ask="${i}" class="link">${icon('chat')}${txt}</button>`
const pc=n=>Number((n*100).toFixed(1)).toString().replace('.',',')+'%'
function factorRow(f,i,count){
 const present=f.value!==null
 return `<details class="factor"><summary>
    <span>${f.name}</span><span class="track" aria-hidden="true"><i style="width:${100*f.value}%"></i></span>
    <b>${present?fmt(f.value):'Нет данных'}</b>${icon('next')}</summary>
   <div class="math">
    <p>${f.explain}</p>
    ${present?`<div class="parts"><span>Расчёт<b>${f.formula}</b></span><span>Вес<b>${pc(f.weight)}</b></span><span>Вклад<b>${fmt(f.contribution)}</b></span></div>`:''}
    <div class="sources">${ext(summaryFolder+f.src,'Источник')}${ask(i,'Спросить об оценке')}</div>
   </div></details>`
}
// Exact case figures, with different scopes kept separate instead of a spurious delta.
const facts={
 'GAZP-DYN-002':[['2023','94,7%'],['Цель','≥ 95%'],['2025','96,5%'],'Доля полезного использования попутного газа.'],
 'ROSN-2025-ИО':[['2023','Есть'],['2024','Есть'],['2025','Не найдено'],'Заключение по отдельным ESG-показателям. Финансовый аудит охватывает другие данные.'],
 'LKOH-DYN-002':[['2023','97,3%'],['Цель','≥ 95%'],['2025','97,7%'],'Доля использованного газа в российских организациях группы.'],
 'TATN-2023-013':[['База','0,34'],['Цель','≤ 0,238'],['2025','0,25'],'Случаев на тысячу работников. Исходная цель — снижение на 30%. В новом отчёте порог изменился.'],
 'NORN-2025-006':[['Ориентир','≥ 80%'],['2025','80,1%'],'Промежуточный результат не входит в расчёт выполнения целей.'],
 'RUAL-2025-002':[['2024','26,151'],['2025','25,188'],['Изменение','−3,68%'],'Млн т CO₂-эквивалента. После округления снижение совпадает с заявленными 3,7%.'],
 'CHMF-2023-011':[['Цель','≤ 0,48'],['Факт','0,59'],['Превышение','+0,11'],'Травм с потерей трудоспособности на миллион рабочих часов. Сотрудники и подрядчики, 2025 год.'],
 'CHMF-2023-007':[['Цель группы','−13%'],['Итог комбината','−30,3%'],'За 2017–2025 годы опубликован результат Череповецкого комбината. Для проверки цели нужны данные всей группы.'],
 'SIBR-2024-008':[['План в 2024 году','2029'],['План в 2025 году','2030'],'Срок сдвинулся на год. Смена срока не доказывает срыв цели.'],
 'PHOR-DYN-003':[['2024','3,25'],['Цель','≤ 2,60'],['2025','2,95'],'Расход воды в кубометрах на тонну продукции.']
}
function caseBlock(item,i){
 const data=facts[item.id]
 const figures=data?`<div class="figures">${data.slice(0,-1).map(([label,value])=>`<span>${label}<b>${value}</b></span>`).join('')}</div>`:''
 return `<article class="case">
  <h3>${item.title}</h3>
  <strong class="verdict ${/Противореч|не выполнена|изменился|Показатель/.test(item.status)?'warn':/Недостаточно|не наступил/.test(item.status)?'quiet':''}">${item.status==='Показатель 1'?'Оценка за заверение — 1':item.status}</strong>
  ${figures}<p>${data?data[data.length-1]:item.reason}</p>
  <div class="pageRefs">${item.links.map(([stem,n])=>`<a href="#pdf/${stem}/${n}" aria-label="Открыть PDF за ${stem.split('-')[1]} год, страница ${n}">${icon('doc')}${stem.split('-')[1]} · с. ${n}</a>`).join('')}</div>
  <div class="sources">${ext(item.url,'Источник')}${ask(10+i,'Обсудить')}</div>
 </article>`
}
function rankings(code){
 return `<dialog id="ranking" aria-labelledby="rankTitle">
   <div class="row dialogHead"><h2 id="rankTitle">Рейтинг по риску</h2>${closeBtn}</div>
   <ol>${rows.map((r,i)=>`<li class="${r.code===code?'selected':''}"><button data-code="${r.code}" ${r.code===code?'aria-current="true"':''}><span>${i+1}</span>${logo(r.code)}<strong>${r.name}</strong>
     <span class="track"><i style="width:${100*Number(r.score.replace(',','.'))}%"></i></span><b>${r.score}</b></button></li>`).join('')}</ol>
   ${ext(summaryFolder+'Сводка_30_компаний.csv','Сводная таблица')}</dialog>`
}
window.drawReport=(selected,back,switchCompany,viewProfile,openChat)=>{
 const rank=rows.findIndex(r=>r.code===selected.code)
 const c=rows[rank]
 const {name,code,score,raex,factors,total,confirmed,conflicts,declarations,open}=c
 const active=factors.filter(f=>f.value!==null)
 const count=active.length,main=active.reduce((p,n)=>p.contribution>=n.contribution?p:n)
 const labels=['Подтверждено','Цель не достигнута','Факт опровергнут','Класс D']
 const counts=[confirmed,c.missed,c.facts,declarations]
 const record=`${c.documentCount} отчёта · 2023–2025`
 $('report').innerHTML=`
 <div class="row reportNav">
   <button id="again" class="link">${icon('arrow')}Новый поиск</button>
   <button class="talk" data-ask="-1">${icon('chat')}Обсудить в чате</button>
 </div>
 <div class="row companyHead">${logo(code)}
   <div><h1 id="companyTitle" tabindex="-1">${name}</h1><button id="reportBooks">${icon('doc')}${record} ${icon('next')}</button></div>
 </div>
 <div class="overview">
  <section class="score">
   <h2>Индекс риска гринвошинга</h2>
   <div class="dial">
    <svg viewBox="0 0 320 173" aria-hidden="true">
     <defs><linearGradient id="riskInk"><stop stop-color="#27ceac"/><stop offset=".34" stop-color="#aff77b"/><stop offset=".62" stop-color="#fed666"/><stop offset="1" stop-color="#ff7b72"/></linearGradient></defs>
     <path d="M7 162A153 153 0 0 1 313 162" pathLength="100" stroke="#b0e5cf" opacity=".64" stroke-dasharray=".18 1.82" stroke-width="5" fill="none"/>
     <path d="M19 162A141 141 0 0 1 301 162" stroke="url(#riskInk)" stroke-linecap="round" stroke-width="14" fill="none"/>
     <g style="--angle:${Number(score.replace(',','.'))*180}deg"><circle cx="19" cy="162" r="10.5" fill="#0b3730" stroke="#fff" stroke-width="4"/></g>
    </svg>
    <p class="grade"><strong id="score">${score}</strong> из 1</p>
   </div>
   <div class="scaleLabel"><span>0 · Меньше риск</span><span>1 · Больше риск</span></div>
   <div class="leader">Наибольший вклад <b>${main.name} <span>+${fmt(main.contribution)}</span></b></div>
   <button id="showRank">Рейтинг по риску <b>${rank+1} из ${rows.length}</b> ${icon('next')}</button>
  </section>
  <section class="breakdown">
    <h2>Из чего сложился индекс</h2>
    ${factors.map((f,i)=>factorRow(f,i,count)).join('')}
    <details class="calc"><summary>Как получили ${score} ${icon('next')}</summary>
      <div class="math"><p class="formula">${active.map(f=>fmt(f.contribution)).join(' + ')} ≈ ${score}</p>
      <p>Вариант E. Складываем вклады доступных показателей. Их веса в сумме дают 100%. Вклады округлены до тысячных.</p></div>
    </details>
  </section>
 </div>
 <div class="lower"><div>
    <section class="coverage">
      <h2>Заявления в расчёте <span>${total}</span></h2>
      <div class="stack" aria-hidden="true">${counts.map((v,i)=>`<i class="c${i}" style="flex:${v}"></i>`).join('')}</div>
      <dl>${counts.map((v,i)=>`<div><dt><i class="c${i}"></i>${labels[i]}</dt><dd>${v}<span>${pc(v/total)}</span></dd></div>`).join('')}</dl>
      <p>Класс D включает заявления, для которых недостаточно доказательств. В реестре сохранены исходные статусы.</p>
      ${ext(summaryFolder+'Сводка_30_компаний.csv','Сводка по компаниям')}
    </section>
    ${raex?`<section class="externalRating">
       <h2>ESG-рейтинг RAEX</h2>
       <p><strong>${raex}</strong> на 1 декабря 2023 года</p>
       <p class="ref">По отчётности за 2022 год. В индекс не входит.</p>
       ${ext(raexUrl,'Рейтинг RAEX (PDF)')}
    </section>`:''}
  </div>
  <section class="examples"><h2>${c.cases.length>1?'Примеры проверки':c.cases.length?'Пример проверки':'Источники'}</h2>${c.cases.map(caseBlock).join('')}<p><a href="claims.html">Открыть реестр заявлений</a></p></section>
 </div>
 ${rankings(code)}`
 $('chatPage').innerHTML=chatWindow(c,rank)
 $('again').onclick=back
 $('reportBooks').onclick=viewProfile
 $('showRank').onclick=()=>$('ranking').showModal()
 $('ranking').querySelectorAll('[data-code]').forEach(b=>b.onclick=()=>{
  $('ranking').close()
  if(b.dataset.code!==code)switchCompany(b.dataset.code)
 })
 {
   const d=$('ranking')
   d.querySelector('.square').onclick=()=>d.close()
   d.onclick=e=>{if(e.target===d){
    const r=d.getBoundingClientRect()
    if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)d.close()
   }}
 }
 for(const detail of $('report').querySelectorAll('details')){
   detail.ontoggle=()=>{
     if(!detail.open)return
     const r=detail.getBoundingClientRect()
     if(r.bottom>innerHeight-16||r.top<0)window.scrollBy(0,r.top-Math.max(12,Math.min((innerHeight-r.height)/2,96)))
   }
 }
 for(const button of $('report').querySelectorAll('[data-ask]')){
   button.onclick=()=>openChat(Number(button.dataset.ask))
 }
 return connectChat(c)
}
