// Same-origin API client. Credentials never leave process memory.
export class ApiError extends Error {
  constructor(status, message, retryAfter = null) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.retryAfter = retryAfter;
  }
}

export function makeApi(prefix, fetcher = globalThis.fetch.bind(globalThis)) {
  if (!/^\/[a-zA-Z0-9_-]+(?:\/[a-zA-Z0-9_-]+)*$/.test(prefix)) {
    throw new Error('Invalid API configuration.');
  }
  let token = null;
  let generation = 0;
  let onUnauthorized = () => {};
  return {
    setToken(value) { token = value; generation += 1; },
    onUnauthorized(callback) { onUnauthorized = callback; },
    async call(path, { method = 'GET', body, auth = false, headers = {}, signal } = {}) {
      if (!path.startsWith('/') || path.startsWith('//')) throw new Error('Invalid API path.');
      const sentToken = auth ? token : null;
      const sentGeneration = generation;
      if (auth && !sentToken) throw new ApiError(401, 'Please sign in.');
      const requestHeaders = { Accept: 'application/json', ...headers };
      if (body !== undefined) requestHeaders['Content-Type'] = 'application/json';
      if (sentToken) requestHeaders.Authorization = 'Bearer ' + sentToken;
      let response;
      const timeout = AbortSignal.timeout(30000);
      const requestSignal = signal ? AbortSignal.any([signal, timeout]) : timeout;
      try {
        response = await fetcher(prefix + path, {
          method, headers: requestHeaders, signal: requestSignal, cache: 'no-store',
          credentials: 'same-origin', redirect: 'error',
          ...(body === undefined ? {} : { body: JSON.stringify(body) }),
        });
      } catch (error) {
        if (signal?.aborted) throw error;
        throw new ApiError(0, 'Connection interrupted. Check the API and try again.');
      }
      let data = null;
      if (response.status !== 204) {
        try { data = await response.json(); }
        catch { if (response.ok) throw new ApiError(0, 'The API returned an unreadable response.'); }
      }
      if (!response.ok) {
        if (response.status === 401 && sentToken && sentGeneration === generation) {
          token = null;
          generation += 1;
          onUnauthorized();
        }
        const message = typeof data?.message === 'string' ? data.message :
          response.status === 422 ? 'Check the information you entered.' :
          response.status === 503 ? 'The service is temporarily unavailable.' :
          'Request failed (' + response.status + ').';
        throw new ApiError(response.status, message, response.headers.get('Retry-After'));
      }
      return { data, headers: response.headers };
    },
  };
}

export function query(path, params) {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== null && value !== undefined && value !== '') search.set(key, value);
  }
  return search.size ? path + '?' + search : path;
}
