"""Public report discovery. Company names are lookup keys, never fetch URLs."""

from __future__ import annotations

import hashlib
import http.client
import io
import ipaddress
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import suppress
from dataclasses import dataclass, replace
from html import unescape
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import parse_qsl, quote, urljoin, urlsplit, urlunsplit

_YEARS = (2023, 2024, 2025)
_PDF_LIMIT = 128 * 1024 * 1024
_PDF_TYPES = {"application/pdf", "application/x-pdf", "application/octet-stream", "binary/octet-stream"}
_REDIRECT = {301, 302, 303, 307, 308}
_TLS = ssl.create_default_context()
_DNS = ThreadPoolExecutor(max_workers=3, thread_name_prefix="public-dns")
_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,62}")
_SENSITIVE = re.compile(
    r"(?:^|[-_])(?:key|api_?key|token|password|passwd|authorization|access_?token|secret|"
    r"signature|credential|session|sessionid|auth|sig|jwt|bearer)(?:$|[-_])", re.I
)


class DiscoveryError(ValueError):
    """A public explanation, without remote response text or private paths."""


def _remaining(deadline):
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise ValueError("Истекло время загрузки")
    return seconds


def _target(url: str):
    if not url or len(url) > 4096 or re.search(r"[\x00-\x1f\x7f\\]", url):
        raise ValueError("Недопустимый адрес")
    parts = urlsplit(url)
    if (parts.scheme != "https" or not parts.hostname or parts.username is not None
            or parts.port not in (443, None) or parts.netloc.endswith(":")):
        raise ValueError("Нужен публичный адрес HTTPS")
    if any(_SENSITIVE.search(key) for key, _ in parse_qsl(parts.query, keep_blank_values=True, max_num_fields=100)):
        raise ValueError("Ссылка содержит параметры доступа")
    host = parts.hostname.encode("idna").decode("ascii").lower()
    if not _HOST.fullmatch(host) or len(host) > 253:
        raise ValueError("Недопустимое имя узла")
    path = quote(parts.path or "/", safe="/%:@,;=~!$&'()*+-_")
    query = quote(parts.query, safe="/%:@,;=~!$&'()*+-_?")
    return host, urlunsplit(("", "", path, query, "")), urlunsplit(("https", host, path, query, ""))


def _connect(host, deadline):
    # Only use A records. Never let a redirect, proxy or second DNS lookup pick
    # a different destination after validation. TLS still verifies the hostname.
    future = _DNS.submit(socket.getaddrinfo, host + ".", 443, socket.AF_INET, socket.SOCK_STREAM)
    try:
        records = future.result(timeout=min(5, _remaining(deadline)))
    finally:
        future.cancel()
    addresses = list(dict.fromkeys(item[4][0] for item in records))
    if not addresses:
        raise ValueError("Нет адреса источника")
    for addr in addresses:
        ip = ipaddress.IPv4Address(addr)
        if (not ip.is_global or ip.is_multicast or ip.is_reserved
                or addr.startswith(("192.0.0.", "192.88.99."))):
            raise ValueError("Источник не в публичной сети")
    for addr in addresses[:3]:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as raw:
                raw.settimeout(min(5, _remaining(deadline)))
                raw.connect((addr, 443))
                raw.settimeout(min(7, _remaining(deadline)))
                tls = _TLS.wrap_socket(raw, server_hostname=host)
                return tls
        except OSError as exc:
            last_error = exc
    raise last_error


def _abort(sock):
    with suppress(OSError):
        sock.shutdown(socket.SHUT_RDWR)


