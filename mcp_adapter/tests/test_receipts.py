import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from h3c_mcp.transport import StudioError
try:
    from h3c_mcp.receipts import ReceiptStore
except ImportError:
    ReceiptStore = None


class ReceiptTest(unittest.TestCase):
    def test_os_lock_is_nonblocking_and_released_after_process_exit(self):
        self.assertIsNotNone(ReceiptStore, 'Use durable OS-released receipt locks')
        with tempfile.TemporaryDirectory() as directory:
            script = "from h3c_mcp.receipts import ReceiptStore; import sys,os; s=ReceiptStore(sys.argv[1],'host'); c=s.claim('key','a'*64); c.__enter__(); s.write('key',dict(request_sha256='a'*64,state='submitting')); print('locked',flush=True); sys.stdin.readline(); os._exit(0)"
            child = subprocess.Popen([sys.executable, '-c', script, directory], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                self.assertEqual(child.stdout.readline().strip(), 'locked')
                store = ReceiptStore(Path(directory), 'host')
                with self.assertRaisesRegex(StudioError, 'busy'):
                    with store.claim('key', 'a'*64):
                        pass
                child.communicate('release\n', timeout=10)
                with store.claim('key', 'a'*64) as record:
                    self.assertEqual(record['state'], 'submitting')
                with self.assertRaisesRegex(StudioError, 'key'):
                    with store.claim('key', 'b'*64):
                        pass
            finally:
                if child.poll() is None:
                    child.kill()
                    child.communicate()

    def test_locked_acquires_nonblocking_lock_and_loads_once(self):
        self.assertIsNotNone(ReceiptStore, 'Use durable OS-released receipt locks')
        with tempfile.TemporaryDirectory() as directory:
            store = ReceiptStore(Path(directory), 'host')
            store.write('key', dict(request_sha256='a' * 64, state='queued'))
            loads = 0
            orig_load = store.load

            def counted_load(key):
                nonlocal loads
                loads += 1
                return orig_load(key)

            store.load = counted_load
            with store.locked('key') as record:
                self.assertEqual(record['state'], 'queued')
            self.assertEqual(loads, 1)

    def test_batch_journal_fsyncs_file_on_posix_and_windows_and_recovers_missing_or_truncated_receipts(self):
        import os
        from unittest import mock

        with tempfile.TemporaryDirectory() as directory:
            store = ReceiptStore(Path(directory), 'host')
            records = {
                f'key-{idx}': dict(request_sha256='a' * 64, state='submitting', id=f'pid-{idx}', idx=idx)
                for idx in range(10)
            }
            # Batch WAL journal fsyncs the file FD once on POSIX and once on Windows (os.name == 'nt').
            with mock.patch('os.fsync', wraps=os.fsync) as spy_fsync:
                wal_path = store.write_batch_journal('batch-1', records)
                self.assertEqual(spy_fsync.call_count, 1)
                self.assertTrue(wal_path.exists())
                for idx in range(10):
                    store.write(f'key-{idx}', records[f'key-{idx}'], sync=False)
                self.assertEqual(spy_fsync.call_count, 1)

            with mock.patch('h3c_mcp.receipts.os.name', 'nt'), \
                 mock.patch('os.fsync', wraps=os.fsync) as win_fsync:
                final_records = {k: {**v, 'state': 'accepted'} for k, v in records.items()}
                store.write_batch_journal('batch-1', final_records)
                self.assertEqual(win_fsync.call_count, 1)

            # Simulate power loss: key-0 missing, key-1 0-byte, key-2 truncated JSON -> all recover from WAL.
            store._path('key-0').unlink()
            store._path('key-1').write_bytes(b'')
            store._path('key-2').write_bytes(b'{"request_sha256": ')

            for idx in (0, 1, 2):
                loaded = store.load(f'key-{idx}')
                self.assertIsNotNone(loaded)
                self.assertEqual(loaded['idx'], idx)
                self.assertEqual(loaded['state'], 'accepted')
                self.assertEqual(loaded['id'], f'pid-{idx}')

            # Subsequent individual sync=True write takes precedence over WAL.
            store.write('key-0', dict(request_sha256='a' * 64, state='completed', id='pid-0', idx=0))
            self.assertEqual(store.load('key-0')['state'], 'completed')

