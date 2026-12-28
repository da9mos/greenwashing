"""One fresh job. All inputs except the company name are obtained on the server."""
import json
import os
import re
import threading
import time

from flow_engine import write_json, RunError
import discovery
import flow_pdf
import flow_prepared
import flow_extract
import flow_export
import flow_local
from flow_model import Reviewer
import evidence
import flow_cache
import catalog

STEPS=(1,14,30,58,81,88,96,100)


def run(name, job, target, save, refresh=False, *, extra=(), review=None, prepare=False, registered=False):
    since=time.monotonic()
    current=0
    phase=since
    timing={}
    latest=0
    lock=threading.Lock()
    reports=[]
    log=[]
    def note(message, fraction=0):
        nonlocal latest
        with lock:
            latest=max(latest,int(STEPS[current]+fraction*(STEPS[current+1]-STEPS[current])))
            log.append(dict(step=current,elapsed=round(time.monotonic()-since,2),message=message))
            save(stage=current,message=message,progress=latest,reports=reports)
    def advance(message):
        nonlocal current,phase
        now=time.monotonic()
        timing[str(current)]=round(now-phase,2)
        current+=1
        phase=now
        note(message)
    note('Ищем годовые и нефинансовые отчёты')
    omissions=[]
    try:
        options = dict(omissions=omissions)
        if os.getenv('ESG_LOCAL_CHECKOUT')=='1':
            options.update(extra=extra,local=True)
        if registered:
            options['registered_only']=True
        prepared = None
        if review and not refresh and options.get('local'):
            prepared = flow_prepared.restore(review, job, name, registered, extra)
        if prepared is not None:
            found, omissions = prepared
            note('Проверены оригиналы из подготовки. Состав отчётов и контрольные суммы совпали.')
        else:
            found=discovery.discover(name,job/'download',note,**options)
    except discovery.DiscoveryError as exc:
        raise RunError(str(exc)) from None
    except ValueError:
        raise RunError('Не удалось получить проверенные PDF из каталогов. Попробуйте позже.') from None
    if not found:
        raise RunError('Подходящие отчёты за 2023–2025 годы не найдены. Проверьте полное название компании.')
    reports=[{k:d[k] for k in ('title','url','pages','year','type')} for d in found]
    company=re.sub(r'[/\\:*?"<>|\x00-\x1f]',' ',found[0]['company']).strip(' .')[:76].strip()
    if not company or not all(d['company']==found[0]['company'] for d in found):
        raise RunError('Нашли неоднозначное совпадение. Уточните полное название компании.')
    form=catalog.RU_FORM.match(catalog.norm(name))
    requested_form=form[0].strip() if form else ''
    fingerprint=flow_cache.fingerprint(found,requested_form)
    recent=None if refresh or review or prepare or registered or omissions else flow_cache.recent(company,fingerprint,target,found)
    if recent:
        return recent
    advance('Сверяем страницы, текст и контрольные суммы PDF')
    registry,proof,reviews=flow_pdf.process(found,company,job,note,refresh=refresh)
    advance('Разбиваем документы на страницы и абзацы')
    if prepare:
        _,bundles=flow_extract.packets(registry)
        flow_extract.agent_review(registry,bundles,flow_extract.instructions(),job/'review.json',None)
        return dict(reports=reports,omissions=omissions,input_signature=flow_prepared.signature(job,name,registered,extra),
                    candidates=sum(len(ids) for _,ids in bundles))
    model=Reviewer()
    records,requests=flow_extract.classify(registry,proof,reviews,job,model,note,requested_form,review=review)
    del proof
    advance('Составляем реестр для проверки фактов')
    folder=flow_export.publish(registry,records,job)
    def factcheck(msg,fraction=0):
        match=re.search(r'(\d+)(?: из |/)(\d+)',msg)
        if match and int(match[2]):
            fraction=(.76 if 'отчёт' in msg else 0)+(.20 if 'отчёт' in msg else .75)*int(match[1])/int(match[2])
        note(msg,fraction)
    with flow_local.index_during_research(job):
        summary=evidence.verify(registry,records,folder,factcheck,
                                evidence.agent_pairs(job/'review.json') if review else model.request)
    warnings=summary.pop('warnings')
    if registered:
        warnings.insert(0,'Использованы редакции PDF из реестра проекта. Другие редакции проверяйте отдельно.')
    count=sum(q['model_ok'] for q in requests)
    summary.update(text_pages_reused=sum(len(r["pages"]) for r in reviews.values() if r["reused_text"]),
                   model_packets=len(requests),model_ok=count,
                   model_cached=sum('cached_at' in q for q in requests),
                   model_complete=bool(requests) and count==len(requests)
                       and all(q['model_ids']==q['blocks'] and not q['rejected'] for q in requests)
                       and all(c['status'] in ('ok','cached') for c in model.calls))
    if review:
        summary['review_source']='agent'
    if any(c['status']=='disabled' and c['kind']=='extraction' for c in model.calls):
        warnings.insert(0,'Автоматическая разметка моделью отключена. Отбор выполнен по правилам, нужна смысловая проверка.')
    elif count < len(requests):
        warnings.insert(0,f'Разметка прошла проверку для {count} из {len(requests)} пакетов. '
                        'Для остальных использованы правила отбора по PDF.')
    if any(c['status']=='quota' for c in model.calls):
        warnings.insert(0,'Суточный лимит разметки отчётов исчерпан. Он обновляется в 00:00 UTC (05:00 по Екатеринбургу).')
    elif any(c['status']=='run_limit' for c in model.calls):
        warnings.insert(0,'Достигнут предел запросов к модели для одной проверки.')
    unmatched=[r['report_id'] for r in registry if not records[r['report_id']]['claims']]
    if unmatched:
        warnings.append('Нет извлечённых заявлений в документах '+', '.join(unmatched)+'. Правила отбора рассчитаны на русский текст.')
    omitted=sum(q['candidates_without_anchor'] for q in requests)
    if omitted and any(q['model_ids'] for q in requests):
        warnings.append(f'Фрагментов без проверяемой ссылки в ответах модели — {omitted}. Повторная сверка выполнена по тексту PDF.')
    missing=sorted({2023,2024,2025}-{d['year'] for d in reports})
    if missing:
        warnings.append('Не найдены проверенные PDF за '+', '.join(map(str,missing))+' г.')
    for item in omissions:
        warnings.append(f"{item['year']} · {item['type']} — {item['reason']}")
    summary.update(missing_years=missing, omissions=omissions, pages=sum(len(r['pages']) for r in reviews.values()))
    weak=sum(p['review'] for r in reviews.values() for p in r['pages'])
    if weak: warnings.append(f'Страниц со слабым текстовым слоем или распознаванием — {weak}.')
    summary['weak_pages']=weak
    advance('Собираем годовые листы, ссылки и комментарии')
    book=flow_export.checked(registry,records,folder,job,warnings)
    advance('Сверяем отобранные строки и источники')
    # Rebuild from the disk copy, not the enriched in-memory rows. Check every
    # selected statement, including its original page, before calculating totals.
    rebuilt=flow_export.rc.load_results(registry,folder.parent)
    original_by_id={c['id']:c for rec in rebuilt.values() for c in rec['claims'] if c['row_number']}
    rows=json.loads((folder/'Проверка'/'presentation.json').read_text())
    for row in rows:
        c=original_by_id[row['atom_id']]
        if (row['exact_quote'],row['source_url'],row['page'])!=(c['exact_quote'],c['source_url'],c['page']):
            raise ValueError('Public quote or source changed')
    selected=[c for rec in records.values() for c in rec['claims'] if c['row_number']]
    if (len(rows)!=summary['claims'] or {r['atom_id'] for r in rows}!={c['id'] for c in selected}
        or sum(summary[k] for k in ('confirmed','conflicts','open','declarations'))!=len(rows)):
        raise ValueError('Mismatch in review totals')
    examples=[]
    for year in sorted({p['year'] for p in rows},reverse=True):
        candidates=[p for p in rows if p['year']==year]
        candidates.sort(key=lambda p:(p['native_verdict'] not in ('true','false'),p['research_status']!='complete',not p['exact_quote'].endswith('.'),
                                     bool(re.search(r'[а-я]\.?\d\b',p['exact_quote'],re.I)),
                                     abs(155-len(p['exact_quote']))))
        for p in candidates[:2]:
            examples.append(dict(quote=p['exact_quote'],year=p['year'],page=p['page'],topic=p['block'],
                                 header=(p.get('table') or {}).get('header'),
                                 statement=p['statement'],reason=p['short_reason'],support=p.get('support_url'),
                                 status=p['verdict'],url=p['source_url']))
    examples.sort(key=lambda x:x['status'] not in ('Подтверждено','Противоречит фактам'))
    write_json(job/'calls.json',dict(requests=sorted(requests,key=lambda q:q['packet']),usage=model.calls))
    advance('Проверяем условия расчёта индекса и контрольные суммы архива')
    card=json.loads((folder/'Проверка'/'scorecard.json').read_text())
    if card['index_score']!=summary['score']: raise ValueError('Score mismatch')
    summary['needs_review']=bool(not summary['model_complete'] or missing or omissions or weak or unmatched
        or summary['cross_year_incomplete']
        or summary['reviewed']!=summary['claims'] or summary['open'] or not summary['claims'])
    metrics=dict(company=company,seconds_by_stage=timing,progress=log,
                 discovery=[{k:v for k,v in d.items() if k!='path'} for d in found])
    flow_export.archive(registry,job,folder,book,summary,warnings,metrics,target)
    timing['6']=round(time.monotonic()-phase,2)
    files={f:flow_cache.rc.base.sha(target/f) for f in ('result.zip','result.xlsx')}
    return dict(stage=6,progress=100,message='Готово',reports=reports,summary=dict(summary,items=examples),
                fingerprint=fingerprint,files=files,
                warnings=warnings,timings=timing)