def _receive(url, stream, limit, deadline, *, pdf=False, cache=None):
    """Stream a single bounded body, revalidating all redirect targets."""
    if not 0 < limit <= _PDF_LIMIT:
        raise ValueError("Недопустимый предел загрузки")
    try:
        for hop in range(5):
            host, path, final = _target(url)
            with _connect(host, deadline) as sock:
                # The watchdog also bounds a slow trickle of headers or chunks.
                timer = threading.Timer(_remaining(deadline), _abort, args=(sock,))
                timer.daemon = True
                timer.start()
                connection = http.client.HTTPConnection(host, 443)
                connection.auto_open = False
                connection.sock = sock
                try:
                    sock.settimeout(min(12, _remaining(deadline)))
                    headers = {
                        "User-Agent": "Mozilla/5.0 (compatible; ESG-Research/1.0; +https://synapt.tech/esg/)",
                        "Accept-Encoding": "identity", "Connection": "close",
                    }
                    if pdf and cache and cache.url == final:
                        headers["If-None-Match"] = cache.etag
                    connection.request("GET", path, headers=headers)
                    with connection.getresponse() as response:
                        if response.status in _REDIRECT:
                            location = response.getheader("Location")
                            if not location or hop == 4:
                                raise ValueError("Некорректное перенаправление")
                            url = urljoin(final, location)
                            continue
                        if response.status == 304 and "If-None-Match" in headers:
                            if response.getheader("ETag", cache.etag) != cache.etag:
                                raise ValueError("Источнику соответствует другая версия файла")
                            cache.copy_to(stream)
                            return "application/pdf", final
                        if response.status != 200:
                            raise ValueError(f"Источник ответил HTTP {response.status}")
                        mime = response.headers.get_content_type()
                        if pdf and mime not in _PDF_TYPES:
                            raise ValueError("Источник вернул другой тип документа")
                        if response.getheader("Content-Encoding", "identity").lower() != "identity":
                            raise ValueError("Сжатый ответ не поддерживается")
                        length = response.getheader("Content-Length")
                        if length is not None and not 0 < int(length) <= limit:
                            raise ValueError("Размер документа вне допустимого диапазона")
                        total = 0
                        while chunk := response.read(min(128 * 1024, limit - total + 1)):
                            _remaining(deadline)
                            total += len(chunk)
                            if total > limit:
                                raise ValueError("Документ слишком большой")
                            if pdf and total == len(chunk) and not chunk.startswith(b"%PDF-"):
                                raise ValueError("Нет заголовка PDF")
                            stream.write(chunk)
                        _remaining(deadline)
                        if not total or (length is not None and int(length) != total):
                            raise ValueError("Загрузка не завершена")
                        if pdf and cache:
                            cache.etag = response.getheader("ETag", "")
                            if "no-store" in response.getheader("Cache-Control", "").lower():
                                cache.etag = ""
                        return mime, final
                finally:
                    timer.cancel()
                    connection.close()
    except (OSError, http.client.HTTPException, UnicodeError) as err:
        raise ValueError("Источник недоступен") from err


def fetch_public(url: str, *, max_bytes: int = 4_000_000, timeout: float = 15) -> tuple[bytes, str, str]:
    """Fetch a public web source selected by the service. Raises ValueError on failure."""
    if not 0 < timeout <= 120:
        raise ValueError("Недопустимое время ожидания")
    with io.BytesIO() as data:
        mime, final = _receive(url, data, max_bytes, time.monotonic() + timeout)
        return data.getvalue(), mime, final


_RSPP = "https://rspp.ru/v12/assets/rspp-sd-data.js"
_AKM = "https://akmrating.ru/kompaniyesg/"
_INION = "https://reportcollection.inion.ru/reports/"
_MIRROR = "https://synapt.tech/esg/reports/"
_TITLES = {"ОУР": "Отчёт об устойчивом развитии", "ИО": "Интегрированный отчёт",
           "ГО": "Годовой отчёт", "ЭО": "Экологический отчёт"}
_SEED = json.loads(Path(__file__).with_name("reports_seed.json").read_text(encoding="utf-8"))
_FORMS = re.compile(
    r"\b(?:(?:(?:публичное|закрытое|открытое|непубличное) )?акционерное общество"
    r"|общество с ограниченной ответственностью|пао|оао|зао|ао|ооо|мкпао|нао|pjsc|jsc)\b", re.I
)


def _words(text):
    return re.sub(r"[^a-zа-я0-9+]+", " ", text.casefold().replace("ё", "е")).strip()


def _key(text):
    return _FORMS.sub("", _words(text)).replace(" ", "")


_NAMES = {_key(value): company for company, variants in _SEED["companies"].items()
          for value in [company, *variants]}


def _company(name):
    clean = _FORMS.sub("", name).strip()
    if (clean[:1], clean[-1:]) in (('«', '»'), ('"', '"'), ('(', ')')):
        clean = clean[1:-1].strip()
    return _NAMES.get(_key(name), clean)


def _form(name):
    match = _FORMS.match(_words(name))
    if not match:
        return ""
    form = match[0]
    return {"pjsc": "пао", "jsc": "ао", "акционерное общество": "ао",
            "общество с ограниченной ответственностью": "ооо"}.get(
        form, "".join(word[0] for word in form.split()) if " " in form else form)


