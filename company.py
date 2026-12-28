"""Run the repository's company pipeline from a clean checkout."""
import argparse
from datetime import datetime, timezone
import os
from pathlib import Path
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parent
API = ROOT / 'Основной_проект/05_Дополнительные_материалы/ESG_платформа/company_api'


def main(argv=None):
    parser = argparse.ArgumentParser(description='Проверить ESG-заявления компании за 2023–2025 годы')
    parser.add_argument('company', nargs='+', help='Название одной компании')
    parser.add_argument('--output', type=Path, default=ROOT / '.esg', help='Папка для отдельных запусков')
    parser.add_argument('--refresh', action='store_true', help='Заново прочитать PDF и проверить заявления')
    parser.add_argument('--registered', action='store_true', help='Проверить только версии PDF из реестра проекта по SHA-256')
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument('--prepare', action='store_true', help='Подготовить документы к разметке агентом')
    selection.add_argument('--review', type=Path, help='Сверить разметку агента с теми же PDF')
    selection.add_argument('--remote-model', action='store_true', help='Разрешить запросы DeepSeek с настроенным ключом')
    parser.add_argument('--report', nargs=3, action='append', metavar=('ГОД', 'ТИП', 'HTTPS'),
                        help='Дополнительный оригинал отчёта для проверки в каталогах')
    args = parser.parse_args(argv)
    if args.registered and args.report:
        parser.error('Для проверки зарегистрированных редакций нельзя добавлять другие PDF.')
    extra = []
    for year, kind, url in args.report or []:
        if year not in ('2023', '2024', '2025') or kind not in ('ГО','ОУР','ИО','ЭО') or not url.startswith('https://'):
            parser.error('Для --report нужны год 2023–2025, ГО/ОУР/ИО/ЭО и HTTPS-ссылка.')
        extra.append((int(year), kind, url))
    name = ' '.join(' '.join(args.company).split())
    if not name or len(name) > 180 or any(c in name for c in ':/@\\?#'):
        parser.error('Ожидается название компании, без ссылки и пути к файлу.')
    if not __debug__:
        parser.error('Для проверки выгрузки запустите Python без флага -O.')
    if args.remote_model:
        credentials = os.getenv('CREDENTIALS_DIRECTORY')
        if not credentials or not (Path(credentials) / 'deepseek').is_file():
            parser.error('Нет файла CREDENTIALS_DIRECTORY/deepseek.')
    state = args.output.expanduser().resolve()
    os.environ.update(ESG_LOCAL_CHECKOUT='1', ESG_REFRESH=str(int(args.refresh)), STATE_DIRECTORY=str(state), ESG_REMOTE_MODEL=str(int(args.remote_model)))
    for path in ('/opt/homebrew/share/tessdata', '/usr/local/share/tessdata', '/usr/share/tesseract-ocr/5/tessdata'):
        if (Path(path) / 'rus.traineddata').is_file():
            os.environ.setdefault('TESSDATA_PREFIX', path)
            break
    sys.path.insert(0, str(API))
    try:
        from flow_engine import RunError, write_json
        import flow_run
        from verify_run import check
    except ModuleNotFoundError as e:
        parser.error(f'Нет модуля {e.name}. Установите зависимости из requirements.txt.')
    started = time.time()
    clock = time.monotonic()
    folder = state / 'runs' / uuid.uuid4().hex
    folder.mkdir(mode=0o700, parents=True)
    previous = None

    def show(**info):
        nonlocal previous
        message = info['message']
        if message != previous:
            print(f"{info['progress']:3d}%  {message}", flush=True)
            previous = message

    print(f'Компания — {name}\nПапка — {folder}', flush=True)
    if args.review:
        print('Сверка разметки агента с оригиналами.', flush=True)
    elif not args.remote_model and not args.prepare:
        print('Локальный отбор по правилам. Модель не вызывается.', flush=True)
    try:
        result = flow_run.run(name, folder, folder, show, refresh=args.refresh,
                              extra=extra, review=args.review, prepare=args.prepare, registered=args.registered)
        if args.prepare:
            write_json(folder/'state.json', dict(result, started=started, status='prepared', query=name))
            for item in result['omissions']:
                print(f"{item['year']} · {item['type']} — {item['reason']}")
            years={r['year'] for r in result['reports']}
            if missing := sorted({2023,2024,2025}-years):
                print('Нет отчётов за', ', '.join(map(str,missing)))
            print(f"Кандидатов для разметки — {result['candidates']}. Время {time.monotonic()-clock:.1f} с.")
            print(folder/'review.json')
            return 0
        check(folder/'result.zip', folder/'result.xlsx', pdf=None if result.get('reused') else folder/'pdf')
    except (RunError, ValueError, OSError, AssertionError) as e:
        print(f'Проверка не завершена. {e or type(e).__name__}', file=sys.stderr)
        return 1
    summary = result['summary']
    pages = sum(r['pages'] for r in result['reports'])
    write_json(folder/'state.json', dict(result, started=started, status='done', query=name,
                                        created=datetime.now(timezone.utc).isoformat()))
    print(f"Отчётов {len(result['reports'])}, страниц {pages}, строк {summary['claims']}, "
          f"завершено проверок {summary['reviewed']}. Время {time.monotonic()-clock:.1f} с.")
    if summary.get('needs_review'):
        print('Есть открытые вопросы. См. «Проверка/questions.json» в архиве.')
    print('Повторно использовано страниц —', summary.get('text_pages_reused', 0))
    independent = summary.get('confirmed_external', 0)
    print(f"Независимых подтверждений {independent}, сверено по отчётам компании "
          f"{summary['confirmed'] - independent}, противоречий {summary['conflicts']}, "
          f"деклараций {summary['declarations']}, открыто {summary['open']}.")
    if summary['score'] is not None:
        print(f"Индекс по доступным данным — {summary['score']:.3f}")
    for warning in result['warnings']:
        print('•', warning)
    print(folder/'result.xlsx', folder/'result.zip', sep='\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
