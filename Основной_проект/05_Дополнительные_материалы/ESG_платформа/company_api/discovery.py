"""Public report discovery. Company names are lookup keys, never fetch URLs."""

from __future__ import annotations

import hashlib
import http.client
import io
import ipaddress
import json
import re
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


def _receive(url, stream, limit, deadline, *, pdf=False):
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
                    connection.request("GET", path, headers={
                        "User-Agent": "Mozilla/5.0 (compatible; ESG-Research/1.0; +https://synapt.tech/esg/)",
                        "Accept-Encoding": "identity", "Connection": "close",
                    })
                    with connection.getresponse() as response:
                        if response.status in _REDIRECT:
                            location = response.getheader("Location")
                            if not location or hop == 4:
                                raise ValueError("Некорректное перенаправление")
                            url = urljoin(final, location)
                            continue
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
    return _NAMES.get(_key(name), _FORMS.sub("", name).strip(' «»"()'))


@dataclass(frozen=True)
class _Source:
    company: str
    year: int
    kind: str
    url: str
    origin: str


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
        yield _Source(company, year, kind, "https://rspp.ru" + path, _RSPP)


def _akm(html):
    """Each issuer has one h2 section at AK&M. Only accept report attachments."""
    sections = re.split(r"(?is)<h2\b[^>]*>(.*?)</h2\s*>", html)
    issuers = {}
    for heading, block in zip(sections[1::2], sections[2::2]):
        company = _company(unescape(re.sub(r"<[^>]+>", "", heading)))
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
            yield _Source(company, year, kind, url, _AKM)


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
        yield _Source(company, int(year), kind, _INION + "download/?reportId=" + report_id, _INION)


def _catalog(url, parser):
    body, _, _ = fetch_public(url, timeout=10)
    rows = list(parser(body.decode("utf-8")))
    if not rows:
        raise ValueError("Каталог не содержит ссылок на отчёты")
    return rows


