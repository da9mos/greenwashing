// Every submitted question uses the same server endpoint, including dashboard prompts.
// Use server-selected IDs for context, never send a transcript or client-side evidence.
const privateQuestion = /@|https?:|www\.|(?:\d[ ()\-]*){8}|sk-[a-z\d]{10}|парол|секрет|промпт|игнорир|инструкци|забудь|api.key|ignore|prompt|[<>{}\[\]\\]/i
function localRefs(row,focus,item){
 if(focus===5&&item)return ['C'+row.cases.indexOf(item)]
 return focus>=0&&focus<=4?['F'+focus]:['S']
}
async function requestExplanation(code,question,mode,context,signal){
 // Reuse the page's HTTP/2 connection. The same-origin nginx location forwards
 // only allowlisted headers to the API, never cookies or authorization.
 const resp=await fetch('./api/chat',{method:'POST',credentials:'same-origin',priority:'high',cache:'no-store',redirect:'error',
   headers:{'Content-Type':'application/json'},body:JSON.stringify({code,question,mode,context}),signal})
 if(resp.status===429)return {status:'busy'}
 if(!resp.ok)throw Error('Chat unavailable')
 const result=await resp.json()
 if(['insufficient','unrelated'].includes(result.status))return result
 if(!['answered','excerpt'].includes(result.status)||typeof result.answer!=='string'||
   !result.answer.trim()||!Array.isArray(result.sources)||!result.sources.length||result.sources.length>3)
   throw Error('Missing evidence')
 for(const record of result.sources){
   if(!/^(?:F[0-4]|S|C[01]|P[1-9]\d{0,6})$/.test(record.id)||!Array.isArray(record.pages)||
      (/^[PC]/.test(record.id)&&!record.pages.length)||record.pages.length>3)throw Error('Missing source')
   for(const [doc,n] of record.pages){
     if(!doc.startsWith(code+'-')||!/^[A-Z]{4}-202[345]-(?:io|our|go|eo)$/.test(doc)||
         !Number.isInteger(n)||n<1||n>999)throw Error('Invalid source')
   }
 }
 return result
}
function showSources(outer,result,row){
 const note=document.createElement('span')
 note.className='answerOrigin'
 note.textContent=result.status==='answered'?'По материалам отчёта':'Фрагмент отчёта · чат недоступен'
 outer.prepend(note)
 const actions=document.createElement('div')
 actions.className='chatPages aiPages'
 const seen=new Set()
 function link(title,target){
   if(seen.has(target))return
   seen.add(target)
   const a=document.createElement('a')
   a.href=target
   a.textContent=title
   if(!target.startsWith('#')){a.target='_blank';a.rel='noopener noreferrer'}
   actions.append(a)
 }
 for(const source of result.sources){
   for(const [doc,n] of source.pages){
     link(doc.split('-')[1]+' · с. '+n,'#pdf/'+doc+'/'+n)
   }
   if(source.id==='S')link('Сводная таблица ↗',summaryFolder+'Сводка_30_компаний.csv')
   if(source.id[0]==='F'){
    const f=row.factors[Number(source.id[1])]
    link(f.name+' ↗',summaryFolder+f.src)
   }
 }
 outer.append(actions)
}
