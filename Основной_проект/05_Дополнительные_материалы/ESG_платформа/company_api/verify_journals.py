"""Re-validate each downloaded packet, source digest and query link with the stage 03 contract."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from zipfile import ZipFile

project=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(project/'03_Фактчекинг/Агент'))
import factcheck as fc


def verify(folder):
    rows=fc.read(folder/'Реестр.json')
    byid={c['id']:c for c in rows}
    statuses=Counter()
    seen=set()
    requests=Counter()
    reports=set()
    for code in sorted({r['code'] for r in rows}):
        directory=folder/'Журналы'
        journal=fc.read(directory/(code+'.json'))
        requests.update(v['status'] for v in journal['searches'].values())
        company=set()
        with tempfile.TemporaryDirectory() as work,ZipFile(directory/(code+'.zip')) as bundle:
            assert bundle.testzip() is None
            for file in bundle.namelist():
                if not file.startswith('Вход/'):continue
                rid=Path(file).stem
                assert rid not in reports
                reports.add(rid)
                src=Path(work)/(rid+'.json')
                src.write_bytes(bundle.read(file))
                queue=Path(work)/rid
                fc.prepare(src,queue)
                plan=fc.load(queue)
                for claim in plan['claims']:
                    cid=claim['source_id']
                    assert cid not in seen
                    seen.add(cid)
                    company.add(cid)
                    row=byid[cid]
                    data=journal['claims'][cid]
                    packet=json.loads(bundle.read(f"Ответы/{rid}/{claim['id']}.r000001.json"))
                    fc.validate(packet,plan)
                    source=claim['original']
                    assert source['statement']==row['quote'] and source['url']==row['pdf']
                    assert data['statement_sha256']==hashlib.sha256(row['quote'].encode()).hexdigest()
                    assert data['status']==packet['research_status']==row['research_status']
                    assert data['verified']==packet['source_review']['status']==row['source_review']
                    assert data['verdict']==packet['verdict'] and data['reason']==packet['reason']
                    assert [journal['searches'][k] for k in data['searches']]==[
                        q for q in packet['searches'] if q['stage']!='disclosures']
                    if packet['research_status']!='complete':assert packet['verdict'] is None
                    statuses[packet['research_status']]+=1
            assert len(company)==sum(f.startswith('Ответы/') for f in bundle.namelist())
            assert company==set(journal['claims'])
    summary=fc.read(folder/'Сводка.json')
    assert len(seen)==len(rows)==summary['linked_live_packets']
    assert len(reports)==summary['reports']
    assert requests==summary['requests'] and statuses==summary['research']
    return dict(rows=len(seen),reports=len(reports),searches=requests,research=statuses)


if __name__=='__main__':
    print(verify(Path(sys.argv[1]) if len(sys.argv)>1 else project/'04_Итоги_проверки/Реестры'))
