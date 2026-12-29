import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {fileURLToPath} from 'node:url';
import {sendLibraryRequest} from '../../web/h3c_copy.mjs';

test('h3c_timeline.js libraryRequest delegates to sanitized sendLibraryRequest helper', () => {
  const source = fs.readFileSync(
    fileURLToPath(new URL('../../web/h3c_timeline.js', import.meta.url)),
    'utf8',
  );
  assert.match(source, /async\s+libraryRequest\s*\(\s*path\s*,\s*body\s*\)\s*\{\s*return\s+sendLibraryRequest\(/);
});

test('sendLibraryRequest preserves structured storage busy and permanent error metadata', async () => {
  const busyFetch = async () => ({
    ok: false,
    status: 503,
    headers: new Headers({'Retry-After': '1'}),
    text: async () => JSON.stringify({
      ok: false,
      error: 'Studio storage is temporarily busy. Please try again in a moment.',
      error_code: 'storage_busy',
      retryable: true,
    }),
  });

  await assert.rejects(
    () => sendLibraryRequest(busyFetch, '/h3c/library/projects/p1/meta', {title: 'New Name'}),
    (err) => {
      assert.equal(err.status, 503);
      assert.equal(err.error_code, 'storage_busy');
      assert.equal(err.retryable, true);
      assert.equal(err.retryAfterMs, 1000);
      assert.match(err.message, /temporarily busy/i);
      return true;
    },
  );

  const fullFetch = async () => ({
    ok: false,
    status: 500,
    text: async () => JSON.stringify({
      ok: false,
      error: 'Studio storage could not be saved because the disk is full. Free up disk space and try again.',
      error_code: 'storage_full',
      retryable: false,
    }),
  });

  await assert.rejects(
    () => sendLibraryRequest(fullFetch, '/h3c/library/folders', {action: 'create', name: 'Dailies'}),
    (err) => {
      assert.equal(err.status, 500);
      assert.equal(err.error_code, 'storage_full');
      assert.equal(err.retryable, false);
      assert.match(err.message, /disk is full/i);
      return true;
    },
  );
});

test('sendLibraryRequest sanitizes raw plain-text and HTML HTTP 500 bodies', async () => {
  const plainText500 = async () => ({
    ok: false,
    status: 500,
    text: async () => '500 Internal Server Error\n\nServer got itself in trouble\nTraceback (most recent call last): sqlite3.OperationalError: database is locked',
  });

  await assert.rejects(
    () => sendLibraryRequest(plainText500, '/h3c/library/projects?view=active'),
    (err) => {
      assert.equal(err.status, 500);
      assert.doesNotMatch(err.message, /Server got itself in trouble/i);
      assert.doesNotMatch(err.message, /Traceback/i);
      assert.doesNotMatch(err.message, /sqlite3/i);
      assert.match(err.message, /internal error/i);
      return true;
    },
  );

  const html500 = async () => ({
    ok: false,
    status: 500,
    text: async () => '<!doctype html><html><body><h1>500 Internal Server Error</h1><p>sqlite3.DatabaseError</p></body></html>',
  });

  await assert.rejects(
    () => sendLibraryRequest(html500, '/h3c/library/projects/p1/meta', {folder: 'Archive'}),
    (err) => {
      assert.equal(err.status, 500);
      assert.doesNotMatch(err.message, /<html|<h1>|sqlite3/i);
      assert.match(err.message, /internal error/i);
      return true;
    },
  );
});
