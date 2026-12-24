"""Verify published reports with a 1 KiB range and verify every thumbnail and first page."""
import concurrent.futures
import hashlib
import http.client
import json
from pathlib import Path
from threading import local

manifest = json.loads((Path(__file__).parent / "catalogue/library.json").read_text())
session = local()


def fetch(path, status, mime, size=None):
    headers = {"Range": "bytes=0-1023"} if size else {}
    for attempt in range(2):
        if not getattr(session, "conn", None):
            session.conn = http.client.HTTPSConnection("synapt.tech", timeout=24)
        try:
            session.conn.request("GET", "/esg/" + path, headers=headers)
            response = session.conn.getresponse()
            assert response.status == status and response.headers.get_content_type() == mime, (path, response.status)
            if size:
                assert response.getheader("Content-Range") == f"bytes 0-1023/{size}", path
            return response.read(2_000_000)
        except (OSError, http.client.HTTPException):
            session.conn.close()
            session.conn = None
            if attempt:
                raise


def check(stem):
    version = manifest[stem]["cover"]
    thumb = (Path(__file__).parent / "catalogue/thumbs" / f"{stem}-{version}.webp").read_bytes()
    digest = hashlib.sha256(thumb).hexdigest()[:10]
    assert fetch(f"covers/{stem}-{digest}.webp", 200, "image/webp") == thumb, stem
    pdf = fetch(f"reports/{stem}.pdf", 206, "application/pdf", manifest[stem]["size"])
    assert len(pdf) == 1024 and b"%PDF-" in pdf, stem
    first = fetch(f"pages/{stem}/1.webp", 200, "image/webp")
    assert first[8:12] == b"WEBP" and len(first) > 100, stem
    return stem


if __name__ == "__main__":
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        passed = set(pool.map(check, manifest))
    assert len(passed) == len(manifest) == 92
    print("PASS", len(passed), "thumbnails, PDF ranges, document sizes and page 1 previews")
