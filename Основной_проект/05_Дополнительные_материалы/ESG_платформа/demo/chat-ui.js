// The opening composition uses the selected company's published documents.
const chatGlyph=path=>`<svg class="icon" aria-hidden="true" viewBox="0 0 24 24"><path d="${path}"/></svg>`
const quick=chatGlyph('M14 2 4 14h7l-1 8 10-12h-7z')
const bars=chatGlyph('M4 19V9m6 10V4m6 15v-6m5 6H2')
const lens=chatGlyph('M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0ZM16 16l5 5')
const suggestions=[
 [bars,'Почему такой индекс?'],
 [chatGlyph('m3 17 7-7 4 4 7-9M14 5h7v7'),'Что повлияло сильнее всего?'],
 [lens,'Где не хватает данных?']
]
function chatWindow(c,rank){
 const covers=c.books.map(([stem,hash])=>{
   const year=stem.split('-')[1]
   return `<a href="#pdf/${stem}/1" aria-label="Открыть отчёт за ${year} год" title="Отчёт за ${year} год"><span>${year}</span><img alt="" data-src="./covers/${stem}-${hash}.webp"></a>`
 }).join('')
 return `<div id="chatWindow" data-empty>
  <div class="chatHead row">
   <button id="chatBack" aria-label="Назад к отчёту" title="Назад к отчёту">${icon('arrow')}</button>
   ${logo(c.code)}<div><h1 id="chatHeading" tabindex="-1">${c.name}</h1><span>Чат по отчёту <span>· 2023–2025</span></span></div>
  </div>
  <div class="chatSpace">
   <div id="chatStart">
     <div class="chatScore">Индекс риска<b>${c.score}</b><span>${rank+1}-е место из ${rows.length}</span></div>
     <div class="chatBooks">${covers}</div>
   </div>
   <div class="conversation" hidden>
    <div id="messages" role="log" aria-label="Обсуждение отчёта" tabindex="0" aria-live="polite"></div>
    <button id="jump" class="square" aria-label="К последнему ответу" hidden>${icon('up')}</button>
   </div>
   <div class="chatControls">
    <p id="refusal" role="alert"></p>
    <form id="askForm" aria-label="Вопрос по отчёту">
     <textarea rows="1" id="question" maxlength="300" enterkeyhint="send" placeholder="Спросите об отчёте" aria-label="Вопрос по отчёту" aria-describedby="refusal"></textarea>
     <div class="composerActions">
      <div id="answerMode" role="group" aria-label="Формат ответа">
       <button type="button" aria-pressed="true">${quick}Кратко</button>
       <button type="button" aria-pressed="false">${bars}С разбором</button>
      </div>
      <button type="button" id="togglePrompts" aria-label="Подсказки" aria-expanded="true" aria-controls="prompts" hidden>${icon('chat')}</button>
      <button id="submitQ" aria-label="Отправить вопрос" disabled>${icon('up')}</button>
     </div>
    </form>
    <div id="prompts">${suggestions.map(([ico,t])=>`<button type="button">${ico}${t}</button>`).join('')}</div>
   </div>
  </div>
 </div>`
}
// Explanations read exactly the values used in the dashboard. No input HTML.
function evidence(row,focus,item){
 const active=row.factors.filter(f=>f.value!==null)
 const values=pairs=>`<div class="chatStats">${pairs.map(([key,val])=>`<span>${key}<b>${val}</b></span>`).join('')}</div>`
 const plot=(title,items)=>`<b class="plotTitle">${title}</b>${items.map(([label,share,n])=>`<div class="chatBar"><span>${label}</span><i aria-hidden="true"><i style="width:${share*100}%"></i></i><b>${n}</b></div>`).join('')}`
 if(focus===5){
   if(!item)return ''
   const data=facts[item.id]
   return values(data.slice(0,-1))+`<div class="plotNote">${data[data.length-1]}</div>
    <div class="chatPages">${item.links.map(([stem,n])=>`<a href="#pdf/${stem}/${n}">${icon('doc')}${stem.split('-')[1]} · с. ${n}</a>`).join('')}</div>`
 }
 if(focus===6&&!row.raex)return values([['Индекс риска',row.score]])
 if(focus===6)return values([['Индекс риска',row.score],['Рейтинг RAEX',row.raex]])+'<div class="plotNote">У рейтинга RAEX своя шкала. Сравнивать его с индексом напрямую нельзя.</div>'
 if(focus===7){
  const groups=[['Подтверждено',row.confirmed],['Цель не достигнута',row.missed],['Факт опровергнут',row.facts],['Класс D',row.declarations]]
  return plot('Доля заявлений в каждой группе',groups.map(([title,n])=>[title,n/row.total,pc(n/row.total)]))
 }
 if(focus>=0){
   const f=row.factors[focus]
   if(f.value===null)return `<div>${f.explain}</div>`
   return `<b class="plotTitle">${f.formula}</b>`+values([['Значение',fmt(f.value)],['Вес',pc(f.weight)],['Вклад',fmt(f.contribution)]])
 }
 const sum=active.reduce((n,f)=>n+f.contribution,0)
 return plot('Из чего складывается индекс',active.map(f=>[f.name,sum?f.contribution/sum:0,fmt(f.contribution)]))+
   `<div class="plotTotal">Индекс риска<b>${row.score}</b></div><div class="plotNote">Вариант E. Вклады округлены до тысячных.</div>`
}
function connectChat(row){
 row.rank=rows.indexOf(row)+1
 const chat=$('chatWindow'), feed=$('messages'), input=$('question'), error=$('refusal')
 let context=-1,caseIndex=0,expanded=false,savedPosition=null
 let refs=[],activeCall=null
 const modes=$('answerMode').querySelectorAll('button')
 modes.forEach((button,i)=>button.onclick=()=>{
   expanded=!!i
   modes.forEach(b=>b.setAttribute('aria-pressed',String(b===button)))
 })
 const follow=()=>{feed.scrollTop=feed.scrollHeight;$('jump').hidden=true}
 const say=(who,msg,source,details,openDetails=expanded)=>{
   const outer=document.createElement('div')
   outer.className=who
   const p=document.createElement('p')
   p.textContent=msg
   if(who==='theirs'){
    for(const [i,seg] of msg.split(/(\d+(?:[,.]\d+)?(?:%| %|\/\d+)?)/g).entries()){
      if(!i)p.textContent=seg
      else if(i%2){const b=document.createElement('strong');b.textContent=seg;p.append(b)}
      else p.append(seg)
    }
   }
   outer.append(p)
   if(source||details){
    const actions=document.createElement('div')
    actions.className='answerActions'
    if(details){
     const chart=document.createElement('div'),toggle=document.createElement('button')
     chart.className='chatData'
     const isCase=!!source&&context===5
     chart.innerHTML=(isCase?'<div class="caseText"></div>':'')+details
     const label=isCase?'Данные и страницы':'Показать разбор'
     function setVisible(open){
       if(isCase){
         p.hidden=open
         if(open)chart.querySelector('.caseText').textContent=msg.split('Страницы PDF')[0].trim()
       }
       toggle.setAttribute('aria-expanded',String(open))
       toggle.textContent=open?'Свернуть':label
       chart.hidden=!open
     }
     setVisible(openDetails)
     toggle.onclick=()=>{
       const before=toggle.getBoundingClientRect().top
       setVisible(chart.hidden)
       feed.scrollTop+=toggle.getBoundingClientRect().top-before
     }
     outer.append(chart)
     actions.append(toggle)
    }
    if(source){
     const a=document.createElement('a')
     a.href=source;a.target='_blank';a.rel='noopener noreferrer';a.textContent='Источник ↗'
     actions.append(a)
    }
    outer.append(actions)
   }
   feed.append(outer)
   return outer
 }
 function size(){
   input.style.height='auto'
   input.style.height=Math.min(input.scrollHeight,112)+'px'
   $('submitQ').disabled=!!activeCall||!input.value.trim()
 }
 function prompts(open){
   $('prompts').hidden=!open
   $('togglePrompts').setAttribute('aria-expanded',String(open))
   follow()
 }
 function send(raw,prior=refs){
   const text=raw.trim()
   if(!text||activeCall)return
   error.textContent=''
   input.value=''
   size()
   if(privateQuestion.test(text)||text.length<2){
     error.textContent='Здесь можно спросить только об отчёте. Не вводите личные данные.'
     input.setAttribute('aria-invalid','true')
     follow();return
   }
   input.removeAttribute('aria-invalid')
   $('chatStart').hidden=true
   chat.removeAttribute('data-empty')
   chat.querySelector('.conversation').hidden=false
   $('togglePrompts').hidden=false
   prompts(false)
   const mine=say('mine',text)
   ask(text,expanded?'detail':'brief',prior,mine)
   follow()
 }
 // Keep the dashboard's math for charts and for clearly labelled service failures.
 function fallback(result,detail){
   context=result.focus
   const item=row.cases.find(x=>result.text.includes(x.title))
   refs=localRefs(row,context,item)
   const src=context>=0&&context<5?summaryFolder+row.factors[context].src:
    context===5?item?.url:
    context===6&&row.raex?raexUrl:summaryFolder+'Сводка_30_компаний.csv'
   const details=/^(Гринвошинг|Сравниваем)/.test(result.text)?'':evidence(row,context,item)
   const outer=say('theirs',result.text,src,details,detail)
   const note=document.createElement('span')
   note.className='answerOrigin'
   note.textContent='Готовый расчёт · чат недоступен'
   outer.prepend(note)
 }
 async function ask(text,mode,prior,mine){
   const detail=mode==='detail'
   const pending=document.createElement('div')
   pending.className='thinking'
   pending.setAttribute('role','status')
   pending.textContent='Сверяю данные отчёта…'
   feed.append(pending)
   const request=activeCall=new AbortController()
   const timeout=setTimeout(()=>request.abort(),18000)
   chat.setAttribute('aria-busy','true')
   $('togglePrompts').disabled=true
   size()
   const data=caseIndex?{...row,cases:[row.cases[caseIndex],row.cases[0]]}:row
   const focus=context
   try{
     const result=await requestExplanation(row.code,text,mode,prior,request.signal)
     if(activeCall!==request||!chat.isConnected)return
     if(result.status==='busy'){
       say('theirs','Сейчас много вопросов. Повторите свой вопрос через минуту.')
     }else if(result.status==='unrelated'){
       mine.remove()
       error.textContent='Здесь можно спросить только об отчёте и его расчётах.'
       input.setAttribute('aria-invalid','true')
       if(!feed.querySelector('.mine')){
         $('chatStart').hidden=false
         chat.setAttribute('data-empty','')
         chat.querySelector('.conversation').hidden=true
         $('togglePrompts').hidden=true
         prompts(true)
       }
     }else if(result.status==='insufficient'){
       say('theirs','В материалах этой компании не нашлось достаточно данных. Уточните показатель и год отчёта.')
     }else{
       refs=result.sources.map(s=>s.id)
       const local=answerQuestion(text,data,focus)
       if(result.status==='excerpt'&&local.ok&&local.focus!==5){
         fallback(local,detail)
         return
       }
       const factor=refs.find(k=>k[0]==='F'), example=refs.find(k=>k[0]==='C')
       if(example)caseIndex=Number(example[1])
       context=example?5:local.ok?local.focus:factor?Number(factor[1]):-1
       const chart=local.ok&&!example&&(factor||refs.includes('S'))&&local.focus!==5?
         evidence(row,local.focus):''
       const outer=say('theirs',result.answer,null,chart,detail)
       showSources(outer,result,row)
     }
   }catch{
     if(activeCall!==request||!chat.isConnected)return
     const local=answerQuestion(text,data,focus)
     if(local.ok)fallback(local,detail)
     else say('theirs','Чат сейчас недоступен. Попробуйте ещё раз чуть позже.')
   }finally{
     clearTimeout(timeout)
     pending.remove()
     if(activeCall===request){
       activeCall=null
       $('togglePrompts').disabled=false
       chat.removeAttribute('aria-busy')
       size();follow()
     }
   }
 }
 $('askForm').onsubmit=e=>{e.preventDefault();send(input.value);if(matchMedia('(pointer:fine)').matches)input.focus()}
 input.oninput=()=>{error.textContent='';input.removeAttribute('aria-invalid');size()}
 input.onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();send(input.value)}}
 $('togglePrompts').onclick=()=>prompts($('prompts').hidden)
 $('prompts').onclick=e=>{const b=e.target.closest('button');if(b)send(b.textContent,[])}
 feed.onscroll=()=>{$('jump').hidden=feed.scrollHeight-feed.clientHeight-feed.scrollTop<100}
 $('jump').onclick=follow
 // Follow the visible area when the software keyboard changes the mobile viewport.
 const sync=()=>{
   if($('chatPage').hidden||!window.visualViewport)return
   const pin=$('jump').hidden
   chat.style.setProperty('--visible',visualViewport.height+'px')
   chat.style.setProperty('--offset',visualViewport.offsetTop+'px')
   chat.toggleAttribute('compact',visualViewport.height<565)
   if(pin)follow()
 }
 let events
 return {
  leave(){
    savedPosition=feed.scrollTop
    events?.abort()
    input.blur()
  },
  show(id=-1){
    error.textContent=''
    input.removeAttribute('aria-invalid')
    for(const image of chat.querySelectorAll('.chatBooks img[data-src]')){
     image.onerror=()=>{image.hidden=true}
     image.src=image.dataset.src
     delete image.dataset.src
    }
    events?.abort()
    events=new AbortController()
    for(const name of ['resize','scroll'])window.visualViewport?.addEventListener(name,sync,{signal:events.signal})
    sync();size()
    if(id>=0){
     caseIndex=id>=10?id-10:0
     context=id>=10?5:id
     const draft=input.value
     send(id>=10?'Как проверили это заявление?':`Как рассчитан показатель «${row.factors[id].name}»?`,[id>=10?'C'+caseIndex:'F'+id])
     input.value=draft;size()
    }
    if(matchMedia('(pointer:fine)').matches)input.focus({preventScroll:true})
    else $('chatHeading').focus({preventScroll:true})
    if(savedPosition!==null&&id<0)feed.scrollTop=savedPosition
    else follow()
    savedPosition=null
  }
 }
}
