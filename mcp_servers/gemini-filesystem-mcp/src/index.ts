import { loadConfig } from './config.js';
import { createApp } from './app.js';

async function main(): Promise<void> {
  const config = loadConfig();
  const { app, shutdown } = createApp(config);

  const server = app.listen(config.port, config.host, () => {
    console.log(`[gemini-filesystem-mcp] Listening on http://${config.host}:${config.port}`);
    console.log(`[gemini-filesystem-mcp] Public Base URL: ${config.publicBaseUrl}`);
    console.log(`[gemini-filesystem-mcp] MCP Endpoint:    ${config.publicBaseUrl}/mcp`);
    console.log(`[gemini-filesystem-mcp] Sandbox Dir:     ${config.sandboxRealPath}`);
    console.log(`[gemini-filesystem-mcp] Audit Log:       ${config.auditLogPath}`);
    console.log(`[gemini-filesystem-mcp] Allow Delete:    ${config.allowDelete}`);
  });

  let shuttingDown = false;
  const handleSignal = async (signal: string) => {
    if (shuttingDown) return;
    shuttingDown = true;
    console.log(`\n[gemini-filesystem-mcp] Received ${signal}, shutting down gracefully...`);
    server.close(async () => {
      await shutdown();
      process.exit(0);
    });
    setTimeout(() => process.exit(1), 5000).unref();
  };

  process.on('SIGINT', () => void handleSignal('SIGINT'));
  process.on('SIGTERM', () => void handleSignal('SIGTERM'));
}

main().catch((err) => {
  console.error('[gemini-filesystem-mcp] Fatal startup error:', err);
  process.exit(1);
});

