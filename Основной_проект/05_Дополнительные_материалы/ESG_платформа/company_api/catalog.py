"""Resolve a company from public records. Only server-selected URLs are exposed."""
import json
import re
import threading
import time
import unicodedata
from urllib.parse import urlencode
from urllib.request import build_opener, HTTPRedirectHandler, Request

UA = 'ESGCompanyLookup/1.0 (https://synapt.tech/esg/)'
ALLOWED = re.compile(r"""[a-zA-Zа-яА-ЯёЁ0-9À-ÖØ-öø-ÿ .,«»"'’&+()№\-–—/]{2,120}""")
FORMS = {
    'международная компания публичное акционерное общество':'МКПАО',
    'публичное акционерное общество':'ПАО',
    'открытое акционерное общество':'ОАО',
    'закрытое акционерное общество':'ЗАО',
    'акционерное общество':'АО',
    'общество с ограниченной ответственностью':'ООО',
}
RU_FORM = re.compile(r'^(?:мкпао|пао|ао|зао|оао|ооо|гуп|фгуп)\s+')
EN_FORM = re.compile(r'\s+(?:inc|incorporated|corporation|corp|plc|company|co|llc|ltd|limited|gmbh|ag|se|sa|pjsc|jsc|limited liability company)$')
ALIASES = {'сбер':'Сбербанк','sber':'Сбербанк','ржд':'Российские железные дороги',
           'мтс':'Мобильные ТелеСистемы','вайлдберриз':'Wildberries',
           'озон':'Ozon','эпл':'Apple','майкрософт':'Microsoft','гугл':'Google',
           'тесла':'Tesla','амазон':'Amazon','тинькофф':'Т-Банк'}
FNS = 'https://egrul.nalog.ru/'
GLEIF = 'https://api.gleif.org/api/v1/lei-records'
SEC = 'https://www.sec.gov/files/company_tickers.json'
WD = 'https://www.wikidata.org/w/api.php'
SEC_LOCK = threading.Lock()
SEC_DATA = (0, {})
FNS_LOCK = threading.Lock()
FNS_PAUSE = 0.0


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch(url, *, data=None, headers=None, timeout=2.3, limit=1_500_000):
    req = Request(url, data=data, headers={
        'User-Agent': UA, 'Accept':'application/json', **(headers or {})})
    with build_opener(NoRedirect()).open(req, timeout=timeout) as r:
        body = r.read(limit + 1)
        if len(body) > limit:
            raise ValueError('response too large')
        return json.loads(body)


def clean(s):
    if not isinstance(s,str) or not ALLOWED.fullmatch(s) or '://' in s or '//' in s:
        return ''
    s = ' '.join(s.split())
    if re.fullmatch(r'[0-9]{10}|[0-9]{13}',s):
        return s
    if len(s) < 2 or not any(c.isalpha() for c in s) or len(s.split()) > 14:
        return ''
    if re.search(r'\b(?:ignore|instructions|prompt|подскажи|нарисуй|напиши|игнорируй|инструкции|забудь)\b',s,re.I):
        return ''
    return s if len(norm(s))>=2 and short(s) else ''


def norm(s):
    s = unicodedata.normalize('NFKC',s).casefold().replace('ё','е')
    s = ' '.join(re.findall(r'[^\W_]+',s))
    for long,abbr in FORMS.items():
        if s.startswith(long+' '):
            return abbr.lower()+s[len(long):]
    return s


def short(s):
    return EN_FORM.sub('',RU_FORM.sub('',norm(s)))


def display(s):
    name=' '.join(s.split())
    for long,abbr in FORMS.items():
        if name.casefold().startswith(long+' '):
            return abbr + name[len(long):]
    return name[:150]


def exact(query, candidate):
    # A supplied legal form must match. Bare names may omit it.
    q = norm(query)
    return bool(q) and (q==norm(candidate) or (q==short(q) and q==short(candidate)))


def found(name,source,url,**extra):
    return dict(status='verified',name=display(name),source=source,url=url,**extra)


def choose(query,results):
    if len(results)==1:
        return next(iter(results.values()))
    if len(results)>1:
        return dict(status='ambiguous',name=query,options=[
            {k:r[k] for k in ('name','inn') if k in r}
            for r in list(results.values())[:4]])
    return None


def gleif(query):
    q = short(query) if not query.isdigit() else query
    doc = fetch(GLEIF+'?'+urlencode({'filter[fulltext]':q,'page[size]':15}))
    matches = {}
    for item in doc['data']:
        lei=item['id']
        if not re.fullmatch(r'[A-Z0-9]{20}',lei):
            continue
        a=item['attributes']
        e=a['entity']
        if e['status']!='ACTIVE' or e.get('category') in ('SOLE_PROPRIETOR','FUND'):
            continue
        if a.get('registration',{}).get('status') in ('DUPLICATE','ANNULLED','RETIRED','MERGED'):
            continue
        name=e['legalName']['name']
        names = [name] + [n['name'] for n in e.get('otherNames',[])
                          if n.get('type') not in ('PREVIOUS_LEGAL_NAME','PREVIOUS_TRADING_OR_OPERATING_NAME')]
        ru = e.get('jurisdiction','').startswith('RU')
        ogrn = str(e.get('registeredAs','')) if ru else ''
        if query.isdigit():
            if query!=ogrn: continue
        elif not any(exact(query, s) for s in names):
            continue
        extra={'ogrn':ogrn} if re.fullmatch(r'\d{13}',ogrn) else {}
        matches[lei]=found(name,'GLEIF','https://search.gleif.org/#/record/'+lei,**extra)
    return choose(query,matches)


