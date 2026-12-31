import { makeApi, query } from './api.mjs';
import { escape as e, isUuid, route, dateParts, filterEvents } from './ui.mjs';
import { beginAttempt, remainingSeconds, clock, terminal, retryable, seatGroups } from './booking.mjs';

const $ = id => document.getElementById(id);
const view = $('view');
const dialog = $('auth-dialog');
let api;
let account = null;
let authMode = 'login';
let authBusy = false;
let authGeneration = 0;
let sessionTimer;
let pageGeneration = 0;
let pageAbort;
let toastTimer;
let events = [];
let nextCursor = null;
let loadingEvents = false;
// Reservation IDs and idempotency keys are scoped to this in-memory session.
let pending = null;
let reservation = null;
let commandBusy = false;
let bookingView = null;
let bookingMessage = '';
let bookingTimer = null;

const button = (label, id, css = '') => '<button type="button" id="' + id + '" class="button ' + css + '">' + label + '</button>';
function toast(message) {
  clearTimeout(toastTimer);
  $('toast').textContent = message;
  $('toast').hidden = false;
  toastTimer = setTimeout(() => { $('toast').hidden = true; }, 6000);
}
function errorPanel(message) {
  return '<div class="state-panel"><div class="empty-icon" aria-hidden="true">!</div><h3>Something went wrong</h3><p>' +
    e(message) + '</p>' + button('Try again', 'retry', 'primary') + '</div>';
}
function listen(id, callback) { $(id)?.addEventListener('click', callback); }
function stateMessage(message, action = '') {
  return '<div class="empty"><div class="empty-icon" aria-hidden="true">♫</div><h3>' +
    e(message) + '</h3><p>' + action + '</p></div>';
}
function renderAccount() {
  const root = $('account');
  const nav = $('reservation-link');
  const context = pending || reservation;
  nav.hidden = !account || !context;
  if (context) nav.href = '#/events/' + context.eventId;

  if (!account) {
    root.innerHTML = button('Sign in', 'sign-in', 'ghost') + button('Join now ↗', 'join', 'primary');
    listen('sign-in', () => openAuth('login'));
    listen('join', () => openAuth('register'));
    return;
  }
  root.innerHTML = '<span class="account-label" title="' + e(account.email) + '">' + e(account.email) +
    '</span><span class="role">' + e(account.role) + '</span>' + button('Sign out', 'sign-out', 'ghost');
  $('sign-out').disabled = commandBusy;
  listen('sign-out', signOut);
}
function clearSession(message) {
  authGeneration += 1;
  clearTimeout(sessionTimer);
  api.setToken(null);
  account = null;
  pending = null;
  reservation = null;
  commandBusy = false;
  bookingMessage = '';
  renderAccount();
  bookingView?.sync();
  if (message) toast(message);
}
async function signOut() {
  if (commandBusy) return;
  const current = authGeneration;
  commandBusy = true;
  $('sign-out').disabled = true;
  bookingView?.sync();
  try {
    await api.call('/auth/logout', { method: 'POST', auth: true });
    if (current === authGeneration) clearSession(reservation?.data.status === 'HELD' || pending ? 'Signed out. Any outstanding hold remains subject to its server deadline.' : 'Signed out.');
  } catch (error) {
    if (current === authGeneration) clearSession('Signed out locally. Server revocation could not be verified.');
  }
}
function setAuthMode(mode) {
  authMode = mode;
  const register = mode === 'register';
  $('auth-title').textContent = register ? 'Your next live moment.' : 'Welcome back.';
  $('auth-description').textContent = register ? 'Create an account to reserve concert seats.' : 'Sign in to reserve your spot.';
  $('login-tab').classList.toggle('active', !register);
  $('login-tab').setAttribute('aria-pressed', String(!register));
  $('register-tab').classList.toggle('active', register);
  $('register-tab').setAttribute('aria-pressed', String(register));
  $('password-hint').hidden = !register;
  $('password').minLength = register ? 15 : 1;
  $('password').autocomplete = register ? 'new-password' : 'current-password';
  $('auth-submit').textContent = register ? 'Create account ↗' : 'Sign in ↗';
  $('auth-error').hidden = true;
}
function openAuth(mode) {
  if (authBusy) return;
  setAuthMode(mode);
  if (!dialog.open) dialog.showModal();
  $('email').focus();
}
function setAuthBusy(busy) {
  authBusy = busy;
  for (const id of ['email', 'password', 'auth-submit', 'login-tab', 'register-tab', 'close-auth']) $(id).disabled = busy;
  if (!busy) $('auth-submit').textContent = authMode === 'register' ? 'Create account ↗' : 'Sign in ↗';
  else $('auth-submit').textContent = 'Please wait…';
}

