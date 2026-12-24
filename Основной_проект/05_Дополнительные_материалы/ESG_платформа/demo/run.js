// The form creates a job once. Opening its URL, including with Back, only reads it.
const runId=/^[a-f0-9]{32}$/
const runStates=['queued','running','done','error','cancelled']
const runUrl=id=>'./api/run'+(id?'/'+id:'')
function previousReport(name){
 const key=norm(name)
 const c=catalogue.find(c=>c.keys.includes(key))
 return c?{href:c.rated?'#'+c.code:'#company/'+c.code,title:c.rated?'Готовый разбор из выборки':'Отчёты из выборки'}:null
}
function showRun(name,id){
 stop();closeDialogs();dismiss()
 const job=current={live:true,id,name,failures:0}
 $('pending').classList.add('liveRun','busy')
 $('pending').dataset.step='-1'
 $('pendingCompany').replaceChildren(document.createElement('span'))
 $('waitTitle').textContent='Проверка отчётности'
 $('currentStep').textContent=id?'Получаем данные':'Запускаем проверку'
 $('processing').textContent=''
 $('time').textContent=$('pct').textContent=$('loadingNote').textContent=''
 $('retry').hidden=true
 $('progress').removeAttribute('value')
 $('runSteps').querySelector('ol').innerHTML=stages.map(title=>'<li>'+title+'</li>').join('')
 $('runSteps').hidden=false
 $('pendingCompany').firstChild.textContent=name
 page('pending',name||'Проверка отчётности')
 $('waitTitle').focus({preventScroll:true})
 return job
}
function setRunName(job,name){
 job.name=name
 $('pendingCompany').firstChild.textContent=name
 const earlier=previousReport(name)
 $('prior').hidden=!earlier
 if(earlier){
   $('prior').textContent=earlier.title
   $('prior').href=earlier.href
 }
}
async function requestRun(path,payload){
 const abort=controller=new AbortController()
 const timeout=setTimeout(()=>abort.abort(),20000)
 try{
   const options={cache:'no-store',credentials:'same-origin',redirect:'error',signal:abort.signal}
   if(payload)Object.assign(options,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)})
   const response=await fetch(path,options)
   const data=await response.json().catch(()=>null)
   if(!response.ok){
     const message=typeof data?.message==='string'?data.message:typeof data?.error==='string'?data.error:''
     throw Object.assign(Error(message),{status:response.status})
   }
   if(!runId.test(data?.id)||!runStates.includes(data.status)||!data.name||
      (path!==runUrl()&&!path.startsWith(runUrl(data.id))))throw Error()
   return data
 }finally{clearTimeout(timeout)}
}
function startRun({name,refresh=false},replace=false){
 // The start request has no persistent URL until the server supplies its ID.
 if(replace)history.replaceState({...history.state,typed:null},'',location.pathname+location.search)
 else push(location.pathname+location.search)
 const job=showRun(name,null)
 job.refresh=refresh
 pollRun(job)
}
function resumeRun(id){
 const job=showRun('',id)
 if(!runId.test(id))return showRunError(job,'Проверьте ссылку или начните новую проверку.')
 pollRun(job)
}
function cancelRun(job){
 if(job.cancelling)return
 job.cancelling=true
 $('cancel').disabled=true
 $('cancel').textContent='Отменяем…'
 // Wait for the ID if the user cancelled before the first response.
 if(!job.id)return
 clearTimeout(timer)
 controller?.abort()
 pollRun(job,true)
}
async function pollRun(job,cancelling=false){
 const creating=!job.id
 try{
   const payload=job.refresh?{name:job.name,refresh:true}:{name:job.name}
   const data=await requestRun(runUrl(job.id)+(cancelling?'/cancel':''),creating?payload:cancelling?{}:null)
   if(current!==job)return
   if(creating){
     job.id=data.id
     history.replaceState(history.state,'','#run/'+job.id)
     if(job.cancelling)return pollRun(job,true)
   }else if(job.cancelling&&!cancelling)return
   if(data.status==='cancelled'&&job.cancelling)return cancel()
   if(data.status==='done')return showRunResult(data)
   if(data.status==='cancelled'||data.status==='error')return showRunError(data,data.message,data.status==='cancelled')
   job.failures=0
   job.cancelling=false
   $('cancel').disabled=false
   $('cancel').textContent='Отменить'
   $('loadingNote').textContent=cancelling?'Запрос на отмену отправлен.':''
   updateProgress(job,data)
   // Slow down while queued. Once the package is being written, show it promptly.
   const delay=data.status==='queued'?2500:data.stage>=5?400:data.elapsed<10?650:1500
   timer=setTimeout(()=>pollRun(job),delay)
 }catch(error){
   if(current!==job||(!creating&&job.cancelling&&!cancelling))return
   if(cancelling){
     job.cancelling=false
     $('cancel').disabled=false
     $('cancel').textContent='Отменить'
     $('loadingNote').textContent='Не удалось подтвердить отмену. Уточняем статус…'
     timer=setTimeout(()=>pollRun(job),1500)
     return
   }
   if(!creating&&(error.status===404||error.status===410))return showRunError(job,'Срок хранения истёк или ссылка неверна.')
   if(creating||[400,401,403,422].includes(error.status)){
     const reason=error.status===429?(/очереди|лимит|слишком много/i.test(error.message)?error.message:'Слишком много запросов. Повторите проверку позже.'):
       error.status===503?error.message||'Проверка временно недоступна. Повторите позже.':
       error.status===400||error.status===422?error.message||'Уточните название компании.':
       'Не удалось получить ответ от сервера. Проверьте подключение и повторите попытку.'
     return showRunError(job,reason)
   }
   // Retry reads only. A second POST could start a duplicate analysis.
   job.failures++
   $('loadingNote').textContent='Связь с сервером прервалась. Обновим статус автоматически.'
   timer=setTimeout(()=>pollRun(job),Math.min(20000,3000*job.failures))
 }
}
function updateProgress(job,data){
 if(job.name!==data.name||job.stage===undefined)setRunName(job,data.name)
 const queued=data.status==='queued'
 const stage=queued?-1:data.stage
 const pending=$('pending')
 if(job.stage!==stage){
   job.stage=stage
   pending.dataset.step=String(stage)
   $('currentStep').innerHTML=queued?'В очереди':'<span><b>Этап '+esc(stage)+'</b>'+esc(stages[stage])+'</span>'
   $('runSteps').querySelectorAll('li').forEach((el,i)=>{
     el.classList.toggle('completed',i<stage)
     if(i===stage)el.setAttribute('aria-current','step')
     else el.removeAttribute('aria-current')
   })
 }
 const message=data.message||''
 if($('processing').textContent!==message)$('processing').textContent=message
 if(Number.isFinite(data.progress)){
   pending.classList.remove('busy')
   $('progress').value=data.progress
   $('pct').textContent=data.progress+'%'
 }
 const seconds=Math.max(0,Math.floor(data.elapsed))
 const two=n=>String(n).padStart(2,'0')
 $('time').textContent=Number.isFinite(seconds)?'Прошло '+(seconds>=3600?two(Math.floor(seconds/3600))+':':'')+two(Math.floor(seconds/60)%60)+':'+two(seconds%60):''
}
function priorLink(name){
 const old=previousReport(name)
 return old?'<a href="'+old.href+'">'+old.title+'</a>':''
}
function runWarnings(data,scoreReason){
 const warnings=(data.warnings||[]).filter(x=>x&&x!==scoreReason)
 if(!warnings.length)return ''
 const lines=warnings.map(x=>'<p>'+esc(x)+'</p>')
 const legacy=warnings.some(x=>x.startsWith('Дневной лимит '))
 const ordinary=data.summary?.model_complete
 const visible=ordinary||legacy?0:2
 const rest=lines.slice(visible)
 const details=rest.length?`<details><summary>${visible?'Ещё ':''}${plural(rest.length,'ограничение','ограничения','ограничений')} проверки</summary>${rest.join('')}</details>`:''
 const retry=legacy?'<p>Часть отчётов осталась без разметки. При повторе сайт проверит, появилась ли разметка для этих PDF.</p><button class="link" id="rerunLimited">Повторить поиск разметки</button>':''
 return `<aside class="runWarnings">${retry}${lines.slice(0,visible).join('')}${details}</aside>`
}
function runCoverage(data){
 const s=data.summary
 if(!s)return ''
 const lines=[]
 const cachedAt=data.reused_at??data.checked_at
 if(Number.isFinite(cachedAt)){
   const at=new Date(cachedAt*1000).toLocaleString('ru-RU',{day:'numeric',month:'long',hour:'2-digit',minute:'2-digit'})
   lines.push('PDF не изменились. Показан результат проверки от '+at+' по местному времени.')
 }
 if(s.model_packets>0){
   const pages=data.reports.reduce((n,r)=>n+(r.pages||0),0)
   if(pages)lines.push('Обработано страниц — '+pages.toLocaleString('ru-RU')+'.')
   if(s.text_pages_reused>0)lines.push('Для '+s.text_pages_reused.toLocaleString('ru-RU')+' стр. использован сверенный текст неизменившихся PDF.')
   if(s.model_cached===s.model_packets)lines.push('Сохранённая разметка сверена с PDF для всех пакетов ('+s.model_packets+' из '+s.model_packets+').')
   else if(s.model_ok)lines.push('Проверено пакетов разметки — '+s.model_ok+' из '+s.model_packets+'.')
   else lines.push('Предварительная проверка по правилам без разметки модели.')
 }
 const refresh=Number.isFinite(cachedAt)||s.text_pages_reused>0?' <button class="link" id="runFresh">Проверить заново</button>':''
 return lines.length?'<p class="runCoverage">'+esc(lines.join(' '))+refresh+'</p>':''
}
function runDuration(elapsed){
 if(!Number.isFinite(elapsed)||elapsed<0)return ''
 const seconds=Math.floor(elapsed)
 const duration=seconds===0?'меньше секунды':[
   seconds>=3600?Math.floor(seconds/3600)+' ч':'',
   seconds>=60?Math.floor(seconds/60)%60+' мин':'',
   seconds%60+' с'
 ].filter(Boolean).join(' ')
 return '<p>Время проверки — '+duration+'</p>'
}
function runTimings(times){
 if(!times||!stages.every((_,i)=>Number.isFinite(times[i])&&times[i]>=0))return ''
 const rows=stages.map((title,i)=>{
   const seconds=times[i].toLocaleString('ru-RU',{maximumFractionDigits:2})
   return `<li><div><span>${title}</span><b>${times[i]===0?'&lt; 0,01':seconds} с</b></div></li>`
 }).join('')
 return `<details class="runTimings"><summary>Время по этапам</summary><ol start="0">${rows}</ol></details>`
}
function showRunError(job,message,cancelled=false){
 stop()
 const heading=cancelled?'Проверка отменена':'Проверка недоступна'
 $('runReport').innerHTML=`<section class="identity">
  <h1 id="runTitle" tabindex="-1">${heading}</h1>
  ${job.name?'<p class="reason">'+esc(job.name)+'</p>':''}
  <p>${esc(message||(cancelled?'Можно запустить её заново.':'Повторите попытку позже.'))}</p>
  ${runWarnings(job)}
  <div class="actions">
    ${job.name?'<button class="action" id="runRetry">Повторить</button>':''}
    <button class="link" id="runEdit">${job.name?'Изменить запрос':'К поиску'}</button>
    ${priorLink(job.name)}
  </div></section>`
 page('runReport',heading)
 $('runTitle').focus({preventScroll:true})
 $('runRetry')?.addEventListener('click',()=>startRun(job,true))
 $('runEdit').onclick=()=>{
   history.replaceState(null,'',location.pathname+location.search)
   home()
   q.value=job.name;filter();q.focus();q.select()
 }
}
function runSource(url,title,page){
 try{
   const link=new URL(url)
   if(['https:','http:'].includes(link.protocol)){
     if(Number.isInteger(+page)&&+page>0)link.hash='page='+page
     return `<a href="${esc(link.href)}" target="_blank" rel="noopener noreferrer">${esc(title)} ${icon('goOut')}</a>`
   }
 }catch{}
 return esc(title)
}
function runBreakdown(summary,scoreReason){
 const score=value=>Number.isFinite(value)?value.toFixed(3).replace('.',','):'Нет данных'
 const labels={confirmed:'Подтверждено',conflicts:'Противоречия',declarations:'Декларации'}
 if(summary.insufficient+summary.pending+summary.unfinished===summary.open){
   labels.insufficient='Недостаточно данных'
   if(summary.pending)labels.pending='Нужна ручная сверка'
   if(summary.unfinished)labels.unfinished='Поиск не завершён'
 }else if(summary.claims===summary.open&&Number.isInteger(summary.reviewed)&&summary.reviewed<summary.claims){
   // Legacy all-open results contain only the number of completed searches.
   summary={...summary,insufficient:summary.reviewed,unfinished:summary.claims-summary.reviewed}
   labels.insufficient='Недостаточно данных'
   labels.unfinished='Проверка не завершена'
 }else labels.open='Недостаточно данных'
 const counts=Object.entries(labels).map(([field,label])=>{
   const n=summary[field]
   const share=summary.claims>0&&Number.isFinite(n)?(n/summary.claims).toLocaleString('ru-RU',{style:'percent',maximumFractionDigits:1}):''
   return `<div><dt><i class="swatch ${field}"></i>${label}</dt><dd>${Number.isFinite(n)?n:'Нет данных'}<span>${share}</span></dd></div>`
 }).join('')
 const factors=(summary.factors||[]).map(f=>`<div><dt>${esc(f.name)}</dt><dd>${score(f.value)}</dd></div>`).join('')
 const scored=Number.isFinite(summary.score)
 const definite=summary.confirmed+summary.conflicts
 const available=(summary.factors||[]).filter(f=>Number.isFinite(f.value)).length
 const coverage=Number.isFinite(definite)&&summary.claims>0?
   '<p>Однозначных выводов — '+definite+' из '+summary.claims+'. Доступно показателей — '+available+' из '+(summary.factors||[]).length+'.</p>':''
 const origin=summary.confirmed_tables?'<p>По таблицам компании подтверждено '+summary.confirmed_tables+' из '+summary.claims+'. В разных отчётах совпали данные о травмах за один и тот же год. Независимого подтверждения этих данных нет.</p>':''
 const effort=[
   Number.isFinite(summary.searches)?plural(summary.searches,'поисковый запрос','поисковых запроса','поисковых запросов'):'',
   Number.isFinite(summary.documents)?plural(summary.documents,'прочитанный источник','прочитанных источника','прочитанных источников'):''
 ].filter(Boolean).join(', ')
 return `<div class="runColumns">
 <section>
   <h2>Заявления${Number.isFinite(summary.claims)?' · '+summary.claims:''}</h2>
   <dl>${counts}</dl>
   ${Number.isFinite(summary.reviewed)?'<p>Поиск по внешним источникам завершён для '+summary.reviewed+' из '+summary.claims+'.</p>':''}
   ${effort?'<p>'+effort+'.</p>':''}
 </section>
 <section>
   <h2>${scored?'Индекс риска · '+score(summary.score):'Индекс не рассчитан'}</h2>
   ${factors?'<dl>'+factors+'</dl>':''}
   ${coverage}${origin}
   <p>${scored?'Оценка предварительная. Чем ближе индекс к единице, тем больше оснований для проверки.':esc(scoreReason||'Для расчёта нужны хотя бы три показателя и три заявления с однозначным результатом.')}</p>
 </section></div>`
}
function runExamples(items=[]){
 if(!items.length)return ''
 return `<section class="runItems"><h2>Заявления из отчётов</h2>${items.map(item=>{
   const source=[item.year,item.page?'с. '+item.page:''].filter(Boolean).join(', ')||'Источник'
   const table=item.statement&&item.statement!==item.quote
   return `<article><p>${esc(table?item.statement:item.quote)}</p><div>
    <strong>${esc(item.status||'Нет данных')}</strong>
    ${item.topic?'<span>'+esc(item.topic)+'</span>':''}
    ${runSource(item.url,source,item.page)}
    ${item.support?runSource(item.support,'Источник проверки'):''}</div>
    ${item.reason?'<details><summary>Основание вывода</summary><p>'+esc(item.reason)+'</p>'+(item.header?'<p>Столбцы в PDF — '+esc(item.header)+'</p>':'')+(table?'<p>Строка в PDF — '+esc(item.quote)+'</p>':'')+'</details>':''}</article>`
 }).join('')}</section>`
}
function showRunResult(data){
 stop()
 const {name,summary,reports=[]}=data
 const scoreReason=summary&&!Number.isFinite(summary.score)?data.warnings?.find(text=>/^Для (?:расчёта )?индекса /i.test(text)):null
 const links=reports.map(r=>`<li>${runSource(r.url,r.title||r.type||'Отчёт')}<span>${esc([r.year,r.pages?r.pages+' стр.':''].filter(Boolean).join(' · '))}</span></li>`).join('')
 const path=runUrl(data.id)
 $('runReport').innerHTML=`<nav class="runNav"><button class="link" id="runHome">${icon('arrow')} Новый поиск</button>${priorLink(name)}</nav>
 <div class="runHeading">
   <div class="runName"><h1 id="runTitle" tabindex="-1">${esc(name)}</h1>${runDuration(data.elapsed)}${runTimings(data.timings)}</div>
   <div class="runDownloads">
    <a class="action" href="${path}/workbook" download>${icon('getPdf')} Скачать Excel</a>
    <a href="${path}/download" download>${icon('getPdf')} Архив ZIP</a>
   </div>
 </div>
 ${runCoverage(data)}
 ${runWarnings(data,scoreReason)}
 ${summary?runBreakdown(summary,scoreReason):'<h2>Индекс не рассчитан</h2><p>'+esc(data.message||'Недостаточно данных для оценки.')+'</p>'}
 ${summary?runExamples(summary.items):''}
 <section class="runReports"><h2>Отчёты компании</h2>
   ${links?'<ul>'+links+'</ul>':'<p>Подходящих отчётов не найдено.</p>'}
 </section>`
 page('runReport',name)
 $('runTitle').focus({preventScroll:true})
 $('runHome').onclick=()=>toHome(true)
 $('rerunLimited')?.addEventListener('click',()=>startRun({name}))
 $('runFresh')?.addEventListener('click',()=>startRun({name,refresh:true}))
 if(history.state?.y)scrollTo(0,history.state.y)
}
