const get = id => document.getElementById(id)
const data = JSON.parse(get('dataset').textContent)
const {overview} = data
const countText = n => new Intl.NumberFormat('ru-RU').format(n)
const pageSize = 25
const filters = ['query', 'company', 'year', 'status']
const colors = new Map([
  ['Внешняя проверка частичная', 'gold'], ['Общая декларация', 'gold'], ['декларативно', 'gold'],
  ['Подтверждено в архиве', 'green'], ['Правда', 'green'], ['подтверждено', 'green'],
  ['противоречит фактам', 'red'], ['Расхождение в архиве — к ручной сверке', 'red']
])
let currentPage = 0
let activeSource
const sourcePath = /^#pdf\/([A-Z]{4}-20\d\d-(?:our|io|eo|go))\/(\d{1,3})\?(.+)$/
function highlight(node,words){
  const text = node.textContent
  const lower=text.toLocaleLowerCase('ru')
  const ranges=[]
  for(const word of words){
    for(let i=lower.indexOf(word);i!==-1;i=lower.indexOf(word,i+word.length))ranges.push([i,i+word.length])
  }
  if(!ranges.length)return
  ranges.sort((a,b)=>a[0]-b[0] || b[1]-a[1])
  node.replaceChildren()
  let end=0
  for(const [a,b] of ranges){
    if(b<=end)continue
    node.append(text.slice(end,a),element('mark',text.slice(Math.max(end,a),b)))
    end=b
  }
  node.append(text.slice(end))
}

function pageLink(row,bench){
  return row.pdf.slice(2)+'?'+(bench?'benchmark':'claim')+'='+encodeURIComponent(row.id)
}
const geometry=new Map()
function loadLines(row){
  const url=data.lines[row.pdf.split('/')[2]]
  if(typeof url==='object')return Promise.resolve(url)
  if(!geometry.has(url))geometry.set(url,fetch(url,{signal:AbortSignal.timeout?.(6000)})
    .then(r=>{if(!r.ok)throw Error();return r.json()})
    .catch(()=>{geometry.delete(url);return null}))
  return geometry.get(url)
}
// Keep in-flight requests alive while the URL changes and the reader mounts.
const previews=new Map()
function prime(key){
  if(!previews.has(key)){
    const img=new Image()
    img.fetchPriority='low'
    img.onerror=()=>previews.delete(key)
    img.src=(location.protocol==='file:'?'https://synapt.tech/esg/':'./')+'pages/'+key+'.webp'
    previews.set(key,img)
    if(previews.size>3)previews.delete(previews.keys().next().value)
  }
  return previews.get(key)
}
function addReport(card,row,bench){
  const link=element('a','Открыть отчёт · '+row.source)
  link.href=pageLink(row,bench)
  const line=element('p','')
  line.append(link)
  card.append(line)
  let preview
  card.addEventListener('toggle',()=>{
    if(!card.open||preview||navigator.connection?.saveData)return
    loadLines(row)
    preview=prime(row.pdf.slice(7))
  })
  link.onclick=event=>{
    if(event.button||event.ctrlKey||event.altKey||event.shiftKey||event.metaKey)return
    event.preventDefault()
    if(!window.libraryUI){location.href=row.pdf;return}
    activeSource=link
    history.replaceState({...history.state,scroll:scrollY},'')
    history.pushState({register:true},'',link.hash)
    readSource()
  }
}
function readSource(){
  const match=sourcePath.exec(location.hash)
  if(!match)return false
  const [,stem,number,query]=match
  const params=new URLSearchParams(query)
  const bench=params.has('benchmark')
  const row=data[bench?'benchmark':'claims'].find(r=>r.id===params.get(bench?'benchmark':'claim'))
  if(!row||!row.pdf.startsWith('./#pdf/'+stem+'/'))return false
  if(!window.libraryUI){location.replace(row.pdf);return true}
  const close=()=>{
    if(history.state?.register&&activeSource)return history.back()
    location.replace(bench?'#benchmark':'#claim/'+encodeURIComponent(row.id))
  }
  document.body.dataset.page='reader'
  get('reader').hidden=false
  document.title=row.company+' · '+row.source
  const ink=loadLines(row).then(lines=>lines?.[(bench?'benchmark/':'claims/')+row.id]||[0])
  window.libraryUI.reader({name:row.company,code:stem.slice(0,4)},stem,+number,close,
    {stem,page:+row.pdf.split('/').pop(),ink,suffix:'?'+query})
  get('readTitle').focus({preventScroll:true})
  return true
}
function navigate(){
  if(readSource())return
  if(!get('reader').hidden){
    window.libraryUI?.release()
    get('reader').hidden=true
    get('reader').replaceChildren()
    delete document.body.dataset.page
    if(activeSource?.isConnected){
      document.title=get('title').textContent+' · Детектор гринвошинга'
      activeSource.focus({preventScroll:true})
      scrollTo(0,history.state?.scroll||0)
      return
    }
  }
  activeSource=null
  setSection()
}

