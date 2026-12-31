import { makeApi, query } from './api.mjs';
import { escape as e, isUuid, route, dateParts, filterEvents } from './ui.mjs';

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
  if (!account) {
    root.innerHTML = button('Sign in', 'sign-in', 'ghost') + button('Join now ↗', 'join', 'primary');
    listen('sign-in', () => openAuth('login'));
    listen('join', () => openAuth('register'));
    return;
  }
  root.innerHTML = '<span class="account-label" title="' + e(account.email) + '">' + e(account.email) +
    '</span><span class="role">' + e(account.role) + '</span>' + button('Sign out', 'sign-out', 'ghost');
  listen('sign-out', signOut);
}
function clearSession(message) {
  authGeneration += 1;
  clearTimeout(sessionTimer);
  api.setToken(null);
  account = null;
  renderAccount();
  if (message) toast(message);
}
async function signOut() {
  const current = authGeneration;
  $('sign-out').disabled = true;
  try {
    await api.call('/auth/logout', { method: 'POST', auth: true });
    if (current === authGeneration) clearSession('Signed out.');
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
      button('Refresh ↻', 'refresh-summary', 'ghost') + '</div><div id="summary"><p class="loading">Loading availability…</p></div></div></section>';
    async function update() {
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
    await update();
  } catch (error) {
    if (generation !== pageGeneration || error.name === 'AbortError') return;
    view.innerHTML = errorPanel(error.message);
    listen('retry', renderRoute);
  }
}
function renderRoute() {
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
