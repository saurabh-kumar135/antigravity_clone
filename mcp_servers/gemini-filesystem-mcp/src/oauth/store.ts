import crypto from 'node:crypto';
import fs from 'node:fs';
import fsp from 'node:fs/promises';
import path from 'node:path';

export interface RegisteredClient {
  client_id: string;
  client_secret?: string;
  client_name: string;
  redirect_uris: string[];
  grant_types: string[];
  response_types: string[];
  token_endpoint_auth_method: 'client_secret_post' | 'client_secret_basic' | 'none';
  scope: string;
  client_id_issued_at: number;
  client_secret_expires_at: number;
}

export interface AuthorizationCodeRecord {
  clientId: string;
  redirectUri: string;
  codeChallenge: string;
  scopes: string[];
  resource?: string;
  expiresAt: number;
  used: boolean;
}

export interface RefreshTokenRecord {
  tokenHash: string;
  familyId: string;
  clientId: string;
  scopes: string[];
  resource?: string;
  expiresAt: number;
  used: boolean;
  revoked: boolean;
}

interface PersistedTokensFile {
  refreshTokens: Record<string, RefreshTokenRecord>;
  revokedJtis: Record<string, number>;
}

const MAX_DCR_CLIENTS = 500;
const AUTH_CODE_TTL_MS = 60 * 1000; // 60 seconds
const REFRESH_TOKEN_TTL_MS = 30 * 24 * 60 * 60 * 1000; // 30 days

function hashToken(raw: string): string {
  return crypto.createHash('sha256').update(raw, 'utf8').digest('hex');
}

function atomicWriteJsonSync(filePath: string, data: unknown): void {
  const tmpPath = `${filePath}.${crypto.randomBytes(6).toString('hex')}.tmp`;
  fs.writeFileSync(tmpPath, JSON.stringify(data, null, 2), { encoding: 'utf8', mode: 0o600 });
  fs.renameSync(tmpPath, filePath);
}

export class OAuthStore {
  private readonly clientsFilePath: string;
  private readonly tokensFilePath: string;
  private readonly clients = new Map<string, RegisteredClient>();
  private readonly authCodes = new Map<string, AuthorizationCodeRecord>();
  private readonly refreshTokens = new Map<string, RefreshTokenRecord>();
  private readonly revokedJtis = new Map<string, number>();
  private readonly cleanupTimer: NodeJS.Timeout;

  constructor(dataDir: string) {
    this.clientsFilePath = path.join(dataDir, 'oauth-clients.json');
    this.tokensFilePath = path.join(dataDir, 'oauth-tokens.json');
    this.loadFromDisk();

    this.cleanupTimer = setInterval(() => this.pruneExpired(), 60_000);
    this.cleanupTimer.unref();
  }

  private loadFromDisk(): void {
    if (fs.existsSync(this.clientsFilePath)) {
      try {
        const raw = fs.readFileSync(this.clientsFilePath, 'utf8');
        const parsed = JSON.parse(raw) as Record<string, RegisteredClient>;
        for (const [id, client] of Object.entries(parsed)) {
          if (client && typeof client.client_id === 'string' && Array.isArray(client.redirect_uris)) {
            this.clients.set(id, client);
          }
        }
      } catch (err) {
        console.error('[oauth-store] Failed to load clients file:', err);
      }
    }

    if (fs.existsSync(this.tokensFilePath)) {
      try {
        const raw = fs.readFileSync(this.tokensFilePath, 'utf8');
        const parsed = JSON.parse(raw) as Partial<PersistedTokensFile>;
        const now = Date.now();
        if (parsed.refreshTokens) {
          for (const [hash, rec] of Object.entries(parsed.refreshTokens)) {
            if (rec && rec.expiresAt > now && !rec.revoked) {
              this.refreshTokens.set(hash, rec);
            }
          }
        }
        if (parsed.revokedJtis) {
          for (const [jti, exp] of Object.entries(parsed.revokedJtis)) {
            if (typeof exp === 'number' && exp > now) {
              this.revokedJtis.set(jti, exp);
            }
          }
        }
      } catch (err) {
        console.error('[oauth-store] Failed to load tokens file:', err);
      }
    }
  }

  private persistClients(): void {
    const obj: Record<string, RegisteredClient> = {};
    for (const [id, client] of this.clients.entries()) {
      obj[id] = client;
    }
    atomicWriteJsonSync(this.clientsFilePath, obj);
  }

  private persistTokens(): void {
    const refreshObj: Record<string, RefreshTokenRecord> = {};
    for (const [hash, rec] of this.refreshTokens.entries()) {
      refreshObj[hash] = rec;
    }
    const jtisObj: Record<string, number> = {};
    for (const [jti, exp] of this.revokedJtis.entries()) {
      jtisObj[jti] = exp;
    }
    atomicWriteJsonSync(this.tokensFilePath, {
      refreshTokens: refreshObj,
      revokedJtis: jtisObj,
    } satisfies PersistedTokensFile);
  }

  getClientCount(): number {
    return this.clients.size;
  }

