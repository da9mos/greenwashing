// Loaded only as the user approaches the catalogue. Only a single PDF page is fetched per turn.
const style=document.createElement('style')
style.textContent=styles
document.head.append(style)
const $=id=>document.getElementById(id)
const cover=(d,hash=d.version)=>'./covers/'+d.key+'-'+hash+'.webp'
const reportRoot=location.protocol==='file:'?'https://synapt.tech/esg/':'./'
const pdf=d=>reportRoot+'reports/'+d.key+'.pdf'
const pages=d=>d.pages+' стр.'
const mb=d=>String(d.mb).replace('.',',')+' МБ'
const symbolPrefix=$('dataset')?'book-':''
const icon=id=>`<svg class="icon" aria-hidden="true"><use href="#${symbolPrefix}${id}"/></svg>`
const anchor=(el,act)=>el.onclick=e=>{if(e.button===0&&!e.altKey&&!e.shiftKey&&!e.metaKey&&!e.ctrlKey){e.preventDefault();act()}}
let life
function release(){life?.abort();life=null}
function company(c,{back,check,open,checked,fromReport}){
 release()
 const {docs,about,reason}=books[c.code]
 const out=$('company')
 // Returning from the reader keeps the decoded covers, including any full-size retries.
 const profile=[c.code,!!checked,!!fromReport].join('-')
 if(out.dataset.profile===profile&&out.querySelectorAll('.bookCover img.ready').length===docs.length)return
 out.dataset.profile=profile
 out.innerHTML=`<div class="profileNav"><button id="profileBack">${icon('arrow')}${fromReport?'К анализу':'Компании выборки'}</button></div>
 <section class="business">
  <div class="bizLogo" aria-hidden="true"><div><svg class="logo"><use href="#logo${c.code}"/></svg></div></div>
  <h1 class="${c.name.length>16?'longName':''}" id="profileTitle" tabindex="-1">${c.name}</h1><p class="about">${about}</p>
  <div class="profileAction">${checked?`<p class="reason" role="status">Индекс не рассчитан. ${reason.replaceAll("&","&amp;").replaceAll("<","&lt;")}</p><button id="resetProfile">Новый поиск</button>`:'<button id="checkCompany">Проверить</button>'}</div>
 </section>
 <section aria-labelledby="booksTitle" class="editions">
  <div class="booksHeading"><h2 id="booksTitle">Отчёты <span>${docs.length}</span></h2><span>${docs.at(-1).year}–${docs[0].year}</span></div>
  <div class="books" style="--count:${docs.length}">
   ${docs.map(d=>`<article class="bookCard">
    <a class="readBook" href="#pdf/${d.key}/1" aria-label="Читать. ${d.title}, ${d.year} год">
     <div class="shelf" aria-hidden="true">
      <div class="bookCover" style="--ratio:${(d.w/d.h).toFixed(5)}">
       <span class="binding"><b>PDF</b><strong>${d.year}</strong></span>
       <img width="${d.w}" height="${d.h}" alt="" fetchpriority="high" decoding="async">
      </div>
     </div>
     <div class="bookMeta"><strong>${d.year}</strong><span>${d.title}</span><small>PDF · ${pages(d)} · ${mb(d)}</small></div>
    </a>
    <a class="original" href="${pdf(d)}" download aria-label="Скачать PDF. ${d.title}, ${d.year} год" title="Скачать PDF">${icon('getPdf')}</a>
    </article>`).join('')}
  </div>
 </section>`
 $('profileBack').onclick=()=>back(false)
 if(!checked)$('checkCompany').onclick=check
 else $('resetProfile').onclick=()=>back(true)
 for(const [i,link] of out.querySelectorAll('.readBook').entries()){
   anchor(link,()=>open(docs[i].key))
   const image=link.querySelector('img'),d=docs[i]
   image.onload=()=>image.classList.add('ready')
   image.onerror=()=>{
     // A stale cache or missing thumbnail must not break the PDF link or collapse the book.
     image.onerror=()=>image.remove()
     image.src=cover(d)
   }
   image.src=cover(d,d.thumb)
 }
}
function reader(c,stem,n,back,citation=history.state?.citation){
 release()
 const d=books[c.code].docs.find(x=>x.key===stem)
 if(!d)return false
 life=new AbortController()
 const {signal}=life
 const root=$('reader')
 const register=!!$('dataset')
 const cited=citation?.stem===stem?citation.page:0
 let kind=0,boxes=[]
 const backLabel=register?'К заявлениям':history.state?.fromChat?'К чату':history.state?.from==='report'?'К анализу':history.state?.from==='home'?'К методике':'К компании'
 root.innerHTML=`<div class="readerHead">
  <button id="readerBack" aria-label="${backLabel}">${icon('arrow')}<span>${backLabel==='К компании'?c.name:backLabel}</span></button>
  <h1 tabindex="-1" id="readTitle"><span class="fullTitle">${d.title}</span><span class="shortTitle">${c.name}</span> · ${d.year}</h1>
  <div class="downloadActions"><a id="openPdf" target="_blank" rel="noopener noreferrer" href="${pdf(d)}">PDF ${icon('goOut')}</a><a id="downloadPdf" href="${pdf(d)}" download title="Скачать PDF" aria-label="Скачать PDF, ${mb(d)}">${icon('getPdf')}</a></div>
  ${cited?`<div class="citationBar">
    <button id="findQuote">Ищем строки · с. ${cited}</button>
    <button id="toggleInk" hidden aria-pressed="true">Скрыть выделение</button>
  </div>`:''}
 </div>
 <div class="pageStage" tabindex="0" aria-label="Страница PDF">
  <div id="paper"><div id="pageFrame"><img id="sheet" alt="" hidden><div id="ink" hidden aria-hidden="true"></div></div></div>
  <div id="paperWait" role="status"><b></b><span>Открываем страницу</span></div>
  <div id="pageError" role="status" hidden><p>Не удалось открыть страницу.</p><button id="retryPage">Повторить</button><a href="${pdf(d)}" target="_blank" rel="noopener noreferrer">Открыть PDF</a></div>
 </div>
 <div class="readerBar">
   <div class="pageBar"><button id="prevPage" aria-label="Предыдущая страница">${icon('next')}</button>
   <form id="jumpPage"><input id="pageNumber" type="text" inputmode="numeric" enterkeyhint="go" maxlength="3" autocomplete="off" aria-label="Страница PDF"><span>из ${d.pages}</span></form>
   <button id="nextPage" aria-label="Следующая страница">${icon('next')}</button></div>
   <div class="magBar"><button id="zoomOut" aria-label="Уменьшить">${icon('minusSign')}</button><button id="zoomFit" aria-label="Вписать страницу">100%</button><button id="zoomIn" aria-label="Увеличить">${icon('plusSign')}</button></div>
 </div>`
 const field=$('pageNumber'),stage=root.querySelector('.pageStage'),sheet=$('sheet')
 const levels=[1,1.5,2,3,4,5],clamp=x=>Math.min(d.pages,Math.max(1,x||1))
 let pos=clamp(n),level=0,ticket=0,hd=false,waiting=false
 const frame=$('pageFrame'),ink=$('ink')
 let marked=true,ratio=d.w/d.h
 // Fetch the page and its coordinates independently. A delayed index must never block reading.
 if(cited)Promise.resolve(citation.ink).then(coords=>{
   if(signal.aborted)return
   kind=coords[0];boxes=coords.slice(1)
   const label=['Выделение недоступно','Совпавшие фрагменты','Цитата','Фрагмент источника','Повторы цитаты'][kind]
   $('findQuote').textContent=label+' · с. '+cited
   for(const [x,y,w,h] of boxes){
     const line=document.createElement('i')
     Object.assign(line.style,{left:x/100+'%',top:y/100+'%',width:w/100+'%',height:h/100+'%'})
     ink.append(line)
   }
   if(pos===cited&&kind){
     zoomToText()
     fit(true)
     showInk()
     centerQuote()
   }
 })
 function showInk(){
   ink.hidden=!(marked&&kind&&pos===cited&&!waiting&&!sheet.hidden)
   if(!kind)return
   $('toggleInk').hidden=pos!==cited
   $('toggleInk').setAttribute('aria-pressed',String(marked))
   $('toggleInk').textContent=marked?'Скрыть выделение':'Выделить строки'
 }
 function centerQuote(){
   const line=ink.firstElementChild
   if(!line||ink.hidden)return
   const first=line.getBoundingClientRect(),area=stage.getBoundingClientRect()
   const lines=[...ink.children].map(i=>i.getBoundingClientRect())
   const last=lines.reverse().find(r=>r.top>=first.top&&r.bottom-first.top<area.height*.75&&Math.abs(r.left-first.left)<area.width*.5)||first
   stage.scrollBy({left:first.left-area.left+(first.width-area.width)/2,
     top:(first.top+last.bottom-area.height)/2-area.top,behavior:'instant'})
 }
 if(cited)$('findQuote').onclick=()=>{
   marked=true
   if(pos!==cited)go(cited)
   else{showInk();centerQuote()}
 }
 if(cited)$('toggleInk').onclick=()=>{marked=!marked;showInk()}
 function fit(center=false){
   if(!stage.isConnected||signal.aborted)return
   const w=stage.clientWidth,h=stage.clientHeight
   const full=Math.min(w-16,(h-20)*ratio)
   const width=full*levels[level],height=width/ratio
   const x=(stage.scrollLeft+w/2)/Math.max(1,stage.scrollWidth),y=(stage.scrollTop+h/2)/Math.max(1,stage.scrollHeight)
   frame.style.width=width+'px'
   frame.style.height=height+'px'
   $('paper').style.width=Math.max(w,width+16)+'px'
   $('paper').style.height=Math.max(h,height+20)+'px'
   if(center){stage.scrollTop=0;stage.scrollLeft=0}
   else {stage.scrollLeft=x*stage.scrollWidth-w/2;stage.scrollTop=y*stage.scrollHeight-h/2}
 }
 function fetchPage(upgrade=false){
   const key=++ticket
   const target=upgrade
   const big=new Image()
   big.fetchPriority=upgrade?'auto':'high'
   if(!upgrade){
     waiting=true;hd=false
     showInk()
     $('pageError').hidden=true
     $('paperWait').hidden=false
     sheet.hidden=true
     sheet.alt=`${c.name}. ${d.title}, ${d.year}. Страница PDF ${pos} из ${d.pages}`
     if(pos===1){
       // Reuse the card preview while the real page renders. Never wait for a full PDF.
       const card=$('company').querySelector(`a[href="#pdf/${stem}/1"] img.ready`)
       sheet.src=card?.currentSrc||cover(d,d.thumb)
       fit(true)
     }
     else sheet.removeAttribute('src')
   }
   big.onload=()=>{
     if(signal.aborted||ticket!==key)return
     ratio=big.naturalWidth/big.naturalHeight
     sheet.src=big.src;sheet.hidden=false;hd=target;waiting=false
     $('paperWait').hidden=true
     fit(!upgrade)
     showInk()
     if(!upgrade)centerQuote()
     if(level>0&&!hd&&pos!==cited)fetchPage(true)
     if(!upgrade&&!cited&&pos<d.pages&&!navigator.connection?.saveData&&!(navigator.connection?.downlink<1)){
       const next=pos+1
       setTimeout(()=>{
         if(signal.aborted||ticket!==key||document.hidden)return
         const ahead=new Image()
         ahead.fetchPriority='low'
         ahead.src=reportRoot+'pages/'+stem+'/'+next+'.webp'
       },550)
     }
   }
   big.onerror=()=>{
     if(signal.aborted||ticket!==key)return
     waiting=false
     if(!upgrade){sheet.hidden=true;$('paperWait').hidden=true;$('pageError').hidden=false}
   }
   big.src=`${reportRoot}pages/${stem}/${pos}${target?'-hd':''}.webp`
 }
 function zoomToText(){
   if(pos===cited&&kind&&stage.clientWidth<700){
     const fraction=boxes[0][2]/10000
     level=fraction<.30?3:fraction<.43?2:fraction<.60?1:0
     $('zoomFit').innerText=Math.round(levels[level]*100)+'%'
     $('zoomOut').disabled=!level
     $('zoomIn').disabled=false
   }
 }
 function go(value,first=false){
   const num=clamp(value)
   field.value=num
   if(!first&&num===pos)return
   pos=num
   $('prevPage').disabled=pos<=1
   $('nextPage').disabled=pos>=d.pages
   $('openPdf').href=pdf(d)+'#page='+pos
   zoomToText()
   history.replaceState(history.state,'','#pdf/'+stem+'/'+pos+(register?citation.suffix:''))
   fetchPage()
 }
 function magnify(next){
   level=Math.max(0,Math.min(levels.length-1,next))
   $('zoomFit').textContent=Math.round(levels[level]*100)+'%'
   $('zoomIn').disabled=level===levels.length-1
   $('zoomOut').disabled=level===0
   fit()
   if(pos===cited)centerQuote()
   if(level>0&&!hd&&!waiting)fetchPage(true)
 }
 $('readerBack').onclick=()=>back(stem)
 $('retryPage').onclick=()=>fetchPage()
 $('prevPage').onclick=()=>go(pos-1)
 $('nextPage').onclick=()=>go(pos+1)
 $('zoomIn').onclick=()=>magnify(level+1)
 $('zoomOut').onclick=()=>magnify(level-1)
 $('zoomFit').onclick=()=>magnify(0)
 field.onfocus=()=>field.select()
 const apply=()=>go(/^\d+$/.test(field.value)?Number(field.value):pos)
 field.onblur=apply
 $('jumpPage').onsubmit=e=>{e.preventDefault();apply();field.blur()}
 sheet.onload=()=>{
   if(signal.aborted)return
   if(waiting&&pos===1&&sheet.naturalWidth){sheet.hidden=false;$('paperWait').hidden=true}
   fit()
 }
 sheet.ondblclick=()=>magnify(level?0:2)
 window.addEventListener('keydown',e=>{
   if(e.key==='Escape'){e.preventDefault();back(stem);return}
   if(e.target===field||e.metaKey||e.altKey||e.ctrlKey)return
   if(['ArrowLeft','ArrowRight','PageUp','PageDown'].includes(e.key)){e.preventDefault();go(pos+(['ArrowLeft','PageUp'].includes(e.key)?-1:1))}
   if(['+','=','-'].includes(e.key)){e.preventDefault();magnify(level+(e.key==='-'?-1:1))}
 },{signal})
 let gesture
 stage.addEventListener('touchstart',e=>{gesture=e.touches.length===1?e.touches[0]:null},{passive:true})
 stage.addEventListener('touchend',e=>{
   if(!gesture||level||e.touches.length||visualViewport?.scale>1)return
   const x=e.changedTouches[0].clientX-gesture.clientX,y=e.changedTouches[0].clientY-gesture.clientY
   if(Math.abs(x)>60&&Math.abs(x)>2*Math.abs(y))go(pos+(x<0?1:-1))
   gesture=null
 },{passive:true})
 const ro=new ResizeObserver(()=>fit())
 ro.observe(stage)
 signal.addEventListener('abort',()=>ro.disconnect(),{once:true})
 magnify(0)
 go(pos,true)
 return true
}
window.libraryUI={company,reader,release}
