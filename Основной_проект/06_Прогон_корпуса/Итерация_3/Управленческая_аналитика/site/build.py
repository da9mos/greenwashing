"""Python 3.10+. Build management cards from the team's semicolon CSV exports."""
from pathlib import Path
from collections import Counter
import csv, json, re, math, sys, hashlib
BASE=Path(__file__).resolve().parent
def read(p):
    with p.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f,delimiter=';'))
def clean(s):return ' '.join(s.split())
def url(u):
    m=re.search(r'(?:/d/|[?&]id=)([-\w]+)',u)
    return 'https://drive.google.com/file/d/'+m[1]+'/view' if m else (u if u.startswith('https://') else '')
def snap(paths):
    h=hashlib.sha256()
    for p in paths: h.update(p.read_bytes())
    return h.hexdigest()
weights=[.30,.10,.30,.15,.15]
queries=[
'Сопоставить цитату с фактом за тот же период. Проверить, совпадают ли подразделения, единицы и базовый год.',
'Разделить общие обещания, будущие сроки и пробелы в доказательствах. Для измеримого тезиса запросить исходную таблицу.',
'Сопоставить первоначальную цель и её новую редакцию. Запросить дату, причину пересмотра и контрольный показатель.',
'Сверить юридическое лицо, дату, итог разбирательства и устранение последствий. Исключить повторы одного события.',
'Проверить заключение за конкретный год и перечень охваченных показателей. Запросить первичные документы по остальным.']
labels=['Расхождения','Декларативный класс','Исполнение целей','Внешние события','Заверение']
raw_names={'true':'Подтверждено','false':'Расхождение','partial':'Частично','not_due':'Срок впереди','not_verifiable':'Нет критерия','declarative_pre_filter':'Общая фраза','insufficient_evidence':'Не хватает данных'}
actions={'true':'Проверить границы источника перед использованием показателя.','false':queries[0],'partial':'Разделить составную цитату. По спорной части запросить отдельное подтверждение.','not_due':'Записать срок и ближайшую контрольную точку.','not_verifiable':'Уточнить измеримый результат, охват и единицы.','declarative_pre_filter':'Не учитывать как измеренный эффект. Запросить показатель, если тезис существенен.','insufficient_evidence':'Найти первичный источник или запросить подтверждение. Оставить вопрос открытым.'}
def build_card(ticker,name,group,rows,coeff,official):
    if not rows or len(set(r['id'] for r in rows))!=len(rows): raise ValueError('Пустой набор или повтор кода '+ticker)
    c=Counter(x['status'] for x in rows)
    raw=Counter(x['raw'] for x in rows)
    n=len(rows); k=c['supported']+c['contradicted']
    if sum(c[x] for x in ('supported','contradicted','declarative'))!=n:raise ValueError('Неизвестный класс')
    if len(coeff)!=5 or any(not 0<=v<=1 for v in coeff if v is not None):raise ValueError('Компоненты вне диапазона')
    if k and (coeff[0] is None or abs(coeff[0]-c['contradicted']/k)>.00051):raise ValueError('Перепроверить C1 '+ticker)
    if coeff[1] is None or abs(coeff[1]-c['declarative']/n)>.00051:raise ValueError('Перепроверить C2 '+ticker)
    coeff=list(coeff)
    if k:coeff[0]=c['contradicted']/k
    coeff[1]=c['declarative']/n
    enough=k>=3 and sum(x is not None for x in coeff)>=3
    denominator=sum(w for w,x in zip(weights,coeff) if x is not None)
    if enough!=(official is not None): raise ValueError('Порог индекса '+ticker)
    parts=[dict(id='C'+str(i+1),label=labels[i],value=x,weight=weights[i],contribution=round(x*weights[i]/denominator,6) if x is not None and enough else None,check=queries[i]) for i,x in enumerate(coeff)]
    if enough and abs(sum(p['contribution'] or 0 for p in parts)-official)>.001:raise ValueError('Индекс вне допуска '+ticker)
    review=[]
    if not enough:review.append('Недостаточно данных. Получить минимум три проверенных тезиса и три доступных компонента до расчёта индекса.')
    elif k==3:review.append('Ровно три проверенных тезиса. Расширить выборку до сравнения с другими компаниями.')
    if c['contradicted']:review.append(f"Разобрать расхождения ({c['contradicted']}) по исходным страницам. Уточнить сроки и охват.")
    if raw['insufficient_evidence']:review.append(f"Запросить недостающие доказательства для строк без источника (всего {raw['insufficient_evidence']}).")
    if raw['partial']:review.append(f"Разделить частично проверенные тезисы ({raw['partial']}) на отдельные утверждения.")
    if raw['not_due']:review.append(f"Перенести в календарь наблюдения будущие сроки ({raw['not_due']}).")
    if coeff[2] is None:review.append('По целям нет оценки. Запросить реестр сроков и фактических результатов.')
    if raw['not_verifiable']+raw['declarative_pre_filter']:review.append(queries[1])
    review.extend(queries[i] for i in [2,3,4] if coeff[i] and coeff[i]>0)
    if any(x['basis']=='assured_primary_report' for x in rows) and queries[4] not in review:review.append(queries[4])
    if not review:review.append(queries[0])
    def split(field):
        res={}
        for val in sorted(set(r[field] for r in rows)):
            part=[r for r in rows if r[field]==val];res[val]=dict(n=len(part),**Counter(r['status'] for r in part))
        return res
    return dict(id=ticker,name=name,group=group,n=n,checked=k,counts=dict(c),raw_counts=dict(raw),index=official,components=parts,actions=review,years=split('year'),topics=split('topic'),rows=rows)
