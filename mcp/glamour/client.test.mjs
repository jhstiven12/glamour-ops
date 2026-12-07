import assert from 'node:assert/strict';
import { test } from 'node:test';

import { REPORTS, buildReportRequest } from './catalog.mjs';
import { GlamourClient, buildUrl, render, safePath } from './client.mjs';

const config = {
  services: { api: 'http://api.test/api/v1', pos: 'http://pos.test' },
  tokenUrl: 'http://idp.test/token',
  clientId: 'id',
  clientSecret: 'secret',
  timeoutMs: 1000,
};

function fakeFetch(responses) {
  const calls = [];
  const impl = async (url, init) => {
    calls.push({ url: String(url), init });
    const next = responses.shift();
    return new Response(JSON.stringify(next.body), { status: next.status });
  };
  return { impl, calls };
}

test('safePath rejects anything that could leave the service', () => {
  for (const bad of ['products', '//evil.test/x', '/a/../b', '/a/%2e%2e/b', '/a?x=1', '/a#b', '/a b', '/a\\b', '/%zz']) {
    assert.throws(() => safePath(bad), bad);
  }
  assert.equal(safePath('/admin/orders'), '/admin/orders');
});

test('buildUrl keeps the host and drops empty filters', () => {
  const url = buildUrl('http://api.test/api/v1', '/admin/orders', { status: 'paid', page: 2, empty: '', none: undefined });
  assert.equal(url.href, 'http://api.test/api/v1/admin/orders?status=paid&page=2');
});

test('every request is a GET with the bearer token, and the token is reused', async () => {
  const { impl, calls } = fakeFetch([
    { status: 200, body: { access_token: 't1', expires_in: 600 } },
    { status: 200, body: { ok: 1 } },
    { status: 200, body: { ok: 2 } },
  ]);
  const client = new GlamourClient(config, impl);
  assert.deepEqual(await client.get('api', '/brands'), { ok: 1 });
  assert.deepEqual(await client.get('pos', '/sales', { limit: 5 }), { ok: 2 });
  assert.equal(calls.length, 3);
  assert.equal(calls[0].init.method, 'POST');
  assert.equal(calls[0].url, 'http://idp.test/token');
  for (const call of calls.slice(1)) {
    assert.equal(call.init.method, 'GET');
    assert.equal(call.init.headers.Authorization, 'Bearer t1');
  }
  assert.equal(calls[2].url, 'http://pos.test/sales?limit=5');
});

test('a 401 renews the token once', async () => {
  const { impl, calls } = fakeFetch([
    { status: 200, body: { access_token: 'old', expires_in: 600 } },
    { status: 401, body: { message: 'expired' } },
    { status: 200, body: { access_token: 'new', expires_in: 600 } },
    { status: 200, body: { ok: true } },
  ]);
  const client = new GlamourClient(config, impl);
  assert.deepEqual(await client.get('api', '/brands'), { ok: true });
  assert.equal(calls[3].init.headers.Authorization, 'Bearer new');
});

test('errors carry the status and the server message, never the token', async () => {
  const { impl } = fakeFetch([
    { status: 200, body: { access_token: 'tok-secret', expires_in: 600 } },
    { status: 403, body: { message: 'denied' } },
  ]);
  const client = new GlamourClient(config, impl);
  await assert.rejects(client.get('api', '/users'), (err) => {
    assert.match(err.message, /HTTP 403: denied/);
    assert.doesNotMatch(err.message, /tok-secret/);
    return true;
  });
});

test('missing credentials fail before any request', async () => {
  const { impl, calls } = fakeFetch([]);
  const client = new GlamourClient({ ...config, clientSecret: '' }, impl);
  await assert.rejects(client.get('api', '/brands'), /MCP_CLIENT_SECRET/);
  assert.equal(calls.length, 0);
});

test('reports map the common range to each endpoint', () => {
  assert.deepEqual(buildReportRequest('pos_finance', { from: '2026-11-01', to: '2026-11-30', branch: 'b1' }), {
    service: 'pos',
    path: '/reports/finance',
    query: { startDate: '2026-11-01', endDate: '2026-11-30', branch: 'b1' },
  });
  assert.deepEqual(buildReportRequest('admin_dashboard', { from: '2026-11-01' }).query, { dateFrom: '2026-11-01' });
  assert.deepEqual(buildReportRequest('pos_top_products', { extra: { limit: 5 } }).query, { limit: 5 });
  assert.throws(() => buildReportRequest('income_statement', { branch: 'b1' }), /does not take "branch"/);
  assert.throws(() => buildReportRequest('nope'), /Unknown report/);
  for (const report of Object.values(REPORTS)) assert.equal(safePath(report.path), report.path);
});

test('render truncates oversized answers', () => {
  const out = render('x'.repeat(50), 10);
  assert.ok(out.startsWith('xxxxxxxxxx\n… truncated: 40 more'));
});