function element(tag, value) {
  const node = document.createElement(tag)
  node.textContent = value
  return node
}

function options(id, values, placeholder) {
  const sorted = [...new Set(values)].sort((a, b) => String(a).localeCompare(String(b), 'ru'))
  get(id).replaceChildren(new Option(placeholder, ''), ...sorted.map(value => new Option(value, value)))
}

function addSource(card, url, label) {
  const line = element('p', '')
  if (url) {
    const link = element('a', label)
    link.href = url
    line.append(link)
  } else {
    line.textContent = label
  }
  card.append(line)
}

const journals=new Map()
function addJournal(card,row){
  const section=element('div','')
  section.className='journal'
  const button=element('button','Показать журнал поиска')
  button.type='button'
  button.setAttribute('aria-expanded','false')
  const list=element('div','')
  list.hidden=true
  list.id='log-'+row.id
  button.setAttribute('aria-controls',list.id)
  section.append(button,list)
  card.append(section)
  button.onclick=async()=>{
    const visible=list.hidden
    list.hidden=!visible
    button.setAttribute('aria-expanded',String(visible))
    button.textContent=visible?'Скрыть журнал поиска':'Показать журнал поиска'
    if(!visible||list.childElementCount)return
    list.textContent='Открываем журнал…'
    try{
      const url=data.journals[row.code]
      if(!journals.has(url))journals.set(url,typeof url==='object'?Promise.resolve(url):fetch(url).then(r=>{
        if(!r.ok)throw Error()
        return r.json()
      }))
      const journal=await journals.get(url)
      const [ids,related,date]=journal.claims[row.id]
      list.replaceChildren(element('p','Проверка от '+date.split('-').reverse().join('.')+'. Сначала сверили отчёты компании. Затем искали подтверждения и опровержения по компании, году и теме.'))
      if(related.length)list.append(element('p','Похожие фрагменты в других отчётах — '+related.join(' и ')+'. Совпадения требуют проверки.'))
      const rows=element('ol','')
      for(const id of ids){
        const [tool,query,status,href,links,note,when]=journal.queries[id]
        const item=element('li','')
        const title=element('a',tool+' ↗')
        title.href=href
        title.target='_blank'
        title.rel='noopener noreferrer'
        item.append(title,element('small',new Date(when).toLocaleTimeString('ru-RU')))
        item.append(element('div',query),element('small',status==='blocked'?'Поиск недоступен. '+note:note))
        links.forEach((url,i)=>{
          const a=element('a','Документ '+(i+1)+' ↗')
          a.href=url
          a.target='_blank'
          a.rel='noopener noreferrer'
          item.append(a)
        })
        rows.append(item)
      }
      list.append(rows,element('small','Время указано в вашем часовом поясе. Ссылки ведут к поиску и прочитанным материалам. Само упоминание компании не подтверждает заявление.'))
    }catch{
      journals.delete(data.journals[row.code])
      list.textContent='Не удалось загрузить журнал. Закройте его и откройте ещё раз.'
    }
  }
}

