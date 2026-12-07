const TOKEN_SKEW_MS = 30_000;

export function readConfig(env = process.env) {
  const idp = (env.GLAMOUR_IDP_URL || 'http://localhost:9000').replace(/\/+$/, '');
  return {
    services: {
      api: (env.GLAMOUR_API_URL || 'http://localhost:6010/api/v1').replace(/\/+$/, ''),
      pos: (env.GLAMOUR_POS_URL || 'http://localhost:6001').replace(/\/+$/, ''),
    },
    tokenUrl: env.GLAMOUR_TOKEN_URL || `${idp}/application/o/token/`,
    clientId: env.MCP_CLIENT_ID || '',
    clientSecret: env.MCP_CLIENT_SECRET || '',
    timeoutMs: Number(env.GLAMOUR_MCP_TIMEOUT_MS || 30_000),
  };
}

export function safePath(path) {
  if (typeof path !== 'string' || !path.startsWith('/') || path.startsWith('//')) {
    throw new Error('path must start with a single "/"');
  }
  if (/[?#\\\s]/.test(path)) throw new Error('path must not carry a query, fragment, backslash or spaces; use "query"');
  let decoded;
  try {
    decoded = decodeURIComponent(path);
  } catch {
    throw new Error('path has an invalid escape');
  }
  if (decoded.split('/').some((segment) => segment === '..' || segment === '.')) {
    throw new Error('path must not contain dot segments');
  }
  return path;
}

export function buildUrl(base, path, query = {}) {
  const url = new URL(base + safePath(path));
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null || value === '') continue;
    url.searchParams.set(key, String(value));
  }
  return url;
}

export class GlamourClient {
  constructor(config, fetchImpl = fetch) {
    this.config = config;
    this.fetch = fetchImpl;
    this.token = null;
    this.tokenExpiresAt = 0;
  }

  async accessToken(force = false) {
    if (!force && this.token && Date.now() < this.tokenExpiresAt - TOKEN_SKEW_MS) return this.token;
    const { clientId, clientSecret, tokenUrl, timeoutMs } = this.config;
    if (!clientId || !clientSecret) throw new Error('MCP_CLIENT_ID and MCP_CLIENT_SECRET are not set');
    const res = await this.fetch(tokenUrl, {
      method: 'POST',
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      body: new URLSearchParams({
        grant_type: 'client_credentials',
        client_id: clientId,
        client_secret: clientSecret,
        scope: 'openid',
      }),
      signal: AbortSignal.timeout(timeoutMs),
    });
    if (!res.ok) throw new Error(`The identity provider refused the service account (HTTP ${res.status})`);
    const body = await res.json();
    this.token = body.access_token;
    this.tokenExpiresAt = Date.now() + Number(body.expires_in || 300) * 1000;
    return this.token;
  }

  async get(service, path, query) {
    const base = this.config.services[service];
    if (!base) throw new Error(`Unknown service "${service}"`);
    const url = buildUrl(base, path, query);
    let res = await this.#send(url, await this.accessToken());
    if (res.status === 401) res = await this.#send(url, await this.accessToken(true));
    const text = await res.text();
    let data = text;
    try {
      data = JSON.parse(text);
    } catch {}
    if (!res.ok) {
      const detail = typeof data === 'object' && data?.message ? data.message : text.slice(0, 300);
      throw new Error(`GET ${url.pathname} → HTTP ${res.status}: ${detail}`);
    }
    return data;
  }

  #send(url, token) {
    return this.fetch(url, {
      method: 'GET',
      headers: { Authorization: `Bearer ${token}`, Accept: 'application/json' },
      redirect: 'error',
      signal: AbortSignal.timeout(this.config.timeoutMs),
    });
  }
}

export function render(data, maxChars = 60_000) {
  const text = typeof data === 'string' ? data : JSON.stringify(data, null, 1);
  if (text.length <= maxChars) return text;
  return `${text.slice(0, maxChars)}\n… truncated: ${text.length - maxChars} more characters. Narrow the range, lower "limit" or page through the results.`;
}
