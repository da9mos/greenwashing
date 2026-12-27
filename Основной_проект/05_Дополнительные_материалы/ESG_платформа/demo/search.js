const $=id=>document.getElementById(id)
const {q,lite,norm,esc,glyph,logo,catalogue,files,filter,loadReport,reduced,connect,dismiss}=window.esgSearch
delete window.esgSearch
let current,timer,controller,chatUI
const stages=['Поиск отчётов','Разбор документов','Выделение заявлений','Проверка фактов','Сводка по годам','Контроль качества','Расчёт индекса']
const icon=glyph
let fetching,rendered,forceTop=false
function loadBooks(){
 if(window.libraryUI)return Promise.resolve(true)
 return fetching||=new Promise(resolve=>{
   const script=document.createElement('script')
   script.src=files.library
   script.fetchPriority=document.body.dataset.page==='home'?'auto':'high'
   script.onload=script.onerror=()=>{
     if(!window.libraryUI){fetching=null;script.remove()}
     resolve(Boolean(window.libraryUI))
   }
   document.head.append(script)
 })
}
let guidePromise
function loadGuide(){
 if(window.esgGuide)return Promise.resolve(true)
 return guidePromise||=new Promise(resolve=>{
   const tag=document.createElement('script')
   tag.src=files.guide
   tag.onload=tag.onerror=()=>{
     if(!window.esgGuide){
       guidePromise=null
       tag.remove()
       $('openGuide').textContent='Загрузить этапы ещё раз'
     }
     resolve(!!window.esgGuide)
   }
   document.head.append(tag)
 })
}
let marks=false
function loadMarks(){
 if(marks)return
 marks=true
 const sprite=document.createElement('script')
 sprite.src=files.marks
 sprite.fetchPriority='low'
 document.head.append(sprite)
}
function prepare(){
 if(!lite)loadMarks()
 q.addEventListener('input',loadMarks,{once:true})
 $('down').addEventListener('click',loadMarks,{once:true})
 $('companies').addEventListener('pointerdown',()=>loadBooks(),{once:true})
 const observer=new IntersectionObserver(entries=>{
   for(const entry of entries){
     if(!entry.isIntersecting)continue
     const t=entry.target
     if(t.id==='companies'){
       loadMarks()
       if(!navigator.connection?.saveData)loadBooks()
       if(!lite)loadGuide()
     }
     else loadGuide()
     observer.unobserve(t)
   }
 },{rootMargin:'0px'})
 for(const el of document.querySelectorAll('#companies,#guide'))observer.observe(el)
}
prepare()
function page(id,title){
 if(document.body.dataset.page==='chatPage'&&id!=='chatPage')chatUI?.leave()
 if(id!=='reader'){window.libraryUI?.release();$('reader').replaceChildren()}
 for(const k of ['home','pending','lookup','report','runReport','chatPage','company','reader'])$(k).hidden=k!==id
 document.body.dataset.page=id
 document.title='Сбер · '+title
 scrollTo(0,0)
}
function stop(){
 clearInterval(timer);clearTimeout(timer);controller?.abort();current=null
 $('cancel').disabled=false
 $('cancel').textContent='Отменить'
 $('prior').hidden=$('runSteps').hidden=true
 $('runSteps').open=false
 $('pending').classList.remove('liveRun')
}
function closeDialogs(){for(const d of document.querySelectorAll('dialog[open]'))d.close()}
function push(hash,extra={}){
 history.replaceState({...history.state,y:scrollY},'',location.href)
 history.pushState({...extra,from:document.body.dataset.page,depth:(history.state?.depth||0)+1},'',hash)
}
function home(restore=false){
 stop();closeDialogs()
 page('home','Детектор гринвошинга')
 const picture=document.querySelector('.plush[data-deferred]')
 if(picture){picture.src=picture.dataset.deferred;delete picture.dataset.deferred}
 $('chatPage').replaceChildren();chatUI=null
 $('lookup').replaceChildren();$('report').replaceChildren();$('company').replaceChildren();$('runReport').replaceChildren();rendered=null
 q.value='';filter()
 const state=history.state
 const code=state?.selected
 if(restore&&!forceTop&&state?.y){
   scrollTo(0,state.y)
   const item=code&&[...document.querySelectorAll('.co')].find(b=>b.dataset.code===code)
   if(item)item.focus({preventScroll:true})
 }else $('pageTitle').focus({preventScroll:true})
 forceTop=false
}
function toHome(top=false){
 forceTop=top
 const depth=history.state?.depth
 if(depth&&depth<history.length)history.go(-depth)
 else{history.replaceState(null,'',location.pathname);home()}
}
function cancel(){
 if(history.state?.depth)history.back()
 else toHome(true)
}
function toList(){
 history.replaceState(null,'',location.pathname);home()
 $('catalogue-title').parentNode.parentNode.scrollIntoView({block:'start'})
}
function restoreReport(s){
 stop();closeDialogs()
 page('report',s.name)
 scrollTo(0,history.state?.y||0)
 $('companyTitle').focus({preventScroll:true})
}
async function openBooks(s,stem,n,checked){
 stop();closeDialogs();dismiss()
 loadMarks()
 const key=current={...s}
 const target=stem?'reader':'company'
 page(target,s.name)
 const out=$(target)
 if(!window.libraryUI){
   out.innerHTML='<div class="waitBooks" role="status">Загружаем отчёты…</div>'
   const ok=await loadBooks()
   if(current!==key)return
   if(!ok){
    out.innerHTML='<div class="waitBooks"><p>Не удалось загрузить отчёты.</p><button class="action">Повторить</button> <button class="link">Назад</button></div>'
    out.querySelector('.action').onclick=()=>openBooks(s,stem,n,checked)
    out.querySelector('.link').onclick=cancel
    return
   }
 }
 if(stem){
   const ok=window.libraryUI.reader(s,stem,n,()=>{
      if(history.state?.depth&&['company','home','report','chatPage'].includes(history.state.from))history.back()
      else {history.replaceState(null,'','#company/'+s.code);profile(s,true)}
   })
   if(ok){$('readTitle').focus({preventScroll:true});return}
   history.replaceState(null,'','#company/'+s.code)
   return profile(s,true)
 }
 const fromReport=history.state?.from==='report'
 window.libraryUI.company(s,{
   checked,fromReport,
   back(reset){
     if(reset)return toHome(true)
     if(history.state?.depth&&!checked)return history.back()
     if(history.state?.depth&&checked)return toHome(false)
     toList()
   },
   check:()=>start(s),
   open(doc){
     push('#pdf/'+doc+'/1')
     openBooks(s,doc,1,false)
   }
 })
 $('profileTitle').focus({preventScroll:true})
 if(history.state?.y)scrollTo(0,history.state.y)
}
function profile(s,pop=false,checked=false){
 if(!pop){
   if(document.body.dataset.page==='home')history.replaceState({...history.state,selected:s.code},'',location.href)
   push('#company/'+s.code)
 }
 return openBooks(s,null,1,checked)
}
const chatFile=()=>location.pathname.endsWith('/chat.html')
function openChat(s,id=-1,fromHistory=false){
 stop();closeDialogs()
 const address=(location.protocol==='file:'?'#chat/':'./chat.html#')+s.code
 if(!fromHistory)push(address,{done:true})
 else if(!chatFile())history.replaceState(history.state,'',address)
 page('chatPage','Чат по отчёту · '+s.name)
 $('chatBack').onclick=()=>{
    if(history.state?.from==='report'&&history.state.depth>0&&history.length>1)return history.back()
    history.replaceState({done:true},'',(location.protocol==='file:'?'#':'./#')+s.code)
    restoreReport(s)
 }
 chatUI.show(id)
}
function route(){
 let path=location.hash.slice(1)
 if(chatFile()){
   if(/^[A-Z]{4}$/.test(path)&&catalogue.some(c=>c.code===path&&c.rated))path='chat/'+path
   else history.replaceState(history.state,'','./'+location.hash)
 }
 if(path.startsWith('run/'))return resumeRun(path.slice(4))
 const doc=/^pdf\/(([A-Z]{4})-\d{4}-(?:our|go|io|eo))(?:\/(\d{1,3}))?$/.exec(path)
 const code=doc?doc[2]:path.replace(/^(?:chat|company)\//,'')
 const selected=catalogue.find(c=>c.code===code)
 if(/^method(?:\/[0-7])?$/.test(path)){
    const y=history.state?.y
    home()
    if(y&&window.esgGuide){scrollTo(0,y);return}
    return openGuide(+(path.split('/')[1]||0),false)
 }
 if(selected){
   if(doc)return openBooks(selected,doc[1],+doc[3]||1,false)
   if(path.startsWith('company/'))return profile(selected,true)
   if(history.state?.checked)return profile(selected,true,true)
   if(rendered===code&&(history.state?.done||path.startsWith('chat/'))){
     if(path.startsWith('chat/'))openChat(selected,-1,true)
     else restoreReport(selected)
     return
   }
   return start(selected,true,path.startsWith('chat/'))
 }
 if(/^\d{10}$/.test(history.state?.typed))return start({name:history.state.typed},true)
 home(true)
}
window.onpopstate=route
$('brandHome').onclick=e=>{e.preventDefault();dismiss();toHome(true)}
$('cancel').onclick=()=>current?.live?cancelRun(current):cancel()
const motion=()=>reduced.matches?'instant':'smooth'
async function openGuide(index=0,smooth=true){
 dismiss();loadMarks()
 if(smooth&&location.hash.startsWith('#method'))history.replaceState(null,'',location.pathname+location.search)
 const button=$('openGuide')
 if(button)button.textContent='Загружаем этапы…'
 const target=$('guide')
 $('guideTitle').focus({preventScroll:true})
 const ok=loadGuide()
 target.scrollIntoView({block:'start',behavior:smooth?motion():'instant'})
 if(await ok&&document.body.dataset.page==='home'&&index)window.esgGuide.go(index,false)
}
$('openGuide').onclick=$('how').onclick=$('moreGuide').onclick=()=>openGuide()
$('topSearch').onclick=()=>{
 if(location.hash.startsWith('#method'))history.replaceState(null,'',location.pathname+location.search)
 scrollTo({top:0,behavior:motion()});q.focus({preventScroll:true})
}
document.addEventListener('click',e=>{
 const link=e.target.closest('a[href^="#"]')
 if(!link||link.classList.contains('readBook')||e.metaKey||e.ctrlKey||e.altKey||e.shiftKey||e.button!==0)return
 if(link.id==='prior'||link.closest('#runReport')){
   e.preventDefault()
   push(link.hash)
   route()
 }else if(link.hash.startsWith('#pdf/')){
   e.preventDefault()
   const fromChat=!!link.closest('#chatWindow')
   push((fromChat?'./':'')+link.hash,{fromChat,citation:link.citation})
   route()
 }else if(link.closest('#guide')&&link.hash==='#CHMF'){
   e.preventDefault();start(catalogue.find(c=>c.code==='CHMF'))
 }
})
if($('how').dataset.queued)openGuide()
function showLookup(s,data){
 if(current!==s)return
 const ambiguous=data.status==='ambiguous'
 const unavailable=data.status==='unavailable'
 const heading=ambiguous?'Уточните компанию':unavailable?'Поиск недоступен':'Компания не найдена'
 let body=''
 if(ambiguous){
  body=`<p>По запросу «${esc(s.name)}» несколько совпадений.</p><div class="documents">${(data.options||[]).filter(o=>o.inn).map(o=>`<button data-inn="${esc(o.inn)}">${esc(o.name)} <small>ИНН ${esc(o.inn)}</small></button>`).join('')}</div>`
 }else body=`<p>${unavailable?'Не удалось получить ответ из реестра. Попробуйте ещё раз.':'Проверьте ИНН '+esc(s.name)+' или введите название компании.'}</p>`
 $('lookup').innerHTML=`<section class="identity">
  <h1 id="foundTitle" tabindex="-1">${esc(heading)}</h1>${body}
  <div class="actions"><button id="revise" class="action">Изменить запрос</button>
  ${unavailable?'<button class="link" id="lookupRetry">Повторить</button>':''}</div></section>`
 page('lookup',heading)
 $('foundTitle').focus({preventScroll:true})
 $('revise').onclick=()=>{
   history.replaceState(null,'',location.pathname)
   home()
   q.value=s.name;filter();q.focus();q.select()
 }
 $('lookupRetry')?.addEventListener('click',()=>start({name:s.name},true))
 for(const b of document.querySelectorAll('[data-inn]'))b.onclick=()=>{
  history.replaceState({check:true,typed:b.dataset.inn},'',location.pathname)
  start({name:b.dataset.inn},true)
 }
}
async function lookup(s){
 const abort=controller=new AbortController()
 const timeout=setTimeout(()=>abort.abort(),12500)
 try{
  const response=await fetch('./api/company',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:s.name}),signal:abort.signal,credentials:'same-origin',redirect:'error',cache:'no-store'})
  if(response.status===400)return {status:'unknown'}
  if(!response.ok)throw Error()
  const result=await response.json()
  if(!['ambiguous','verified','unknown','unavailable'].includes(result.status))throw Error()
  return result
 }catch{return {status:'unavailable'}}
 finally{clearTimeout(timeout)}
}
const plural=(n,a,b,c)=>n+' '+(n%100>10&&n%100<15?c:n%10===1?a:n%10>=2&&n%10<=4?b:c)
function step(index,title){
 const active=index>=0
 $('pending').dataset.step=String(index)
 const n=document.createElement('span')
 n.textContent=title
 let detail=''
 if(active){
  const label=document.createElement('b');label.textContent='Этап '+index
  n.prepend(label)
  const [docs,pages,total,yes,no,open,risk]=figures[current.code]
  detail=[
    plural(docs,'отчёт','отчёта','отчётов')+' · 2023–2025',
    plural(pages,'страница','страницы','страниц')+' в документах',
    plural(total,'заявление','заявления','заявлений')+' в проверке',
    'Подтверждено — '+yes+' · Класс C — '+no,
    'Класс D — '+(total-yes-no)+' из '+total,
    'Тест моделей · '+overview.tested+' из '+overview.tested+' проверено · '+overview.agreed+' совпадения',
    'Индекс риска — '+risk
  ][index]
 }
 $('currentStep').replaceChildren(n)
 const result=document.createElement('span')
 result.textContent=detail
 $('processing').replaceChildren(result)
}
async function finish(s){
 if(!s||current!==s)return
 $('retry').hidden=true
 if(!window.drawReport)step(-1,'Открываем разбор')
 const ok=await s.file
 if(current!==s)return
 if(!ok){
  $('retry').hidden=false
  $('loadingNote').textContent='Проверьте подключение к сети.'
  return
 }
 rendered=s.code
 history.replaceState({...history.state,done:true},'',location.href)
 chatUI=window.drawReport(s,()=>toHome(true),code=>start(catalogue.find(c=>c.code===code)),()=>profile(s),id=>openChat(s,id))
 if(s.chat)openChat(s,-1,true)
 else{
   page('report',s.name)
   $('companyTitle').focus({preventScroll:true})
 }
 enableCache()
}
$('retry').onclick=()=>{if(current){current.file=loadReport();finish(current)}}
let registration
function enableCache(){
 if('serviceWorker' in navigator&&location.pathname==='/esg/'){
   registration||=navigator.serviceWorker.register('./sw.js',{scope:'./',updateViaCache:'none'}).catch(()=>{registration=null})
 }
}
// Wait until the page is usable. Never compete with the first search on a metered connection.
if(!lite&&!location.hash)addEventListener('load',()=>setTimeout(enableCache,3900),{once:true})
function start(choice,pop=false,chat=false){
 stop();closeDialogs();dismiss()
 loadMarks()
 const s=current={...choice}
 if(!pop){
   const from=document.body.dataset.page
   if(from==='report')history.replaceState({...history.state,done:false},'','#'+s.code)
   else push(s.code?'#'+s.code:location.pathname,{typed:s.code?null:s.name,check:true})
 }
 $('pending').dataset.step='0'
 $('pendingCompany').innerHTML=(s.code?logo(s):'')+`<span>${esc(s.name)}</span>`
 $('retry').hidden=true
 $('loadingNote').textContent=''
 $('waitTitle').textContent=s.rated?'Как мы проверили отчёты':s.code?'Ищем отчёты':'Ищем компанию'
 $('pending').classList.toggle('busy',!s.rated)
 page('pending','Проверка · '+s.name)
 $('waitTitle').focus({preventScroll:true})
 const bar=$('progress')
 if(!s.rated){
   bar.removeAttribute('value')
   step(-1,s.code?'Сверяем годы публикаций':'Сверяем название с реестрами')
   if(s.code)loadBooks()
   const result=s.code?Promise.resolve({status:'verified'}):lookup(s)
   Promise.all([result,new Promise(resolve=>setTimeout(resolve,reduced.matches?0:560))]).then(([data])=>{
     if(current!==s)return
     if(s.code){
       history.replaceState({...history.state,checked:true},'',location.href)
       profile(s,true,true);return
     }
     if(data.status==='verified'&&data.name){
      startRun({name:data.name},true)
     }else showLookup(s,data)
   })
   return
 }
 s.file=loadReport()
 if(pop&&chat){s.chat=true;finish(s);return}
 const t0=Date.now(),duration=3850
 let last=-1
 function tick(){
  const elapsed=Math.min(duration,Math.max(0,Date.now()-t0))
  const pct=Math.floor(100*elapsed/duration)
  const seconds=Math.ceil((duration-elapsed)/1000)
  bar.value=pct
  $('pending').style.setProperty('--progress',pct+'%')
  $('pct').textContent=pct+'%'
  $('time').textContent='Осталось 00:'+String(seconds).padStart(2,'0')
  const i=Math.min(6,Math.floor(elapsed*7/duration))
  if(last!==i){last=i;step(i,stages[i])}
  if(elapsed>=duration){clearInterval(timer);timer=setTimeout(()=>finish(s),190)}
 }
 tick();timer=setInterval(tick,70)
}

connect((s,pop,kind)=>{
 if(kind==='route')return route()
 if(kind==='profile')return profile(s)
 if(/^\d{10}$/.test(s.name))return start(s,pop)
 startRun(s)
})
