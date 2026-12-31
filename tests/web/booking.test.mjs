import test from 'node:test';
import assert from 'node:assert/strict';
import { beginAttempt, remainingSeconds, clock, terminal, retryable, seatGroups } from '../../src/slotguard/web/booking.mjs';

test('retry preserves the key and rejects a different seat or event', () => {
  const event = { id: 'e', title: 'Concert' };
  const seat = { id: 's', label: 'A-01' };
  const first = beginAttempt(null, event, seat, () => 'first-key');
  assert.equal(first.key, 'first-key');
  assert.strictEqual(beginAttempt(first, event, seat, () => 'new-key'), first);
  assert.throws(() => beginAttempt(first, event, { id: 'other' }));
  assert.throws(() => beginAttempt(first, { id: 'other' }, seat));
});

test('countdown clamps to zero, rounds up, and does not imply a database transition', () => {
  assert.equal(remainingSeconds('2026-12-31T12:05:00Z', Date.parse('2026-12-31T12:00:00.001Z')), 300);
  assert.equal(remainingSeconds('2026-12-31T12:05:00Z', Date.parse('2026-12-31T12:05:01Z')), 0);
  assert.equal(clock(65), '01:05');
  assert.equal(clock(0), '00:00');
  assert.equal(terminal('HELD'), false);
  assert.equal(terminal('EXPIRED'), true);
  assert.equal(terminal('CONFIRMED'), true);
  assert.equal(terminal('CANCELLED'), true);
});

test('classify ambiguous failures and group venue-defined labels without inventing rows', () => {
  for (const status of [0, 429, 500, 503]) assert.equal(retryable(status), true);
  for (const status of [401, 404, 409, 422]) assert.equal(retryable(status), false);
  const groups = seatGroups([{ label: 'A-01' }, { label: 'A-02' }, { label: 'VIP' }, { label: 'B-01' }]);
  assert.deepEqual([...groups.keys()], ['Row A', 'Other seats', 'Row B']);
  assert.equal(groups.get('Row A').length, 2);
});
