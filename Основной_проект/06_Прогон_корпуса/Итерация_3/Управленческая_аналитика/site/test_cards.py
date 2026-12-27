"""Check exported cards and the boundary conditions for the scoring gate."""
import json,sys
from pathlib import Path
from build import build_card

def check(path):
    data=json.loads(path.read_text(encoding="utf-8"))
    cards=data['companies']
    assert cards and len(set(c['id'] for c in cards))==len(cards)
    for c in cards:
        assert len(c['rows'])==sum(c['counts'].values())==c['n']
        assert len({r['id'] for r in c['rows']})==c['n']
        assert all(r['url'].startswith('https://') and r['page']>0 for r in c['rows'])
        assert c['checked']==sum(c['counts'].get(k,0) for k in ('supported','contradicted'))
        assert (c['index'] is not None)==(c['checked']>=3 and sum(p['value'] is not None for p in c['components'])>=3)
        if c['index'] is not None:
            assert abs(sum(p['contribution'] or 0 for p in c['components'])-c['index'])<=.001
    def run(n,coeff,official):
        rows=[dict(id=str(j),year=2025,topic='E',status='supported',raw='true',basis='') for j in range(n)]
        return build_card('TEST','Пример','Пилот',rows,coeff,official)
    assert run(2,[0,0,None,0,0],None)['index'] is None
    assert run(3,[0,0,None,None,None],None)['index'] is None
    assert run(3,[0,0,None,0,0],0)['index']==0
    for co,idx in [([0,0,None,0,0],1),([0,0,None,0,0],None),([1,0,None,0,0],0)]:
        try: run(3,co,idx)
        except ValueError: pass
        else: raise AssertionError('Ошибка валидации')
    print('OK',len(cards),sum(c['n'] for c in cards))


def test_cards():
    check(Path(__file__).with_name('analytics.json'))


if __name__ == '__main__':
    check(Path(sys.argv[1]))
