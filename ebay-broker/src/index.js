export const AUTHORIZE_URL = "https://auth.ebay.com/oauth2/authorize";
export const TOKEN_URL = "https://api.ebay.com/identity/v1/oauth2/token";
export const MAX_BODY_BYTES = 8192;

export const SCOPES = [
  "https://api.ebay.com/oauth/api_scope",
  "https://api.ebay.com/oauth/api_scope/sell.inventory",
  "https://api.ebay.com/oauth/api_scope/sell.fulfillment",
  "https://api.ebay.com/oauth/api_scope/sell.account",
  "https://api.ebay.com/oauth/api_scope/sell.analytics.readonly",
  "https://api.ebay.com/oauth/api_scope/sell.marketing",
  "https://api.ebay.com/oauth/api_scope/sell.finances",
  "https://api.ebay.com/oauth/api_scope/sell.logistics",
];

const STATE_PATTERN = /^[A-Za-z0-9._~-]{8,256}$/;
const TOKEN_PATTERN = /^[\x21-\x7e]{1,4096}$/;
const SCOPE_PATTERN = /^https:\/\/api\.ebay\.com\/oauth\/api_scope(\/[a-z.]+)?$/;
const ERROR_PATTERN = /^[a-z_]{1,64}$/;

class HttpError extends Error {
  constructor(status, code, description) {
    super(description);
    this.status = status;
    this.code = code;
  }
}

function json(status, body) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", "cache-control": "no-store" },
  });
}

function redirect(location) {
  return new Response(null, { status: 302, headers: { location, "cache-control": "no-store" } });
}

function escapeHtml(text) {
  return text.replace(/[&<>"']/g, (ch) => `&#${ch.charCodeAt(0)};`);
}

function page(title, body) {
  const html = `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>${escapeHtml(title)}</title><style>body{font:16px/1.5 system-ui,sans-serif;max-width:36rem;margin:4rem auto;padding:0 1rem;color:#1f2328;background:#fff}@media (prefers-color-scheme:dark){body{color:#e6edf3;background:#0d1117}textarea{color:inherit;background:transparent}}textarea{width:100%;font:13px ui-monospace,monospace;padding:.5rem}</style></head><body><h1>${escapeHtml(title)}</h1>${body}</body></html>`;
  return new Response(html, {
    status: 200,
    headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" },
  });
}

function parsePort(value) {
  if (!/^\d{4,5}$/.test(value ?? "")) return null;
  const port = Number(value);
  if (port < 1024 || port > 65535) return null;
  return port;
}

function encodeState(port, state) {
  return btoa(JSON.stringify({ port, state })).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export function decodeState(value) {
  if (!value || value.length > 1024) return null;
  try {
    const padded = value.replace(/-/g, "+").replace(/_/g, "/");
    const data = JSON.parse(atob(padded));
    const port = parsePort(String(data.port));
    if (!port || typeof data.state !== "string" || !STATE_PATTERN.test(data.state)) return null;
    return { port, state: data.state };
  } catch {
    return null;
  }
}

function login(url, env) {
  const port = parsePort(url.searchParams.get("port"));
  if (!port) throw new HttpError(400, "invalid_request", "port must be a number from 1024 to 65535");
  const state = url.searchParams.get("state") ?? "";
  if (!STATE_PATTERN.test(state)) throw new HttpError(400, "invalid_request", "state is missing or malformed");
  const params = new URLSearchParams({
    client_id: env.EBAY_CLIENT_ID,
    redirect_uri: env.EBAY_RU_NAME,
    response_type: "code",
    scope: SCOPES.join(" "),
    state: encodeState(port, state),
  });
  return redirect(`${AUTHORIZE_URL}?${params.toString().replace(/\+/g, "%20")}`);
}

function appCallback(port, params) {
  return redirect(`http://127.0.0.1:${port}/api/auth/ebay/broker-callback?${params}`);
}

function callback(url) {
  const decoded = decodeState(url.searchParams.get("state"));
  const code = url.searchParams.get("code");
  const declined = url.searchParams.has("declined") || url.searchParams.has("error") || !code;
  if (declined) {
    const reported = url.searchParams.get("error") ?? "";
    const error = ERROR_PATTERN.test(reported) ? reported : "access_denied";
    if (decoded) return appCallback(decoded.port, new URLSearchParams({ error, state: decoded.state }));
    return page(
      "eBay sign-in was cancelled",
      "<p>Card Lister was not connected to eBay. You can close this tab and try again from Card Lister.</p>"
    );
  }
  if (!TOKEN_PATTERN.test(code)) throw new HttpError(400, "invalid_request", "code is malformed");
  if (decoded) return appCallback(decoded.port, new URLSearchParams({ code, state: decoded.state }));
  return page(
    "Almost done",
    `<p>Copy this code and paste it into Card Lister under Settings → eBay Account.</p><textarea rows="5" readonly onclick="this.select()">${escapeHtml(code)}</textarea>`
  );
}

async function readJson(request) {
  if (!(request.headers.get("content-type") ?? "").toLowerCase().startsWith("application/json")) {
    throw new HttpError(415, "invalid_request", "body must be application/json");
  }
  if (Number(request.headers.get("content-length") ?? 0) > MAX_BODY_BYTES) {
    throw new HttpError(413, "invalid_request", "body is too large");
  }
  const chunks = [];
  let size = 0;
  if (request.body) {
    const reader = request.body.getReader();
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > MAX_BODY_BYTES) {
        await reader.cancel();
        throw new HttpError(413, "invalid_request", "body is too large");
      }
      chunks.push(value);
    }
  }
  const bytes = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.byteLength;
  }
  let data;
  try {
    data = JSON.parse(new TextDecoder().decode(bytes));
  } catch {
    throw new HttpError(400, "invalid_request", "body is not valid JSON");
  }
  if (!data || typeof data !== "object" || Array.isArray(data)) {
    throw new HttpError(400, "invalid_request", "body must be a JSON object");
  }
  return data;
}