$('close-auth').addEventListener('click', () => dialog.close());
dialog.addEventListener('cancel', event => { if (authBusy) event.preventDefault(); });
dialog.addEventListener('close', () => {
  $('password').value = '';
  $('auth-error').hidden = true;
});
listen('login-tab', () => setAuthMode('login'));
listen('register-tab', () => setAuthMode('register'));
$('auth-form').addEventListener('submit', async event => {
  event.preventDefault();
  if (authBusy || !api) return;
  const credentials = { email: $('email').value.trim(), password: $('password').value };
  const mode = authMode;
  setAuthBusy(true);
  $('auth-error').hidden = true;
  try {
    if (mode === 'register') {
      await api.call('/auth/register', { method: 'POST', body: credentials });
      setAuthMode('login');
    }
    const { data: token } = await api.call('/auth/login', { method: 'POST', body: credentials });
    api.setToken(token.access_token);
    const { data: who } = await api.call('/auth/me', { auth: true });
    account = who;
    const current = ++authGeneration;
    clearTimeout(sessionTimer);
    sessionTimer = setTimeout(() => {
      if (current === authGeneration) clearSession('Your session expired. Sign in again.');
    }, token.expires_in * 1000);
    renderAccount();
    bookingView?.sync();
    dialog.close();
    toast(mode === 'register' ? 'Account created. You’re signed in.' : 'You’re signed in.');
  } catch (error) {
    api.setToken(null);
    $('auth-error').textContent = error.message;
    $('auth-error').hidden = false;
  } finally {
    credentials.password = '';
    setAuthBusy(false);
    $('password').value = '';
  }
});

