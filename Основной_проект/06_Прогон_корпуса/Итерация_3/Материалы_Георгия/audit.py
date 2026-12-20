import html,csv,re,collections,sys,unicodedata,json
from pathlib import Path
src,root,out=map(Path,sys.argv[1:4]);out.mkdir(exist_ok=True,parents=True)
def read(f):return list(csv.reader(f.open(encoding='utf-8-sig'),delimiter=';'))
def norm(s):return re.sub(r'[^а-яa-z0-9]+','',s.lower().replace('ё','е'))
def strict(s):return re.sub(r'\s+',' ',s).strip()
h,*data=read(src)
if h[0:2]==['claim_id','компания']:data=[[r[i] for i in [2,3,13,14,0,4,5,6,7,10,11,12]] for r in data]
else:
 cols='company_id year report_id page claim_id quote type esg_block label supporting_fact fact_source_url model_confidence'.split()
 data=[[r[h.index(k)] for k in cols] for r in data]
md={f.stem:f for f in root.rglob('*.md')}
ids=collections.Counter(r[4] for r in data);dups=collections.Counter((r[0],r[1],norm(r[5])) for r in data)
rows=[]
for report in sorted(set(r[2] for r in data)):
 s=md[report].read_text() if report in md else ''
 split=re.split(r'<!--\s*pdf_page:\s*(\d+)\s*-->',s)
 pages={k:strict(html.unescape(re.sub(r"<[^>]+>"," ",v))) for k,v in zip(split[1::2],split[2::2])};texts={k:norm(v) for k,v in pages.items()}
 for r in data:
  if r[2]!=report:continue
  c,y,rep,p,i,q,t,e,l,f,u,m=r
  nq=norm(q);possible=[k for k,v in texts.items() if nq and nq in v]
  status='текст совпал' if strict(q) and strict(q) in pages.get(p,'') else 'после нормализации' if p in possible else 'другая страница' if possible else 'нет совпадения' if pages else 'нет разбиения'
  if status in ['нет совпадения','другая страница'] and len(nq)>=35:
   parts=[nq[j:j+16] for j in range(0,len(nq)-15,8)]
   scores={k:sum(z in v for z in parts)/len(parts) for k,v in texts.items()}
   if scores and scores.get(p,0)>=0.8:status='частично на странице'
   elif not possible and scores and max(scores.values())>=0.8:status='похожая страница';possible=[max(scores,key=scores.get)]
  flags=[]
  if ids[i]>1:flags.append('повтор ID')
  if dups[c,y,norm(q)]>1:flags.append('повтор цитаты')
  if not rep.startswith(c+'-'+y+'-'):flags.append('проверить год или компанию')
  if not all(r[:8]):flags.append('пустые поля')
  for name,v in zip(['класс','факт','источник','уверенность'],r[8:]):
   if not v.strip():flags.append('нет поля '+name)
  if u and not re.search('https?://',u):flags.append('проверить URL')
  if l and l not in ['подтверждено','декларативно','противоречит фактам']:flags.append('класс вне кодбука')
  rows.append([i,rep,p,status,','.join(possible),', '.join(flags),q])
with (out/'Сверка.csv').open('w',encoding='utf-8-sig',newline='') as fp:
 w=csv.writer(fp,delimiter=';');w.writerow(['claim_id','report_id','page','совпадение','страницы_кандидаты','замечания','цитата']);w.writerows(rows)
assert len(rows)==len(data)
print(len(rows),len(ids),len(set(r[0] for r in data)),len(set(r[2] for r in data)),collections.Counter(r[3] for r in rows),sum(v-1 for v in dups.values()))
