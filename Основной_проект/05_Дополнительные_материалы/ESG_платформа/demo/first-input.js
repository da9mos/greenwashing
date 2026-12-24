// The form works even if the remaining HTML is still in transit.
const form=document.getElementById('search'), q=document.getElementById('q')
const welcome=document.getElementById('welcome'), hint=document.getElementById('hint')
if(location.pathname.endsWith('/chat.html')&&!location.hash)history.replaceState(null,'','./')
// Native modality blocks early clicks, tabbing and gestures. Keep a clock even
// with reduced motion or disabled CSS. Shared document URLs open their target.
if(!location.hash&&welcome.showModal){
 welcome.oncancel=e=>e.preventDefault()
 welcome.onclose=()=>performance.mark('welcome-dismissed')
 welcome.showModal()
 setTimeout(()=>{if(welcome.open)welcome.close()},1550)
}
form.onsubmit=e=>{
 e.preventDefault()
 form.dataset.queued='1'
 hint.textContent='Открываем проверку…'
 q.blur()
}
q.oninput=()=>{delete form.dataset.queued;hint.textContent=''}
performance.mark('submit-ready')
const img=document.querySelector('.plush')
const net=navigator.connection,nav=performance.getEntriesByType('navigation')[0]
const lite=net?.saveData||net?.downlink<.65||nav&&performance.now()-nav.responseStart>425
const small=matchMedia('(max-width:760px)').matches||net?.downlink<1.5
img.onload=()=>{
 const art=img.closest('.environment')
 art.style.setProperty('--sprite','url("'+img.getAttribute("src")+'")')
 art.classList.add('ready')
 performance.mark('hero-images')
}
const image='./art/plush-esg'+(lite?'-xs':small?'-s':'')+'.webp'
if(location.pathname.endsWith('/chat.html')||/^#(?:chat|company|pdf|run)\//.test(location.hash))img.dataset.deferred=image
else img.src=image