function render() {
  const bench = location.hash === '#benchmark'
  const source = bench ? data.benchmark : data.claims
  const values = filters.map(id => get(id).value)
  get('clear').hidden = !values.some(Boolean)
  const words = values[0].toLocaleLowerCase('ru').trim().split(/\s+/).filter(Boolean)
  const results = source.filter(row => {
    const [company, year, status] = values.slice(1)
    if ((company && row.company !== company) || (year && String(row.year) !== year) ||
        (status && row.status !== status)) return false
    const text = `${row.id} ${row.company} ${row.quote}`.toLocaleLowerCase('ru')
    return words.every(word => text.includes(word))
  })
  const totalPages = Math.max(1, Math.ceil(results.length / pageSize))
  currentPage = Math.min(currentPage, totalPages - 1)
  const start = currentPage * pageSize
  get('count').textContent = results.length
    ? results.length===1 ? 'Найдено одно заявление' : `Показаны ${start + 1}–${Math.min(start + pageSize, results.length)} из ${countText(results.length)}`
    : 'Заявлений не найдено. Измените запрос или сбросьте фильтры.'
  get('items').replaceChildren(...results.slice(start, start + pageSize).map(row => {
    const card = element('details', '')
    card.className = 'details'
    const title = element('summary', '')
    const company = element('span', row.company)
    company.className = 'company'
    company.append(element('small', row.id))
    const quote = element('span', row.quote)
    quote.className = 'quote'
    if(words.length){
      highlight(quote,words)
      highlight(company.querySelector('small'),words)
    }
    const meta = element('span', row.status)
    meta.className = 'meta'
    meta.dataset.color = colors.get(row.status) || 'neutral'
    title.append(company, quote, meta)
    card.append(title)
    if (bench) {
      card.append(element('p', `Первая модель — ${row.a}. Вторая модель — ${row.b}.`))
    } else {
      card.append(element('p', `${row.kind[0].toUpperCase()+row.kind.slice(1)} · ${row.theme}. ${row.citation}`))
    }
    if (!bench) {
      const decision={excluded:'За пределами расчёта',supported:'S · Подтверждено',missed:'C · Цель не достигнута',
                      contradicted:'C · Факт опровергнут',declarative:'D · Декларация или недостаточно доказательств'}
      card.append(element('p','Вариант E · '+decision[row.decision]))
    }
    if (row.reason) card.append(element('p', (bench?'':'Первичная проверка · ')+row.reason))
    if(row.pdf)addReport(card,row,bench)
    else addSource(card,'',row.source)
    if(location.hash.startsWith('#claim/')&&results.length===1&&get('query').value===row.id)card.open=true
    if (row.external) addSource(card, row.external, 'Внешний источник')
    if(!bench)addJournal(card,row)
    return card
  }))
  get('page').textContent = `${currentPage + 1} / ${totalPages}`
  get('prev').disabled = currentPage === 0
  get('next').disabled = currentPage + 1 === totalPages
  get('pager').hidden = totalPages < 2
}

function setSection() {
  const bench = location.hash === '#benchmark'
  const source = bench ? data.benchmark : data.claims
  get('title').textContent = bench ? 'Эталонная выборка' : 'Реестр заявлений'
  document.title = get('title').textContent + ' · Детектор гринвошинга'
  const percentage = (100 * overview.agreed / overview.tested).toFixed(1).replace('.', ',')
  get('intro').textContent = bench
    ? `Две модели проверили ${overview.tested} из ${overview.tested} заявлений. Это модельный эталон. До арбитража оценки совпали по ${overview.agreed} строкам из ${overview.tested} (${percentage}%).`
    : `В реестре ${countText(overview.claims)} заявления из ${overview.reports} отчётов ${overview.companies} компаний за 2023–2025 годы. Для расчёта по варианту E отобрали ${countText(overview.analysed)}. Раскройте строку, чтобы увидеть её роль в расчёте, исходный статус и журнал поиска.`
  get('statusTitle').textContent = bench ? 'Итоговый класс' : 'Первичный статус'
  get('corpusLink').setAttribute('aria-current', !bench ? 'page' : 'false')
  get('benchmarkLink').setAttribute('aria-current', bench ? 'page' : 'false')
  options('company', source.map(row => row.company), 'Все компании')
  options('year', source.map(row => row.year), 'Все годы')
  options('status', source.map(row => row.status), 'Все статусы')
  get('query').value = location.hash.startsWith('#claim/') ? decodeURIComponent(location.hash.slice(7)) : ''
  currentPage = 0
  render()
}

document.querySelector('form').addEventListener('submit', event => event.preventDefault())
get('clear').onclick = () => {
  if(location.hash.startsWith('#claim/'))history.replaceState(null,'','#corpus')
  setSection()
  get('query').focus()
}
filters.forEach(id => get(id).addEventListener(id === 'query' ? 'input' : 'change', () => {
  if(location.hash.startsWith('#claim/'))history.replaceState(null,'','#corpus')
  currentPage = 0
  render()
}))
for (const [id, delta] of [['prev', -1], ['next', 1]]) {
  get(id).onclick = () => {
    currentPage += delta
    render()
    get('count').focus({preventScroll:true})
    get('count').scrollIntoView({block: 'start'})
  }
}
history.scrollRestoration='manual'
addEventListener('hashchange',navigate)
if(sourcePath.test(location.hash))addEventListener('DOMContentLoaded',navigate,{once:true})
else setSection()
