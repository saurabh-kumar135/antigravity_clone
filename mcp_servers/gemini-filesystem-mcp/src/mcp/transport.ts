import type { Request, RequestHandler, Response, Router } from 'express';
import express from 'express';
import { McpServer } from '@modelcontextprotocol/sdk/server/mcp.js';
import type { AuthInfo } from '@modelcontextprotocol/sdk/server/auth/types.js';
import { StreamableHTTPServerTransport } from '@modelcontextprotocol/sdk/server/streamableHttp.js';
import type { AppConfig } from '../config.js';
import type { JwtService } from '../oauth/jwt.js';
import type { OAuthStore } from '../oauth/store.js';
import type { SandboxManager } from '../security/sandbox.js';
import { registerFilesystemTools } from './tools.js';

interface AuthenticatedRequest extends Request {
  auth?: AuthInfo;
}

function summarizeRpcBody(body: unknown): string {
  if (Array.isArray(body)) {
    return body
      .map((item) =>
        item && typeof item === 'object' && 'method' in item ? String((item as { method?: unknown }).method) : 'unknown',
      )
      .join(',');
  }
  if (body && typeof body === 'object' && 'method' in body) {
    return String((body as { method?: unknown }).method);
  }
  return 'unknown';
}

export function createMcpRouter(
  config: AppConfig,
  store: OAuthStore,
  jwtService: JwtService,
  sandbox: SandboxManager,
): { router: Router; closeAllSessions: () => Promise<void> } {
  const router = express.Router();
  const activeTransports = new Set<{ close: () => Promise<void> }>();

  const wwwAuthenticateHeader = `Bearer resource_metadata="${config.publicBaseUrl}/.well-known/oauth-protected-resource"`;

  const requireBearerAuth: RequestHandler = async (req: AuthenticatedRequest, res: Response, next) => {
    const authHeader = req.headers.authorization;
    if (!authHeader) {
      console.warn(`[mcp/auth] 401 ${req.method} /mcp: missing Authorization header`);
      res.setHeader('WWW-Authenticate', wwwAuthenticateHeader);
      res.status(401).json({
        error: 'unauthorized',
        error_description: 'Missing Authorization: Bearer token.',
      });
      return;
    }

    const match = /^Bearer\s+(.+)$/i.exec(authHeader);
    if (!match || !match[1]) {
      console.warn(`[mcp/auth] 401 ${req.method} /mcp: non-Bearer Authorization scheme`);
      res.setHeader('WWW-Authenticate', wwwAuthenticateHeader);
      res.status(401).json({
        error: 'invalid_token',
        error_description: 'Authorization header must use Bearer scheme.',
      });
      return;
    }

    const token = match[1].trim();
    try {
      const verified = await jwtService.verifyAccessToken(token, store);
      req.auth = {
        token,
        clientId: verified.clientId,
        scopes: verified.scopes,
        expiresAt: verified.expiresAt,
      };
      next();
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Invalid or expired access token.';
      console.warn(`[mcp/auth] 401 ${req.method} /mcp: ${msg}`);
      res.setHeader('WWW-Authenticate', wwwAuthenticateHeader);
      res.status(401).json({
        error: 'invalid_token',
        error_description: msg,
      });
    }
  };

  async function handleStatelessMcpRequest(
    req: AuthenticatedRequest,
    res: Response,
    parsedBody?: unknown,
  ): Promise<void> {
    const auth = req.auth!;
    const server = new McpServer({
      name: 'gemini-filesystem-mcp',
      version: '1.0.0',
    });

    registerFilesystemTools(server, sandbox, {
      allowDelete: config.allowDelete,
      clientId: auth.clientId,
      scopes: auth.scopes,
    });

    const transport = new StreamableHTTPServerTransport({
      sessionIdGenerator: undefined,
    });

    const tracker = {
      close: async () => {
        await transport.close().catch(() => {});
        await server.close().catch(() => {});
      },
    };
    activeTransports.add(tracker);

    res.on('close', () => {
      activeTransports.delete(tracker);
      void tracker.close();
    });

    await server.connect(transport);
    await transport.handleRequest(req, res, parsedBody);
  }

  router.post('/mcp', requireBearerAuth, async (req: AuthenticatedRequest, res: Response) => {
    const rpcMethod = summarizeRpcBody(req.body);
    console.log(`[mcp] POST method=${rpcMethod} client=${req.auth?.clientId ?? 'unknown'}`);
    await handleStatelessMcpRequest(req, res, req.body);
  });

  router.get('/mcp', requireBearerAuth, async (req: AuthenticatedRequest, res: Response) => {
    await handleStatelessMcpRequest(req, res);
  });

  router.delete('/mcp', requireBearerAuth, async (req: AuthenticatedRequest, res: Response) => {
    await handleStatelessMcpRequest(req, res);
  });

  async function closeAllSessions(): Promise<void> {
    const closing = [...activeTransports].map((t) => t.close());
    activeTransports.clear();
    await Promise.all(closing);
  }

  return { router, closeAllSessions };
}
