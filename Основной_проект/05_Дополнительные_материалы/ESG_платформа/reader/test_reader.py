"""Regression tests for the read-only cache and simultaneous viewers."""
from concurrent.futures import ThreadPoolExecutor
import threading
import time
import unittest
from unittest.mock import patch

import reader


class CacheTests(unittest.TestCase):
    def tearDown(self):
        reader._load.cache_clear()
        self.assertFalse(reader.PENDING)

    def test_one_render_for_concurrent_readers(self):
        barrier = threading.Barrier(8)

        def request(_):
            barrier.wait(timeout=4)
            return reader.load('NORN-2025-our', 1, True)

        def render(*_, **__):
            time.sleep(.12)
            return type('Render', (), {'stdout': b'RIFF'+(80).to_bytes(4,'little')+b'WEBP'+bytes(76)})()

        with patch.object(reader.subprocess, 'run', side_effect=render) as process:
            with ThreadPoolExecutor(8) as pool:
                results = list(pool.map(request, range(8)))
            self.assertEqual(len(set(results)),1)
            self.assertEqual(process.call_count,1)

    def test_fallback_and_retry_on_failure(self):
        for _ in range(2):
            with patch.object(reader, 'prepared_file') as source, patch.object(reader.subprocess, 'run') as process:
                source.return_value.read_bytes.return_value = b'broken file'
                process.return_value.stdout = b''
                with self.assertRaises(ValueError):
                    reader.load('NORN-2025-our', 1, False)
                process.assert_called_once()

    def test_prepared_page_needs_no_process(self):
        with patch.object(reader, 'prepared_file') as source, patch.object(reader.subprocess, 'run') as process:
            page=b'RIFF'+(80).to_bytes(4,'little')+b'WEBP'+bytes(76)
            source.return_value.read_bytes.return_value=page
            self.assertEqual(reader.load('NORN-2025-our', 1, False),page)
            process.assert_not_called()


if __name__=='__main__':
    unittest.main()
