"""Offline regression tests. DISCOVERY_LIVE=1 additionally fetches public reports."""

import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

import discovery as d


class TransportTests(unittest.TestCase):
    def test_https_public_host_without_secrets(self):
        for url in [
            "http://example.org/a", "file:///etc/hosts", "//example.org", "https://127.0.0.1",
            "https://[::1]/a", "https://example.org:8443", "https://name:pass@example.org",
            "https://user@example.com", "https://example.org\\@example.net", "https://localhost/",
            "https://example.org/?access_token=x", "https://example.org/?X-Amz-Signature=x",
            "https://example.org/?%61pi_key=x", "https://example.org/\nabc",
        ]:
            with self.subTest(url=url), self.assertRaises(ValueError):
                d._target(url)
        self.assertEqual(d._target("HTTPS://EXAMPLE.ORG/Файл 1.pdf#page=1")[-1],
                         "https://example.org/%D0%A4%D0%B0%D0%B9%D0%BB%201.pdf")
        for _, _, _, url in d._SEED["reports"]:
            self.assertTrue(d._target(url)[-1].startswith("https://"))

    @staticmethod
    def record(ip):
        return d.socket.AF_INET, d.socket.SOCK_STREAM, 6, "", (ip, 443)

    def test_any_private_answer_blocks_connection(self):
        for ip in ("127.0.0.1", "10.0.0.1", "169.254.169.254", "100.64.0.1", "192.168.3.4",
                   "192.0.0.8", "192.88.99.1", "198.18.0.1", "224.1.1.1", "0.0.0.0"):
            records = [self.record("93.184.216.34"), self.record(ip)]
            with self.subTest(ip=ip), patch.object(d.socket, "getaddrinfo", return_value=records), \
                    patch.object(d.socket, "socket") as socket, self.assertRaises(ValueError):
                d._connect("example.org", time.monotonic() + 2)
            socket.assert_not_called()

    def test_dns_answer_pinned_and_tls_verifies_hostname(self):
        with patch.object(d.socket, "getaddrinfo", side_effect=[
            [self.record("93.184.216.34")], [self.record("127.0.0.1")]
        ]) as lookup, patch.object(d.socket, "socket") as constructor, patch.object(d, "_TLS") as tls:
            d._connect("example.org", time.monotonic() + 2)
            raw = constructor.return_value.__enter__.return_value
            raw.connect.assert_called_once_with(("93.184.216.34", 443))
            tls.wrap_socket.assert_called_once_with(raw, server_hostname="example.org")
            lookup.assert_called_once()

    @staticmethod
    def response(data):
        sock = MagicMock()
        sock.__enter__.return_value = sock
        sock.makefile.return_value = io.BytesIO(data)
        return sock

    def test_every_redirect_is_rechecked(self):
        start = b"HTTP/1.1 302 Found\r\nLocation: "
        for url in [b"http://public.org/", b"https://127.0.0.1/", b"https://a@public.org/"]:
            with patch.object(d, "_connect", return_value=self.response(start + url + b"\r\n\r\n")) as connect:
                with self.assertRaises(ValueError):
                    d.fetch_public("https://example.org/start")
                connect.assert_called_once()
        with patch.object(d, "_connect", side_effect=[
            self.response(start + b"https://other.org/test\r\n\r\n"),
            self.response(b"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\n\r\nok"),
        ]) as connect:
            self.assertEqual(d.fetch_public("https://example.org/"), (b"ok", "text/html", "https://other.org/test"))
            self.assertEqual([call.args[0] for call in connect.call_args_list], ["example.org", "other.org"])

    def test_invalid_or_incomplete_responses(self):
        for headers in [
            b"Content-Length: 9\r\n\r\nabc", b"Content-Length: 4\r\n\r\nabc",
            b"Content-Encoding: gzip\r\n\r\nabc", b"\r\n123456", b"\r\n",
        ]:
            with patch.object(d, "_connect", return_value=self.response(b"HTTP/1.1 200 OK\r\n" + headers)):
                with self.assertRaises(ValueError):
                    d.fetch_public("https://example.org/test", max_bytes=5)
        for value in [b"text/html\r\n\r\n%PDF-1.6", b"application/pdf\r\n\r\n<html>"]:
            with patch.object(d, "_connect", return_value=self.response(b"HTTP/1.1 200 OK\r\nContent-Type: " + value)):
                with self.assertRaises(ValueError):
                    d._receive("https://example.org/report", io.BytesIO(), 500, time.monotonic() + 2, pdf=True)