function eventCard(event) {
  if (!isUuid(event.id)) return '';
  const date = dateParts(event.starts_at);
  return '<a class="event-card" href="#/events/' + e(event.id) + '"><div class="card-art"><div class="date-tile"><span>' +
    e(date.month) + '</span><b>' + e(date.day) + '</b></div><span class="art-type">LIVE MUSIC</span></div>' +
    '<div class="card-body"><h3>' + e(event.title) + '</h3><p class="event-meta"><span aria-hidden="true">⌖</span> ' +
    e(event.venue) + '</p><p class="event-meta"><span aria-hidden="true">◷</span> ' +
    e(date.full) + '</p><div class="card-bottom"><span>View concert</span><span aria-hidden="true">↗</span></div></div></a>';
}
function renderEventList() {
  const results = $('event-results');
  if (!results) return;
  const term = $('search').value;
  const filtered = filterEvents(events, term);
  const notice = loadingEvents ? '<p class="loading">Loading concerts…</p>' : '';
  results.innerHTML = filtered.length ? '<div class="event-grid">' + filtered.map(eventCard).join('') + '</div>' :
    loadingEvents ? '' : stateMessage(term.trim() ? 'No matching concerts' : 'No upcoming concerts yet',
      term.trim() ? 'Search another title or venue, or load more events.' : 'When a concert is added, it will appear here.');
  $('load-events').hidden = !nextCursor;
  $('load-events').disabled = loadingEvents;
  $('load-events').textContent = loadingEvents ? 'Loading…' : 'Load more concerts';
  $('event-loading').innerHTML = notice;
  $('event-count').textContent = events.length ? filtered.length + ' of ' + events.length + ' loaded concerts' : 'Upcoming concerts';
}
async function loadEvents(generation, signal) {
  if (loadingEvents) return;
  loadingEvents = true;
  $('event-error').hidden = true;
  renderEventList();
  try {
    const { data } = await api.call(query('/events', { limit: 12, cursor: nextCursor }), { signal });
    if (generation !== pageGeneration) return;
    const known = new Set(events.map(item => item.id));
    events.push(...data.items.filter(item => !known.has(item.id)));
    nextCursor = data.next_cursor;
  } catch (error) {
    if (generation !== pageGeneration || error.name === 'AbortError') return;
    $('event-error').hidden = false;
    $('event-error-text').textContent = error.message;
  } finally {
    if (generation === pageGeneration) {
      loadingEvents = false;
      renderEventList();
    }
  }
}
function discover(generation, signal) {
  events = [];
  nextCursor = null;
  loadingEvents = false;
  view.innerHTML = '<section class="hero"><div class="hero-content"><p class="eyebrow">Find your next live experience</p>' +
    '<h1>Closer to<br>the <em>music.</em></h1><p>Discover upcoming concerts, choose your seat and reserve your moment.</p>' +
    '<button class="button primary" id="explore">Explore concerts <span aria-hidden="true">↓</span></button></div></section>' +
    '<section id="concerts" aria-labelledby="concert-heading"><div class="section-head"><div><h2 id="concert-heading" tabindex="-1">Upcoming concerts</h2>' +
    '<p class="muted" id="event-count">Upcoming concerts</p></div><label class="search"><span aria-hidden="true">⌕</span><input type="search" id="search" aria-label="Search loaded concerts" placeholder="Search concerts or venues"></label></div>' +
    '<div id="event-error" class="message error" role="alert" hidden><span id="event-error-text"></span> ' + button('Retry', 'retry-events') + '</div>' +
    '<div id="event-results"></div><div id="event-loading"></div><div class="load-row"><button class="button" id="load-events" hidden>Load more concerts</button></div></section>';
  listen('explore', () => { $('concert-heading').focus(); $('concerts').scrollIntoView({ behavior: 'smooth', block: 'start' }); });
  $('search').addEventListener('input', renderEventList);
  listen('load-events', () => loadEvents(generation, signal));
  listen('retry-events', () => loadEvents(generation, signal));
  loadEvents(generation, signal);
}
function availability(summary) {
  const fields = [['available', 'Available'], ['held', 'Held'], ['confirmed', 'Confirmed'], ['disabled', 'Unavailable']];
  return '<div class="availability-stats">' + fields.map(([key, label]) =>
    '<div class="stat"><b>' + e(summary[key]) + '</b><span>' + label + '</span></div>').join('') +
    '</div><p class="subtle">Snapshot: ' + e(dateParts(summary.as_of).full) + '. Seat availability may change.</p>';
}
async function detail(id, generation, signal) {
  view.innerHTML = '<p class="loading">Loading concert…</p>';
  try {
    const { data: event } = await api.call('/events/' + id, { signal });
    if (generation !== pageGeneration) return;
    const date = dateParts(event.starts_at);
    view.innerHTML = '<section class="detail"><a class="back" href="#/">← All concerts</a><div class="detail-banner"><div><p class="eyebrow">Live concert</p><h1>' +
      e(event.title) + '</h1><p class="event-meta">⌖ ' + e(event.venue) + '</p><p class="event-meta">◷ ' + e(date.full) +
      '</p></div><div class="date-tile"><span>' + e(date.month) + '</span><b>' + e(date.day) + '</b></div></div>' +
      '<div class="section-card"><div class="section-head"><div><h2>Seat availability</h2><p class="muted">Current inventory snapshot</p></div>' +
      button('Refresh ↻', 'refresh-summary', 'ghost') + '</div><div id="summary"><p class="loading">Loading availability…</p></div></div>' +
      '<div class="booking-layout"><section class="section-card seat-section" aria-labelledby="seat-heading"><div class="section-head"><div><h2 id="seat-heading">Choose your seat</h2><p class="muted">Select one available seat</p></div>' +
      button('Refresh ↻', 'refresh-seats', 'ghost') + '</div><div class="legend"><span><i class="available"></i>Available</span><span><i class="selected"></i>Selected</span><span><i class="held"></i>Held</span><span><i class="confirmed"></i>Booked</span><span><i class="disabled"></i>Unavailable</span></div>' +
      '<div class="stage"><span>STAGE / FRONT</span></div><div id="seat-results"><p class="loading">Loading seats…</p></div><div id="seat-error" class="message error" hidden role="alert"></div><div class="load-row"><button class="button" id="load-seats" hidden>Load more seats</button></div><p class="subtle">Seat labels are supplied by the venue. This is a selection grid, not a physical floor plan.</p></section>' +
      '<aside class="section-card booking-sidebar" id="booking-sidebar" aria-label="Your reservation"></aside></div></section>';
    async function update() {
      if ($('refresh-summary').disabled) return;
      $('refresh-summary').disabled = true;
      try {
        const { data } = await api.call('/events/' + id + '/availability', { signal });
        if (generation === pageGeneration) $('summary').innerHTML = availability(data);
      } catch (error) {
        if (generation === pageGeneration) $('summary').innerHTML = '<p class="message error">' + e(error.message) + '</p>';
      } finally {
        if (generation === pageGeneration) $('refresh-summary').disabled = false;
      }
    }
    listen('refresh-summary', update);
    mountBooking(event, generation, signal, update);
    await update();
  } catch (error) {
    if (generation !== pageGeneration || error.name === 'AbortError') return;
    view.innerHTML = errorPanel(error.message);
    listen('retry', renderRoute);
  }
}
function mountBooking(event, generation, signal, refreshSummary) {
  let seats = [];
  let nextAfter = null;
  let selected = null;
  let loading = false;
  let refreshed = false;
  const current = () => generation === pageGeneration;

  function renderSeats() {
    if (!current()) return;
    const locked = commandBusy || Boolean(pending) ||
      Boolean(reservation && (!terminal(reservation.data.status) || reservation.eventId === event.id));
    const groups = seatGroups(seats);
    $('seat-results').innerHTML = seats.length ? [...groups].map(([row, members]) =>
      '<div class="seat-row"><div class="row-label">' + e(row) + '</div><div class="seat-grid">' +
      members.filter(seat => isUuid(seat.id)).map(seat => {
        const state = ['AVAILABLE', 'HELD', 'CONFIRMED', 'DISABLED'].includes(seat.state) ? seat.state : 'DISABLED';
        const chosen = selected?.id === seat.id;
        const own = reservation?.eventId === event.id && reservation?.seatId === seat.id &&
          ['HELD', 'CONFIRMED'].includes(reservation.data.status);
        return '<button type="button" class="seat ' + state.toLowerCase() + (chosen ? ' selected' : '') +
          (own ? ' own' : '') + '" data-seat="' + e(seat.id) + '" aria-pressed="' + chosen +
          '" aria-label="Seat ' + e(seat.label) + ', ' + (own ? 'your reservation, ' : '') + e(state.toLowerCase()) +
          '" ' + ((state !== 'AVAILABLE' || locked || loading) ? 'disabled' : '') + '>' + e(seat.label) + '</button>';
      }).join('') + '</div></div>').join('') : loading ? '<p class="loading">Loading seats…</p>' :
      stateMessage('No seats listed', 'This concert does not have seats available to select yet.');
    $('load-seats').hidden = !nextAfter;
    $('load-seats').disabled = loading;
    $('load-seats').textContent = loading ? 'Loading…' : 'Load more seats';
    $('refresh-seats').disabled = loading;
    for (const seatButton of $('seat-results').querySelectorAll('[data-seat]')) {
      seatButton.addEventListener('click', () => {
        const seat = seats.find(item => item.id === seatButton.dataset.seat);
        if (!seat || seat.state !== 'AVAILABLE' || locked) return;
        selected = seat;
        bookingMessage = '';
        renderSeats();
        renderSidebar();
        $('seat-results').querySelector('[data-seat="' + seat.id + '"]')?.focus();
      });
    }
  }

  async function loadSeats(reset) {
    if (loading || !current()) return;
    loading = true;
    $('seat-error').hidden = true;
    if (reset) {
      // Retain selection only when its current page is successfully refreshed.
      seats = [];
      nextAfter = null;
    }
    renderSeats();
    try {
      const { data } = await api.call(query('/events/' + event.id + '/seats', { limit: 100, after: nextAfter }), { signal });
      if (!current()) return;
      const known = new Set(seats.map(seat => seat.id));
      seats.push(...data.items.filter(seat => !known.has(seat.id)));
      nextAfter = data.next_after;
      if (selected && !seats.some(seat => seat.id === selected.id && seat.state === 'AVAILABLE')) {
        selected = null;
      }
      refreshed = true;
    } catch (error) {
      if (current() && error.name !== 'AbortError') {
        $('seat-error').textContent = error.message;
        $('seat-error').hidden = false;
        if (reset) selected = null;
      }
    } finally {
      if (current()) {
        loading = false;
        renderSeats();
        renderSidebar();
      }
    }
  }

  function statusNotice() {
    return bookingMessage ? '<p class="message" role="status">' + e(bookingMessage) + '</p>' : '';
  }
  function renderSidebar() {
    if (!current()) return;
    const sidebar = $('booking-sidebar');
    const other = pending || (reservation && !terminal(reservation.data.status) ? reservation : null);
    if (other && other.eventId !== event.id) {
      sidebar.innerHTML = '<h2>Your reservation</h2><p class="muted">Finish your current reservation before starting another.</p>' +
        '<p class="booking-event">' + e(other.eventTitle) + '</p><a class="button primary block" href="#/events/' +
        e(other.eventId) + '">View current reservation ↗</a>';
      return;
    }

    if (!pending && reservation?.eventId === event.id) {
      const { data } = reservation;
      const held = data.status === 'HELD';
      const done = terminal(data.status);
      const heading = { HELD: 'Seat is held', CONFIRMED: 'Reservation confirmed', CANCELLED: 'Hold cancelled', EXPIRED: 'Hold expired' }[data.status] || 'Reservation status';
      sidebar.innerHTML = '<p class="eyebrow">Your reservation</p><h2>' + e(heading) + '</h2><p class="muted">' + e(event.title) + '</p>' +
        '<div class="booking-seat"><span>Seat</span><b>' + e(reservation.seatLabel) + '</b><span class="status-pill ' + e(data.status.toLowerCase()) + '">' + e(data.status) + '</span></div>' +
        (held ? '<div class="timer-panel"><span>Time remaining</span><strong id="hold-clock" aria-live="off">--:--</strong><p id="deadline-note" class="subtle">Server deadline: ' + e(dateParts(data.expires_at).full) + '</p></div>' :
          '<p class="terminal-description">' + (data.status === 'CONFIRMED' ? 'Your seat is booked. No payment is required in this local demonstration.' : 'This reservation is closed. You can select another available seat.') + '</p>') +
        '<div class="reservation-id"><span>Reservation reference</span><code>' + e(data.id) + '</code></div>' + statusNotice() +
        (held ? button('Confirm reservation ↗', 'confirm', 'primary block') + button('Cancel hold', 'cancel-hold', 'block') : '') +
        button('Check reservation status ↻', 'check-reservation', 'ghost block') +
        (done ? button('Choose another seat', 'new-reservation', 'block') : '');
      for (const id of ['confirm', 'cancel-hold', 'check-reservation', 'new-reservation']) if ($(id)) $(id).disabled = commandBusy;
      listen('confirm', () => resolve('confirm'));
      listen('cancel-hold', () => resolve('cancel'));
      listen('check-reservation', () => resolve(null));
      listen('new-reservation', () => {
        if (commandBusy) return;
        reservation = null;
        bookingMessage = '';
        selected = null;
        renderAccount();
        sync();
        loadSeats(true);
        refreshSummary();
      });
      tick();
      return;
    }

    if (pending?.eventId === event.id) {
      sidebar.innerHTML = '<p class="eyebrow">Your reservation</p><h2>Hold request pending</h2><div class="booking-seat"><span>Seat</span><b>' +
        e(pending.seatLabel) + '</b></div><p class="muted">If the response was interrupted, retrying uses the same request key to avoid a second reservation.</p>' +
        statusNotice() + button(commandBusy ? 'Sending request…' : 'Retry hold request ↗', 'retry-hold', 'primary block');
      $('retry-hold').disabled = commandBusy || !account;
      listen('retry-hold', () => hold(true));
      return;
    }

    sidebar.innerHTML = '<p class="eyebrow">Your selection</p><h2>' + (selected ? 'Great spot.' : 'Make it yours.') + '</h2><p class="muted">' + e(event.title) +
      '</p><div class="booking-seat"><span>Selected seat</span><b>' + e(selected?.label || '—') +
      '</b></div><p class="muted">A temporary hold reserves your seat for a limited time. Confirm before the server deadline.</p>' +
      statusNotice() + button(account ? 'Hold seat ↗' : 'Sign in to reserve ↗', 'hold-seat', 'primary block') +
      '<p class="booking-footnote">No payment integration. Your seat is secured only after a successful server response.</p>';
    $('hold-seat').disabled = commandBusy || (account && (!selected || !refreshed || loading));
    listen('hold-seat', () => account ? hold(false) : openAuth('login'));
  }

  function tick() {
    if (!current() || reservation?.eventId !== event.id || reservation.data.status !== 'HELD') return;
    const seconds = remainingSeconds(reservation.data.expires_at);
    if ($('hold-clock')) $('hold-clock').textContent = clock(seconds);
    if ($('deadline-note')) {
      $('deadline-note').textContent = seconds === 0 ?
        'Local countdown reached zero. Check status; the server decides whether the hold expired.' :
        'Server deadline: ' + dateParts(reservation.data.expires_at).full;
    }
    // The local clock is advisory. The server still validates the deadline.
    if ($('confirm')) $('confirm').disabled = commandBusy || seconds === 0;
  }

  function sync() {
    if (!current()) return;
    renderSeats();
    renderSidebar();
  }
  function updateViews(refresh = false) {
    renderAccount();
    bookingView?.sync();
    if (refresh) bookingView?.refresh();
  }

  async function hold(retry) {
    if (commandBusy || !account || (reservation && !terminal(reservation.data.status))) return;
    if (!retry && (!selected || pending || loading)) return;
    if (retry && pending?.eventId !== event.id) return;
    if (!retry) pending = beginAttempt(null, event, selected);
    const attempt = pending;
    const ownerGeneration = authGeneration;
    commandBusy = true;
    bookingMessage = '';
    updateViews();
    try {
      const result = await api.call('/reservations', {
        auth: true, method: 'POST', body: { event_id: attempt.eventId, seat_id: attempt.seatId },
        headers: { 'Idempotency-Key': attempt.key },
      });
      if (ownerGeneration !== authGeneration) return;
      // Replays return the original hold response, not necessarily current status.
      // Do not present a replay as live unless we can read its current state.
      let data = result.data;
      if (result.headers.get('Idempotency-Replayed') === 'true') {
        const currentRecord = await api.call('/reservations/' + data.id, { auth: true });
        data = currentRecord.data;
      }
      if (ownerGeneration !== authGeneration) return;
      reservation = { ...attempt, data };
      pending = null;
      selected = null;
      toast(data.status === 'HELD' ? 'Seat held. Confirm before it expires.' : 'Reservation status recovered.');
    } catch (error) {
      if (ownerGeneration !== authGeneration) return;
      // As long as a failure is ambiguous or rate limited, do not generate another key.
      if (retryable(error.status) || error.status === undefined) {
        bookingMessage = error.message + (error.retryAfter ? ' Retry after ' + error.retryAfter + ' seconds.' : '');
      } else {
        pending = null;
        selected = null;
        bookingMessage = error.message;
      }
    } finally {
      if (ownerGeneration === authGeneration) {
        commandBusy = false;
        updateViews(true);
      }
    }
  }

  async function resolve(action) {
    if (commandBusy || !account || reservation?.eventId !== event.id) return;
    if (action && reservation.data.status !== 'HELD') return;
    if (action === 'confirm' && remainingSeconds(reservation.data.expires_at) === 0) return;
    const ownerGeneration = authGeneration;
    const record = reservation;
    commandBusy = true;
    bookingMessage = '';
    updateViews();
    const path = '/reservations/' + record.data.id;
    try {
      const result = await api.call(path + (action ? '/' + action : ''), { auth: true, method: action ? 'POST' : 'GET' });
      if (ownerGeneration !== authGeneration) return;
      reservation = { ...record, data: result.data };
      if (action) toast(result.data.status === 'CONFIRMED' ? 'Reservation confirmed.' : 'Reservation updated.');
      else bookingMessage = 'Reservation status checked.';
    } catch (error) {
      if (ownerGeneration !== authGeneration) return;
      bookingMessage = error.message;
      // A resolution conflict can commit expiration. Re-read the authoritative row.
      if (action) {
        try {
          const { data } = await api.call(path, { auth: true });
          if (ownerGeneration === authGeneration) reservation = { ...record, data };
        } catch {
          if (ownerGeneration === authGeneration) bookingMessage += ' Current state could not be verified. Check status again.';
        }
      }
    } finally {
      if (ownerGeneration === authGeneration) {
        commandBusy = false;
        updateViews(true);
      }
    }
  }

  bookingView = { sync, refresh: () => { loadSeats(true); refreshSummary(); } };
  listen('refresh-seats', () => { loadSeats(true); refreshSummary(); });
  listen('load-seats', () => loadSeats(false));
  bookingTimer = setInterval(tick, 1000);
  sync();
  loadSeats(true);
}

function renderRoute() {
  bookingView = null;
  clearInterval(bookingTimer);
  pageAbort?.abort();
  pageAbort = new AbortController();
  const generation = ++pageGeneration;
  const current = route(location.hash);
  $('discover').classList.toggle('current', current.page === 'discover');
  if (current.page === 'event') detail(current.id, generation, pageAbort.signal);
  else discover(generation, pageAbort.signal);
  window.scrollTo(0, 0);
}
async function start() {
  try {
    const response = await fetch('./config.json', { cache: 'no-store' });
    if (!response.ok) throw new Error('Cannot load the application configuration.');
    const config = await response.json();
    api = makeApi(config.apiPrefix);
    api.onUnauthorized(() => clearSession('Your session is no longer valid. Sign in again.'));
    renderAccount();
    window.addEventListener('hashchange', () => { if (location.hash !== '#main') renderRoute(); });
    renderRoute();
  } catch (error) {
    view.innerHTML = errorPanel(error.message);
    listen('retry', start);
  }
}
start();