function requireToken(data, field) {
  const value = data[field];
  if (typeof value !== "string" || !TOKEN_PATTERN.test(value)) {
    throw new HttpError(400, "invalid_request", `${field} is missing or malformed`);
  }
  return value;
}

function optionalScope(data) {
  if (data.scope === undefined || data.scope === null) return null;
  if (typeof data.scope !== "string") throw new HttpError(400, "invalid_request", "scope must be a string");
  const scopes = data.scope.split(" ");
  if (scopes.length > SCOPES.length * 2 || !scopes.every((s) => SCOPE_PATTERN.test(s))) {
    throw new HttpError(400, "invalid_request", "scope is malformed");
  }
  return scopes.join(" ");
}

async function ebayToken(env, form) {
  const credentials = btoa(`${env.EBAY_CLIENT_ID}:${env.EBAY_CLIENT_SECRET}`);
  let response;
  try {
    response = await fetch(TOKEN_URL, {
      method: "POST",
      headers: {
        authorization: `Basic ${credentials}`,
        "content-type": "application/x-www-form-urlencoded",
        accept: "application/json",
      },
      body: new URLSearchParams(form).toString(),
    });
  } catch {
    throw new HttpError(502, "upstream_unavailable", "could not reach eBay");
  }
  let body;
  try {
    body = await response.json();
  } catch {
    throw new HttpError(502, "upstream_error", `eBay answered ${response.status} without JSON`);
  }
  return json(response.status, body);
}

async function token(request, env) {
  const data = await readJson(request);
  return ebayToken(env, {
    grant_type: "authorization_code",
    code: requireToken(data, "code"),
    redirect_uri: env.EBAY_RU_NAME,
  });
}

async function refresh(request, env) {
  const data = await readJson(request);
  const form = { grant_type: "refresh_token", refresh_token: requireToken(data, "refresh_token") };
  const scope = optionalScope(data);
  if (scope) form.scope = scope;
  return ebayToken(env, form);
}

const ROUTES = {
  "/ebay/login": { method: "GET", handle: (request, env, url) => login(url, env) },
  "/ebay/callback": { method: "GET", handle: (request, env, url) => callback(url) },
  "/ebay/token": { method: "POST", handle: (request, env) => token(request, env) },
  "/ebay/refresh": { method: "POST", handle: (request, env) => refresh(request, env) },
};

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const route = ROUTES[url.pathname];
    try {
      if (!route) throw new HttpError(404, "not_found", "no such endpoint");
      if (request.method !== route.method) throw new HttpError(405, "method_not_allowed", `use ${route.method}`);
      if (!env.EBAY_CLIENT_ID || !env.EBAY_CLIENT_SECRET || !env.EBAY_RU_NAME) {
        throw new HttpError(503, "not_configured", "broker secrets are not set");
      }
      return await route.handle(request, env, url);
    } catch (err) {
      if (err instanceof HttpError) return json(err.status, { error: err.code, error_description: err.message });
      return json(500, { error: "server_error", error_description: "unexpected error" });
    }
  },
};
