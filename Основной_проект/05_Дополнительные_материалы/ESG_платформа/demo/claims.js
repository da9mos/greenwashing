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
    if (row.reason) card.append(element('p', row.reason))
    addSource(card, row.pdf, row.pdf ? 'Открыть отчёт · ' + row.source : row.source)
    if (row.external) addSource(card, row.external, 'Внешний источник')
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
    ? `Две модели проверили ${overview.tested} из ${overview.tested} заявлений. До арбитража оценки совпали по ${overview.agreed} строкам из ${overview.tested} (${percentage}%).`
    : `В реестре ${countText(overview.claims)} заявления из ${overview.reports} отчётов ${overview.companies} компаний за 2023–2025 годы. Раскройте цитату, чтобы увидеть подробности проверки и источник.`
  get('statusTitle').textContent = bench ? 'Итоговый класс' : 'Статус проверки'
  get('corpusLink').setAttribute('aria-current', !bench ? 'page' : 'false')
  get('benchmarkLink').setAttribute('aria-current', bench ? 'page' : 'false')
  options('company', source.map(row => row.company), 'Все компании')
  options('year', source.map(row => row.year), 'Все годы')
  options('status', source.map(row => row.status), 'Все статусы')
  get('query').value = ''
  currentPage = 0
  render()
}

document.querySelector('form').addEventListener('submit', event => event.preventDefault())
get('clear').onclick = () => {
  setSection()
  get('query').focus()
}
filters.forEach(id => get(id).addEventListener(id === 'query' ? 'input' : 'change', () => {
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
addEventListener('hashchange', setSection)
setSection()
