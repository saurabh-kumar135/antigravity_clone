import express, { type Express, type NextFunction, type Request, type Response } from 'express';
import type { AppConfig } from './config.js';
import { JwtService } from './oauth/jwt.js';
import { createOAuthRouter } from './oauth/routes.js';
import { OAuthStore } from './oauth/store.js';
import { createMcpRouter } from './mcp/transport.js';
import { SandboxManager } from './security/sandbox.js';

export interface AppInstance {
  app: Express;
  store: OAuthStore;
  shutdown: () => Promise<void>;
}

export function createApp(config: AppConfig): AppInstance {
  const app = express();
  app.disable('x-powered-by');
  app.set('trust proxy', 1);

  // Security headers
  app.use((_req: Request, res: Response, next: NextFunction) => {
    res.setHeader('X-Content-Type-Options', 'nosniff');
    res.setHeader('Referrer-Policy', 'no-referrer');
    next();
  });

  // CORS for Bearer-authenticated MCP + OAuth discovery/token endpoints (no cookies)
  app.use((req: Request, res: Response, next: NextFunction) => {
    const reqOrigin = req.headers.origin;
    if (reqOrigin) {
      res.setHeader('Access-Control-Allow-Origin', reqOrigin);
      res.setHeader('Vary', 'Origin');
    } else {
      res.setHeader('Access-Control-Allow-Origin', '*');
    }
    res.setHeader('Access-Control-Allow-Methods', 'GET, POST, DELETE, OPTIONS');
    res.setHeader(
      'Access-Control-Allow-Headers',
      'Content-Type, Authorization, Mcp-Session-Id, Mcp-Protocol-Version, Accept',
    );
    res.setHeader('Access-Control-Expose-Headers', 'Mcp-Session-Id, WWW-Authenticate');

    if (req.method === 'OPTIONS') {
      res.status(204).end();
      return;
    }
    next();
  });

  // Body parsing (6mb JSON limit supports 5MB file writes over JSON-RPC)
  app.use(express.json({ limit: '6mb' }));
  app.use(express.urlencoded({ extended: false, limit: '64kb' }));

  // Request logging (never logs secrets, passphrases, or Authorization headers)
  app.use((req: Request, res: Response, next: NextFunction) => {
    const start = Date.now();
    res.on('finish', () => {
      const ms = Date.now() - start;
      console.log(`[http] ${req.method} ${req.path} -> ${res.statusCode} (${ms}ms)`);
    });
    next();
  });

  const store = new OAuthStore(config.dataDir);
  const jwtService = new JwtService(config.jwtSecret, config.publicBaseUrl);
  const sandbox = new SandboxManager(
    config.sandboxRealPath,
    config.maxFileSizeBytes,
    config.auditLogPath,
    {
      protectedRealPaths: config.protectedRealPaths,
      blockTopLevelDotfiles: config.blockTopLevelDotfiles,
    },
  );

  app.get('/health', (_req: Request, res: Response) => {
    res.json({
      status: 'ok',
      service: 'gemini-filesystem-mcp',
      allowDelete: config.allowDelete,
    });
  });

  app.use(createOAuthRouter(config, store, jwtService));
  const { router: mcpRouter, closeAllSessions } = createMcpRouter(config, store, jwtService, sandbox);
  app.use(mcpRouter);

  // Express error handler (never leak stack traces)
  app.use((err: unknown, _req: Request, res: Response, _next: NextFunction) => {
    if (err instanceof SyntaxError && 'body' in err) {
      res.status(400).json({ error: 'invalid_request', error_description: 'Malformed JSON body.' });
      return;
    }
    const statusErr = err as { status?: number; type?: string };
    if (statusErr?.type === 'entity.too.large' || statusErr?.status === 413) {
      res.status(413).json({ error: 'payload_too_large', error_description: 'Request payload exceeds size limit.' });
      return;
    }
    console.error('[server] Unhandled error:', err);
    if (!res.headersSent) {
      res.status(500).json({ error: 'server_error', error_description: 'Internal server error.' });
    }
  });

  async function shutdown(): Promise<void> {
    await closeAllSessions();
    await store.flushAndClose();
  }

  return { app, store, shutdown };
}

