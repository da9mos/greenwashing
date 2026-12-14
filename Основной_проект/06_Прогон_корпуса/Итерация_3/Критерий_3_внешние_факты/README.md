# Критерий 3 — внешние факты и юрлица (Егор Коровкин)

Пилот 3-й итерации: 9 компаний (GAZP, ROSN, LKOH, TATN, NORN, RUAL, CHMF, SIBR, PHOR), 28 отчётов 2023–2025.

## Файлы

- `entities.csv` — карта юрлиц по компаниям (50 строк). Поле `inn` пустое — заполняется после проверки на rusprofile.ru/nalog.ru (правило «ИНН не угадывать»).
- `external_facts.csv` — 37 фактов: 7 внешних (перенесены из `Итерация_2/Внешние_факты.csv`) + 30 самоподтверждённых (вытащены из md-отчётов, цитата + страница). Колонки по контракту: `fact_id;company_id;legal_entity;inn;event_date;event_period;publication_date;source_type;publisher;source_url;locator;excerpt;fact_status`.
- `claim_fact_links.csv` — 34 связи факт→заявление: `claim_id;fact_id;relation;reason`, relation = supports/contradicts/context.
- `Журнал_проверок.md` — статус по 4 категориям (Росприроднадзор, Ростехнадзор, суды, СМИ), что недоступно с зарубежного IP, пробелы.

## Значения fact_status

- `self_reported` — дословная цитата из отчёта компании.
- `self_reported_zero` — компания сама пишет «нарушений/штрафов не было» (нужна внешняя проверка).
- `fragment` — цитата обрезана на границе таблицы в md, полный текст — дотянуть/сверить с PDF.
- `table_join` — название показателя + значение из соседних ячеек таблицы.
- внешние факты (итер. 2) — статусы по исходной схеме (`prescription_item_annulled_cassation_upheld`, `investigation_complete_corrective_actions_controlled` и др.).

## Что ещё нужно (открытые задачи)

1. Независимые внешние факты по ROSN, LKOH, TATN, RUAL, SIBR, PHOR (регуляторы/суды/СМИ) — сейчас у них только самоподтверждённые.
2. ИНН юрлиц — проверка владельцем (rusprofile/nalog).
3. Дотянуть `fragment`-цитаты до полного текста.

Выгрузка: UTF-8 с BOM, CSV-разделитель `;`.
