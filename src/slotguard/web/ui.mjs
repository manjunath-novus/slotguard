// All dynamic API/user content is escaped before insertion into HTML.
export const escape = value => String(value ?? '').replace(/[&<>"']/g, char => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
})[char]);

export const isUuid = value => /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value);
export function route(hash) {
  const match = /^#\/events\/([^/]+)$/.exec(hash);
  if (match && isUuid(match[1])) return { page: 'event', id: match[1] };
  return { page: 'discover' };
}

export function dateParts(value) {
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return { day: '—', month: '—', full: 'Date unavailable' };
  return {
    day: new Intl.DateTimeFormat(undefined, { day: '2-digit' }).format(date),
    month: new Intl.DateTimeFormat(undefined, { month: 'short' }).format(date),
    full: new Intl.DateTimeFormat(undefined, {
      weekday: 'short', month: 'short', day: 'numeric', year: 'numeric',
      hour: 'numeric', minute: '2-digit', timeZoneName: 'short',
    }).format(date),
  };
}

export function filterEvents(events, term) {
  const needle = term.trim().toLocaleLowerCase();
  return events.filter(item => (item.title + ' ' + item.venue).toLocaleLowerCase().includes(needle));
}