  registerClient(input: {
    client_name: string;
    redirect_uris: string[];
    grant_types: string[];
    response_types: string[];
    token_endpoint_auth_method: 'client_secret_post' | 'client_secret_basic' | 'none';
    scope: string;
  }): RegisteredClient {
    if (this.clients.size >= MAX_DCR_CLIENTS) {
      throw new Error('Maximum number of registered OAuth clients reached.');
    }

    const clientId = `mcp_client_${crypto.randomBytes(12).toString('hex')}`;
    const issuedAt = Math.floor(Date.now() / 1000);
    const isPublic = input.token_endpoint_auth_method === 'none';

    const client: RegisteredClient = {
      client_id: clientId,
      ...(isPublic ? {} : { client_secret: crypto.randomBytes(32).toString('base64url') }),
      client_name: input.client_name,
      redirect_uris: input.redirect_uris,
      grant_types: input.grant_types,
      response_types: input.response_types,
      token_endpoint_auth_method: input.token_endpoint_auth_method,
      scope: input.scope,
      client_id_issued_at: issuedAt,
      client_secret_expires_at: 0,
    };

    this.clients.set(clientId, client);
    this.persistClients();
    return client;
  }

  getDynamicClient(clientId: string): RegisteredClient | undefined {
    return this.clients.get(clientId);
  }

  createAuthorizationCode(params: {
    clientId: string;
    redirectUri: string;
    codeChallenge: string;
    scopes: string[];
    resource?: string;
  }): string {
    const code = crypto.randomBytes(32).toString('base64url');
    const codeHash = hashToken(code);
    this.authCodes.set(codeHash, {
      clientId: params.clientId,
      redirectUri: params.redirectUri,
      codeChallenge: params.codeChallenge,
      scopes: params.scopes,
      resource: params.resource,
      expiresAt: Date.now() + AUTH_CODE_TTL_MS,
      used: false,
    });
    return code;
  }

  consumeAuthorizationCode(code: string): AuthorizationCodeRecord | null {
    const codeHash = hashToken(code);
    const record = this.authCodes.get(codeHash);
    if (!record) {
      return null;
    }
    if (record.used || record.expiresAt <= Date.now()) {
      this.authCodes.delete(codeHash);
      return null;
    }
    record.used = true;
    this.authCodes.delete(codeHash);
    return record;
  }

  issueRefreshToken(params: {
    clientId: string;
    scopes: string[];
    resource?: string;
    familyId?: string;
  }): { refreshToken: string; expiresInSeconds: number } {
    const refreshToken = `mcp_rt_${crypto.randomBytes(36).toString('base64url')}`;
    const tokenHash = hashToken(refreshToken);
    const familyId = params.familyId ?? crypto.randomBytes(16).toString('hex');

    this.refreshTokens.set(tokenHash, {
      tokenHash,
      familyId,
      clientId: params.clientId,
      scopes: params.scopes,
      resource: params.resource,
      expiresAt: Date.now() + REFRESH_TOKEN_TTL_MS,
      used: false,
      revoked: false,
    });
    this.persistTokens();

    return {
      refreshToken,
      expiresInSeconds: Math.floor(REFRESH_TOKEN_TTL_MS / 1000),
    };
  }

  rotateRefreshToken(rawToken: string, clientId: string): {
    oldRecord: RefreshTokenRecord;
    newRefreshToken: string;
  } | null {
    const tokenHash = hashToken(rawToken);
    const record = this.refreshTokens.get(tokenHash);
    if (!record) {
      return null;
    }

    if (record.clientId !== clientId || record.revoked || record.expiresAt <= Date.now()) {
      return null;
    }

    // Reuse detection: if an already-rotated refresh token is replayed, revoke the entire family
    if (record.used) {
      this.revokeFamily(record.familyId);
      return null;
    }

    record.used = true;
    record.revoked = true;
    this.refreshTokens.delete(tokenHash);

    const { refreshToken: newRefreshToken } = this.issueRefreshToken({
      clientId: record.clientId,
      scopes: record.scopes,
      resource: record.resource,
      familyId: record.familyId,
    });

    return { oldRecord: record, newRefreshToken };
  }

  private revokeFamily(familyId: string): void {
    let changed = false;
    for (const [hash, rec] of this.refreshTokens.entries()) {
      if (rec.familyId === familyId) {
        this.refreshTokens.delete(hash);
        changed = true;
      }
    }
    if (changed) {
      this.persistTokens();
    }
  }

  revokeRefreshToken(rawToken: string): boolean {
    const tokenHash = hashToken(rawToken);
    const existed = this.refreshTokens.delete(tokenHash);
    if (existed) {
      this.persistTokens();
    }
    return existed;
  }

  revokeAccessTokenJti(jti: string, expiresAtMs: number): void {
    this.revokedJtis.set(jti, expiresAtMs);
    this.persistTokens();
  }

  isJtiRevoked(jti: string): boolean {
    const exp = this.revokedJtis.get(jti);
    if (exp === undefined) {
      return false;
    }
    if (exp <= Date.now()) {
      this.revokedJtis.delete(jti);
      return false;
    }
    return true;
  }

  private pruneExpired(): void {
    const now = Date.now();
    for (const [codeHash, rec] of this.authCodes.entries()) {
      if (rec.expiresAt <= now || rec.used) {
        this.authCodes.delete(codeHash);
      }
    }

    let tokensChanged = false;
    for (const [hash, rec] of this.refreshTokens.entries()) {
      if (rec.expiresAt <= now || rec.revoked) {
        this.refreshTokens.delete(hash);
        tokensChanged = true;
      }
    }
    for (const [jti, exp] of this.revokedJtis.entries()) {
      if (exp <= now) {
        this.revokedJtis.delete(jti);
        tokensChanged = true;
      }
    }
    if (tokensChanged) {
      this.persistTokens();
    }
  }

  async flushAndClose(): Promise<void> {
    clearInterval(this.cleanupTimer);
    await fsp.mkdir(path.dirname(this.clientsFilePath), { recursive: true });
    this.persistClients();
    this.persistTokens();
  }
}

