const DEFAULT_UPSTREAM_ID_URL = 'https://api.azhkthg1.net/id';
const DEFAULT_UPSTREAM_WS_URL = 'wss://websocket.azhkthg1.net/websocket';
const CONFIG_BOOTSTRAP_URL =
  'https://raw.githubusercontent.com/code-ngay-code-dem/web_s_config/refs/heads/main/swebv363.json';
const DOMAIN_CACHE_TTL_MS = 30 * 60 * 1000;

let DEFAULT_ORIGIN = 'https://web.sunwin.creditcard';
let DEFAULT_REFERER = 'https://web.sunwin.creditcard/';
let _domainCache = null;

const DEFAULT_USER_AGENT =
  'Mozilla/5.0 (Windows NT 10.0; Win64; x64) ' +
  'AppleWebKit/537.36 (KHTML, like Gecko) ' +
  'Chrome/157.0.0.0 Safari/537.36';

const CORS_HEADERS = {
  'Access-Control-Allow-Origin': '*',
  'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
  'Access-Control-Allow-Headers': 'Content-Type, Accept, Accept-Language, Authorization, x-proxy-key'
};

function jsonResp(obj, status = 200) {
  return new Response(JSON.stringify(obj), {
    status,
    headers: {
      ...CORS_HEADERS,
      'Content-Type': 'application/json; charset=utf-8',
      'Cache-Control': 'no-store'
    }
  });
}

