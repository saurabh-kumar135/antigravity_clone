import crypto from 'node:crypto';
import express, { type Request, type Response, type Router } from 'express';
import type { AppConfig } from '../config.js';
import { SlidingWindowRateLimiter } from '../security/rateLimit.js';
import type { JwtService } from './jwt.js';
import {
  isAllowedRedirectUri,
  isValidCodeChallenge,
  timingSafeStringEqual,
  verifyPkceS256,
} from './pkce.js';
import type { OAuthStore, RegisteredClient } from './store.js';

const SUPPORTED_SCOPES = ['files:read', 'files:write'] as const;
const SCOPE_DESCRIPTIONS: Record<string, string> = {
  'files:read': 'List directories, search filenames/text, and read files inside the sandbox.',
  'files:write': 'Create, overwrite, and append files inside the sandbox.',
};

function escapeHtml(str: string): string {
  return str
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function parseScopes(rawScope: unknown): string[] | null {
  if (typeof rawScope !== 'string' || rawScope.trim() === '') {
    return [...SUPPORTED_SCOPES];
  }
  const requested = rawScope
    .trim()
    .split(/\s+/)
    .filter(Boolean);
  if (requested.length === 0) {
    return [...SUPPORTED_SCOPES];
  }
  const unique: string[] = [];
  for (const s of requested) {
    if (!SUPPORTED_SCOPES.includes(s as (typeof SUPPORTED_SCOPES)[number])) {
      return null;
    }
    if (!unique.includes(s)) {
      unique.push(s);
    }
  }
  return unique;
}

function buildErrorRedirect(redirectUri: string, error: string, description: string, state?: string): string {
  const url = new URL(redirectUri);
  url.searchParams.set('error', error);
  url.searchParams.set('error_description', description);
  if (state) {
    url.searchParams.set('state', state);
  }
  return url.toString();
}

function signCsrfToken(
  jwtSecret: string,
  payload: {
    clientId: string;
    redirectUri: string;
    codeChallenge: string;
    state: string;
    scope: string;
    resource: string;
  },
): string {
  const issuedAt = Date.now().toString();
  const nonce = crypto.randomBytes(16).toString('hex');
  const data = JSON.stringify([
    issuedAt,
    nonce,
    payload.clientId,
    payload.redirectUri,
    payload.codeChallenge,
    payload.state,
    payload.scope,
    payload.resource,
  ]);
  const sig = crypto.createHmac('sha256', jwtSecret).update(data, 'utf8').digest('base64url');
  return `${issuedAt}.${nonce}.${sig}`;
}

function verifyCsrfToken(
  jwtSecret: string,
  token: string,
  payload: {
    clientId: string;
    redirectUri: string;
    codeChallenge: string;
    state: string;
    scope: string;
    resource: string;
  },
): boolean {
  if (typeof token !== 'string') {
    return false;
  }
  const parts = token.split('.');
  if (parts.length !== 3) {
    return false;
  }
  const [issuedAtStr, nonce, sig] = parts;
  const issuedAt = Number.parseInt(issuedAtStr, 10);
  if (!Number.isFinite(issuedAt) || Date.now() - issuedAt > 10 * 60 * 1000 || issuedAt > Date.now() + 60_000) {
    return false;
  }
  const data = JSON.stringify([
    issuedAtStr,
    nonce,
    payload.clientId,
    payload.redirectUri,
    payload.codeChallenge,
    payload.state,
    payload.scope,
    payload.resource,
  ]);
  const expectedSig = crypto.createHmac('sha256', jwtSecret).update(data, 'utf8').digest('base64url');
  return timingSafeStringEqual(sig, expectedSig);
}

function renderErrorHtml(title: string, message: string): string {
  return `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>${escapeHtml(title)}</title>
  <style>
    body { font-family: system-ui, -apple-system, sans-serif; background: #0f172a; color: #e2e8f0; display: flex; align-items: center; justify-content: center; min-height: 100vh; margin: 0; padding: 16px; }
    .card { background: #1e293b; border: 1px solid #334155; border-radius: 12px; max-width: 480px; width: 100%; padding: 28px; box-shadow: 0 20px 40px rgba(0,0,0,0.4); }
    h1 { margin: 0 0 12px; font-size: 20px; color: #f87171; }
    p { margin: 0; line-height: 1.5; color: #cbd5e1; }
  </style>
</head>
<body>
  <div class="card">
    <h1>${escapeHtml(title)}</h1>
    <p>${escapeHtml(message)}</p>
  </div>
</body>
</html>`;
}

function renderConsentHtml(params: {
  clientName: string;
  clientId: string;
  redirectOrigin: string;
  scopes: string[];
  sandboxDir: string;
  state: string;
  redirectUri: string;
  codeChallenge: string;
  codeChallengeMethod: string;
  resource: string;
  csrfToken: string;
  errorMessage?: string;
}): string {
  const scopeItems = params.scopes
    .map(
      (s) =>
        `<li><code>${escapeHtml(s)}</code> — ${escapeHtml(SCOPE_DESCRIPTIONS[s] ?? 'Access sandbox resource.')}</li>`,
    )
    .join('\n');

  const errorBanner = params.errorMessage
    ? `<div class="error">${escapeHtml(params.errorMessage)}</div>`
    : '';

  return `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Authorize Gemini MCP Filesystem Access</title>
  <style>
    * { box-sizing: border-box; }
    body { font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; background: #0b1120; color: #e2e8f0; display: flex; align-items: center; justify-content: center; min-height: 100vh; margin: 0; padding: 16px; }
    .card { background: #111827; border: 1px solid #1f2937; border-radius: 14px; max-width: 520px; width: 100%; padding: 28px; box-shadow: 0 24px 48px rgba(0,0,0,0.5); }
    h1 { margin: 0 0 6px; font-size: 20px; color: #f8fafc; }
    .subtitle { margin: 0 0 20px; font-size: 14px; color: #94a3b8; }
    .box { background: #0f172a; border: 1px solid #1e293b; border-radius: 10px; padding: 14px 16px; margin-bottom: 16px; font-size: 13px; }
    .label { font-size: 11px; text-transform: uppercase; letter-spacing: 0.06em; color: #64748b; margin-bottom: 4px; }
    .mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; color: #38bdf8; word-break: break-all; }
    ul { margin: 8px 0 0; padding-left: 18px; line-height: 1.55; color: #cbd5e1; }
    code { background: #1e293b; padding: 2px 6px; border-radius: 4px; color: #a5f3fc; font-size: 12px; }
    label { display: block; font-size: 13px; font-weight: 600; margin-bottom: 8px; color: #e2e8f0; }
    input[type="password"] { width: 100%; padding: 10px 12px; border-radius: 8px; border: 1px solid #334155; background: #0f172a; color: #f8fafc; font-size: 14px; margin-bottom: 16px; }
    input[type="password"]:focus { outline: none; border-color: #38bdf8; }
    .actions { display: flex; gap: 10px; }
    button { flex: 1; padding: 10px 14px; border-radius: 8px; border: none; font-size: 14px; font-weight: 600; cursor: pointer; }
    .approve { background: #2563eb; color: #ffffff; }
    .approve:hover { background: #1d4ed8; }
    .deny { background: #1e293b; color: #cbd5e1; border: 1px solid #334155; }
    .deny:hover { background: #334155; }
    .error { background: rgba(239, 68, 68, 0.14); border: 1px solid #ef4444; color: #fca5a5; padding: 10px 12px; border-radius: 8px; font-size: 13px; margin-bottom: 16px; }
  </style>
</head>
<body>
  <div class="card">
    <h1>Authorize MCP Filesystem Access</h1>
    <p class="subtitle"><strong>${escapeHtml(params.clientName)}</strong> requests access to your local Gemini sandbox.</p>

    ${errorBanner}

    <div class="box">
      <div class="label">Client ID</div>
      <div class="mono">${escapeHtml(params.clientId)}</div>
      <div class="label" style="margin-top:10px;">Redirect Origin</div>
      <div class="mono">${escapeHtml(params.redirectOrigin)}</div>
    </div>

    <div class="box">
      <div class="label">Sandboxed Workspace Path</div>
      <div class="mono">${escapeHtml(params.sandboxDir)}</div>
    </div>

    <div class="box">
      <div class="label">Requested Permissions</div>
      <ul>${scopeItems}</ul>
    </div>

    <form method="POST" action="/oauth/authorize" autocomplete="off">
      <input type="hidden" name="client_id" value="${escapeHtml(params.clientId)}" />
      <input type="hidden" name="redirect_uri" value="${escapeHtml(params.redirectUri)}" />
      <input type="hidden" name="response_type" value="code" />
      <input type="hidden" name="scope" value="${escapeHtml(params.scopes.join(' '))}" />
      <input type="hidden" name="state" value="${escapeHtml(params.state)}" />
      <input type="hidden" name="code_challenge" value="${escapeHtml(params.codeChallenge)}" />
      <input type="hidden" name="code_challenge_method" value="${escapeHtml(params.codeChallengeMethod)}" />
      <input type="hidden" name="resource" value="${escapeHtml(params.resource)}" />
      <input type="hidden" name="csrf_token" value="${escapeHtml(params.csrfToken)}" />

      <label for="passphrase">Admin Passphrase (from .env)</label>
      <input id="passphrase" name="passphrase" type="password" placeholder="Enter ADMIN_PASSPHRASE" autofocus />

      <div class="actions">
        <button class="deny" type="submit" name="action" value="deny">Deny</button>
        <button class="approve" type="submit" name="action" value="approve">Approve Access</button>
      </div>
    </form>
  </div>
</body>
</html>`;
}

function extractClientCredentials(req: Request): {
  clientId?: string;
  clientSecret?: string;
  authMethodUsed: 'basic' | 'post' | 'none' | 'conflict';
} {
  const authHeader = req.headers.authorization;
  let basicId: string | undefined;
  let basicSecret: string | undefined;
  let hasBasic = false;

  if (authHeader && authHeader.toLowerCase().startsWith('basic ')) {
    hasBasic = true;
    const encoded = authHeader.slice(6).trim();
    const decoded = Buffer.from(encoded, 'base64').toString('utf8');
    const colonIdx = decoded.indexOf(':');
    if (colonIdx === -1) {
      return { authMethodUsed: 'conflict' };
    }
    basicId = decodeURIComponent(decoded.slice(0, colonIdx));
    basicSecret = decodeURIComponent(decoded.slice(colonIdx + 1));
  }

  const body = (req.body ?? {}) as Record<string, unknown>;
  const bodyId = typeof body.client_id === 'string' && body.client_id ? body.client_id : undefined;
  const bodySecret = typeof body.client_secret === 'string' && body.client_secret ? body.client_secret : undefined;

  if (hasBasic && bodyId && bodyId !== basicId) {
    return { authMethodUsed: 'conflict' };
  }
  if (hasBasic && bodySecret && bodySecret !== basicSecret) {
    return { authMethodUsed: 'conflict' };
  }

  if (hasBasic) {
    return { clientId: basicId, clientSecret: basicSecret, authMethodUsed: 'basic' };
  }
  if (bodySecret) {
    return { clientId: bodyId, clientSecret: bodySecret, authMethodUsed: 'post' };
  }
  return { clientId: bodyId, authMethodUsed: 'none' };
}

export function createOAuthRouter(
  config: AppConfig,
  store: OAuthStore,
  jwtService: JwtService,
): Router {
  const router = express.Router();

  const registerLimiter = new SlidingWindowRateLimiter(30, 15 * 60 * 1000);
  const passphraseFailureLimiter = new SlidingWindowRateLimiter(8, 15 * 60 * 1000);
  const authorizePostLimiter = new SlidingWindowRateLimiter(30, 15 * 60 * 1000);
  const tokenLimiter = new SlidingWindowRateLimiter(100, 15 * 60 * 1000);

  function resolveClient(clientId: string): { client: RegisteredClient; isStatic: boolean } | null {
    const dynamic = store.getDynamicClient(clientId);
    if (dynamic) {
      return { client: dynamic, isStatic: false };
    }
    if (timingSafeStringEqual(clientId, config.staticClientId)) {
      return {
        client: {
          client_id: config.staticClientId,
          client_secret: config.staticClientSecret,
          client_name: 'Static Gemini Client',
          redirect_uris: [],
          grant_types: ['authorization_code', 'refresh_token'],
          response_types: ['code'],
          token_endpoint_auth_method: 'client_secret_post',
          scope: SUPPORTED_SCOPES.join(' '),
          client_id_issued_at: 0,
          client_secret_expires_at: 0,
        },
        isStatic: true,
      };
    }
    return null;
  }

  function validateClientRedirectUri(resolved: { client: RegisteredClient; isStatic: boolean }, redirectUri: string): boolean {
    if (!isAllowedRedirectUri(redirectUri)) {
      return false;
    }
    if (resolved.isStatic) {
      return true;
    }
    return resolved.client.redirect_uris.includes(redirectUri);
  }

  // RFC 9728 OAuth Protected Resource Metadata
  const protectedResourceHandler = (_req: Request, res: Response): void => {
    res.setHeader('Cache-Control', 'no-store');
    res.json({
      resource: `${config.publicBaseUrl}/mcp`,
      authorization_servers: [config.publicBaseUrl],
      scopes_supported: [...SUPPORTED_SCOPES],
      bearer_methods_supported: ['header'],
    });
  };
  router.get('/.well-known/oauth-protected-resource', protectedResourceHandler);
  router.get('/.well-known/oauth-protected-resource/mcp', protectedResourceHandler);

  // RFC 8414 OAuth Authorization Server Metadata
  router.get('/.well-known/oauth-authorization-server', (_req: Request, res: Response) => {
    res.setHeader('Cache-Control', 'no-store');
    res.json({
      issuer: config.publicBaseUrl,
      authorization_endpoint: `${config.publicBaseUrl}/oauth/authorize`,
      token_endpoint: `${config.publicBaseUrl}/oauth/token`,
      registration_endpoint: `${config.publicBaseUrl}/oauth/register`,
      revocation_endpoint: `${config.publicBaseUrl}/oauth/revoke`,
      response_types_supported: ['code'],
      grant_types_supported: ['authorization_code', 'refresh_token'],
      code_challenge_methods_supported: ['S256'],
      scopes_supported: [...SUPPORTED_SCOPES],
      token_endpoint_auth_methods_supported: ['client_secret_post', 'client_secret_basic', 'none'],
      revocation_endpoint_auth_methods_supported: ['client_secret_post', 'client_secret_basic', 'none'],
    });
  });

  // RFC 7591 Dynamic Client Registration
  router.post('/oauth/register', (req: Request, res: Response) => {
    const ip = req.ip || 'unknown';
    const rl = registerLimiter.record(ip);
    if (!rl.allowed) {
      res.setHeader('Retry-After', String(rl.retryAfterSeconds));
      res.status(429).json({ error: 'too_many_requests', error_description: 'Rate limit exceeded for client registration.' });
      return;
    }

    const body = req.body as Record<string, unknown> | undefined;
    console.log('[oauth/register] incoming payload:', JSON.stringify({
      client_name: body?.client_name,
      redirect_uris: body?.redirect_uris,
      grant_types: body?.grant_types,
      response_types: body?.response_types,
      token_endpoint_auth_method: body?.token_endpoint_auth_method,
      scope: body?.scope,
      keys: body && typeof body === 'object' ? Object.keys(body) : [],
    }));
    if (!body || typeof body !== 'object') {
      res.status(400).json({ error: 'invalid_client_metadata', error_description: 'JSON request body required.' });
      return;
    }

    const rawRedirects = body.redirect_uris;
    if (!Array.isArray(rawRedirects) || rawRedirects.length === 0 || rawRedirects.length > 10) {
      res.status(400).json({
        error: 'invalid_redirect_uri',
        error_description: 'redirect_uris must be a non-empty array of at most 10 URIs.',
      });
      return;
    }

    const redirectUris: string[] = [];
    for (const item of rawRedirects) {
      if (typeof item !== 'string' || !isAllowedRedirectUri(item)) {
        console.warn('[oauth/register] rejected redirect_uri:', item);
        res.status(400).json({
          error: 'invalid_redirect_uri',
          error_description: `Redirect URI is not permitted by allowlist: ${String(item)}`,
        });
        return;
      }
      if (!redirectUris.includes(item)) {
        redirectUris.push(item);
      }
    }

    const clientName =
      typeof body.client_name === 'string' && body.client_name.trim()
        ? body.client_name.trim().slice(0, 120)
        : 'Gemini Connected App';

    const grantTypesRaw = Array.isArray(body.grant_types) ? body.grant_types : ['authorization_code', 'refresh_token'];
    const grantTypes = grantTypesRaw.filter((g): g is string => typeof g === 'string');
    if (
      grantTypes.length === 0 ||
      !grantTypes.includes('authorization_code') ||
      grantTypes.some((g) => g !== 'authorization_code' && g !== 'refresh_token')
    ) {
      res.status(400).json({
        error: 'invalid_client_metadata',
        error_description: 'grant_types must be a subset of ["authorization_code", "refresh_token"] including authorization_code.',
      });
      return;
    }

    const responseTypesRaw = Array.isArray(body.response_types) ? body.response_types : ['code'];
    const responseTypes = responseTypesRaw.filter((r): r is string => typeof r === 'string');
    if (responseTypes.length !== 1 || responseTypes[0] !== 'code') {
      res.status(400).json({
        error: 'invalid_client_metadata',
        error_description: 'response_types must be ["code"].',
      });
      return;
    }

    const authMethodRaw =
      typeof body.token_endpoint_auth_method === 'string'
        ? body.token_endpoint_auth_method
        : 'client_secret_post';
    if (
      authMethodRaw !== 'client_secret_post' &&
      authMethodRaw !== 'client_secret_basic' &&
      authMethodRaw !== 'none'
    ) {
      res.status(400).json({
        error: 'invalid_client_metadata',
        error_description: 'Unsupported token_endpoint_auth_method.',
      });
      return;
    }

    const parsedScopes = parseScopes(body.scope);
    if (!parsedScopes) {
      res.status(400).json({
        error: 'invalid_client_metadata',
        error_description: 'Requested scope contains unsupported values.',
      });
      return;
    }

    try {
      const client = store.registerClient({
        client_name: clientName,
        redirect_uris: redirectUris,
        grant_types: grantTypes,
        response_types: responseTypes,
        token_endpoint_auth_method: authMethodRaw,
        scope: parsedScopes.join(' '),
      });

      res.setHeader('Cache-Control', 'no-store');
      res.status(201).json(client);
    } catch (err) {
      res.status(400).json({
        error: 'invalid_client_metadata',
        error_description: err instanceof Error ? err.message : 'Unable to register client.',
      });
    }
  });

  function setConsentHeaders(res: Response): void {
    res.setHeader(
      'Content-Security-Policy',
      "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'",
    );
    res.setHeader('X-Frame-Options', 'DENY');
    res.setHeader('Cache-Control', 'no-store');
  }

  // OAuth 2.1 Authorization Endpoint (GET consent screen)
  router.get('/oauth/authorize', (req: Request, res: Response) => {
    setConsentHeaders(res);

    const clientId = typeof req.query.client_id === 'string' ? req.query.client_id : '';
    const redirectUri = typeof req.query.redirect_uri === 'string' ? req.query.redirect_uri : '';
    const responseType = typeof req.query.response_type === 'string' ? req.query.response_type : '';
    const codeChallenge = typeof req.query.code_challenge === 'string' ? req.query.code_challenge : '';
    const codeChallengeMethod = typeof req.query.code_challenge_method === 'string' ? req.query.code_challenge_method : '';
    const state = typeof req.query.state === 'string' ? req.query.state : '';
    const resource = typeof req.query.resource === 'string' ? req.query.resource : '';

    const resolved = resolveClient(clientId);
    if (!resolved) {
      res.status(400).send(renderErrorHtml('Invalid Client', 'The specified client_id is not registered.'));
      return;
    }
    if (!validateClientRedirectUri(resolved, redirectUri)) {
      console.warn('[oauth/authorize] rejected redirect_uri:', redirectUri, 'for client:', clientId);
      res.status(400).send(renderErrorHtml('Invalid Redirect URI', 'The redirect_uri is not permitted for this client.'));
      return;
    }

    if (responseType !== 'code') {
      res.redirect(302, buildErrorRedirect(redirectUri, 'unsupported_response_type', 'Only response_type=code is supported.', state));
      return;
    }
    if (codeChallengeMethod !== 'S256' || !isValidCodeChallenge(codeChallenge)) {
      res.redirect(302, buildErrorRedirect(redirectUri, 'invalid_request', 'PKCE code_challenge_method=S256 and valid code_challenge are required.', state));
      return;
    }

    const scopes = parseScopes(req.query.scope);
    if (!scopes) {
      res.redirect(302, buildErrorRedirect(redirectUri, 'invalid_scope', 'Requested scope is not supported.', state));
      return;
    }

    const scopeStr = scopes.join(' ');
    const csrfToken = signCsrfToken(config.jwtSecret, {
      clientId: resolved.client.client_id,
      redirectUri,
      codeChallenge,
      state,
      scope: scopeStr,
      resource,
    });

    res.status(200).send(
      renderConsentHtml({
        clientName: resolved.client.client_name,
        clientId: resolved.client.client_id,
        redirectOrigin: new URL(redirectUri).origin,
        scopes,
        sandboxDir: config.sandboxRealPath,
        state,
        redirectUri,
        codeChallenge,
        codeChallengeMethod,
        resource,
        csrfToken,
      }),
    );
  });

  // OAuth 2.1 Authorization Endpoint (POST passphrase + consent)
  router.post('/oauth/authorize', (req: Request, res: Response) => {
    setConsentHeaders(res);

    const ip = req.ip || 'unknown';
    const postRl = authorizePostLimiter.record(ip);
    if (!postRl.allowed) {
      res.setHeader('Retry-After', String(postRl.retryAfterSeconds));
      res.status(429).send(renderErrorHtml('Too Many Requests', 'Please wait before retrying authorization.'));
      return;
    }

    const body = (req.body ?? {}) as Record<string, unknown>;
    const clientId = typeof body.client_id === 'string' ? body.client_id : '';
    const redirectUri = typeof body.redirect_uri === 'string' ? body.redirect_uri : '';
    const responseType = typeof body.response_type === 'string' ? body.response_type : '';
    const codeChallenge = typeof body.code_challenge === 'string' ? body.code_challenge : '';
    const codeChallengeMethod = typeof body.code_challenge_method === 'string' ? body.code_challenge_method : '';
    const state = typeof body.state === 'string' ? body.state : '';
    const resource = typeof body.resource === 'string' ? body.resource : '';
    const csrfToken = typeof body.csrf_token === 'string' ? body.csrf_token : '';
    const action = typeof body.action === 'string' ? body.action : 'approve';
    const passphrase = typeof body.passphrase === 'string' ? body.passphrase : '';

    const resolved = resolveClient(clientId);
    if (!resolved) {
      res.status(400).send(renderErrorHtml('Invalid Client', 'The specified client_id is not registered.'));
      return;
    }
    if (!validateClientRedirectUri(resolved, redirectUri)) {
      console.warn('[oauth/authorize] rejected redirect_uri:', redirectUri, 'for client:', clientId);
      res.status(400).send(renderErrorHtml('Invalid Redirect URI', 'The redirect_uri is not permitted for this client.'));
      return;
    }

    if (responseType !== 'code' || codeChallengeMethod !== 'S256' || !isValidCodeChallenge(codeChallenge)) {
      res.redirect(302, buildErrorRedirect(redirectUri, 'invalid_request', 'Invalid authorization parameters.', state));
      return;
    }

    const scopes = parseScopes(body.scope);
    if (!scopes) {
      res.redirect(302, buildErrorRedirect(redirectUri, 'invalid_scope', 'Requested scope is not supported.', state));
      return;
    }
    const scopeStr = scopes.join(' ');

    if (
      !verifyCsrfToken(config.jwtSecret, csrfToken, {
        clientId: resolved.client.client_id,
        redirectUri,
        codeChallenge,
        state,
        scope: scopeStr,
        resource,
      })
    ) {
      res.status(403).send(renderErrorHtml('Invalid or Expired Consent Session', 'Please restart the authorization flow from your client application.'));
      return;
    }

    if (action === 'deny') {
      res.redirect(302, buildErrorRedirect(redirectUri, 'access_denied', 'User denied access.', state));
      return;
    }

    const failCheck = passphraseFailureLimiter.check(ip);
    if (!failCheck.allowed) {
      res.setHeader('Retry-After', String(failCheck.retryAfterSeconds));
      res.status(429).send(
        renderErrorHtml('Too Many Failed Attempts', `Too many invalid passphrase attempts. Try again in ${failCheck.retryAfterSeconds} seconds.`),
      );
      return;
    }

    if (!passphrase || !timingSafeStringEqual(passphrase, config.adminPassphrase)) {
      const failRec = passphraseFailureLimiter.record(ip);
      const freshCsrf = signCsrfToken(config.jwtSecret, {
        clientId: resolved.client.client_id,
        redirectUri,
        codeChallenge,
        state,
        scope: scopeStr,
        resource,
      });
      res.status(401).send(
        renderConsentHtml({
          clientName: resolved.client.client_name,
          clientId: resolved.client.client_id,
          redirectOrigin: new URL(redirectUri).origin,
          scopes,
          sandboxDir: config.sandboxRealPath,
          state,
          redirectUri,
          codeChallenge,
          codeChallengeMethod,
          resource,
          csrfToken: freshCsrf,
          errorMessage: failRec.allowed
            ? `Invalid ADMIN_PASSPHRASE (${failRec.remaining} attempts remaining).`
            : 'Too many invalid passphrase attempts.',
        }),
      );
      return;
    }

    passphraseFailureLimiter.reset(ip);

    const code = store.createAuthorizationCode({
      clientId: resolved.client.client_id,
      redirectUri,
      codeChallenge,
      scopes,
      resource: resource || undefined,
    });

    const target = new URL(redirectUri);
    target.searchParams.set('code', code);
    if (state) {
      target.searchParams.set('state', state);
    }
    res.redirect(302, target.toString());
  });

  // OAuth 2.1 Token Endpoint
  router.post('/oauth/token', async (req: Request, res: Response) => {
    res.setHeader('Cache-Control', 'no-store');
    res.setHeader('Pragma', 'no-cache');

    const ip = req.ip || 'unknown';
    const rl = tokenLimiter.record(ip);
    if (!rl.allowed) {
      res.setHeader('Retry-After', String(rl.retryAfterSeconds));
      res.status(429).json({ error: 'too_many_requests', error_description: 'Token endpoint rate limit exceeded.' });
      return;
    }

    const creds = extractClientCredentials(req);
    if (creds.authMethodUsed === 'conflict' || !creds.clientId) {
      res.status(401).json({ error: 'invalid_client', error_description: 'Missing or conflicting client credentials.' });
      return;
    }

    const resolved = resolveClient(creds.clientId);
    if (!resolved) {
      res.status(401).json({ error: 'invalid_client', error_description: 'Unknown client_id.' });
      return;
    }

    // Verify client_secret for confidential clients
    if (resolved.client.client_secret !== undefined) {
      if (!creds.clientSecret || !timingSafeStringEqual(creds.clientSecret, resolved.client.client_secret)) {
        res.status(401).json({ error: 'invalid_client', error_description: 'Invalid client_secret.' });
        return;
      }
    }

    const body = (req.body ?? {}) as Record<string, unknown>;
    const grantType = typeof body.grant_type === 'string' ? body.grant_type : '';

    if (grantType === 'authorization_code') {
      const code = typeof body.code === 'string' ? body.code : '';
      const redirectUri = typeof body.redirect_uri === 'string' ? body.redirect_uri : '';
      const codeVerifier = typeof body.code_verifier === 'string' ? body.code_verifier : '';

      if (!code || !redirectUri || !codeVerifier) {
        res.status(400).json({
          error: 'invalid_request',
          error_description: 'code, redirect_uri, and code_verifier are required.',
        });
        return;
      }

      const authRecord = store.consumeAuthorizationCode(code);
      if (!authRecord) {
        res.status(400).json({
          error: 'invalid_grant',
          error_description: 'Authorization code is invalid, expired, or already used.',
        });
        return;
      }

      if (authRecord.clientId !== resolved.client.client_id || authRecord.redirectUri !== redirectUri) {
        res.status(400).json({
          error: 'invalid_grant',
          error_description: 'Authorization code does not match client_id or redirect_uri.',
        });
        return;
      }

      if (!verifyPkceS256(codeVerifier, authRecord.codeChallenge)) {
        res.status(400).json({
          error: 'invalid_grant',
          error_description: 'PKCE code_verifier validation failed.',
        });
        return;
      }

      const { accessToken, expiresIn } = await jwtService.signAccessToken({
        clientId: resolved.client.client_id,
        scopes: authRecord.scopes,
        resource: authRecord.resource,
      });

      const { refreshToken } = store.issueRefreshToken({
        clientId: resolved.client.client_id,
        scopes: authRecord.scopes,
        resource: authRecord.resource,
      });

      res.json({
        access_token: accessToken,
        token_type: 'Bearer',
        expires_in: expiresIn,
        refresh_token: refreshToken,
        scope: authRecord.scopes.join(' '),
      });
      return;
    }

    if (grantType === 'refresh_token') {
      const refreshToken = typeof body.refresh_token === 'string' ? body.refresh_token : '';
      if (!refreshToken) {
        res.status(400).json({ error: 'invalid_request', error_description: 'refresh_token is required.' });
        return;
      }

      const rotated = store.rotateRefreshToken(refreshToken, resolved.client.client_id);
      if (!rotated) {
        res.status(400).json({
          error: 'invalid_grant',
          error_description: 'Refresh token is invalid, expired, or revoked.',
        });
        return;
      }

      let scopes = rotated.oldRecord.scopes;
      if (typeof body.scope === 'string' && body.scope.trim()) {
        const requested = parseScopes(body.scope);
        if (!requested || requested.some((s) => !rotated.oldRecord.scopes.includes(s))) {
          res.status(400).json({
            error: 'invalid_scope',
            error_description: 'Requested scope exceeds originally granted scopes.',
          });
          return;
        }
        scopes = requested;
      }

      const { accessToken, expiresIn } = await jwtService.signAccessToken({
        clientId: resolved.client.client_id,
        scopes,
        resource: rotated.oldRecord.resource,
      });

      res.json({
        access_token: accessToken,
        token_type: 'Bearer',
        expires_in: expiresIn,
        refresh_token: rotated.newRefreshToken,
        scope: scopes.join(' '),
      });
      return;
    }

    res.status(400).json({
      error: 'unsupported_grant_type',
      error_description: 'Supported grant_types: authorization_code, refresh_token.',
    });
  });

  // RFC 7009 Token Revocation Endpoint
  router.post('/oauth/revoke', async (req: Request, res: Response) => {
    res.setHeader('Cache-Control', 'no-store');

    const creds = extractClientCredentials(req);
    if (creds.authMethodUsed === 'conflict') {
      res.status(401).json({ error: 'invalid_client' });
      return;
    }

    if (creds.clientId) {
      const resolved = resolveClient(creds.clientId);
      if (!resolved) {
        res.status(401).json({ error: 'invalid_client' });
        return;
      }
      if (resolved.client.client_secret !== undefined) {
        if (!creds.clientSecret || !timingSafeStringEqual(creds.clientSecret, resolved.client.client_secret)) {
          res.status(401).json({ error: 'invalid_client' });
          return;
        }
      }
    }

    const body = (req.body ?? {}) as Record<string, unknown>;
    const token = typeof body.token === 'string' ? body.token.trim() : '';
    if (!token) {
      res.status(400).json({ error: 'invalid_request', error_description: 'token parameter is required.' });
      return;
    }

    // Attempt refresh token revocation
    store.revokeRefreshToken(token);

    // Attempt JWT access token revocation by jti
    const jtiInfo = await jwtService.extractRevocableJti(token);
    if (jtiInfo) {
      store.revokeAccessTokenJti(jtiInfo.jti, jtiInfo.expiresAtMs);
    }

    res.status(200).json({});
  });

  return router;
}