@dataclass(frozen=True)
class _Source:
    company: str
    year: int
    kind: str
    url: str
    origin: str
    form: str = ""
    requested_form: str = ""
    sha256: str = ""


def _mirrors():
    """Mirrors are local CLI fallbacks, pinned to the project's audited originals."""
    names = {v[0]: k for k, v in _SEED["companies"].items()}
    kinds = {"our": "ОУР", "io": "ИО", "go": "ГО", "eo": "ЭО"}
    for slug, sha in _SEED["mirror_sha256"].items():
        code, year, kind = slug.split("-")
        yield _Source(names[code], int(year), kinds[kind], _MIRROR + slug + ".pdf", _MIRROR, sha256=sha)


def _previous_links(name):
    """Only recover public addresses. Even --refresh downloads and inspects them again."""
    if not os.getenv("STATE_DIRECTORY"):
        return
    root = Path(os.environ["STATE_DIRECTORY"]) / "runs"
    company = _company(name)
    previous = {}
    for run in root.glob("*"):
        if not re.fullmatch("[a-f0-9]{32}", run.name) or run.is_symlink():
            continue
        path = run / "state.json"
        try:
            if path.is_symlink() or path.stat().st_size > 2_000_000:
                continue
            state = json.loads(path.read_bytes())
            if state["status"] not in ("prepared", "done") or _key(_company(state["query"])) != _key(company):
                continue
            if _form(name) and _form(state["query"]) not in ("", _form(name)):
                continue
            for report in state["reports"]:
                issuer = report["title"].split(" · ", 1)[0]
                if _key(_company(issuer)) != _key(company):
                    continue
                year, kind = report["year"], report["type"]
                url = _target(report["url"])[-1]
                if year not in _YEARS or kind not in _TITLES or url.startswith(_MIRROR):
                    continue
                started = float(state["started"])
                if started > previous.get((year, kind), (0,))[0]:
                    previous[year, kind] = started, _Source(issuer, year, kind, url, url)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
            continue
    for _, source in previous.values():
        yield source


def _rspp(js):
    """Read the public library as data. Never evaluate scripts returned by a site."""
    decoder = json.JSONDecoder()

    def field(pattern):
        match = re.search(pattern, js)
        if not match:
            raise ValueError("Изменился формат библиотеки РСПП")
        return decoder.raw_decode(js, match.end())[0]

    names = field(r"\bvar\s+REG\s*=\s*\{[^}]*?\bC\s*:\s*")
    items = field(r"\bvar\s+REG\s*=\s*\{[^}]*?\bR\s*:\s*")
    files = field(r"\bRSPP_SD_DATA\.FILES\s*=\s*")
    if not isinstance(names, list) or not isinstance(files, dict) or not isinstance(items, str):
        raise ValueError("Некорректная структура библиотеки РСПП")
    # REG.R packs company (base 36), sector, period relative to 2000, type.
    # An index can have a bibliographical record with no downloadable file.
    for index, record in enumerate(items.split()):
        path = files.get(f"r{index}")
        if not isinstance(path, str) or not path.startswith("/files/rspp.ru/") or not path.lower().endswith(".pdf"):
            continue
        match = re.fullmatch(r"([0-9a-z]+)\.[0-9a-z]+\.(23|24|25)(?:-\d\d)?\.([013])", record)
        if not match:
            continue
        number, period, code = match.groups()
        position = int(number, 36)
        if position >= len(names) or not isinstance(names[position], str):
            continue
        company = _company(names[position])
        year = 2000 + int(period)
        kind = {"0": "ИО", "1": "ОУР", "3": "ЭО"}[code]
        if company == "Сбербанк" and "sber-ar-" in path.lower():
            kind = "ИО"
        yield _Source(company, year, kind, "https://rspp.ru" + path, _RSPP, _form(names[position]))