class CatalogTests(unittest.TestCase):
    def test_public_registry_without_script_execution(self):
        js = """
        var REG = {S:["test"],C:["ПАО «Акрон»","ПАО «Сбербанк России»"],
                   R:"0.1.22.1 1.5.25.1 1.5.24.0 0.1.23.3 0.1.24.0"};
        window.RSPP_SD_DATA.FILES = {
          "r0":"/files/rspp.ru/x/old.pdf", "r1":"/files/rspp.ru/download/xyz/sber-ar-2025-ru.pdf",
          "r2":"//example.org/file.pdf", "r3":"/files/rspp.ru/x/ЭО 2023.pdf",
          "r4":"/files/rspp.ru/x/book.zip"
        };
        """
        self.assertEqual([(r.company, r.year, r.kind) for r in d._rspp(js)],
                         [("Сбербанк", 2025, "ИО"), ("Акрон", 2023, "ЭО")])
        with self.assertRaises(ValueError):
            list(d._rspp("not a catalog"))

    def test_akm_scopes_links_by_company(self):
        html = """
        <h2>Сбербанк</h2><a href="Https://www.akm.ru/upload/akmrating/Sber_annual_report_2025.pdf"></a>
        <a href="https://another.org/upload/akmrating/Sber_annual_report_2024.pdf"></a>
        <h2 class="heading">Компания вне выборки</h2>
        <a href="https://www.akm.ru/upload/akmrating/New-sustainability-report_2023.pdf"></a>
        <h2>X5 Group</h2><a href="https://www.akm.ru/upload/akmrating/X5-sustainability-report_2023.pdf"></a>
        <h2>Яндекс</h2><a href="https://www.akm.ru/upload/akmrating/X5-sustainability-report_2023.pdf"></a>
        """
        self.assertEqual([(r.company, r.year, r.kind) for r in d._akm(html)],
                         [("Сбербанк", 2025, "ИО"), ("Компания вне выборки", 2023, "ОУР"),
                          ("X5 Group", 2023, "ОУР")])

    def test_inion_full_document_first(self):
        html = "".join(f"""
        <h5 class="card-title">2024</h5><p class="card-text">Годовой отчет компании «Северсталь»</p>
        <a class="file" title="Скачать файл отчета, {size}" href="/reports/download/?reportId={i}">файл</a>
        """ for i, size in enumerate(["270,1 KB", "14,6 MB"]))
        rows = list(d._inion(html))
        self.assertEqual([r.url.split("=")[-1] for r in rows], ["1", "0"])
        self.assertEqual(rows[0].kind, "ИО")

    def test_aliases_and_strict_matching(self):
        for name in ("Сбер", "СБЕРБАНК", "ПАО «Сбербанк России»", "SBER", "7707083893",
                     "Публичное акционерное общество Сбербанк России"):
            self.assertEqual(d._company(name), "Сбербанк")
        self.assertNotEqual(d._company("Сбербанк страхование жизни"), "Сбербанк")
        self.assertNotEqual(d._company("Газпром нефть"), "Газпром")
        with patch.object(d, "_catalog", return_value=[
            d._Source("Вне выборки", 2025, "ОУР", "https://example.org/source.pdf", d._INION)
        ]) as catalog:
            self.assertFalse(d._sources("https://example.org/file.pdf", lambda _: None))
            catalog.assert_not_called()
            self.assertEqual(set(d._sources("ООО «Вне выборки»", lambda _: None)), {(2025, "ОУР")})
            self.assertFalse(d._sources("Вне выбор", lambda _: None))
        with patch.object(d, "_catalog", side_effect=ValueError("test")):
            self.assertEqual(set(d._sources("Сбер", lambda _: None)), {(year, "ИО") for year in d._YEARS})
            with self.assertRaises(ValueError):
                d._sources("Банк без отчётов", lambda _: None)

    def test_report_must_confirm_name_and_period(self):
        d._match_report("Сбербанк", 2023, ["", "Годовой отчет ПАО Сбербанк России за 2023 год"])
        with self.assertRaises(ValueError):
            d._match_report("Яндекс", 2023, ["Годовой отчет X5 Group 2023", "Наш партнер Яндекс"])
        with self.assertRaises(ValueError):
            d._match_report("Партнёр", 2024, ["Годовой отчет ООО «Другой эмитент» 2024", "При участии АО «Партнёр»"])
        for company, year, page in [
            ("Яндекс", 2023, "Годовой отчёт X5 Group за 2023 год"),
            ("Газпром", 2023, "Годовой отчёт Газпром нефть за 2023 год"),
            ("Сбербанк", 2025, "Отчет Сбербанк Страхование жизни 2025"),
            ("Сбербанк", 2025, "Годовой отчет Сбербанка за 2024 год"),
            ("Яндекс", 2023, "Годовой отчет Яндекс за 2024 год. Сравнение с 2023 годом"),
            ("Яндекс", 2023, "Яндекс 2023. Каталог услуг"),
            ("Россети Центр", 2025, "Годовой отчёт Россети Центр и Приволжье за 2025 год"),
            ("Интер РАО", 2024, "Годовой отчёт Интер РАО — Электрогенерация 2024"),
        ]:
            with self.subTest(page=page), self.assertRaises(ValueError):
                d._match_report(company, year, [page])

    def test_local_supplement_keeps_catalogs_and_rechecks_targets(self):
        url = "https://issuer.org/annual.pdf"
        entries = [d._Source("За пределами", 2024, "ГО", f"https://example.org/{i}", d._AKM)
                   for i in range(4)]
        with patch.object(d, "_catalog", return_value=entries):
            public = d._sources("За пределами", lambda _: None)
            self.assertEqual(len(public[2024, "ГО"]), 3)
            local = d._sources("За пределами", lambda _: None, local=True, extra=[
                (2025, "ОУР", url), (2025, "ОУР", url), (2024, "ГО", url)])
            self.assertEqual(len(local[2024, "ГО"]), 5)
            self.assertEqual([r.url for r in local[2025, "ОУР"]], [url])
            self.assertEqual(local[2024, "ГО"][0].url, url)
        with patch.object(d, "_catalog", side_effect=ValueError):
            self.assertEqual(set(d._sources("За пределами", lambda _: None, local=True,
                                            extra=[(2023, "ГО", url)])), {(2023, "ГО")})
        for local, row in [(False, (2023, "ГО", url)), (True, (2022, "ГО", url)),
                           (True, (2023, "ГО", "http://issuer.org/report.pdf")),
                           (True, (2024, "XXX", url)), (True, (2025, "ИО", "https://127.0.0.1/"))]:
            with self.subTest(row=row), self.assertRaises(d.DiscoveryError):
                d._sources("За пределами", lambda _: None, local=local, extra=[row])

    def test_legal_form_is_never_used_as_an_alias(self):
        rows = list(d._akm("""
          <h2>ПАО «Тест»</h2><a href="https://www.akm.ru/upload/akmrating/T-annual-report_2023.pdf"></a>
          <h2>ООО «Тест»</h2><a href="https://www.akm.ru/upload/akmrating/T-annual-report_2024.pdf"></a>
        """))
        with patch.object(d, "_catalog", return_value=rows):
            with self.assertRaises(d.DiscoveryError):
                d._sources("Тест", lambda _: None)
            self.assertEqual(set(d._sources("Публичное акционерное общество Тест", lambda _: None)), {(2023, "ГО")})
        self.assertEqual(d._issuer_form("отчет пао тест за 2023", "Тест", "", "пао"), "пао")
        with self.assertRaises(ValueError):
            d._issuer_form("отчет пао тест за 2023", "Тест", "", "ооо")
        with self.assertRaises(ValueError):
            d._issuer_form("отчет пао тест за 2023", "Тест", "ооо")

    def test_cli_mirrors_match_the_entire_native_register(self):
        project = Path(d.__file__).resolve().parents[3]
        if not (project / "00_Отчёты/manifest.json").is_file():
            self.skipTest("The public service does not package local corpus files")
        manifest = json.loads((project / "00_Отчёты/manifest.json").read_text())
        library = json.loads((Path(d.__file__).resolve().parents[1] / "demo/catalogue/library.json").read_text())
        mirrors = {r.url.split("/")[-1][:-4]: r for r in d._mirrors()}
        self.assertEqual(len(mirrors), 92)
        self.assertEqual({*mirrors}, {*library})
        self.assertEqual(len({s.company for s in mirrors.values()}), 30)
        self.assertEqual({(s.company, s.year, s.kind) for s in mirrors.values()},
                         {(r["company"], int(r["year"]), r["report_type"]) for r in manifest})
        for slug, row in mirrors.items():
            self.assertEqual(d._company(slug.split("-")[0]), row.company)
            self.assertRegex(row.sha256, "^[a-f0-9]{64}$")
        with patch.object(d, "_catalog", return_value=[]):
            aliases = d._sources("GAZP", lambda _: None, local=True)
            self.assertTrue(all(group[-1].origin == d._MIRROR for group in aliases.values()))
            self.assertEqual(len(aliases), 4)

    def test_local_retry_and_prev_links_for_same_issuer_only(self):
        with patch.object(d, "_catalog", side_effect=[ValueError("offline"), ["ok"]]) as fetch, \
                patch.object(d.time, "sleep"):
            self.assertEqual(d._catalog_retry(d._RSPP, d._rspp), ["ok"])
            self.assertEqual(fetch.call_count, 2)
        with tempfile.TemporaryDirectory() as work, patch.dict(os.environ, {"STATE_DIRECTORY": work, "ESG_REFRESH": "1"}):
            folder = Path(work) / "runs" / ("a" * 32)
            folder.mkdir(parents=True)
            old = dict(year=2024, type="ГО", title="Компания · Отчёт", url="https://example.org/new.pdf")
            state = dict(status="done", query="Компания", started=100, reports=[
                old, dict(old, title="Компания Сервис · Отчёт", year=2025),
                dict(old, year=2023, url="http://localhost/x")])
            (folder / "state.json").write_text(json.dumps(state))
            self.assertEqual([r.url for r in d._previous_links("Компания")], [old["url"]])
            self.assertFalse(list(d._previous_links("Одноимённая компания")))
            with patch.object(d, "_catalog_retry", side_effect=ValueError):
                results = d._sources("Компания", lambda _: None, local=True)
            self.assertEqual(set(results), {(2024, "ГО")})
            self.assertEqual(results[2024, "ГО"][0].url, old["url"])


