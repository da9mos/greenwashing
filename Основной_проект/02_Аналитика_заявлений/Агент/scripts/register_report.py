"""Register an independently prepared Markdown report in a local company registry."""

import argparse
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

import esg_agent_v3 as base
from prepare_corpus import CORPUS_REGISTRY


def register(registry, source, company_id, company, year, report_type, pdf_url):
    if registry.resolve() == CORPUS_REGISTRY.resolve():
        raise ValueError('Укажите отдельный реестр новой компании')
    report_id = f'{company_id}-{year}-{report_type}'
    if not re.fullmatch(r'[\w-]+', report_id):
        raise ValueError('Код компании и тип отчёта должны состоять из букв, цифр, дефисов или подчёркиваний')
    source = source.resolve()
    if source.suffix.lower() != '.md':
        raise ValueError('Для реестра нужен Markdown с маркерами физических страниц PDF')
    pages, _ = base.load_pages(source)
    rows = base.read(registry) if registry.exists() else []
    entry = {
        'report_id': report_id,
        'company_id': company_id,
        'company': company,
        'year': year,
        'report_type': report_type,
        'physical_pages': len(pages),
        'repository_path': str(source),
        'packaged_md_sha256': base.sha(source),
        'pdf_source_url': pdf_url,
    }
    previous = next((row for row in rows if row['report_id'] == report_id), None)
    if previous is not None:
        if previous != entry:
            raise ValueError(f'{report_id}: в реестре уже есть другой отчёт с таким ID')
        return report_id
    registry.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=registry.parent, delete=False) as temp:
        temp_path = Path(temp.name)
    try:
        base.write(temp_path, [*rows, entry])
        temp_path.replace(registry)
    finally:
        temp_path.unlink(missing_ok=True)
    return report_id


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--registry', type=Path, required=True)
    parser.add_argument('--company-id', required=True)
    parser.add_argument('--company', required=True)
    parser.add_argument('--year', type=int, required=True)
    parser.add_argument('--report-type', required=True)
    parser.add_argument('--pdf-url', required=True)
    args = parser.parse_args()
    try:
        print(register(args.registry, args.source, args.company_id, args.company, args.year,
                       args.report_type, args.pdf_url))
    except (OSError, ValueError) as error:
        parser.error(str(error))