def _akm(html):
    """Each issuer has one h2 section at AK&M. Only accept report attachments."""
    sections = re.split(r"(?is)<h2\b[^>]*>(.*?)</h2\s*>", html)
    issuers = {}
    for heading, block in zip(sections[1::2], sections[2::2]):
        issuer = unescape(re.sub(r"<[^>]+>", "", heading))
        company = _company(issuer)
        for link in re.findall(r"""(?i)\bhref\s*=\s*["']([^"']+\.pdf)["']""", block):
            url = unescape(link)
            match = re.fullmatch(
                r"https://(?:www\.)?akm\.ru/upload/akmrating/[^/]+?(sustainability|annual|environmental)"
                r"[-_ ]report[-_ ](202[345])[^/]*\.pdf", url, re.I)
            if not match:
                continue
            # A copied link occasionally appears under the following issuer as
            # well (e.g. the X5 file under Yandex). Never assign it to both.
            if issuers.setdefault(url, company) != company:
                continue
            year = int(match[2])
            kind = {"sustainability": "ОУР", "annual": "ГО", "environmental": "ЭО"}[match[1].lower()]
            # Sber 2023 is a single combined publication, despite the AK&M filename.
            if (kind == "ГО" and year in _SEED["integrated"].get(company, [])) or (
                company == "Сбербанк" and url.lower().endswith("sber-sustainability-report_2023.pdf")
            ):
                kind = "ИО"
            yield _Source(company, year, kind, url, _AKM, _form(issuer))


def _inion(html):
    """INION RAS publishes each report as a card. Prefer the full file to appendices."""
    types = {"Годовой отчет": "ГО", "Отчет устойчивого развития": "ОУР", "Экологический отчет": "ЭО"}
    cards = re.findall(
        r'<h5 class="card-title">(202[345])</h5>\s*'
        r'<p class="card-text">([^<]+?) компании «([^<]+)»</p>\s*'
        r'<a [^>]+title="[^"]+?([\d,]+) (MB|KB)" href="/reports/download/\?reportId=(\d+)"',
        unescape(html),
    )
    for year, title, issuer, _, _, report_id in sorted(
        cards, key=lambda card: float(card[3].replace(",", ".")) * (1024 if card[4] == "MB" else 1),
        reverse=True,
    ):
        if title not in types:
            continue
        company = _company(issuer.split(",", 1)[0])
        kind = types[title]
        if kind == "ГО" and int(year) in _SEED["integrated"].get(company, []):
            kind = "ИО"
        yield _Source(company, int(year), kind, _INION + "download/?reportId=" + report_id, _INION, _form(issuer))


def _catalog(url, parser):
    body, _, _ = fetch_public(url, timeout=10)
    rows = list(parser(body.decode("utf-8")))
    if not rows:
        raise ValueError("Каталог не содержит ссылок на отчёты")
    return rows


def _catalog_retry(url, parser):
    try:
        return _catalog(url, parser)
    except ValueError:
        time.sleep(.25)
        return _catalog(url, parser)


def _sources(name, progress, *, extra=(), local=False):
    """Match full names or explicit aliases. Do not query URLs inferred from user input."""
    key = _key(_company(name))
    if not key or len(name) > 180 or re.search(r"[:/@\\?#]|[\x00-\x1f]", name):
        return {}
    supplied = []
    for year, kind, url in extra:
        if not local or type(year) is not int or year not in _YEARS or kind not in _TITLES:
            raise DiscoveryError("Неверный год или тип дополнительного отчёта")
        try:
            url = _target(url)[-1]
        except (ValueError, TypeError):
            raise DiscoveryError("Нужна публичная ссылка HTTPS на отчёт без параметров доступа") from None
        supplied.append(_Source(_company(name), year, kind, url, url))
    progress("Ищу отчёты за 2023–2025 годы в библиотеках РСПП, AK&M и ИНИОН РАН")
    # Keep the preferred order independent of which HTTP request finishes first.
    rows = []
    catalogs = [("РСПП", _RSPP, _rspp), ("AK&M", _AKM, _akm)]
    for category in ("Annual", "SustainableDevelopment", "Environmental"):
        url = _INION + "?YearFrom=2023&YearTo=2025&PageSize=240&TypeId=" + category
        catalogs.append(("ИНИОН РАН", url, _inion))
    with ThreadPoolExecutor(max_workers=5 if local else 4) as pool:
        load = _catalog_retry if local else _catalog
        queries = [(label, pool.submit(load, url, parser)) for label, url, parser in catalogs]
        failed = set()
        for label, query in queries:
            try:
                rows.extend(query.result())
            except (ValueError, RecursionError):
                if label not in failed:
                    progress(f"Есть недоступные страницы в каталоге {label}. Проверяю другие источники")
                    failed.add(label)
    # Supplements supply addresses only. The origin still validates every download.
    supplemental = [_Source(_company(company), year, kind, url, url)
                    for company, year, kind, url in _SEED["reports"]]
    groups = {}
    seen = set()
    # Prefer links already verified in the project to alternate INION editions.
    display = None
    requested = _form(name)
    forms = {r.form for r in rows if _key(r.company) == key and r.form}
    if not requested and len(forms) > 1:
        raise DiscoveryError("В каталогах несколько одноимённых организаций. Укажите юридическую форму.")
    candidates = sorted([*supplied, *rows, *supplemental], key=lambda row: row.origin == _INION)
    if local:
        candidates.extend(_previous_links(name))
        candidates.extend(_mirrors())
    for row in candidates:
        if _key(row.company) != key or row.year not in _YEARS or row.kind not in _TITLES:
            continue
        if requested and row.form and requested != row.form:
            continue
        try:
            url = _target(row.url)[-1]
        except ValueError:
            continue
        identity = (row.year, row.kind, url)
        if identity in seen or (url.startswith(_MIRROR) and not row.sha256):
            continue
        seen.add(identity)
        display = display or row.company
        group = groups.setdefault((row.year, row.kind), [])
        if local or len(group) < 3:
            group.append(replace(row, company=display, url=url, requested_form=requested))
    if not groups and not rows:
        raise DiscoveryError("Каталоги отчётов недоступны. Повторите поиск позже.")
    return groups