class DownloadTests(unittest.TestCase):
    def test_title_identifies_issuer_without_subsidiary_prefix(self):
        doc = [MagicMock() for _ in range(8)]
        for page in doc:
            page.get_text.return_value = "АО «Северсталь Менеджмент»"
        doc[-1].get_text.return_value = "Единый отчёт ПАО «Северсталь» за 2023 год"
        front = "ао северсталь менеджмент "
        self.assertEqual(d._declared_issuer_form(doc, "Северсталь", front), "пао")
        with self.assertRaises(ValueError):
            d._declared_issuer_form(doc, "Северсталь", front, requested_form="ооо")

    def test_unified_report_discovered_under_two_headings(self):
        import pymupdf

        doc = MagicMock(is_pdf=True, needs_pass=False, is_repaired=False)
        doc.__len__.return_value = 6
        pages = [MagicMock() for _ in range(6)]
        doc.__getitem__.side_effect = pages.__getitem__
        for page in pages:
            page.get_text.return_value = "ПАО «Пример» 2023"
        pages[0].get_text.return_value = "Единый\nотчёт 2023 ПАО «Пример»"
        with patch.object(pymupdf, "open") as opened:
            opened.return_value.__enter__.return_value = doc
            for kind in ("ГО", "ОУР"):
                self.assertEqual(d._inspect("file", "Пример", 2023, kind)[1], "ИО")
            pages[0].get_text.return_value = "Годовой отчёт 2023 ПАО «Пример»"
            pages[1].get_text.return_value = "См. единый отчёт за 2022 год"
            self.assertEqual(d._inspect("file", "Пример", 2023, "ГО")[1], "ГО")

    def test_registered_replay_requires_local_complete_matching_set(self):
        sources = [d._Source("Demo", year, "ГО", "https://example.org/r", "mirror", sha256=digest * 64)
                   for year, digest in [(2023, "a"), (2024, "b")]]
        with tempfile.TemporaryDirectory() as folder, patch.object(d, "_mirrors", return_value=sources), \
                patch.object(d, "_download") as download, patch.object(d, "_sources") as search:
            def replay(**kwargs):
                return d.discover("Demo", Path(folder), lambda _: None, registered_only=True, **kwargs)

            with self.assertRaises(d.DiscoveryError):
                replay()
            with self.assertRaises(d.DiscoveryError):
                replay(local=True, extra=["https://example.org/r"])
            download.assert_not_called()

            def fetch(group, *_):
                row, = group
                digest = row.sha256 if row.year == 2023 else second
                if digest:
                    return dict(year=row.year, type=row.kind, pages=1, _form="", sha256=digest,
                                origin_url=row.origin, url=row.url)

            download.side_effect = fetch
            for second in [None, "c" * 64]:
                with self.assertRaises(d.DiscoveryError):
                    replay(local=True)
            second = "b" * 64
            self.assertEqual([r["year"] for r in replay(local=True)], [2023, 2024])
            search.assert_not_called()

    @staticmethod
    def pdf(n=6, issuer="Example Group", year=2024):
        import pymupdf

        with pymupdf.open() as doc:
            for index in range(n):
                doc.new_page().insert_text((50, 50), f"{issuer} annual report {year} {index}")
            return doc.tobytes()

    def test_fallback_deduplication_different_types_and_cleanup(self):
        def source(kind, name, origin):
            return d._Source("Example Group", 2024, kind, "https://example.org/" + name, origin)

        groups = {
            (2024, "ГО"): [source("ГО", "broken", d._INION), source("ГО", "a", d._INION)],
            (2024, "ИО"): [source("ИО", "b", d._RSPP)],
            (2024, "ЭО"): [source("ЭО", "c", d._RSPP)],
            (2024, "ОУР"): [source("ОУР", "short", d._RSPP)],
        }
        original = self.pdf()
        bodies = {"broken": b"%PDF-1.4", "a": original, "b": original,
                  "c": self.pdf(7), "short": self.pdf(2)}

        def receive(url, sink, *_args, **_kwargs):
            sink.write(bodies[url.rsplit("/", 1)[-1]])
            return "application/pdf", url

        with tempfile.TemporaryDirectory() as work, patch.object(d, "_sources", return_value=groups), \
                patch.object(d, "_receive", side_effect=receive):
            missing = []
            rows = d.discover("Example Group", Path(work), lambda _: None, omissions=missing)
            self.assertEqual(missing, [dict(year=2024, type="ОУР", reason="Не удалось проверить PDF")])
            self.assertEqual([(r["year"], r["type"]) for r in rows], [(2024, "ИО"), (2024, "ЭО")])
            self.assertEqual(len(list(Path(work).iterdir())), 2)
            for row in rows:
                path = Path(row["path"])
                self.assertEqual(path.parent, Path(work).resolve())
                self.assertTrue(path.is_absolute())
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), row["sha256"])

    def test_only_identical_files_deduplicated_and_reclassifications_resolve_omissions(self):
        import pymupdf

        first = self.pdf(12)
        with pymupdf.open(stream=first, filetype="pdf") as doc:
            doc[8].insert_text((50, 100), "Corrected emissions: 87 t")
            second = doc.tobytes()
        groups = {(2024, k): [d._Source("Example Group", 2024, k, "https://example.org/" + key, d._AKM)]
                  for k, key in [("ГО", "annual"), ("ИО", "combined")]}
        bodies = {"annual": first, "combined": second}

        def receive(url, sink, *_args, **_kwargs):
            sink.write(bodies[url.rsplit("/", 1)[-1]])
            return "application/pdf", url

        with tempfile.TemporaryDirectory() as work, patch.object(d, "_sources", return_value=groups), \
                patch.object(d, "_receive", side_effect=receive):
            missing = []
            rows = d.discover("Example Group", Path(work) / "both", lambda _: None, omissions=missing)
            self.assertEqual({a["type"] for a in rows}, {"ГО", "ИО"})
            self.assertEqual(len({a["sha256"] for a in rows}), 2)
            self.assertEqual(missing, [])
            bodies["annual"] = self.pdf(12, issuer="Example Group integrated")
            with self.assertRaisesRegex(d.DiscoveryError, "редакций"):
                d.discover("Example Group", Path(work) / "different", lambda _: None, omissions=missing)
            self.assertEqual(len(list((Path(work) / "different").glob("*.pdf"))), 2)
            self.assertEqual([v["type"] for v in missing], ["ИО"])
            pin = d._Source("Example Group", 2024, "ИО", "https://example.org/combined",
                            d._MIRROR, sha256=hashlib.sha256(second).hexdigest())
            with patch.object(d, "_mirrors", return_value=[pin]):
                picked = []
                rows = d.discover("Example Group", Path(work) / "local", lambda _: None,
                                  local=True, omissions=picked)
                self.assertEqual([r["sha256"] for r in rows], [pin.sha256])
                self.assertIn(hashlib.sha256(bodies["annual"]).hexdigest(), picked[0]["reason"])
                self.assertIn("https://example.org/annual", picked[0]["reason"])
                self.assertEqual(len(list((Path(work) / "local").glob("*.pdf"))), 2)
                for options in ({}, {"local": True, "extra": [(2024, "ГО", "https://example.org/annual")]}):
                    with self.assertRaisesRegex(d.DiscoveryError, "редакций"):
                        d.discover("Example Group", Path(work) / "manual", lambda _: None, **options)
            missing.clear()
            bodies["combined"] = b"invalid"
            rows = d.discover("Example Group", Path(work) / "alternative", lambda _: None, omissions=missing)
            self.assertEqual([a["type"] for a in rows], ["ИО"])
            self.assertEqual(missing, [])

    def test_cli_download_cache_needs_sha_and_server_revalidation(self):
        url = "https://example.org/report"
        row = d._Source("Example Group", 2024, "ГО", url, d._AKM)
        data = self.pdf()
        fresh = (b'HTTP/1.1 200 OK\r\nContent-Type: application/pdf\r\nETag: "v1"\r\n\r\n' + data)
        unchanged = b'HTTP/1.1 304 Not Modified\r\nETag: "v1"\r\n\r\n'

        def fetch(body, label, conditional):
            sock = TransportTests.response(body)
            with patch.object(d, "_connect", return_value=sock):
                result = d.discover("Example Group", Path(work) / label, lambda _: None, local=True)
            wire = b"".join(c.args[0] for c in sock.sendall.call_args_list)
            self.assertEqual(b'If-None-Match: "v1"' in wire, conditional)
            self.assertEqual(Path(result[0]["path"]).read_bytes(), data)

        with tempfile.TemporaryDirectory() as work, patch.dict(os.environ, {"STATE_DIRECTORY": work, "ESG_REFRESH": ""}), \
                patch.object(d, "_sources", return_value={(2024, "ГО"): [row]}):
            fetch(fresh, "first", False)
            fetch(unchanged, "second", True)
            path, = (Path(work) / "downloads").iterdir()
            path.write_bytes(path.read_bytes() + b"corrupted")
            fetch(fresh, "third", False)
            with patch.dict(os.environ, {"ESG_REFRESH": "1"}):
                fetch(fresh, "refresh", False)
            fetch(fresh.replace(b'"v1"', b'W/"v1"'), "weak", True)
            with patch.dict(os.environ, {"STATE_DIRECTORY": work + "/uncached"}):
                fetch(fresh.replace(b'"v1"', b'W/"v1"'), "weak2", False)
                fetch(fresh, "weak3", False)

    def test_missing_year_and_kind_are_reported(self):
        row = d._Source("Example Group", 2024, "ГО", "https://example.org/report", d._AKM)
        notes = []
        with tempfile.TemporaryDirectory() as work, patch.object(d, "_sources", return_value={(2024, "ГО"): [row]}), \
                patch.object(d, "_receive", side_effect=ValueError("broken")), self.assertRaises(d.DiscoveryError):
            d.discover(row.company, Path(work), notes.append)
        self.assertIn("Не удалось проверить PDF · 2024 · ГО", notes)

    def test_changed_mirror_rejected_before_reading_pdf(self):
        row = next(d._mirrors())
        with tempfile.TemporaryDirectory() as work, patch.object(d, "_verify") as verify, \
                patch.object(d, "_receive", side_effect=lambda url, sink, *a, **kw: (
                    sink.write(self.pdf()), url)):
            self.assertIsNone(d._download([row], Path(work), lambda _: None, d._Budget()))
            verify.assert_not_called()
            self.assertEqual(list(Path(work).iterdir()), [])

    @unittest.skipUnless(os.getenv("DISCOVERY_LIVE") == "1", "real network and PDF downloads")
    def test_public_sber(self):
        with tempfile.TemporaryDirectory() as work:
            rows = d.discover("Сбер", Path(work), print)
            self.assertEqual({r["year"] for r in rows}, set(d._YEARS))
            for report in rows:
                self.assertEqual(report["code"], "SBER")
                self.assertTrue(report["url"].startswith("https://"))
                self.assertGreater(report["pages"], 100)
                self.assertEqual(Path(report["path"]).parent, Path(work).resolve())


if __name__ == "__main__":
    unittest.main()