def main(root,dest):
    pilot=root/'Пилот_9_компаний';test=root/'Контрольный_прогон_3_компании'
    registry=read(pilot/'Реестр_отчётов_пилота.csv')
    links={r['report_id']:url(r['source_url']) for r in registry}
    names={r['company_id']:r['company'] for r in registry}
    names.update(MAGN='ММК',TRNF='Транснефть',KMAZ='КАМАЗ',SIBR='СИБУР',RUAL='РУСАЛ',LKOH='ЛУКОЙЛ')
    notes=json.loads((BASE/'notes.json').read_text(encoding='utf8'))
    links={**notes['links'],**links}
    allrows=[];cards=[]
    for group,d,summary in [('Пилот',pilot,'Сводка_9_компаний_полный_прогон.csv'),('Контроль',test,'Сводка_3_новых_компаний.csv')]:
        control=d==test
        files=sorted(d.glob('factcheck_*.csv')) if control else [pilot/'Пилот_295_полный_прогон.csv']
        data=[r for f in files for r in read(f)]
        stamp=snap(files+[d/summary]+([pilot/'dynamics.csv',pilot/'goals.csv',pilot/'assurance.csv',pilot/'external_facts.csv',pilot/'Реестр_отчётов_пилота.csv'] if not control else [test/'company_context_3.csv']))
        for rec in read(d/summary):
            t=rec['Компания'];rows=[]
            for r in data:
                if r['company_id']!=t:continue
                if control:
                    key=f"{t}-{r['year']}-{int(r['row_num']):03d}"
                    page=int(r['source_ref'].split('#page=')[-1])
                    rid=notes['ref'].get(r['source_ref'].split('#')[0],r['source_ref'].split('#')[0].split('/')[-1])
                else:key=r['claim_id'];page=int(r['page']);rid=r['report_id']
                raw=r.get('raw_status',r.get('new_raw_status'))
                rows.append(dict(id=key,year=int(r['year']),topic=r['esg_block'],report=rid,page=page,url=links.get(rid,r.get('source_ref','')),quote=clean(r.get('quote',r.get('claim_text'))),status=r['tz_class'],raw=raw,raw_label=raw_names[raw],basis=r['basis'],review=actions[raw],reason=clean(r.get('reason',r.get('rationale')))))
            cls=Counter(r['status'] for r in rows)
            if [len(rows),cls['supported'],cls['contradicted'],cls['declarative']]!=[int(rec[l]) for l in ['Всего заявлений','Подтверждено','Противоречит','Декларативно']]:raise ValueError('Сводка расходится с реестром '+t)
            v=lambda prefix:next((float(x) if x else None) for key,x in rec.items() if key.startswith(prefix))
            coeff=[v(l) for l in ['C1 ','C2 ','C3 ','C4 (корень)' if control else 'C4_sqrt','C5 ']]
            head=v('H_i');base=v('C4 (исх.')
            if head and head>0 and base is not None:
                exact=min(1.,base*math.sqrt(68592/head))
                if coeff[3] is None or abs(coeff[3]-exact)>.00055:raise ValueError('Перепроверить C4 '+t)
                coeff[3]=exact
            official=v('Индекс E (офиц.' if control else 'Индекс E (эксп.')
            card=build_card(t,names.get(t,t),group,rows,coeff,official)
            card['case']=notes['cases'].get(t) if notes['snapshots'].get(group)==stamp else None
            if card['case']:
                if t=='PHOR' and not any(row['claim_id']=='PHOR-DYN-003' for row in read(pilot/'dynamics.csv')):raise ValueError('Нет PHOR-DYN-003')
                byid={r['id'] for r in rows}
                if not all(x in byid or '-DYN-' in x for x in card['case']['refs']):raise ValueError(t)
            cards.append(card);allrows.extend(rows)
            if not notes['snapshots'].get(group):print(group,stamp)
        if sum(c['n'] for c in cards if c['group']==group)!=len(data):raise ValueError('Лишние строки вне сводки')
    if len(set(r['id'] for r in allrows))!=len(allrows) or len({c['id'] for c in cards})!=len(cards):raise ValueError('Неуникальные коды')
    result={'schema':1,'version':notes['source'] if all(c['case'] for c in cards) else 'Требуется ручная сверка','companies':cards}
    dest.mkdir(exist_ok=True,parents=True)
    s=json.dumps(result,ensure_ascii=False,separators=(',',':'),allow_nan=False)
    (dest/'analytics.json').write_text(s,encoding='utf8')
    template=(BASE/'template.html').read_text(encoding='utf8') if (BASE/'template.html').exists() else ''
    if template:
        before,after=template.split('/*DATA*/')
        _,after=after.split('/*ENDDATA*/')
        (dest/'index.html').write_text(before+s.replace('<',r'\u003c')+after,encoding='utf8')
    print(len(cards),len(allrows),Counter(r['status'] for r in allrows))
if __name__=='__main__':main(Path(sys.argv[1]),Path(sys.argv[2]) if len(sys.argv)>2 else BASE)