def _match_report(company, year, pages):
    """Require issuer, reporting period and report wording in the document itself."""
    text = [_words(re.sub(r"[-\u00ad]\s*\n", "", page)) for page in pages]
    front = " ".join(text[:5])[:16000]
    if not re.search(r"\b(?:отчет[ауыомех]*|reports?)\b", front):
        raise ValueError("Не найден заголовок отчёта")
    # Prefer the reporting period on the cover over comparison years in tables.
    years = set(re.findall(r"(?<!\d)20\d\d(?!\d)", text[0]))
    if years and str(year) not in years:
        raise ValueError("Год на обложке не совпал")
    if not re.search(rf"(?<!\d){year}(?!\d)", front):
        raise ValueError("Год отчёта не подтверждён")
    if not years or len(years) > 1:
        heading = re.search(r"охватывает период с 1 января по 31 декабря (20\d\d)\b", front[:500])
        heading = heading or re.search(r"(?:годов\w+ отчет\w*|отчет\w* об устойчивом развитии|"
                            r"отчетн\w+ период\w*|annual report|sustainability report)"
                            r"[^0-9]{0,100}(?:\d )?(20\d\d)\b", front)
        if heading and int(heading[1]) != year:
            raise ValueError("Период отчёта не совпал")
    variants = [company, *_SEED["companies"].get(company, [])[1:]]
    # The parent's brand alone can occur in the name of a subsidiary.
    if company == "Газпром":
        front = re.sub(r"\b(?:газпром|gazprom) (?:нефт\w*|банк\w*|neft|bank)\b", "", front)
    elif company == "Сбербанк":
        front = re.sub(r"\b(?:сбер(?:банк)?|sber(?:bank)?) (?:страхован\w*|insurance)\b", "", front)
    elif _key(company) == "интеррао":
        front = re.sub(r"\bинтер рао электрогенерация\b", "", front)
    elif _key(company) == "россетицентр":
        front = re.sub(r"\bроссети центр и приволжье\b", "", front)
    aliases = [_words(value) for value in variants if _words(value)]
    if not any(f" {alias} " in f" {front} " for alias in aliases):
        raise ValueError("Название компании в отчёте не совпало")
    cover = f" {text[0]} "
    if not any(f" {alias} " in cover for alias in aliases):
        # Reject a different known issuer on the cover even if this company
        # appears later as a customer, counterparty or supplier.
        if (re.search(_FORMS.pattern + r'\s*[«"][^»"\n]{2,120}[»"]', pages[0], re.I)
                or any(f" {_words(issuer)} " in cover for issuer in _SEED["companies"]
                       if issuer != company and len(issuer) >= 4)):
            raise ValueError("На титульной странице другая компания")
    return front