function normalizeOriginReferer(rawUrl) {
  const cleaned = String(rawUrl || '').trim().replace(/\/+$/, '');
  if (!cleaned || !/^https?:\/\//i.test(cleaned)) return null;
  return {
    origin: cleaned,
    referer: `${cleaned}/`
  };
}

async function resolveSunWinDomains(forceRefresh = false) {
  const now = Date.now();
  if (!forceRefresh && _domainCache && now < _domainCache.expiresAt) {
    return _domainCache;
  }

  try {
    const resp = await fetch(`${CONFIG_BOOTSTRAP_URL}?_=${now}`, {
      headers: {
        'User-Agent': DEFAULT_USER_AGENT,
        'Accept': 'application/json'
      }
    });
    if (resp.ok) {
      const data = await resp.json();
      const rawSunDomain =
        data?.web_domains?.['sun.win'] ||
        data?.lp_domain ||
        '';
      const normalized = normalizeOriginReferer(rawSunDomain);
      if (normalized) {
        DEFAULT_ORIGIN = normalized.origin;
        DEFAULT_REFERER = normalized.referer;
        _domainCache = {
          origin: normalized.origin,
          referer: normalized.referer,
          updatedAt: new Date(now).toISOString(),
          expiresAt: now + DOMAIN_CACHE_TTL_MS,
          source: CONFIG_BOOTSTRAP_URL
        };
        return _domainCache;
      }
    }
  } catch (_) {
    // Fallback to last known DEFAULT_ORIGIN / DEFAULT_REFERER
  }

  _domainCache = {
    origin: DEFAULT_ORIGIN,
    referer: DEFAULT_REFERER,
    updatedAt: new Date(now).toISOString(),
    expiresAt: now + 5 * 60 * 1000,
    source: 'fallback'
  };
  return _domainCache;
}

function isAuthorized(request, url, env) {
  const secret = String(env?.PROXY_KEY || '').trim();
  if (!secret) return true;
  const headerKey = request.headers.get('x-proxy-key') || '';
  const bearer = (request.headers.get('authorization') || '').replace(/^Bearer\s+/i, '');
  const queryKey = url.searchParams.get('key') || '';
  return headerKey === secret || bearer === secret || queryKey === secret;
}

function buildUpstreamHeaders(incomingHeaders, isWs = false, domains = null) {
  const activeOrigin = domains?.origin || DEFAULT_ORIGIN;
  const activeReferer = domains?.referer || DEFAULT_REFERER;

  const out = new Headers();
  out.set('Accept', incomingHeaders.get('accept') || '*/*');
  out.set('Accept-Language', incomingHeaders.get('accept-language') || 'en-US,en;q=0.5');
  out.set('Origin', activeOrigin);
  out.set('User-Agent', incomingHeaders.get('user-agent') || DEFAULT_USER_AGENT);

  if (isWs) {
    out.set('Upgrade', 'websocket');
    const proto = incomingHeaders.get('sec-websocket-protocol');
    if (proto) out.set('Sec-WebSocket-Protocol', proto);
  } else {
    out.set('Referer', activeReferer);
    out.set('Content-Type', incomingHeaders.get('content-type') || 'application/json; charset=UTF-8');
  }
  return out;
}

function toHttpUpgradeUrl(wsUrl, search) {
  const httpBase = String(wsUrl || DEFAULT_UPSTREAM_WS_URL)
    .replace(/^wss:/i, 'https:')
    .replace(/^ws:/i, 'http:');
  if (!search) return httpBase;
  const cleanQuery = search.replace(/^\?/, '');
  if (!cleanQuery) return httpBase;
  const sep = httpBase.includes('?') ? '&' : '?';
  return `${httpBase}${sep}${cleanQuery}`;
}

function safeClose(ws, code, reason) {
  try {
    const validCode = typeof code === 'number' && (code === 1000 || (code >= 3000 && code <= 4999)) ? code : 1000;
    ws.close(validCode, String(reason || '').slice(0, 120));
  } catch (_) {}
}

async function handleIdProxy(request, env) {
  const upstreamUrl = String(env?.UPSTREAM_ID_URL || DEFAULT_UPSTREAM_ID_URL).trim();
  const domains = await resolveSunWinDomains();
  const bodyBuf = request.method === 'GET' || request.method === 'HEAD' ? undefined : await request.arrayBuffer();

  const upstreamResp = await fetch(upstreamUrl, {
    method: 'POST',
    headers: buildUpstreamHeaders(request.headers, false, domains),
    body: bodyBuf
  });

  const respHeaders = new Headers(CORS_HEADERS);
  const ct = upstreamResp.headers.get('content-type');
  if (ct) respHeaders.set('Content-Type', ct);
  respHeaders.set('Cache-Control', 'no-store');
  const upstreamRay = upstreamResp.headers.get('cf-ray');
  if (upstreamRay) respHeaders.set('x-upstream-cf-ray', upstreamRay);

  return new Response(upstreamResp.body, {
    status: upstreamResp.status,
    headers: respHeaders
  });
}

async function handleWsProxy(request, url, env) {
  if ((request.headers.get('upgrade') || '').toLowerCase() !== 'websocket') {
    return jsonResp({ error: 'Expected Upgrade: websocket' }, 426);
  }

  const domains = await resolveSunWinDomains();
  // Strip optional proxy auth `key` param before forwarding query to upstream
  const fwdUrl = new URL(url.toString());
  fwdUrl.searchParams.delete('key');
  const targetUrl = toHttpUpgradeUrl(env?.UPSTREAM_WS_URL || DEFAULT_UPSTREAM_WS_URL, fwdUrl.search);

  const upstreamResp = await fetch(targetUrl, {
    headers: buildUpstreamHeaders(request.headers, true, domains)
  });

  const upstreamWs = upstreamResp.webSocket;
  if (!upstreamWs) {
    const errText = await upstreamResp.text().catch(() => '');
    return new Response(errText || `Upstream WS Upgrade failed (HTTP ${upstreamResp.status})`, {
      status: upstreamResp.status || 502,
      headers: { ...CORS_HEADERS, 'Content-Type': 'text/plain; charset=utf-8' }
    });
  }

  upstreamWs.accept();

  const [clientWs, workerWs] = Object.values(new WebSocketPair());
  workerWs.accept();

  upstreamWs.addEventListener('message', (ev) => {
    try {
      workerWs.send(ev.data);
    } catch (_) {
      safeClose(upstreamWs, 1000, 'client send failed');
    }
  });

  workerWs.addEventListener('message', (ev) => {
    try {
      upstreamWs.send(ev.data);
    } catch (_) {
      safeClose(workerWs, 1000, 'upstream send failed');
    }
  });

  upstreamWs.addEventListener('close', (ev) => safeClose(workerWs, ev.code, ev.reason));
  workerWs.addEventListener('close', (ev) => safeClose(upstreamWs, ev.code, ev.reason));
  upstreamWs.addEventListener('error', () => safeClose(upstreamWs, 1000, 'upstream ws error'));
  workerWs.addEventListener('error', () => safeClose(upstreamWs, 1000, 'client ws error'));

  return new Response(null, { status: 101, webSocket: clientWs });
}

export { buildUpstreamHeaders, toHttpUpgradeUrl, isAuthorized, resolveSunWinDomains };

export default {
  async fetch(request, env) {
    if (request.method === 'OPTIONS') {
      return new Response(null, { status: 204, headers: CORS_HEADERS });
    }

    const url = new URL(request.url);
    const pathname = url.pathname.replace(/\/+$/, '') || '/';
    if (pathname === '/favicon.ico') {
      return new Response(null, { status: 204 });
    }

    if (!isAuthorized(request, url, env)) {
      return jsonResp({ error: 'Unauthorized proxy key' }, 401);
    }

    if (
      (pathname === '/websocket' || pathname === '/ws') ||
      (pathname === '/' && (request.headers.get('upgrade') || '').toLowerCase() === 'websocket')
    ) {
      return handleWsProxy(request, url, env);
    }

    if (request.method === 'POST' && (pathname === '/id' || pathname === '/')) {
      return handleIdProxy(request, env);
    }

    if (request.method === 'GET' && (pathname === '/' || pathname === '/health' || pathname === '/status')) {
      const domains = await resolveSunWinDomains(url.searchParams.get('refresh') === '1');
      return jsonResp({
        ok: true,
        service: 'SunWin Proxy (Cloudflare Workers)',
        colo: request.cf?.colo || '',
        protectedByKey: Boolean(String(env?.PROXY_KEY || '').trim()),
        upstreamId: String(env?.UPSTREAM_ID_URL || DEFAULT_UPSTREAM_ID_URL),
        activeOrigin: domains.origin,
        activeReferer: domains.referer,
        domainSource: domains.source,
        domainUpdatedAt: domains.updatedAt,
        endpoints: {
          idProxy: ['POST /id', 'POST /'],
          wsProxy: 'GET /websocket (Upgrade: websocket)',
          health: 'GET /health'
        }
      });
    }

    return jsonResp({ error: 'Not Found' }, 404);
  }
};
