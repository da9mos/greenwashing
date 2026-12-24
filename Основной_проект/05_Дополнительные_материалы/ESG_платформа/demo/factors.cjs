// One calculation for the browser and the server's report excerpts.
function factorsFor(r){
 const fmt=n=>n.toFixed(3).replace('.',',')
 const pc=n=>Number((n*100).toFixed(1)).toString().replace('.',',')+'%'
 const {confirmed,conflicts,declarations,total,met,missed,unknown,events,assurance}=r
 const verified=confirmed+conflicts, known=met+missed
 function ratio(name,a,b,explain,src){
  const value=b?a/b:null
  return {name,value,explain,src,formula:b?`${a} / ${b} ${Number(value.toFixed(3))===value?'=':'≈'} ${fmt(value)}`:'Нет сопоставимых результатов'}
 }
 return [
  ratio('Противоречия',conflicts,verified,`Подтверждено — ${confirmed}, опровергнуто — ${conflicts}. Доля противоречий среди этих заявлений — ${pc(conflicts/verified)}.`,'Сводка_9_компаний.csv'),
  ratio('Декларации',declarations,total,`Заявлений без измеримого результата — ${declarations} из ${total} (${pc(declarations/total)}).`,'Сводка_9_компаний.csv'),
  ratio('Невыполненные цели',missed,known,known?
   `Цели с результатом — ${known}. Достигнуто — ${met}, не достигнуто — ${missed}. Цели без данных о результате (${unknown}) исключены.`:
   `Целей без итогового результата — ${unknown}. Показатель не вошёл в индекс.`,'dynamics.csv'),
  ratio('Внешние события',Math.min(events,5),5,
   `Неблагоприятных событий в независимых источниках — ${events}. Каждое добавляет 0,2 к показателю. Максимум — 1.`,'external_facts.csv'),
  {name:'Заверение отчётов',value:assurance,src:'assurance.csv',formula:'По шкале заверения — '+fmt(assurance),
   explain:assurance===1?'За 2023 и 2024 годы есть заключения по отдельным ESG-показателям. За 2025 год заключение не найдено.':
    assurance===.25?'Аудиторское заверение сохранилось. Общественного заверения в новом отчёте нет.':
     'Профессиональное и общественное заверение отчётности сохранилось.'}
 ]
}
module.exports=factorsFor