def _issuer_form(front, company, catalog_form="", requested_form=""):
    # A bare name may refer to an issuer and its namesake. Only forms immediately
    # before the issuer matter; a report also mentions partners and subsidiaries.
    names = [_words(s) for s in [company, *_SEED["companies"].get(company, [])[1:]] if _words(s)]
    front += " "
    forms = {_form(m[0]) for m in _FORMS.finditer(front)
             if any(front.startswith(" " + name + " ", m.end()) for name in names)}
    if len(forms) > 1:
        # A group report can also name a subsidiary or a predecessor. Do not
        # infer an issuer form from those mentions without catalogue support.
        forms = {catalog_form} if catalog_form in forms else set()
    if catalog_form:
        forms.add(catalog_form)
    if len(forms) > 1 or (requested_form and requested_form not in forms):
        raise ValueError("Юридическая форма компании не подтверждена")
    return next(iter(forms), "")


def _declared_issuer_form(doc, company, front, catalog_form="", requested_form=""):
    """Use a complete quoted issuer in the report title, never a group-company prefix."""
    titles = set()
    names = {_words(s) for s in [company, *_SEED["companies"].get(company, [])[1:]]}
    heading = re.compile(
        r"\b(?:единый|годовой|интегрированный(?: годовой)?) отч[её]т "
        r"(?P<form>" + _FORMS.pattern + r")\s*[«\"](?P<name>[^»\"]{1,160})[»\"]", re.I
    )
    for i in range(min(10, len(doc))):
        page = " ".join(doc[i].get_text("text")[:16000].split())
        for m in heading.finditer(page):
            if _words(m["name"]) in names:
                titles.add(_form(m["form"]))
    if not titles:
        return _issuer_form(front, company, catalog_form, requested_form)
    if (len(titles) != 1 or (catalog_form and catalog_form not in titles)
            or (requested_form and requested_form not in titles)):
        raise ValueError("Юридическая форма компании не подтверждена")
    return titles.pop()


def _inspect(path, company, year, kind, catalog_form="", requested_form=""):
    import pymupdf

    pymupdf.TOOLS.mupdf_display_errors(False)
    pymupdf.TOOLS.mupdf_display_warnings(False)
    with pymupdf.open(path) as doc:
        if not doc.is_pdf or doc.needs_pass or doc.is_repaired or not 5 <= len(doc) <= 1500:
            raise ValueError("Формат, целостность или число страниц вне допустимых пределов")
        front = _match_report(company, year, [doc[i].get_text("text")[:16000] for i in range(5)])
        form = _declared_issuer_form(doc, company, front, catalog_form, requested_form)
        unified = re.search(r"\bединый отчет\b", _words(doc[0].get_text("text")[:16000]))
        if kind in ("ГО", "ОУР") and (unified or re.search(
            r"\b(?:интегрированный (?:годовой )?отчет|единый годовой отчет|integrated annual report)\b",
            front[:1300],
        )):
            kind = "ИО"
        return len(doc), kind, form


def _verify(path, row, deadline):
    # Parse native PDF data outside the HTTP server and impose per-document
    # resource limits. A crash or slow malformed file cannot stall the job.
    try:
        result = subprocess.run(
            [sys.executable, "-IB", str(Path(__file__).resolve()), str(path)],
            input=json.dumps([row.company, row.year, row.kind, row.form, row.requested_form]), text=True,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=min(15, _remaining(deadline)), check=True,
        )
        pages, kind, form = json.loads(result.stdout)
        if not 5 <= pages <= 1500 or kind not in _TITLES:
            raise ValueError("Некорректный результат проверки")
        return pages, kind, form
    except (subprocess.SubprocessError, OSError, json.JSONDecodeError) as exc:
        raise ValueError("Не удалось подтвердить содержимое PDF") from exc


class _Budget:
    def __init__(self, local=False):
        self.lock = threading.Lock()
        self.left = 384 * 1024 * 1024
        self.deadline = time.monotonic() + (300 if local else 120)
        self.attempt = 120 if local else 45
        self.cache = (Path(os.environ["STATE_DIRECTORY"]) / "downloads"
                      if local and os.getenv("STATE_DIRECTORY") else None)

    def charge(self, n):
        with self.lock:
            self.left -= n
            if self.left < 0:
                raise ValueError("Достигнут лимит объёма загрузки")


class _Sink:
    def __init__(self, stream, budget):
        self.stream = stream
        self.budget = budget
        self.sha = hashlib.sha256()

    def write(self, data):
        self.budget.charge(len(data))
        self.sha.update(data)
        self.stream.write(data)


