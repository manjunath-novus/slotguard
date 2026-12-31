// Pure booking-state helpers; the API remains the source of truth.
export function beginAttempt(existing, event, seat, makeKey = () => crypto.randomUUID()) {
  if (existing) {
    if (existing.eventId !== event.id || existing.seatId !== seat.id)
      throw new Error('Resolve the previous hold attempt first.');
    return existing;
  }
  return { eventId: event.id, eventTitle: event.title, seatId: seat.id, seatLabel: seat.label, key: makeKey() };
}
export function remainingSeconds(expiresAt, now = Date.now()) {
  return Math.max(0, Math.ceil((Date.parse(expiresAt) - now) / 1000)) || 0;
}
export function clock(seconds) {
  return String(Math.floor(seconds / 60)).padStart(2, '0') + ':' + String(seconds % 60).padStart(2, '0');
}
export const terminal = status => ['CONFIRMED', 'CANCELLED', 'EXPIRED'].includes(status);
export const retryable = status => status === 0 || status === 429 || status >= 500;
export function seatGroups(seats) {
  const groups = new Map();
  for (const seat of seats) {
    const match = /^([A-Z]+)-[0-9]+$/.exec(seat.label);
    const row = match ? 'Row ' + match[1] : 'Other seats';
    if (!groups.has(row)) groups.set(row, []);
    groups.get(row).push(seat);
  }
  return groups;
}
