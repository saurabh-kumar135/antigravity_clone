import crypto from 'node:crypto';

const GOOGLE_REDIRECT_HOSTS = new Set([
  'oauth-redirect.googleusercontent.com',
  'oauth-redirect-sandbox.googleusercontent.com',
  'oauth-redirect-test.googleusercontent.com',
]);

const PKCE_VERIFIER_REGEX = /^[A-Za-z0-9._~-]{43,128}$/;
const PKCE_CHALLENGE_REGEX = /^[A-Za-z0-9_-]{43,128}$/;

export function isAllowedRedirectUri(rawUri: string): boolean {
  if (typeof rawUri !== 'string' || rawUri.length === 0 || rawUri.length > 2048) {
    return false;
  }

  let url: URL;
  try {
    url = new URL(rawUri);
  } catch {
    return false;
  }

  // Disallow fragments or embedded userinfo credentials
  if (url.hash !== '' || url.username !== '' || url.password !== '') {
    return false;
  }

  if (url.protocol === 'https:') {
    if (!GOOGLE_REDIRECT_HOSTS.has(url.hostname)) {
      return false;
    }
    if (url.port !== '') {
      return false;
    }
    return (
      (url.pathname.startsWith('/r/') || url.pathname.startsWith('/a/')) &&
      url.pathname.length > 3
    );
  }

  if (url.protocol === 'http:') {
    return url.hostname === 'localhost' || url.hostname === '127.0.0.1';
  }

  return false;
}

export function isValidCodeChallenge(challenge: string): boolean {
  return typeof challenge === 'string' && PKCE_CHALLENGE_REGEX.test(challenge);
}

export function verifyPkceS256(codeVerifier: string, codeChallenge: string): boolean {
  if (typeof codeVerifier !== 'string' || typeof codeChallenge !== 'string') {
    return false;
  }
  if (!PKCE_VERIFIER_REGEX.test(codeVerifier) || !PKCE_CHALLENGE_REGEX.test(codeChallenge)) {
    return false;
  }
  const computed = crypto.createHash('sha256').update(codeVerifier, 'ascii').digest('base64url');
  return timingSafeStringEqual(computed, codeChallenge);
}

export function timingSafeStringEqual(a: string, b: string): boolean {
  const hashA = crypto.createHash('sha256').update(a, 'utf8').digest();
  const hashB = crypto.createHash('sha256').update(b, 'utf8').digest();
  return crypto.timingSafeEqual(hashA, hashB);
}