class _CachedPDF:
    """CLI only. A strong ETag validates the exact URL, SHA-256 validates the bytes."""
    tag = re.compile(r'"[!#-~]{1,256}"')

    def __init__(self, directory, url):
        self.path = directory / (hashlib.sha256(url.encode()).hexdigest() + ".cache")
        self.url, self.etag, self.reused = None, "", False
        if os.getenv("ESG_REFRESH") == "1" or self.path.is_symlink():
            return
        try:
            if not 0 < self.path.stat().st_size <= _PDF_LIMIT + 8192:
                return
            with self.path.open("rb") as f:
                final, etag, digest = json.loads(f.readline(8192))
                if (not self.tag.fullmatch(etag) or not isinstance(final, str)
                        or hashlib.file_digest(f, "sha256").hexdigest() != digest):
                    return
            self.url, self.etag, self.digest = final, etag, digest
        except (OSError, ValueError, TypeError):
            return

    def copy_to(self, sink):
        with self.path.open("rb") as f:
            f.readline(8192)
            shutil.copyfileobj(f, sink, length=128 * 1024)
        if sink.sha.hexdigest() != self.digest:
            raise ValueError("Сохранённый PDF изменился во время проверки")
        self.reused = True

    def save(self, source, final, digest):
        if self.reused or not self.tag.fullmatch(self.etag):
            return
        temporary = None
        try:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with source.open("rb") as f, NamedTemporaryFile(dir=self.path.parent, delete=False) as out:
                temporary = Path(out.name)
                out.write(json.dumps([final, self.etag, digest]).encode() + b"\n")
                shutil.copyfileobj(f, out)
            temporary.replace(self.path)
        except OSError:
            if temporary:
                with suppress(OSError):
                    temporary.unlink(missing_ok=True)


def _download(group, folder, progress, budget):
    for row in group:
        if budget.left <= 0 or time.monotonic() >= budget.deadline:
            return None
        progress(f"Проверяю PDF за {row.year} год · {row.kind} · {urlsplit(row.url).hostname}")
        with NamedTemporaryFile(dir=folder, suffix=".pdf", delete=False) as out:
            path = Path(out.name)
            sink = _Sink(out, budget)
            keep = False
            try:
                cache = _CachedPDF(budget.cache, row.url) if budget.cache else None
                _, url = _receive(row.url, sink, _PDF_LIMIT, min(budget.deadline, time.monotonic() + budget.attempt),
                                  pdf=True, cache=cache)
                out.flush()
                if out.tell() < 1024:
                    raise ValueError("Файл слишком мал")
                out.seek(-1024, 2)
                if b"%%EOF" not in out.read():
                    raise ValueError("Отсутствует конец PDF")
                if row.sha256 and sink.sha.hexdigest() != row.sha256:
                    raise ValueError("Резервная копия отличается от проверенного PDF")
                pages, kind, form = _verify(path, row, budget.deadline)
                if cache:
                    cache.save(path, url, sink.sha.hexdigest())
                    if cache.reused:
                        progress(f"Источник подтвердил неизменность PDF · {row.year} · {kind}")
                result = {
                    "year": row.year, "type": kind, "url": url, "origin_url": row.origin,
                    "title": f"{row.company} · {_TITLES[kind]} за {row.year} год",
                    "path": str(path), "pages": pages, "company": row.company,
                    "code": _SEED["companies"].get(row.company, [""])[0],
                    "sha256": sink.sha.hexdigest(), "_form": form,
                }
                keep = True
                return result
            except ValueError:
                progress(f"Источник за {row.year} год не прошёл проверку · {urlsplit(row.url).hostname}")
            finally:
                if not keep:
                    path.unlink(missing_ok=True)
    return None


