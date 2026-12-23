"""Conservative supplement for reports with no recorded full extraction."""
import re
import html
from run_company import agent, compact, digest, PROJECT
from run_longitudinal import normalized
from longitudinal import PAGE

TOPICS = [
    ('G', re.compile(r'утечк\w* (?:данн|информац)', re.I)),
    ('S', re.compile(r'несчастн\w* случа|травм|погиб|гибел|смертельн|пострада|LTIFR|TRIR|текучест\w* (?:персонала|кадров)', re.I)),
    ('E', re.compile(
        r'выброс|сброс|загрязн|отход|водопотреб|водозабор|энергопотреб|рекультив|экологическ|разлив|утечк|'
        r'авари[ияйю]|окружающ\w+ сред', re.I)),
    ('G', re.compile(r'коррупци|взяточничеств|антимонопольн|конфликт\w* интересов', re.I)),
]
EXCLUDE = re.compile(
        r'^Е[её] |^Его |обучен|затраты Компании на|матри(?:ц|ч)|при расч[её]те|методик|рассчитывается|'
        r'на заседани|рассматривал|классификаци|чрезвычайн\w* ситуац\w* природн|участи\w* в акци|'
        r'проведена акци|пострадал\w* от (?:наводнен|паводк)|урок|мониторинг рисков|тренинг|профилактик|'
        r'поставлен\w* задач|включая риск|✓|^Показатель |^США|^Если |^Существенный разлив|^\d{1,3} |'
        r'пострадавш\w* от изменени|куб\.$|млн долл\.$|инструктаж|один раз в|(?:\b\d+[.,]\d+ ){2}|'
        r'\d{4} \d{4} \d{4}|(?:CO|СО) -экв|учени[яй]|учебн|предотвращ|предупреждени|в целях|сценари|'
        r'планиру|возможн|трениров|предусматр|оценк\w* риск|прогноз|может|должн|направлен\w* на|ожидает|'
        r'по снижению|в случае|программа|вероятност|условн\w* авари|риск\w* (?:возникнов|авари|травм)|'
        r'не более|не менее|(?:ISO|ГОСТ|ФЗ)\b', re.I)
VALID = re.compile(
        r'произош|зафиксиров|зарегистриров|выявл|отсутствова|не было|не допущ|не выяв|не происход|'
        r'не случил|не зафикс|не регистрир|погибл|пострада(?:л|ли)|составил|вырос|увеличил|снизил|'
        r'сократил|уменьшил|достигл|превысил|уменьшен|снижен[аоы]\b|сокращен[аоы]\b|наложен|уплачен', re.I)
SPLIT = re.compile(r'(?<!\bг\.)(?<!\bтыс\.)(?<!\bмлн\.)(?<=[.!?])\s+(?=[А-ЯЁ«0-9A-Z])')


def sentences(body):
    body = re.sub(r'<table\b.*?</table>', '\n\n', body, flags=re.I|re.S)
    body = re.sub(r'<br\s*/?>|</p>\s*<p>', '\n', body, flags=re.I)
    body = html.unescape(re.sub(r'</?(?:p|em|b|strong|i|span|sup|sub)\b[^>]*>', '', body))
    for para in re.split(r'\n\s*\n', body):
        if any(s in para for s in ('|','<','>','http','![')):
            continue
        para = compact(re.sub(r'(?<=[а-яё])-\s*\n\s*(?=[а-яё])', '', para).replace('**','').replace('\xad',''))
        for sentence in SPLIT.split(para):
            yield sentence.lstrip('•–—- ')


def classify(text, year, policy):
    if not (policy['sentence_min'] <= len(text) <= policy['sentence_max']
            and text.endswith('.') and re.match(r'[А-ЯЁ«0-9A-Z]', text)):
        return None
    if (re.search(r'[\[\]#*_=]|\.{2}|^(\d+\.\s|Он[аио]? |Это |Данны[ей] |Так, |В том числе)|\d\s*г\.$', text)
            or text.count('«') != text.count('»') or text.count('(') != text.count(')')
            or EXCLUDE.search(text) or not VALID.search(text)):
        return None
    if re.search(r'[А-ЯЁ]{6,}\s+[А-ЯЁ]{3,}|[→•]|[а-яё]{2,}[А-ЯЁ]|(?:\d+\s+){4}|[\x00-\x1f]', text):
        return None
    years = re.findall(r'\b(?:19|20)\d{2}\b', text)
    if years and (year not in years or max(years) > year):
        return None
    topic = next((name for name, rx in TOPICS if rx.search(text)), None)
    if not topic:
        return None
    decision = agent.iteration3.register_decision(dict(statement=text, type='результат'), year)
    if decision['action'] != 'review':
        return None
    return topic


def supplement(report, variants, policy):
    raw = (PROJECT / report['repository_path']).read_text()
    rid = report['report_id']
    pages = PAGE.split(raw)[2::2]
    if len(pages) != len(variants):
        raise ValueError(f'{rid}: страницы PDF и Markdown расходятся')
    seen = set()
    for page, body in enumerate(pages, 1):
        for text in sentences(body):
            block = classify(text, report['year'], policy)
            if not block:
                continue
            key = normalized(text)
            if key in seen or not any(f' {key} ' in f' {v} ' for v in variants[page]):
                continue
            seen.add(key)
            yield dict(id=f'{rid}-{digest(key)[:14]}', page=page, statement=text, type='результат', block=block)