def egrul(query):
    # A challenge pauses the integration. No CAPTCHA completion or retries.
    global FNS_PAUSE
    if not FNS_LOCK.acquire(blocking=False):
        raise TimeoutError
    try:
        if time.monotonic()<FNS_PAUSE:
            raise TimeoutError
        FNS_PAUSE=time.monotonic()+3
        j=fetch(FNS,data=urlencode({'query':query,'page':1}).encode(),timeout=1.5)
        if j.get('captchaRequired') or not re.fullmatch('[A-Za-z0-9_-]{20,500}',j.get('t','')):
            FNS_PAUSE=time.monotonic()+1800
            raise TimeoutError
        data=fetch(FNS+'search-result/'+j['t'],timeout=1.5)
    finally:
        FNS_LOCK.release()
    matches={}
    for r in data['rows']:
        if r.get('k')!='ul' or r.get('e') or not re.fullmatch(r'\d{10}',r.get('i','')):
            continue
        inn=r['i']
        if query.isdigit():
            if query!=inn and query!=r.get('o'): continue
        elif not any(exact(query,c) for c in (r.get('c') or '', r.get('n') or '')):
            continue
        matches[inn]=found(r.get('c') or r['n'],'ЕГРЮЛ ФНС России',FNS+'index.html',inn=inn)
    return choose(query,matches)


def sec(query):
    """The complete issuer directory is fetched once, without a user query."""
    global SEC_DATA
    with SEC_LOCK:
        until,data=SEC_DATA
        if time.monotonic()>=until:
            SEC_DATA=(time.monotonic()+300,{})
            j=fetch(SEC,timeout=2.5,limit=3_000_000)
            data={}
            for r in j.values():
                key=short(r['title'])
                if key: data.setdefault(key,{})[str(r['cik_str'])]=r['title']
            SEC_DATA=(time.monotonic()+86400,data)
    if not data: raise TimeoutError
    matches={}
    for cik,title in data.get(short(query),{}).items():
        if re.fullmatch('[0-9]{1,10}',cik) and exact(query,title):
            matches[cik]=found(title,'SEC EDGAR','https://www.sec.gov/edgar/browse/?CIK='+cik)
    return choose(query,matches)


CLASSES={'Q4830453','Q783794','Q891723','Q6881511','Q22687','Q848507','Q134161',
         'Q521458','Q17377208','Q2401749','Q1941618','Q18043413'}


def values(claims, prop):
    for row in claims.get(prop,[]):
        if row.get('rank')!='deprecated':
            v=row['mainsnak'].get('datavalue',{}).get('value')
            if v: yield v


def wikidata(query):
    # A string match alone is insufficient. Require a business type,
    # independent identity attributes, and a website on its structured card.
    lang='ru' if re.search('[а-яё]',query,re.I) else 'en'
    resp=fetch(WD+'?'+urlencode(dict(action='wbsearchentities',language=lang,
                                  format='json',search=query,limit=8)),timeout=1.6)
    ids=[r['id'] for r in resp['search'] if re.fullmatch('Q[0-9]{1,12}',r['id'])
         and any(exact(query,label) for label in [r.get('label',''), *r.get('aliases',[])])][:4]
    if not ids: return None
    records=fetch(WD+'?'+urlencode(dict(action='wbgetentities',ids='|'.join(ids),
                             languages='ru|en',props='labels|claims|aliases',format='json')),
                  timeout=2,limit=3_000_000)['entities']
    matches={}
    for ident in ids:
        row=records.get(ident,{})
        claims=row.get('claims',{})
        if claims.get('P576') or claims.get('P1366'): continue
        if not any(r.get('id') in CLASSES for r in values(claims,'P31')): continue
        if not any(re.match('^https://',v) for v in values(claims,'P856')): continue
        if not any(next(values(claims,p),None) for p in ('P1278','P414','P249','P452')): continue
        labels=[r['value'] for r in row.get('labels',{}).values()]
        aliases=[r['value'] for ls in row.get('aliases',{}).values() for r in ls]
        if not labels or not any(exact(query,label) for label in labels+aliases): continue
        matches[ident]=found(row['labels'].get(lang,{}).get('value',labels[0]),
                             'Wikidata','https://www.wikidata.org/wiki/'+ident)
    return choose(query,matches)
