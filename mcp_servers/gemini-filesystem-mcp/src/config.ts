import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import dotenv from 'dotenv';

export interface AppConfig {
  port: number;
  host: string;
  publicBaseUrl: string;
  sandboxDir: string;
  sandboxRealPath: string;
  maxFileSizeBytes: number;
  allowDelete: boolean;
  dataDir: string;
  auditLogPath: string;
  protectedRealPaths: string[];
  blockTopLevelDotfiles: boolean;
  jwtSecret: string;
  staticClientId: string;
  staticClientSecret: string;
  adminPassphrase: string;
  allowedOrigins: string[];
}

function isSubPath(parentReal: string, childPath: string): boolean {
  const resolvedChild = path.resolve(childPath);
  return resolvedChild === parentReal || resolvedChild.startsWith(parentReal + path.sep);
}

function requireNonEmptyEnv(name: string, minLength = 1): string {
  const value = process.env[name]?.trim();
  if (!value) {
    throw new Error(`Missing required environment variable: ${name}. Run "npm run setup" first.`);
  }
  if (value.startsWith('replace-with-')) {
    throw new Error(`Environment variable ${name} still holds a placeholder value. Run "npm run setup" or set a strong secret.`);
  }
  if (value.length < minLength) {
    throw new Error(`Environment variable ${name} must be at least ${minLength} characters long.`);
  }
  return value;
}

export function loadConfig(envFilePath?: string): AppConfig {
  dotenv.config({ path: envFilePath ?? path.resolve(process.cwd(), '.env') });

  const portRaw = process.env.PORT?.trim() || '3333';
  const port = Number.parseInt(portRaw, 10);
  if (!Number.isInteger(port) || port < 1 || port > 65535) {
    throw new Error(`Invalid PORT: "${portRaw}"`);
  }

  const host = process.env.HOST?.trim() || '127.0.0.1';
  const rawPublicUrl = process.env.PUBLIC_BASE_URL?.trim() || `http://localhost:${port}`;
  let parsedPublicUrl: URL;
  try {
    parsedPublicUrl = new URL(rawPublicUrl);
  } catch {
    throw new Error(`Invalid PUBLIC_BASE_URL: "${rawPublicUrl}"`);
  }
  if (parsedPublicUrl.protocol !== 'http:' && parsedPublicUrl.protocol !== 'https:') {
    throw new Error(`PUBLIC_BASE_URL must use http or https protocol: "${rawPublicUrl}"`);
  }
  const publicBaseUrl = rawPublicUrl.replace(/\/+$/, '');

  const rawSandboxDir = process.env.SANDBOX_DIR?.trim() || './gemini-workspace';
  const sandboxDir = path.resolve(process.cwd(), rawSandboxDir);
  fs.mkdirSync(sandboxDir, { recursive: true });
  const sandboxRealPath = fs.realpathSync(sandboxDir);

  if (sandboxRealPath === path.parse(sandboxRealPath).root) {
    throw new Error('Security violation: SANDBOX_DIR cannot be the OS filesystem root ("/").');
  }

  const maxFileRaw = process.env.MAX_FILE_SIZE_BYTES?.trim() || '5242880';
  const maxFileSizeBytes = Number.parseInt(maxFileRaw, 10);
  if (!Number.isInteger(maxFileSizeBytes) || maxFileSizeBytes < 1024 || maxFileSizeBytes > 100 * 1024 * 1024) {
    throw new Error(`Invalid MAX_FILE_SIZE_BYTES: "${maxFileRaw}" (must be between 1024 and 104857600)`);
  }

  const allowDelete = process.env.ALLOW_DELETE?.trim().toLowerCase() === 'true';

  const serverRootRealPath = fs.realpathSync(process.cwd());
  const dataDir = path.resolve(process.cwd(), process.env.DATA_DIR?.trim() || './data');
  fs.mkdirSync(dataDir, { recursive: true });
  const dataRealPath = fs.realpathSync(dataDir);

  const auditLogPath = path.resolve(process.cwd(), process.env.AUDIT_LOG_PATH?.trim() || './audit.log');
  fs.mkdirSync(path.dirname(auditLogPath), { recursive: true });
  const auditDirRealPath = fs.realpathSync(path.dirname(auditLogPath));
  const auditCanonicalPath = path.join(auditDirRealPath, path.basename(auditLogPath));

  if (isSubPath(dataRealPath, sandboxRealPath)) {
    throw new Error(`Security violation: SANDBOX_DIR (${sandboxRealPath}) cannot be inside DATA_DIR (${dataRealPath}).`);
  }
  if (sandboxRealPath === serverRootRealPath) {
    throw new Error(`Security violation: SANDBOX_DIR cannot be the MCP server root directory (${serverRootRealPath}).`);
  }

  let homeRealPath = '';
  try {
    homeRealPath = fs.realpathSync(os.homedir());
  } catch {
    homeRealPath = path.resolve(os.homedir());
  }

  // Block direct access to server secrets/data/audit paths when sandbox is a parent directory (e.g. $HOME)
  const protectedRealPaths = [
    path.join(serverRootRealPath, '.env'),
    dataRealPath,
    auditCanonicalPath,
  ];
  if (sandboxRealPath !== path.join(serverRootRealPath, 'gemini-workspace')) {
    protectedRealPaths.push(serverRootRealPath);
  }

  const blockTopLevelDotfiles = sandboxRealPath === homeRealPath;

  const jwtSecret = requireNonEmptyEnv('JWT_SECRET', 32);
  const staticClientId = requireNonEmptyEnv('STATIC_CLIENT_ID', 8);
  const staticClientSecret = requireNonEmptyEnv('STATIC_CLIENT_SECRET', 16);
  const adminPassphrase = requireNonEmptyEnv('ADMIN_PASSPHRASE', 8);

  const allowedOrigins = (process.env.ALLOWED_ORIGINS || '')
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);

  return {
    port,
    host,
    publicBaseUrl,
    sandboxDir,
    sandboxRealPath,
    maxFileSizeBytes,
    allowDelete,
    dataDir: dataRealPath,
    auditLogPath: auditCanonicalPath,
    protectedRealPaths,
    blockTopLevelDotfiles,
    jwtSecret,
    staticClientId,
    staticClientSecret,
    adminPassphrase,
    allowedOrigins,
  };
}