def discover(name: str, folder: Path, progress, *, extra=(), local=False, omissions=None, registered_only=False) -> list[dict]:
    """Download only verified reports into this job's private directory."""
    if registered_only:
        # Explicit local replay of a registered corpus. Fresh search remains the default.
        if (not local or extra or len(name) > 180 or re.search(r"[:/@\\?#]|[\x00-\x1f]", name)):
            raise DiscoveryError("Повтор реестра доступен только локально, без дополнительных ссылок.")
        groups = {}
        for source in _mirrors():
            if source.company != _company(name) or source.year not in _YEARS:
                continue
            if not re.fullmatch(r"[0-9a-f]{64}", source.sha256):
                raise DiscoveryError("У записи реестра нет контрольной суммы")
            groups[(source.year, source.kind)] = [replace(source, requested_form=_form(name))]
        if not groups:
            raise DiscoveryError("Компания не найдена в реестре")
        progress("Повтор реестра по контрольным суммам. Свежие редакции не запрашиваются.")
    else:
        groups = _sources(name, progress, extra=extra, local=local)
    if not groups:
        return []
    folder = Path(folder).resolve()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    budget = _Budget(local)
    checked = []
    missing = set()
    with ThreadPoolExecutor(max_workers=3, thread_name_prefix="report") as pool:
        # Spread available time across the three years before additional editions.
        ordered = sorted(groups)
        first = {}
        for key in ordered:
            first.setdefault(key[0], key)
        ordered.sort(key=lambda k: first[k[0]] != k)
        tasks = {pool.submit(_download, groups[key], folder, progress, budget): key for key in ordered}
        for task in as_completed(tasks):
            item = task.result()
            if item is None:
                missing.add(tasks[task])
                continue
            # A pinned replay retains the original registry IDs, including
            # historical ОУР entries with «Единый отчёт» on the cover.
            if (registered_only and item["type"] != tasks[task][1]
                    and item["sha256"] == groups[tasks[task]][0].sha256):
                item["type"] = tasks[task][1]
                item["title"] = f"{item['company']} · {_TITLES[item['type']]} за {item['year']} год"
            checked.append(item)
            progress(f"Проверено · {item['year']} · {item['type']} · {item['pages']} стр.")
    # A ГО or ОУР may have been verified as ИО, even if the ИО link failed.
    for year, kind in sorted(missing - {(r["year"], r["type"]) for r in checked}):
        reason = "Не удалось проверить PDF"
        progress(f"{reason} · {year} · {kind}")
        if omissions is not None:
            omissions.append(dict(year=year, type=kind, reason=reason))
    if not checked:
        raise DiscoveryError("Ссылки найдены, но ни один PDF не удалось скачать и проверить.")
    if len({item.pop("_form") for item in checked} - {""}) > 1:
        for item in checked:
            Path(item["path"]).unlink(missing_ok=True)
        raise DiscoveryError("В отчётах разные юридические формы. Укажите полное название организации.")
    found = {}
    digests = set()
    pinned = set()
    if local and not (extra or registered_only):
        pinned = {(s.company, s.year, s.sha256) for s in _mirrors() if s.sha256}

    def registered(item):
        return (item.get("company"), item["year"], item["sha256"]) in pinned

    for item in sorted(checked, key=lambda r: (not registered(r), r["origin_url"] == _INION, r["url"])):
        key = item["year"], item["type"]
        if item["sha256"] in digests:
            progress(f"Исключён повтор PDF · {key[0]} · {key[1]}")
            Path(item["path"]).unlink(missing_ok=True)
            continue
        if key in found:
            # Preserve both distinct PDFs for review. A shared cover is not proof
            # of identical figures or an identical assurance scope on later pages.
            if registered(found[key]) and not registered(item):
                reason = ("Выбрана редакция из реестра по SHA-256. Другая редакция "
                          f"не включена в расчёт ({item['sha256']}) · {item['url']}")
                progress(f"{key[0]} · {key[1]} — {reason}")
                if omissions is not None:
                    omissions.append(dict(year=key[0], type=key[1], reason=reason))
                digests.add(item["sha256"])
                continue
            reason = "Нужна сверка разных редакций отчёта"
            if omissions is not None:
                omissions.append(dict(year=key[0], type=key[1], reason=reason))
            raise DiscoveryError(f"{reason} · {key[0]} · {key[1]}")
        found[key] = item
        digests.add(item["sha256"])
    if registered_only and (set(found) != set(groups) or any(
            item["sha256"] != groups[key][0].sha256 for key, item in found.items())):
        raise DiscoveryError("Не удалось проверить весь комплект зарегистрированных отчётов")
    return [found[key] for key in sorted(found)]


if __name__ == "__main__":
    # Production packages are installed alongside this read-only module.
    # Keep isolated mode: never inherit the caller's PYTHONPATH, CWD or user site.
    sys.path.insert(0, str(Path(__file__).resolve().parent / "vendor"))
    if sys.platform.startswith("linux"):
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (512 * 1024**2, 512 * 1024**2))
        resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
    print(json.dumps(_inspect(sys.argv[1], *json.load(sys.stdin))))
