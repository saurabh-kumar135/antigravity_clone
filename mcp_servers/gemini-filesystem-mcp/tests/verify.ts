import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import fs from 'node:fs/promises';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import { Client } from '@modelcontextprotocol/sdk/client/index.js';
import { StreamableHTTPClientTransport } from '@modelcontextprotocol/sdk/client/streamableHttp.js';
import { createApp } from '../src/app.js';
import { loadConfig } from '../src/config.js';

function extractCsrfToken(html: string): string {
  const match = /name="csrf_token"\s+value="([^"]+)"/.exec(html);
  assert.ok(match && match[1], 'Expected csrf_token hidden input in consent HTML');
  return match[1];
}

function generatePkce(): { codeVerifier: string; codeChallenge: string } {
  const codeVerifier = crypto.randomBytes(32).toString('base64url');
  const codeChallenge = crypto.createHash('sha256').update(codeVerifier, 'ascii').digest('base64url');
  return { codeVerifier, codeChallenge };
}

async function runTests(): Promise<void> {
  const baseConfig = loadConfig();
  const tempRoot = await fs.mkdtemp(path.join(os.tmpdir(), 'gemini-mcp-test-'));
  const tempDataDir = path.join(tempRoot, 'data');
  const tempAuditLog = path.join(tempRoot, 'audit.log');
  await fs.mkdir(tempDataDir, { recursive: true });

  // Bind ephemeral port for isolated test run while exercising real ./gemini-workspace sandbox
  const serverHolder: { server?: http.Server } = {};
  const tempConfig = {
    ...baseConfig,
    port: 0,
    host: '127.0.0.1',
    dataDir: tempDataDir,
    auditLogPath: tempAuditLog,
  };

  // Create initial app to bind port, then rebuild with exact ephemeral publicBaseUrl
  const probeServer = http.createServer();
  await new Promise<void>((resolve) => probeServer.listen(0, '127.0.0.1', () => resolve()));
  const addr = probeServer.address();
  assert.ok(addr && typeof addr === 'object');
  const testPort = addr.port;
  await new Promise<void>((resolve) => probeServer.close(() => resolve()));

  const baseUrl = `http://127.0.0.1:${testPort}`;
  tempConfig.port = testPort;
  tempConfig.publicBaseUrl = baseUrl;

  const { app, shutdown } = createApp(tempConfig);
  const httpServer = app.listen(testPort, '127.0.0.1');
  serverHolder.server = httpServer;
  await new Promise<void>((resolve) => httpServer.once('listening', () => resolve()));

  const testSubdirName = `_verify_test_${crypto.randomBytes(4).toString('hex')}`;
  const testSubdirAbs = path.join(baseConfig.sandboxRealPath, testSubdirName);

  try {
    console.log(`\n[test] Running verification suite against ${baseUrl}`);
    console.log(`[test] Sandbox directory: ${baseConfig.sandboxRealPath}`);

    // -------------------------------------------------------------------------
    // 1. Unauthenticated /mcp returns 401 + WWW-Authenticate
    // -------------------------------------------------------------------------
    {
      const res = await fetch(`${baseUrl}/mcp`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'initialize' }),
      });
      assert.equal(res.status, 401, 'Unauthenticated POST /mcp must return 401');
      const wwwAuth = res.headers.get('www-authenticate');
      assert.equal(
        wwwAuth,
        `Bearer resource_metadata="${baseUrl}/.well-known/oauth-protected-resource"`,
        'WWW-Authenticate header must advertise protected resource metadata URL',
      );

      const badRes = await fetch(`${baseUrl}/mcp`, {
        method: 'GET',
        headers: { Authorization: 'Bearer invalid.jwt.token' },
      });
      assert.equal(badRes.status, 401, 'Invalid Bearer token must return 401');
      console.log('✓ Test 1 passed: Unauthenticated /mcp returns 401 with WWW-Authenticate header');
    }

    // -------------------------------------------------------------------------
    // 2. OAuth discovery metadata endpoints
    // -------------------------------------------------------------------------
    {
      const prRes = await fetch(`${baseUrl}/.well-known/oauth-protected-resource`);
      assert.equal(prRes.status, 200);
      const prJson = (await prRes.json()) as Record<string, unknown>;
      assert.deepEqual(prJson.authorization_servers, [baseUrl]);
      assert.equal(prJson.resource, `${baseUrl}/mcp`);

      const asRes = await fetch(`${baseUrl}/.well-known/oauth-authorization-server`);
      assert.equal(asRes.status, 200);
      const asJson = (await asRes.json()) as Record<string, unknown>;
      assert.equal(asJson.issuer, baseUrl);
      assert.equal(asJson.authorization_endpoint, `${baseUrl}/oauth/authorize`);
      assert.equal(asJson.token_endpoint, `${baseUrl}/oauth/token`);
      assert.equal(asJson.registration_endpoint, `${baseUrl}/oauth/register`);
      assert.equal(asJson.revocation_endpoint, `${baseUrl}/oauth/revoke`);
      assert.deepEqual(asJson.response_types_supported, ['code']);
      assert.deepEqual(asJson.grant_types_supported, ['authorization_code', 'refresh_token']);
      assert.deepEqual(asJson.code_challenge_methods_supported, ['S256']);
      assert.deepEqual(asJson.scopes_supported, ['files:read', 'files:write']);
      console.log('✓ Test 2 passed: OAuth discovery metadata endpoints return valid fields');
    }

    // -------------------------------------------------------------------------
    // 3. Redirect URI allowlist + DCR + full OAuth 2.1 PKCE (S256) + Refresh + Revoke
    // -------------------------------------------------------------------------
    let accessToken = '';
    let refreshToken = '';
    let dcrClientId = '';
    let dcrClientSecret = '';

    {
      // Disallowed redirect URI must fail
      for (const badUri of [
        'https://evil.example.com/callback',
        'https://oauth-redirect.googleusercontent.com/not-r',
        'http://192.168.1.50:8080/callback',
      ]) {
        const badDcr = await fetch(`${baseUrl}/oauth/register`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            client_name: 'Bad Client',
            redirect_uris: [badUri],
          }),
        });
        assert.equal(badDcr.status, 400, `Expected 400 for disallowed redirect URI: ${badUri}`);
      }

      // Allowed Google + localhost redirect URIs
      const redirectUri = 'http://localhost:45678/oauth/callback';
      const dcrRes = await fetch(`${baseUrl}/oauth/register`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          client_name: 'Gemini Test Client',
          redirect_uris: [
            redirectUri,
            'https://oauth-redirect.googleusercontent.com/r/test-project',
            'https://oauth-redirect-sandbox.googleusercontent.com/r/test-project',
            'https://oauth-redirect-test.googleusercontent.com/r/test-project',
            'https://oauth-redirect.googleusercontent.com/a/test-project',
            'https://oauth-redirect-sandbox.googleusercontent.com/a/test-project',
            'https://oauth-redirect-test.googleusercontent.com/a/test-project',
          ],
          grant_types: ['authorization_code', 'refresh_token'],
          response_types: ['code'],
          token_endpoint_auth_method: 'client_secret_post',
        }),
      });
      assert.equal(dcrRes.status, 201, 'DCR should succeed for allowlisted redirect URIs');
      const dcrJson = (await dcrRes.json()) as { client_id: string; client_secret: string };
      dcrClientId = dcrJson.client_id;
      dcrClientSecret = dcrJson.client_secret;
      assert.ok(dcrClientId && dcrClientSecret);

      // Verify persistence to oauth-clients.json
      const persistedClientsRaw = await fs.readFile(path.join(tempDataDir, 'oauth-clients.json'), 'utf8');
      assert.ok(persistedClientsRaw.includes(dcrClientId), 'DCR client must be persisted to JSON file');

      const { codeVerifier, codeChallenge } = generatePkce();
      const state = 'test_state_123';

      // GET /oauth/authorize consent page
      const authUrl = new URL(`${baseUrl}/oauth/authorize`);
      authUrl.searchParams.set('client_id', dcrClientId);
      authUrl.searchParams.set('redirect_uri', redirectUri);
      authUrl.searchParams.set('response_type', 'code');
      authUrl.searchParams.set('scope', 'files:read files:write');
      authUrl.searchParams.set('state', state);
      authUrl.searchParams.set('code_challenge', codeChallenge);
      authUrl.searchParams.set('code_challenge_method', 'S256');

      const consentGet = await fetch(authUrl.toString());
      assert.equal(consentGet.status, 200);
      const consentHtml = await consentGet.text();
      assert.ok(consentHtml.includes(baseConfig.sandboxRealPath), 'Consent page should show sandbox folder');
      const csrfToken = extractCsrfToken(consentHtml);

      // Wrong passphrase must fail with 401
      const wrongPost = await fetch(`${baseUrl}/oauth/authorize`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
        body: new URLSearchParams({
          client_id: dcrClientId,
          redirect_uri: redirectUri,
          response_type: 'code',
          scope: 'files:read files:write',
          state,
          code_challenge: codeChallenge,
          code_challenge_method: 'S256',
          resource: '',
          csrf_token: csrfToken,
          passphrase: 'definitely-wrong-passphrase',
          action: 'approve',
        }),
        redirect: 'manual',
      });
      assert.equal(wrongPost.status, 401, 'Wrong passphrase must return 401');
      const freshCsrf = extractCsrfToken(await wrongPost.text());

      // Valid passphrase issues 302 redirect with auth code
      const okPost = await fetch(`${baseUrl}/oauth/authorize`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
        body: new URLSearchParams({
          client_id: dcrClientId,
          redirect_uri: redirectUri,
          response_type: 'code',
          scope: 'files:read files:write',
          state,
          code_challenge: codeChallenge,
          code_challenge_method: 'S256',
          resource: '',
          csrf_token: freshCsrf,
          passphrase: baseConfig.adminPassphrase,
          action: 'approve',
        }),
        redirect: 'manual',
      });
      assert.equal(okPost.status, 302, 'Valid passphrase must redirect with code');
      const loc = okPost.headers.get('location');
      assert.ok(loc, 'Redirect location header expected');
      const locUrl = new URL(loc);
      assert.equal(locUrl.searchParams.get('state'), state);
      const authCode = locUrl.searchParams.get('code');
      assert.ok(authCode, 'Authorization code must be present in redirect');

      // Wrong PKCE verifier fails (and consumes the single-use code)
      const wrongPkceRes = await fetch(`${baseUrl}/oauth/token`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
        body: new URLSearchParams({
          grant_type: 'authorization_code',
          code: authCode,
          redirect_uri: redirectUri,
          client_id: dcrClientId,
          client_secret: dcrClientSecret,
          code_verifier: 'wrong_verifier_abcdefghijklmnopqrstuvwxyz_0123456789',
        }),
      });
      assert.equal(wrongPkceRes.status, 400, 'Wrong PKCE verifier must be rejected');

      // Reusing consumed auth code must also fail
      const replayRes = await fetch(`${baseUrl}/oauth/token`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
        body: new URLSearchParams({
          grant_type: 'authorization_code',
          code: authCode,
          redirect_uri: redirectUri,
          client_id: dcrClientId,
          client_secret: dcrClientSecret,
          code_verifier: codeVerifier,
        }),
      });
      assert.equal(replayRes.status, 400, 'Single-use code cannot be replayed');

      // Fresh authorization code exchange with STATIC_CLIENT_ID / STATIC_CLIENT_SECRET fallback
      const pkce2 = generatePkce();
      const staticRedirect = 'https://oauth-redirect.googleusercontent.com/r/gemini-app';
      const staticAuthUrl = new URL(`${baseUrl}/oauth/authorize`);
      staticAuthUrl.searchParams.set('client_id', baseConfig.staticClientId);
      staticAuthUrl.searchParams.set('redirect_uri', staticRedirect);
      staticAuthUrl.searchParams.set('response_type', 'code');
      staticAuthUrl.searchParams.set('scope', 'files:read files:write');
      staticAuthUrl.searchParams.set('state', 'static-state');
      staticAuthUrl.searchParams.set('code_challenge', pkce2.codeChallenge);
      staticAuthUrl.searchParams.set('code_challenge_method', 'S256');

      const staticGet = await fetch(staticAuthUrl.toString());
      assert.equal(staticGet.status, 200);
      const staticCsrf = extractCsrfToken(await staticGet.text());

      const staticPost = await fetch(`${baseUrl}/oauth/authorize`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
        body: new URLSearchParams({
          client_id: baseConfig.staticClientId,
          redirect_uri: staticRedirect,
          response_type: 'code',
          scope: 'files:read files:write',
          state: 'static-state',
          code_challenge: pkce2.codeChallenge,
          code_challenge_method: 'S256',
          resource: '',
          csrf_token: staticCsrf,
          passphrase: baseConfig.adminPassphrase,
          action: 'approve',
        }),
        redirect: 'manual',
      });
      assert.equal(staticPost.status, 302);
      const staticCode = new URL(staticPost.headers.get('location')!).searchParams.get('code')!;

      const tokenRes = await fetch(`${baseUrl}/oauth/token`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/x-www-form-urlencoded',
          Authorization: `Basic ${Buffer.from(`${baseConfig.staticClientId}:${baseConfig.staticClientSecret}`).toString('base64')}`,
        },
        body: new URLSearchParams({
          grant_type: 'authorization_code',
          code: staticCode,
          redirect_uri: staticRedirect,
          code_verifier: pkce2.codeVerifier,
        }),
      });
      assert.equal(tokenRes.status, 200, 'Valid PKCE + static client exchange must succeed');
      const tokenJson = (await tokenRes.json()) as {
        access_token: string;
        refresh_token: string;
        token_type: string;
        expires_in: number;
      };
      assert.equal(tokenJson.token_type, 'Bearer');
      assert.equal(tokenJson.expires_in, 3600);
      assert.ok(tokenJson.access_token && tokenJson.refresh_token);

      // Refresh token flow + rotation check
      const refreshRes = await fetch(`${baseUrl}/oauth/token`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
        body: new URLSearchParams({
          grant_type: 'refresh_token',
          refresh_token: tokenJson.refresh_token,
          client_id: baseConfig.staticClientId,
          client_secret: baseConfig.staticClientSecret,
        }),
      });
      assert.equal(refreshRes.status, 200, 'Refresh token grant must succeed');
      const refreshedJson = (await refreshRes.json()) as {
        access_token: string;
        refresh_token: string;
      };
      assert.notEqual(refreshedJson.refresh_token, tokenJson.refresh_token, 'Refresh token must rotate');

      // Replaying old refresh token must fail
      const replayRefreshRes = await fetch(`${baseUrl}/oauth/token`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
        body: new URLSearchParams({
          grant_type: 'refresh_token',
          refresh_token: tokenJson.refresh_token,
          client_id: baseConfig.staticClientId,
          client_secret: baseConfig.staticClientSecret,
        }),
      });
      assert.equal(replayRefreshRes.status, 400, 'Reused refresh token must be rejected');

      accessToken = refreshedJson.access_token;
      refreshToken = refreshedJson.refresh_token;
      console.log('✓ Test 3 passed: OAuth 2.1 + PKCE (S256), DCR, static client, and refresh token rotation succeeded');
    }

    // -------------------------------------------------------------------------
    // 4. MCP Streamable HTTP: tools/list, write_file, append_file, read_file, search_files, list_directory
    // -------------------------------------------------------------------------
    const client = new Client({ name: 'verify-client', version: '1.0.0' });
    const transport = new StreamableHTTPClientTransport(new URL(`${baseUrl}/mcp`), {
      requestInit: {
        headers: {
          Authorization: `Bearer ${accessToken}`,
        },
      },
    });
    await client.connect(transport);

    {
      const listed = await client.listTools();
      const toolNames = listed.tools.map((t) => t.name).sort();
      assert.deepEqual(
        toolNames,
        ['append_file', 'list_directory', 'read_file', 'search_files', 'write_file'],
        'delete_file must not be registered when ALLOW_DELETE=false',
      );

      const relFile = `${testSubdirName}/nested/hello.txt`;
      const writeRes = await client.callTool({
        name: 'write_file',
        arguments: { path: relFile, content: 'line1\nline2\nline3\n' },
      });
      assert.ok(!writeRes.isError, 'write_file should succeed');

      const appendRes = await client.callTool({
        name: 'append_file',
        arguments: { path: relFile, content: 'line4-secret-needle\n' },
      });
      assert.ok(!appendRes.isError, 'append_file should succeed');

      const readRes = await client.callTool({
        name: 'read_file',
        arguments: { path: relFile, startLine: 2, endLine: 4 },
      });
      assert.ok(!readRes.isError, 'read_file should succeed');
      const readText = (readRes.content as Array<{ type: string; text: string }>)[0].text;
      const readPayload = JSON.parse(readText) as { content: string; totalLines: number };
      assert.ok(readPayload.content.includes('line2'));
      assert.ok(readPayload.content.includes('line4-secret-needle'));

      const searchRes = await client.callTool({
        name: 'search_files',
        arguments: { query: 'secret-needle', path: testSubdirName },
      });
      assert.ok(!searchRes.isError);
      const searchText = (searchRes.content as Array<{ type: string; text: string }>)[0].text;
      assert.ok(searchText.includes('hello.txt'));

      const dirRes = await client.callTool({
        name: 'list_directory',
        arguments: { path: `${testSubdirName}/nested` },
      });
      assert.ok(!dirRes.isError);
      const dirText = (dirRes.content as Array<{ type: string; text: string }>)[0].text;
      assert.ok(dirText.includes('hello.txt'));

      console.log('✓ Test 4 passed: MCP tools/list, write_file, append_file, read_file, search_files, and list_directory work in ./gemini-workspace');
    }

    // -------------------------------------------------------------------------
    // 5. Path traversal and symlink escape rejection + audit.log verification
    // -------------------------------------------------------------------------
    {
      for (const badPath of [
        '../../etc/passwd',
        '..\\..\\Windows\\win.ini',
        '/etc/passwd',
        'nested/../../../etc/passwd',
        'bad\0file.txt',
        '.env',
        '.ssh/id_rsa',
        '.bashrc',
        'sub/secret.pem',
        '.gemini/antigravity/scratch/gemini-filesystem-mcp/.env',
      ]) {
        const res = await client.callTool({
          name: 'read_file',
          arguments: { path: badPath },
        });
        assert.equal(res.isError, true, `Path traversal must be rejected: ${badPath}`);
      }

      // Create symlink inside sandbox pointing to /etc/passwd and ensure read_file rejects it
      await fs.mkdir(testSubdirAbs, { recursive: true });
      const symlinkPath = path.join(testSubdirAbs, 'escape_link');
      await fs.symlink('/etc/passwd', symlinkPath);
      const symRes = await client.callTool({
        name: 'read_file',
        arguments: { path: `${testSubdirName}/escape_link` },
      });
      assert.equal(symRes.isError, true, 'Symlink escaping sandbox must be rejected');

      const auditRaw = await fs.readFile(tempAuditLog, 'utf8');
      assert.ok(auditRaw.includes('"status":"denied"'), 'Audit log must record denied traversal/symlink attempts');
      assert.ok(auditRaw.includes('"status":"success"'), 'Audit log must record successful tool calls');

      console.log('✓ Test 5 passed: Path traversal (../../etc/passwd, ..\\..\\Windows\\win.ini), symlinks, and audit logging verified');
    }

    await client.close();

    // -------------------------------------------------------------------------
    // 6. Token revocation invalidates access and refresh tokens
    // -------------------------------------------------------------------------
    {
      const revokeRes = await fetch(`${baseUrl}/oauth/revoke`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
        body: new URLSearchParams({
          token: accessToken,
          client_id: baseConfig.staticClientId,
          client_secret: baseConfig.staticClientSecret,
        }),
      });
      assert.equal(revokeRes.status, 200);

      const postRevokeMcp = await fetch(`${baseUrl}/mcp`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${accessToken}`,
        },
        body: JSON.stringify({ jsonrpc: '2.0', id: 99, method: 'initialize' }),
      });
      assert.equal(postRevokeMcp.status, 401, 'Revoked access token must return 401');

      const revokeRefreshRes = await fetch(`${baseUrl}/oauth/revoke`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
        body: new URLSearchParams({
          token: refreshToken,
          client_id: baseConfig.staticClientId,
          client_secret: baseConfig.staticClientSecret,
        }),
      });
      assert.equal(revokeRefreshRes.status, 200);

      const refreshAfterRevoke = await fetch(`${baseUrl}/oauth/token`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
        body: new URLSearchParams({
          grant_type: 'refresh_token',
          refresh_token: refreshToken,
          client_id: baseConfig.staticClientId,
          client_secret: baseConfig.staticClientSecret,
        }),
      });
      assert.equal(refreshAfterRevoke.status, 400, 'Revoked refresh token must fail');
      console.log('✓ Test 6 passed: Token revocation invalidates both access and refresh tokens');
    }

    console.log('\nALL VERIFICATION TESTS PASSED!');
  } finally {
    await fs.rm(testSubdirAbs, { recursive: true, force: true }).catch(() => {});
    await fs.rm(tempRoot, { recursive: true, force: true }).catch(() => {});
    await new Promise<void>((resolve) => {
      if (serverHolder.server) {
        serverHolder.server.close(() => resolve());
      } else {
        resolve();
      }
    });
    await shutdown();
  }
}

runTests().catch((err) => {
  console.error('\n[test] VERIFICATION FAILED:', err);
  process.exit(1);
});

