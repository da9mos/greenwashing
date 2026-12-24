"""Read back every generated sheet, link and CSV independently of the JS builder."""
from collections import Counter
import csv
import json
from pathlib import Path
import re
from urllib.parse import unquote
from openpyxl import load_workbook


def require(condition, where):
    if not condition:
        raise ValueError(f'Несовпадение данных в {where}')


def verify(folder):
    summary = json.loads((folder/'Сводка.json').read_text())
    records = json.loads((folder/'Реестр.json').read_text())
    years = list(csv.reader((folder/'Сводка.csv').read_text(encoding='utf-8-sig').splitlines()))[1:]
    require(len({c['id'] for c in records}) == len(records) == summary['claims'], 'ID')
    require(Counter(c['status'] for c in records) == summary['claim_statuses'], 'статусах')
    require(len(list(folder.glob('*/*.xlsx'))) == len(set(y[0] for y in years)) == summary['companies'], 'компаниях')
    require(len(list(folder.glob('*/CSV/*.csv'))) == len(years), 'годах')
    total = links = checks = 0
    for name in sorted({y[1] for y in years}):
        f = folder / name
        book = load_workbook(f/f'{name}.xlsx')
        cached = load_workbook(f/f'{name}.xlsx', data_only=True)
        require(book.sheetnames == [y[2] for y in years if y[1]==name], name)
        for sheet in book:
            with (f/'CSV'/f'{sheet.title}.csv').open(encoding='utf-8-sig',newline='') as stream:
                rows = list(csv.reader(stream))
            expected = [c for c in records if c['company']==name and str(c['year'])==sheet.title]
            require(len(rows) == sheet.max_row == len(expected)+1 and sheet.max_column==9, name)
            require(rows[0] == list(next(sheet.values)), name)
            require(not expected or len(sheet.tables)==1, name)
            for i, record in enumerate(expected, 2):
                where = (name, sheet.title, i)
                cells = list(cached[sheet.title][i])
                require(all(c.data_type!='e' and c.value is not None for c in cells), where)
                values = [str(c.value) for c in cells]
                for col, field in [(2,'pdf'), (8,'external')]:
                    url = record[field]
                    if not url:
                        require(values[col]=='—', where)
                        continue
                    formula = sheet.cell(i,col+1).value
                    match = re.fullmatch(r'=HYPERLINK\("([^"]+)","([^"]+)"\)', formula)
                    require(match and unquote(match[1])==unquote(url) and match[2]==values[col], where)
                    values[col] = url
                    links += col==2
                    checks += col==8
                require(values == rows[i-1], where)
                require(values[:7] == [str(i-1),re.sub(r'[\uf06e\uf0b7\uf0a7]','•',re.sub(r'[ \t]+(?=\r?\n)', '',record['quote'])),
                                       record['pdf'], record['kind'].capitalize(),record['theme'],
                                       record['cross'],record['status']], where)
                require(values[7].endswith(record['reason']), where)
                total += 1
        book.close()
        cached.close()
    require(total == links == len(records), 'итоге')
    return dict(books=summary['companies'],sheets=len(years),claims=total,sources=links,evidence=checks)


if __name__ == '__main__':
    import sys
    print(verify(Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).parent/'Реестры'))