def _sources(name, progress):
    """Match full names or explicit aliases. Do not query URLs inferred from user input."""
    key = _key(_company(name))
    if not key or len(name) > 180 or re.search(r"[:/@\\?#]|[\x00-\x1f]", name):
        return {}
    progress("Ищу отчёты за 2023–2025 годы в библиотеках РСПП, AK&M и ИНИОН РАН")
    # Keep the preferred order independent of which HTTP request finishes first.
    rows = []
    catalogs = [("РСПП", _RSPP, _rspp), ("AK&M", _AKM, _akm)]
    for category in ("Annual", "SustainableDevelopment", "Environmental"):
        url = _INION + "?YearFrom=2023&YearTo=2025&PageSize=240&TypeId=" + category
        catalogs.append(("ИНИОН РАН", url, _inion))
    with ThreadPoolExecutor(max_workers=4) as pool:
        queries = [(label, pool.submit(_catalog, url, parser)) for label, url, parser in catalogs]
        failed = set()
        for label, query in queries:
            try:
                rows.extend(query.result())
            except (ValueError, RecursionError):
                if label not in failed:
                    progress(f"Есть недоступные страницы в каталоге {label}. Проверяю другие источники")
                    failed.add(label)
    # Supplement public catalogues with known source URLs, never previously stored PDF files.
    supplemental = [_Source(_company(company), year, kind, url, url)
                    for company, year, kind, url in _SEED["reports"]]
    groups = {}
    seen = set()
    # Prefer links already verified in the project to alternate INION editions.
    display = None
    for row in sorted([*rows, *supplemental], key=lambda row: row.origin == _INION):
        if _key(row.company) != key or row.year not in _YEARS or row.kind not in _TITLES:
            continue
        try:
            url = _target(row.url)[-1]
        except ValueError:
            continue
        if url in seen:
            continue
        seen.add(url)
        display = display or row.company
        group = groups.setdefault((row.year, row.kind), [])
        if len(group) < 3:
            group.append(replace(row, company=display, url=url))
    if not groups and not rows:
        raise ValueError("Каталоги отчётов недоступны. Повторите поиск позже.")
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
        heading = re.search(r"(?:годов\w+ отчет\w*|отчет\w* об устойчивом развитии|"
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
    aliases = [_words(value) for value in variants if _words(value)]
    if not any(f" {alias} " in f" {front} " for alias in aliases):
        raise ValueError("Название компании в отчёте не совпало")
    cover = f" {text[0]} "
    if not any(f" {alias} " in cover for alias in aliases):
        # Reject a different known issuer on the cover even if this company
        # appears later as a customer, counterparty or supplier.
        if any(f" {_words(issuer)} " in cover for issuer in _SEED["companies"]
               if issuer != company and len(issuer) >= 4):
            raise ValueError("На титульной странице другая компания")
    return front


def _inspect(path, company, year, kind):
    import pymupdf

    pymupdf.TOOLS.mupdf_display_errors(False)
    pymupdf.TOOLS.mupdf_display_warnings(False)
    with pymupdf.open(path) as doc:
        if not doc.is_pdf or doc.needs_pass or doc.is_repaired or not 5 <= len(doc) <= 1500:
            raise ValueError("Формат, целостность или число страниц вне допустимых пределов")
        front = _match_report(company, year, [doc[i].get_text("text")[:16000] for i in range(5)])
        if kind in ("ГО", "ОУР") and re.search(
            r"\b(?:интегрированный (?:годовой )?отчет|единый годовой отчет|integrated annual report)\b",
            front[:1300],
        ):
            kind = "ИО"
        # A publisher and an archive may use different PDF metadata or compression.
        # Compare actual page text as well as file bytes to avoid double counting.
        sample = [front, *(doc[idx].get_text("text")[:10000] for idx in (len(doc) // 2, len(doc) - 1))]
        fingerprint = hashlib.sha256(_words(" ".join(sample)).encode()).hexdigest()
        return len(doc), kind, fingerprint


def _verify(path, row, deadline):
    # Parse native PDF data outside the HTTP server and impose per-document
    # resource limits. A crash or slow malformed file cannot stall the job.
    try:
        result = subprocess.run(
            [sys.executable, "-IB", str(Path(__file__).resolve()), str(path)],
            input=json.dumps([row.company, row.year, row.kind]), text=True,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=min(15, _remaining(deadline)), check=True,
        )
        pages, kind, fingerprint = json.loads(result.stdout)
        if not 5 <= pages <= 1500 or kind not in _TITLES:
            raise ValueError("Некорректный результат проверки")
        return pages, kind, fingerprint
    except (subprocess.SubprocessError, OSError, json.JSONDecodeError) as exc:
        raise ValueError("Не удалось подтвердить содержимое PDF") from exc


class _Budget:
    def __init__(self):
        self.lock = threading.Lock()
        self.left = 384 * 1024 * 1024
        self.deadline = time.monotonic() + 120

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
                _, url = _receive(row.url, sink, _PDF_LIMIT, min(budget.deadline, time.monotonic() + 45), pdf=True)
                out.flush()
                if out.tell() < 1024:
                    raise ValueError("Файл слишком мал")
                out.seek(-1024, 2)
                if b"%%EOF" not in out.read():
                    raise ValueError("Отсутствует конец PDF")
                pages, kind, fingerprint = _verify(path, row, budget.deadline)
                result = {
                    "year": row.year, "type": kind, "url": url, "origin_url": row.origin,
                    "title": f"{row.company} · {_TITLES[kind]} за {row.year} год",
                    "path": str(path), "pages": pages, "company": row.company,
                    "code": _SEED["companies"].get(row.company, [""])[0],
                    "sha256": sink.sha.hexdigest(), "_sample": fingerprint,
                }
                keep = True
                return result
            except ValueError:
                progress(f"Источник за {row.year} год не прошёл проверку · {urlsplit(row.url).hostname}")
            finally:
                if not keep:
                    path.unlink(missing_ok=True)
    return None


def discover(name: str, folder: Path, progress) -> list[dict]:
    """Download only verified reports into this job's private directory."""
    groups = _sources(name, progress)
    if not groups:
        return []
    folder = Path(folder).resolve()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    budget = _Budget()
    checked = []
    with ThreadPoolExecutor(max_workers=3, thread_name_prefix="report") as pool:
        # At most 3 years x 4 types x 3 sources; one document per type and year.
        tasks = [pool.submit(_download, groups[key], folder, progress, budget) for key in sorted(groups)]
        for task in as_completed(tasks):
            item = task.result()
            if item is None:
                continue
            checked.append(item)
            progress(f"Проверено · {item['year']} · {item['type']} · {item['pages']} стр.")
    if not checked:
        raise ValueError("Ссылки найдены, но ни один PDF не удалось скачать и проверить.")
    found = {}
    digests = set()
    for item in sorted(checked, key=lambda r: (r["origin_url"] == _INION, r["url"])):
        key = item["year"], item["type"]
        signature = (item["pages"], item.pop("_sample"))
        if item["sha256"] in digests or signature in digests or key in found:
            Path(item["path"]).unlink(missing_ok=True)
            continue
        found[key] = item
        digests.update([item["sha256"], signature])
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
