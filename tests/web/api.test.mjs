import test from 'node:test';
import assert from 'node:assert/strict';
import { makeApi, query, ApiError } from '../../src/slotguard/web/api.mjs';
import { escape, route, filterEvents } from '../../src/slotguard/web/ui.mjs';

test('URL paths, query encoding, and escaped API text', () => {
  assert.throws(() => makeApi('//evil.example'));
  assert.equal(query('/events', { cursor: 'a/b+c', limit: 12, ignored: null }), '/events?cursor=a%2Fb%2Bc&limit=12');
  assert.equal(escape('<img onerror="x">&'), '&lt;img onerror=&quot;x&quot;&gt;&amp;');
  assert.equal(route('#/events/6b877ead-370a-47d3-b2ae-40b9de8fc51a').page, 'event');
  assert.equal(route('#/events/../../auth').page, 'discover');
  assert.equal(filterEvents([{ title: 'Evening Jazz', venue: 'Arena' }], ' ARENA ').length, 1);
});

test('bearer is attached only to authenticated requests and removed on logout', async () => {
  const seen = [];
  const api = makeApi('/api/v1', async (url, options) => {
    seen.push([url, options]);
    return Response.json({ ok: true });
  });
  api.setToken('secret');
  await api.call('/events');
  await api.call('/auth/me', { auth: true });
  assert.equal(seen[0][1].headers.Authorization, undefined);
  assert.equal(seen[1][1].headers.Authorization, 'Bearer secret');
  api.setToken(null);
  await assert.rejects(api.call('/auth/me', { auth: true }), error => error.status === 401);
  assert.equal(seen.length, 2);
});

test('expired session clears only current bearer, never newer session', async () => {
  let respond;
  let expired = 0;
  const api = makeApi('/api/v1', () => new Promise(resolve => { respond = resolve; }));
  api.onUnauthorized(() => { expired += 1; });
  api.setToken('old');
  const first = api.call('/auth/me', { auth: true });
  api.setToken('new');
  respond(Response.json({ message: 'unauthorized' }, { status: 401 }));
  await assert.rejects(first, ApiError);
  assert.equal(expired, 0);
  const second = api.call('/auth/me', { auth: true });
  respond(Response.json({ message: 'unauthorized' }, { status: 401 }));
  await assert.rejects(second, ApiError);
  assert.equal(expired, 1);
});

test('network and retryable API errors retain useful status and Retry-After', async () => {
  const api = makeApi('/api/v1', async () => new Response(JSON.stringify({ message: 'Wait' }), { status: 429, headers: { 'Retry-After': '30' } }));
  await assert.rejects(api.call('/events'), error => error.status === 429 && error.retryAfter === '30');
  const failed = makeApi('/api/v1', async () => { throw new Error('offline'); });
  await assert.rejects(failed.call('/events'), error => error.status === 0);
});
