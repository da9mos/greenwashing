// The catalogue is small enough to search before the rest of the page has arrived.
const $=id=>document.getElementById(id)
$('how').onclick=e=>{e.currentTarget.dataset.queued='1'}
const q=$('q'), list=$('matches'), hero=$('welcome')
const nav=performance.getEntriesByType('navigation')[0]
const net=navigator.connection
const lite=Boolean(net?.saveData||net?.downlink<.5||nav&&performance.now()-nav.responseStart>730)
if(!lite)$('sberFonts').media='all'
const reduced=matchMedia('(prefers-reduced-motion:reduce)')
let action,pending,loaded,matches=[],ix=-1
const esc=x=>String(x).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))
const norm=s=>s.toLowerCase().replaceAll('ё','е').replace(/^(п?ао|ооо|оао|зао|ип)\s+/,'').replace(/[^\p{L}\p{N}]/gu,'')
const dismiss=()=>{if(hero.open)hero.close()}
history.scrollRestoration='manual'
window.scrollTo(0,0)
const glyph=(id,cls='icon')=>`<svg class="${cls}" aria-hidden="true"><use href="#${id}"/></svg>`
const logo=c=>glyph('logo'+c.code,'logo')
const catalogue=directory.map(([code,name,aliases,rated])=>({code,name,rated,keys:[name,code,...aliases].map(norm)}))
const shortNames={SHLZ:'ЩЛЗ',IRKN:'ИНК'}
const item=(c,compact=false)=>`${logo(c)}<span>${compact&&shortNames[c.code]?`<span class="lengthy">${esc(c.name)}</span><span class="abbr">${shortNames[c.code]}</span>`:esc(c.name)}</span>${c.rated?'':'<i class="unscored" aria-hidden="true"></i>'}`
function loadReport(){
 if(!loaded)loaded=new Promise(resolve=>{
   const s=document.createElement('script')
   s.src=files.report
   s.onload=s.onerror=()=>{
     if(!window.drawReport){loaded=null;s.remove()}
     resolve(!!window.drawReport)
   }
   document.head.append(s)
 })
 return loaded
}
function hideMatches(){
 list.hidden=true;list.replaceChildren();matches=[];ix=-1
 q.setAttribute('aria-expanded','false')
 q.removeAttribute('aria-activedescendant')
}
function filter(){
 hideMatches()
 $('reset').hidden=!q.value
 $('hint').textContent=''
 q.removeAttribute('aria-invalid')
 const k=norm(q.value.trim())
 if(!k)return
 const hits=catalogue.filter(c=>c.keys.some(a=>a.includes(k)))
 matches=hits.sort((a,b)=>Number(b.keys.includes(k))-Number(a.keys.includes(k))).slice(0,4)
 if(!matches.length||(matches.length===1&&matches[0].keys.includes(k)))return
 list.innerHTML=matches.map((c,i)=>`<div role="option" id="choice-${i}" data-i="${i}" aria-selected="false">${item(c)}</div>`).join('')
 list.hidden=false;q.setAttribute('aria-expanded','true')
}
function begin(choice){
 dismiss()
 hideMatches()
 q.blur()
 const selected=typeof choice==='string'?{name:choice}:choice
 if(action)action(selected)
 else {pending=selected;$('hint').textContent='Открываем проверку…'}
}
function submit(){
 const name=q.value.trim().replace(/\s+/g,' ')
 const k=norm(name)
 if(ix>=0&&matches[ix])return begin(matches[ix])
 if(k.length<2||!(/\p{L}/u.test(k)||/^\d{10}$/.test(k))||/[<>]/.test(name)){
   $('hint').textContent='Введите название компании или ИНН из 10 цифр.'
   q.setAttribute('aria-invalid','true');hideMatches();q.focus();return
 }
 const found=catalogue.find(c=>c.keys.includes(k))
 begin(found||name)
}
const syncKeyboard=()=>{
 const h=window.visualViewport?.height||innerHeight
 const active=document.activeElement===q&&h<Math.max(innerHeight,screen.height)*.78&&h<600
 document.documentElement.style.setProperty('--keyboard-height',h+'px')
 document.body.classList.toggle('typing',active)
}
window.visualViewport?.addEventListener('resize',syncKeyboard)
q.addEventListener('focus',syncKeyboard)
q.addEventListener('blur',()=>document.body.classList.remove('typing'))
q.oninput=filter
q.onclick=()=>{if(q.value)filter()}
q.onkeydown=e=>{
 if(e.isComposing)return
 if(e.key==='Escape'){if(!list.hidden)hideMatches();else $('reset').click();return}
 if(!['ArrowUp','ArrowDown'].includes(e.key))return
 if(list.hidden)filter()
 if(list.hidden||!matches.length)return
 e.preventDefault()
 ix=e.key==='ArrowDown'?(ix+1)%matches.length:ix<=0?matches.length-1:ix-1
 for(const [i,opt] of Array.from(list.children).entries())opt.setAttribute('aria-selected',String(i===ix))
 list.children[ix].scrollIntoView({block:'nearest'})
 q.setAttribute('aria-activedescendant','choice-'+ix)
}
document.addEventListener('pointerdown',e=>{if(!e.target.closest('.entry'))hideMatches()})
document.addEventListener('focusin',e=>{if(!e.target.closest('.entry'))hideMatches()})
list.onmousedown=e=>e.preventDefault()
list.onclick=e=>{const opt=e.target.closest('[data-i]');if(opt)begin(matches[+opt.dataset.i])}
$('reset').onclick=()=>{q.value='';filter();q.focus()}
$('search').onsubmit=e=>{e.preventDefault();submit()}
$('companies').onclick=e=>{
 const b=e.target.closest('.co')
 if(b&&!e.ctrlKey&&!e.metaKey&&!e.shiftKey&&!e.altKey&&e.button===0){
  e.preventDefault();dismiss();hideMatches()
  const c=catalogue.find(c=>c.code===b.dataset.code)
  if(action)action(c,false,'profile')
  else pending={...c,earlyProfile:true}
 }
}
$('down').onclick=()=>{
 hideMatches()
 $('catalogue-title').focus({preventScroll:true})
 $('catalogue-title').parentNode.parentNode.scrollIntoView({behavior:reduced.matches?'instant':'smooth',block:'start'})
}
window.esgSearch={q,lite,norm,esc,glyph,logo,catalogue,files,filter,loadReport,reduced,dismiss,connect(fn){
 action=fn
 if(pending)action(pending,false,pending.earlyProfile?'profile':'check')
 else if(location.hash){
   const hash=location.hash
   const show=()=>{if(location.hash===hash&&document.body.dataset.page==='home')fn(null,true,'route')}
   if(hero.open)hero.addEventListener('close',show,{once:true})
   else show()
 }
 pending=null
}}
performance.mark('search-ready')
const filters=$('catalogue-filters').querySelectorAll('button')
const rated=catalogue.filter(c=>c.rated).sort((a,b)=>b.rated.localeCompare(a.rated))
function renderList(list,ranked){
 const title=$('catalogue-title')
 title.firstChild.textContent=ranked?'Рейтинг по риску ':list===catalogue?'Компании выборки ':'Компании без индекса '
 title.querySelector('span').hidden=list!==catalogue
 $('companies').classList.toggle('riskList',ranked)
 $('companies').innerHTML=list.map((c,i)=>{
   const label=esc(c.name)+(ranked?', индекс риска '+c.rated:c.rated?'':', без индекса')
   const track=ranked?`<i class="indexTrack" aria-hidden="true"><i style="width:${Number(c.rated.replace(',','.'))*100}%"></i></i><b>${c.rated}</b>`:''
   return `<a href="#company/${c.code}" class="co" data-code="${c.code}" aria-label="${label}">${ranked?`<small>${i+1}</small>`:''}${item(c,true)}${track}</a>`
 }).join('')
}
renderList(catalogue,false)
const lists=[catalogue,rated,catalogue.filter(c=>!c.rated)]
filters.forEach((button,i)=>{
 const list=lists[i]
 if(i)button.querySelector('b').textContent=list.length
 button.onclick=()=>{
   filters.forEach(b=>b.setAttribute('aria-pressed',String(b===button)))
   renderList(list,i===1)
 }
})
if($('search').dataset.queued){delete $('search').dataset.queued;submit()}
else if(q.value)filter()
