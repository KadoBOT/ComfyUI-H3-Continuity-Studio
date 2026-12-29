"""Atomic local receipts with process-lifetime, nonblocking ownership locks."""
import hashlib
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .transport import StudioError, encoded, parse


class ReceiptStore:
    def __init__(self, state_dir, studio_identity):
        self.root = Path(state_dir) / hashlib.sha256(studio_identity.encode()).hexdigest()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key, suffix='.json'):
        if not isinstance(key, str) or not key.strip() or len(key) > 256:
            raise StudioError('Use a nonempty request key of at most 256 characters.', code='invalid_request_key')
        return self.root / (hashlib.sha256(key.encode()).hexdigest() + suffix)

    def _wal_path(self, batch_key):
        if not isinstance(batch_key, str) or not batch_key.strip() or len(batch_key) > 256:
            raise StudioError('Use a nonempty batch key of at most 256 characters.', code='invalid_request_key')
        return self.root / ('batch_' + hashlib.sha256(batch_key.encode()).hexdigest() + '.wal.json')

    def _load_from_journals(self, key):
        try:
            journals = sorted(
                self.root.glob('batch_*.wal.json'),
                key=lambda p: (p.stat().st_mtime_ns, p.name),
                reverse=True,
            )
        except OSError:
            return None
        for journal_path in journals:
            try:
                payload = parse(journal_path.read_bytes())
            except (OSError, StudioError, ValueError):
                continue
            records = payload.get('records') if isinstance(payload, dict) else None
            if isinstance(records, dict) and key in records and isinstance(records[key], dict):
                return records[key]
        return None

    def load(self, key):
        path = self._path(key)
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            return self._load_from_journals(key)
        try:
            data = parse(raw)
        except (StudioError, ValueError):
            recovered = self._load_from_journals(key)
            if recovered is not None:
                return recovered
            raise
        if isinstance(data, dict):
            return data
        recovered = self._load_from_journals(key)
        return recovered if recovered is not None else data

    def _write_atomic(self, path, value, *, sync=True):
        fd, temporary = tempfile.mkstemp(dir=self.root, suffix='.tmp')
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(encoded(value))
                stream.flush()
                if sync:
                    os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def write(self, key, value, *, sync=True):
        self._write_atomic(self._path(key), value, sync=sync)

    def write_batch_journal(self, batch_key, records):
        """Write and fsync a single cross-platform batch WAL file for O(1)-flush durability."""
        wal_path = self._wal_path(batch_key)
        self._write_atomic(wal_path, {'version': 1, 'batch_key': batch_key, 'records': records}, sync=True)
        return wal_path

    @contextmanager
    def locked(self, key):
        with self._path(key, '.lock').open('a+b') as lock:
            lock.seek(0)
            if os.fstat(lock.fileno()).st_size == 0:
                lock.write(b'0')
                lock.flush()
            lock.seek(0)
            try:
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                raise StudioError('Request receipt is busy in another process.', code='receipt_busy') from error
            try:
                yield self.load(key)
            finally:
                lock.seek(0)
                if os.name == 'nt':
                    msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(lock.fileno(), fcntl.LOCK_UN)

    @contextmanager
    def claim(self, key, request_hash):
        with self.locked(key) as value:
            if value is not None and value.get('request_sha256') != request_hash:
                raise StudioError('Request key already belongs to different content.', code='idempotency_conflict')
            yield value
