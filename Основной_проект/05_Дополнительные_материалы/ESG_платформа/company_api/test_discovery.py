"""Offline regression tests. DISCOVERY_LIVE=1 additionally fetches public reports."""

import hashlib
import io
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
        for company, year, page in [
            ("Яндекс", 2023, "Годовой отчёт X5 Group за 2023 год"),
            ("Газпром", 2023, "Годовой отчёт Газпром нефть за 2023 год"),
            ("Сбербанк", 2025, "Отчет Сбербанк Страхование жизни 2025"),
            ("Сбербанк", 2025, "Годовой отчет Сбербанка за 2024 год"),
            ("Яндекс", 2023, "Годовой отчет Яндекс за 2024 год. Сравнение с 2023 годом"),
            ("Яндекс", 2023, "Яндекс 2023. Каталог услуг"),
        ]:
            with self.subTest(page=page), self.assertRaises(ValueError):
                d._match_report(company, year, [page])


class DownloadTests(unittest.TestCase):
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
        bodies = {"broken": b"%PDF-1.4", "a": self.pdf(), "b": self.pdf(),
                  "c": self.pdf(7), "short": self.pdf(2)}

        def receive(url, sink, *_args, **_kwargs):
            sink.write(bodies[url.rsplit("/", 1)[-1]])
            return "application/pdf", url

        with tempfile.TemporaryDirectory() as work, patch.object(d, "_sources", return_value=groups), \
                patch.object(d, "_receive", side_effect=receive):
            rows = d.discover("Example Group", Path(work), lambda _: None)
            self.assertEqual([(r["year"], r["type"]) for r in rows], [(2024, "ИО"), (2024, "ЭО")])
            self.assertEqual(len(list(Path(work).iterdir())), 2)
            for row in rows:
                path = Path(row["path"])
                self.assertEqual(path.parent, Path(work).resolve())
                self.assertTrue(path.is_absolute())
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), row["sha256"])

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
