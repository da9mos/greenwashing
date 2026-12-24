"""Read-only integration test for the public company lookup. Run sequentially."""
import json
import time
import urllib.request

BASE='https://synapt.tech'
CASES=[('Яндекс','GLEIF'),('Apple','SEC EDGAR'),('Магнит','GLEIF'),('Ozon','Wikidata'),
       ('Факчщэкзлфтр738',None)]

def probe(query):
    t=time.monotonic()
    req=urllib.request.Request(BASE+'/esg/api/company',
        data=json.dumps({'name':query},ensure_ascii=False).encode(),
        headers={'Content-Type':'application/json','Origin':BASE,'Sec-Fetch-Site':'same-origin'})
    with urllib.request.urlopen(req,timeout=13) as r:
        assert r.status==200 and r.headers['Cache-Control']=='no-store'
        item=json.load(r)
    print(query,item.get('source'),item['status'],item['name_confirmed'],round(time.monotonic()-t,3),flush=True)
    return item

if __name__=='__main__':
    for query,source in CASES:
        item=probe(query)
        if source:
            assert item['status']=='verified' and item['source']==source and item['name_confirmed'] is True
            assert item['url'].startswith('https://')
        else:
            assert item['status']=='unknown' and item['name_confirmed'] is False and 'url' not in item
