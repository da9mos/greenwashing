function answerQuestion(text, company, focus = -1) {
  const refuse = {ok: false, focus, text: 'Здесь можно спросить только об отчёте и его расчётах.'};
  if (typeof text !== 'string' || text.length > 500 || !company?.factors?.length) return refuse;
  const q = text.toLowerCase().replace(/ё/g, 'е');
  if (/[^а-яa-z\d\s.,!?«»„“”"()№%:—–−-]/.test(q)) return refuse;
  const words = q.match(/[а-яa-z\d]+/g) || [];
  const match = re => words.some(w => re.test(w));
  const subjects = [
    /^(противореч|расхожд|опроверг)/,
    /^деклара/,
    /^(цел[ьяеию]|невыполн|выполн|обязательств|обещан)/,
    /^(событи|инцидент|неблагоприят|штраф|авари)/,
    /^(заверен|заверил|аудит)/,
    /^(пример|кейс|источник|доказательств|цитат|страниц|выброс|травм|ltifr|чермк|вод[ыуеа]|попутн|нейтральн)/,
    /^(raex|раэкс)$/,
    /^(охват|открыт|непровер|подтвер|подтверж|остал|остает|полнот|надеж|довер|хват|недостат|верифиц)/,
    /^(индекс|оцен|балл|риск|гринвошинг|рейтинг|фактор|показател|вклад|методик|формул|результат|итог|вес(а|у|ы|ов)?$|расчет|проект|аналитик|проверк|заявлени|данны|повлия|влия|коэффициент|вывод|отчет)/
  ];
  const hits = subjects.map(match);
  const link = /^(а|в|на|у|с|к|за|и|о|об|по|из|при|для|от|до|их|она|они|без|или|же|ли|ей|его|не|ни|про|но|esg|есг|пао|что|чем|чего|почему|зачем|откуда|кто|где|как|так|сколько|каков|всего|то|который|мы|мне|вы|можно|здесь|еще|уже|именно|тут|только|сейчас|пока|нет|да|все|подробнее|пожалуйста|год|лет|есть|\d+)$/;
  const terms = /^(как[оаиу]|эт[оаиу]|так[оиуа]|ваш|наш|сам[ыоа]|компани|внешн|производственн|углеродн|газ(а|у|ом|е|ы|ов)?$|независим|сравн|разниц|отлич|свер|заявл|факт|строк|данн|общ|высок|низк|нул|статус|год[ауоы]|процент|частот|остальн|срок|дол[ияюей]|критери|цифр|числ|средн|сумм|разбор|анализ|документ|конкретн|прошл|сильн|наибол|выше|ниже|исходн|финальн|максимал|главн|больш|основн|важне|экологич|сопостав|кажд|много|мало|сведени|ответ|значени|шкал|период|основани|уров(ень|н)|мест[оае]$|сказан|количеств|занима|позиц)/;
  const verbs = /^(провер|счит|рассчит|посчит|получ|сложил|складыв|состои|завис|объясни|поясни|покажи|разбер|расскажи|значит|означа|связа|причин|выстав|стави|присво|постав|вычисл|вход|вош|помеч|учт|учитыв|учел|учли|использ|брали|взя|нашл|найд|видн|достиг|закрыт|закрыл|был|повысил|снизил|добавил|дал|обосно|опреде|опира|строит|объясня)/;
  const name = company.name.toLowerCase().replace(/ь$/, '');
  const known = w => link.test(w) || terms.test(w) || verbs.test(w) || subjects.some(re => re.test(w)) ||
    w === company.code.toLowerCase() || (w.startsWith(name) && /^(ь|а|у|е|и|ом|ю|ью)?$/.test(w.slice(name.length)));
  const followUp = /^(почему|поясни(те)?|объясни(те)?|подробнее)( так)?[?!. ]*$/.test(q.trim());
  const {factors, cases, score, total, confirmed, conflicts, declarations, open} = company;

  const num = q.match(/\b(\d+(?:[.,]\d+)?)\s*(%|процент)|\b(0[.,]\d+)\b/);
  const decimal = num?.[3]?.replace('.', ',');
  const exactScore = !!decimal && +decimal.replace(',', '.') === +score.replace(',', '.');
  const percent = v => +(100*v).toFixed(1);
  const isValue = f => f?.value != null && num && (decimal
    ? +f.value.toFixed(3) === +decimal.replace(',', '.')
    : percent(f.value) === +num[1].replace(',', '.'));
  const subscore = isValue(factors[focus]) ? focus : num ? factors.findIndex(isValue) : -1;
  if (!followUp && (!(hits.some(Boolean) || exactScore || subscore >= 0) || !words.every(known))) return refuse;

  const active = factors.filter(f => f.value != null);
  if (!active.length) return refuse;
  const strongest = active.reduce((a, b) => a.value >= b.value ? a : b);
  const weight = 100 / active.length;
  const pct = v => String(percent(v)).replace('.', ',') + '%';
  const contribution = f => (f.value / active.length).toFixed(3).replace('.', ',');
  const reply = (index, str) => ({
    ok: true, focus: index,
    text: str.replace(/(^|\s)([авикосуя]) /gi, '$1$2\u00a0').replace(/ —/g,'\u00a0—').replace(/(\d) (год|декабря|компан|отчёт)/g,'$1\u00a0$2')
  });
  if (match(/^(мест[оае]$|позиц)/) && !hits[6] && company.rank) return reply(-1, `Место по риску — ${company.rank} из 9. Индекс — ${score}. Первой идёт компания с самым высоким риском.`);
  const byFactor = hits.slice(0, 5).indexOf(true);
  const general = exactScore || match(/^(индекс|методик|формул|проект|риск|гринвошинг|итог|вывод|фактор|общ|вес|кажд)/);
  const share = match(/^вклад/);
  let target = hits[5] ? 5 : hits[6] ? 6 : byFactor;
  if (target < 0 && (hits[7] || /без\s+провер/.test(q))) target = 7;
  if (target < 0 && match(/^рейтинг/) && match(/^(како|внешн|esg|есг|отлич|сравн|разниц|индекс)/)) target = 6;
  if (target < 0 && match(/^(сильн|главн|максимал|больш|важне|наибол|основн)/)) target = factors.indexOf(strongest);
  if (target < 0 && match(/^заявлен/) && match(/^провер/) && !match(/^сколько/)) target = 5;
  if (target < 0 && match(/^заявлен/) && !general) target = 7;
  if (target < 0 && !exactScore) {
    if (share && factors[focus]) target = focus;
    else if (!general && !match(/^рейтинг/)) target = subscore >= 0 ? subscore : focus;
  }
  if (target >= 0 && target < 5) {
    const f = factors[target];
    const label = `«${f.name}»`;
    if (f.value == null) return reply(target, `${label}. Итоги по целям неизвестны, поэтому показатель не вошёл в индекс.`);
    const value = `${label} — ${pct(f.value)}.`;
    const reason = f.explain.split(/\.\s+/, target === 3 || (target === 4 && f.value === 1) ? 2 : 1).join('. ').replace(/\.?$/, '.');
    const formula = f.formula.replace(/\.$/, '');
    if (!share && subscore === target) return reply(target, `${reason} ${formula}${formula.includes('%') ? '' : `, или ${pct(f.value)}`}.`);
    const calc = share ? `Вес показателя — ${weight}%.` : `${reason} ${formula}.`;
    return reply(target, `${value} ${calc} Вклад в индекс — ${contribution(f)}.`);
  }
  if (target === 5) {
    const topic = q.match(/выброс|травм|попутн|нейтральн|вод[ыуеа]|чермк|ltifr/)?.[0];
    const key = topic?.replace('чермк', 'выброс').replace('ltifr', 'травм').replace(/^вод.$/, 'вод');
    const item = key ? cases.find(c => c.title.toLowerCase().includes(key)) : cases[0];
    if (!item) return refuse;
    const reason = item.reason.replace(/В\s+\S+\s+смену срока/, 'Смену срока');
    return reply(5, `${item.title}. ${reason} ${item.ref}.`);
  }
  if (target === 6) return reply(6, `Индекс риска компании «${company.name}» — ${score}. ${company.rank && !hits[6] ? `Место по риску — ${company.rank} из 9. ` : ''}Рейтинг RAEX — ${company.raex} на 1 декабря 2023 года по отчётности за 2022 год. Рейтинг не входит в индекс.`);
  if (target === 7) {
    const count = n => `${n} (${pct(n/total)})`;
    return reply(7, `Всего заявлений — ${total}. Недостаточно данных — ${count(open)}. Подтверждено — ${count(confirmed)}. Противоречия — ${count(conflicts)}. Декларации — ${count(declarations)}.`);
  }
  if (match(/^гринвошинг/) && !match(/^(риск|индекс|балл|оцен)/)) return reply(-1, 'Гринвошинг — расхождение между экологическими заявлениями компании и фактами. По индексу нельзя судить о намерениях компании.');
  if (match(/^(проект|отчет)/) && !match(/^(индекс|методик|риск|оцен|вывод|результат|итог)/)) return reply(-1, 'Сравниваем заявления компаний с фактами. В выборке 92 отчёта 30 компаний за 2023–2025 годы. Индекс рассчитан для девяти компаний.');
  const count = active.length === 5 ? 'пяти' : 'четырёх';
  const skipped = active.length === 5 ? '' : ' Итоги по целям неизвестны, поэтому их исключили из расчёта.';
  const base = `Индекс ${score} — среднее ${count} показателей. Вес каждого — ${weight}%.`;
  if (match(/^(вес|кажд|фактор|методик|формул|складыв|состои)/)) {
    const names = active.map(f => `«${f.name}»`).join(', ');
    return reply(-1, `${base} В расчёт входят ${names}.${skipped}`);
  }
  return reply(-1, `${base} Наибольший вклад у показателя «${strongest.name}» — ${contribution(strongest)}.${skipped}`);
}
