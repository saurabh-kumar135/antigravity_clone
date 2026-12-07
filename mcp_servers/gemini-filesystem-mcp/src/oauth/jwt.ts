import crypto from 'node:crypto';
import { SignJWT, jwtVerify } from 'jose';
import type { OAuthStore } from './store.js';

export const ACCESS_TOKEN_TTL_SECONDS = 3600; // 1 hour

export interface VerifiedAccessToken {
  jti: string;
  clientId: string;
  scopes: string[];
  expiresAt: number;
  resource?: string;
}

export class JwtService {
  private readonly secretKey: Uint8Array;
  private readonly issuer: string;
  private readonly validAudiences: string[];

  constructor(jwtSecret: string, publicBaseUrl: string) {
    this.secretKey = new TextEncoder().encode(jwtSecret);
    this.issuer = publicBaseUrl;
    this.validAudiences = [publicBaseUrl, `${publicBaseUrl}/mcp`];
  }

  async signAccessToken(params: {
    clientId: string;
    scopes: string[];
    resource?: string;
  }): Promise<{ accessToken: string; expiresIn: number; jti: string }> {
    const jti = crypto.randomUUID();
    const audiences = [...this.validAudiences];
    if (params.resource && !audiences.includes(params.resource)) {
      // Only include resource if it shares our origin; otherwise ignore untrusted aud
      try {
        const resUrl = new URL(params.resource);
        const issUrl = new URL(this.issuer);
        if (resUrl.origin === issUrl.origin) {
          audiences.push(params.resource);
        }
      } catch {
        // Ignore malformed resource
      }
    }

    const accessToken = await new SignJWT({
      client_id: params.clientId,
      scope: params.scopes.join(' '),
      token_use: 'access',
    })
      .setProtectedHeader({ alg: 'HS256', typ: 'at+jwt' })
      .setJti(jti)
      .setIssuer(this.issuer)
      .setSubject(params.clientId)
      .setAudience(audiences)
      .setIssuedAt()
      .setExpirationTime(`${ACCESS_TOKEN_TTL_SECONDS}s`)
      .sign(this.secretKey);

    return {
      accessToken,
      expiresIn: ACCESS_TOKEN_TTL_SECONDS,
      jti,
    };
  }

  async verifyAccessToken(token: string, store: OAuthStore): Promise<VerifiedAccessToken> {
    const { payload } = await jwtVerify(token, this.secretKey, {
      algorithms: ['HS256'],
      issuer: this.issuer,
      audience: this.validAudiences,
    });

    if (payload.token_use !== 'access') {
      throw new Error('Invalid token_use claim');
    }
    if (typeof payload.jti !== 'string' || !payload.jti) {
      throw new Error('Missing jti claim');
    }
    if (store.isJtiRevoked(payload.jti)) {
      throw new Error('Token has been revoked');
    }

    const clientId =
      typeof payload.client_id === 'string' && payload.client_id
        ? payload.client_id
        : typeof payload.sub === 'string'
          ? payload.sub
          : '';
    if (!clientId) {
      throw new Error('Missing client_id claim');
    }

    const scopeStr = typeof payload.scope === 'string' ? payload.scope : '';
    const scopes = scopeStr
      .split(/\s+/)
      .map((s) => s.trim())
      .filter(Boolean);

    const exp = typeof payload.exp === 'number' ? payload.exp : Math.floor(Date.now() / 1000);

    return {
      jti: payload.jti,
      clientId,
      scopes,
      expiresAt: exp,
    };
  }

  async extractRevocableJti(token: string): Promise<{ jti: string; expiresAtMs: number; clientId: string } | null> {
    try {
      const { payload } = await jwtVerify(token, this.secretKey, {
        algorithms: ['HS256'],
        issuer: this.issuer,
        currentDate: new Date(0), // Allow revoking recently expired tokens too
      });
      if (typeof payload.jti !== 'string' || !payload.jti) {
        return null;
      }
      const expSeconds = typeof payload.exp === 'number' ? payload.exp : Math.floor(Date.now() / 1000) + ACCESS_TOKEN_TTL_SECONDS;
      const clientId =
        typeof payload.client_id === 'string'
          ? payload.client_id
          : typeof payload.sub === 'string'
            ? payload.sub
            : '';
      return {
        jti: payload.jti,
        expiresAtMs: expSeconds * 1000,
        clientId,
      };
    } catch {
      return null;
    }
  }
}

