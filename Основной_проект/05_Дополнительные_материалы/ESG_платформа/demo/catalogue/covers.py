"""Extract original first pages and verify all documents referenced by the public catalogue."""
import hashlib
import json
from pathlib import Path
import os
import fitz
from PIL import Image

here = Path(__file__).resolve().parent
project = here.parents[1]
source = Path(os.environ.get('ESG_ORIGINALS',project/'originals'))
registry = json.loads((project/'data/registry.json').read_text())
types = {'ОУР':'our', 'ИО':'io', 'ЭО':'eo', 'ГО':'go'}
rows = {}
covers = here/'covers'
covers.mkdir(exist_ok=True)
for r in registry:
    rid = r['report_id']
    stem = r['company_id']+'-'+str(r['year'])+'-'+types[r['report_type']]
    pdf = source / (rid+'.pdf')
    assert not pdf.is_symlink() and pdf.is_file() and stem not in rows
    with fitz.open(pdf) as doc:
        assert doc.is_pdf and len(doc)==r['physical_pages'] and not doc.needs_pass, rid
        p = doc[0]
        scale = min(520/p.rect.width,620/p.rect.height)
        pix = p.get_pixmap(matrix=fitz.Matrix(scale,scale), colorspace=fitz.csRGB, alpha=False,annots=False)
        im = Image.frombytes('RGB', (pix.width, pix.height), pix.samples)
        with (covers/(stem+'.webp')).open('wb') as target:
            im.save(target,format='WEBP',method=5,quality=83)
        digest = hashlib.sha256((covers/(stem+'.webp')).read_bytes()).hexdigest()[:10]
        print(stem,len(doc),pix.width,pix.height,' '.join(p.get_text().split())[:130],flush=True)
        rows[stem]={'pages':len(doc),'size':pdf.stat().st_size,'w':pix.width,'h':pix.height,'cover':digest}
assert len(rows)==92 and sum(r['pages'] for r in rows.values())==14731
(here/'library.json').write_text(json.dumps(rows,indent=2,ensure_ascii=False)+'\n')
