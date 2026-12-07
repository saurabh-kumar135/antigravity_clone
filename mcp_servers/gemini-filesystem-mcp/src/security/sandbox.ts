import fs from 'node:fs/promises';
import path from 'node:path';

export class SandboxError extends Error {
  readonly code:
    | 'INVALID_PATH'
    | 'TRAVERSAL_DENIED'
    | 'SYMLINK_ESCAPED'
    | 'SIZE_EXCEEDED'
    | 'NOT_FOUND'
    | 'IS_DIRECTORY'
    | 'NOT_DIRECTORY';

  constructor(code: SandboxError['code'], message: string) {
    super(message);
    this.name = 'SandboxError';
    this.code = code;
  }
}

export interface AuditEntry {
  timestamp: string;
  tool: string;
  path: string;
  clientId?: string;
  status: 'success' | 'denied' | 'error';
  detail?: string;
}

export interface SafeResolveOptions {
  allowRoot?: boolean;
  mustExist?: boolean;
}

export interface SandboxSecurityOptions {
  protectedRealPaths?: string[];
  blockTopLevelDotfiles?: boolean;
}

const SENSITIVE_DIR_OR_FILE_NAMES = new Set([
  '.ssh',
  '.gnupg',
  '.aws',
  '.kube',
  '.docker',
  '.npmrc',
  '.netrc',
  '.git-credentials',
]);

const PRIVATE_KEY_EXACT_NAMES = new Set(['id_rsa', 'id_ed25519', 'id_ecdsa', 'id_dsa']);

function isSubPath(parentReal: string, childPath: string): boolean {
  const normalizedChild = path.resolve(childPath);
  return normalizedChild === parentReal || normalizedChild.startsWith(parentReal + path.sep);
}

function isSensitiveSegment(seg: string): boolean {
  const lower = seg.toLowerCase();
  if (SENSITIVE_DIR_OR_FILE_NAMES.has(lower)) {
    return true;
  }
  if (lower === '.env' || lower.startsWith('.env.')) {
    return true;
  }
  if (PRIVATE_KEY_EXACT_NAMES.has(lower)) {
    return true;
  }
  if (
    lower.endsWith('.pem') ||
    lower.endsWith('.key') ||
    lower.endsWith('.p12') ||
    lower.endsWith('.pfx')
  ) {
    return true;
  }
  return false;
}

export class SandboxManager {
  readonly sandboxRealPath: string;
  readonly maxFileSizeBytes: number;
  readonly auditLogPath: string;
  readonly protectedRealPaths: string[];
  readonly blockTopLevelDotfiles: boolean;

  constructor(
    sandboxRealPath: string,
    maxFileSizeBytes: number,
    auditLogPath: string,
    options: SandboxSecurityOptions = {},
  ) {
    this.sandboxRealPath = sandboxRealPath;
    this.maxFileSizeBytes = maxFileSizeBytes;
    this.auditLogPath = auditLogPath;
    this.protectedRealPaths = (options.protectedRealPaths ?? []).map((p) => path.resolve(p));
    this.blockTopLevelDotfiles = options.blockTopLevelDotfiles ?? false;
  }

  isInsideSandbox(targetPath: string): boolean {
    return isSubPath(this.sandboxRealPath, targetPath);
  }

  isProtectedOrSensitive(targetAbsPath: string): boolean {
    const resolved = path.resolve(targetAbsPath);
    for (const protectedPath of this.protectedRealPaths) {
      if (isSubPath(protectedPath, resolved)) {
        return true;
      }
    }

    if (!this.isInsideSandbox(resolved)) {
      return true;
    }

    const rel = path.relative(this.sandboxRealPath, resolved);
    if (!rel || rel === '.') {
      return false;
    }

    const segments = rel.split(path.sep).filter(Boolean);
    if (this.blockTopLevelDotfiles && segments.length > 0 && segments[0].startsWith('.')) {
      return true;
    }

    for (const seg of segments) {
      if (isSensitiveSegment(seg)) {
        return true;
      }
    }

    return false;
  }

  isEntryAllowed(entryRealPath: string): boolean {
    return this.isInsideSandbox(entryRealPath) && !this.isProtectedOrSensitive(entryRealPath);
  }

  toRelativePath(absPath: string): string {
    const rel = path.relative(this.sandboxRealPath, absPath);
    if (!rel || rel === '') {
      return '.';
    }
    return rel.split(path.sep).join('/');
  }

  async safeResolvePath(relativePath: string, options: SafeResolveOptions = {}): Promise<string> {
    const { allowRoot = false, mustExist = false } = options;

    if (typeof relativePath !== 'string') {
      throw new SandboxError('INVALID_PATH', 'Path must be a string.');
    }
    if (relativePath.includes('\0')) {
      throw new SandboxError('INVALID_PATH', 'Path contains invalid null byte.');
    }
    // Reject Windows-style backslashes and drive prefixes on all platforms
    if (relativePath.includes('\\') || /^[a-zA-Z]:/.test(relativePath)) {
      throw new SandboxError('TRAVERSAL_DENIED', 'Backslashes and drive prefixes are not permitted.');
    }

    const trimmed = relativePath.trim();
    if (trimmed.startsWith('/') || path.isAbsolute(trimmed)) {
      throw new SandboxError('TRAVERSAL_DENIED', 'Absolute paths are not permitted.');
    }

    const segments = trimmed.split('/').filter((seg) => seg.length > 0 && seg !== '.');
    for (const seg of segments) {
      if (seg === '..') {
        throw new SandboxError('TRAVERSAL_DENIED', 'Path traversal ("..") is not permitted.');
      }
    }

    if (segments.length === 0) {
      if (!allowRoot) {
        throw new SandboxError('INVALID_PATH', 'A relative file path is required.');
      }
      return this.sandboxRealPath;
    }

    if (this.blockTopLevelDotfiles && segments[0].startsWith('.')) {
      throw new SandboxError('TRAVERSAL_DENIED', 'Access to hidden home dotfiles and config directories is denied.');
    }
    for (const seg of segments) {
      if (isSensitiveSegment(seg)) {
        throw new SandboxError('TRAVERSAL_DENIED', 'Access to protected credential or environment files is denied.');
      }
    }

    const candidate = path.resolve(this.sandboxRealPath, ...segments);
    if (!this.isInsideSandbox(candidate)) {
      throw new SandboxError('TRAVERSAL_DENIED', 'Resolved path escapes sandbox.');
    }
    if (this.isProtectedOrSensitive(candidate)) {
      throw new SandboxError('TRAVERSAL_DENIED', 'Access to protected server or credential path is denied.');
    }

    // Check if the candidate exists via lstat (does NOT follow symlinks)
    let targetLstat: Awaited<ReturnType<typeof fs.lstat>> | null = null;
    try {
      targetLstat = await fs.lstat(candidate);
    } catch (err) {
      const nodeErr = err as NodeJS.ErrnoException;
      if (nodeErr.code !== 'ENOENT') {
        throw new SandboxError('INVALID_PATH', `Unable to inspect path: ${nodeErr.code ?? 'unknown error'}`);
      }
    }

    if (targetLstat !== null) {
      let realTarget: string;
      try {
        realTarget = await fs.realpath(candidate);
      } catch {
        throw new SandboxError('SYMLINK_ESCAPED', 'Target is a broken or unresolvable symlink.');
      }
      if (!this.isInsideSandbox(realTarget)) {
        throw new SandboxError('SYMLINK_ESCAPED', 'Symlink target resolves outside the sandbox.');
      }
      if (this.isProtectedOrSensitive(realTarget)) {
        throw new SandboxError('TRAVERSAL_DENIED', 'Target resolves to a protected path.');
      }
      if (targetLstat.isSymbolicLink()) {
        const realParent = await fs.realpath(path.dirname(candidate));
        if (!this.isInsideSandbox(realParent)) {
          throw new SandboxError('SYMLINK_ESCAPED', 'Symlink parent resolves outside the sandbox.');
        }
      }
      return realTarget;
    }

    if (mustExist) {
      throw new SandboxError('NOT_FOUND', `Path does not exist: ${segments.join('/')}`);
    }

    // Target does not exist yet: walk up to nearest existing ancestor and verify realpath
    let current = path.dirname(candidate);
    const missingTail: string[] = [path.basename(candidate)];

    while (true) {
      if (!this.isInsideSandbox(current)) {
        throw new SandboxError('TRAVERSAL_DENIED', 'Parent path escapes sandbox.');
      }
      try {
        const ancestorLstat = await fs.lstat(current);
        let realAncestor: string;
        try {
          realAncestor = await fs.realpath(current);
        } catch {
          throw new SandboxError('SYMLINK_ESCAPED', 'Ancestor contains a broken or unresolvable symlink.');
        }
        if (!this.isInsideSandbox(realAncestor)) {
          throw new SandboxError('SYMLINK_ESCAPED', 'Ancestor symlink resolves outside the sandbox.');
        }
        if (this.isProtectedOrSensitive(realAncestor)) {
          throw new SandboxError('TRAVERSAL_DENIED', 'Ancestor resolves to a protected path.');
        }
        if (!ancestorLstat.isDirectory()) {
          const realStat = await fs.stat(realAncestor);
          if (!realStat.isDirectory()) {
            throw new SandboxError('NOT_DIRECTORY', 'An ancestor component in the path is a file, not a directory.');
          }
        }
        const finalTarget = path.join(realAncestor, ...missingTail);
        if (this.isProtectedOrSensitive(finalTarget)) {
          throw new SandboxError('TRAVERSAL_DENIED', 'Target resolves to a protected path.');
        }
        return finalTarget;
      } catch (err) {
        if (err instanceof SandboxError) {
          throw err;
        }
        const nodeErr = err as NodeJS.ErrnoException;
        if (nodeErr.code !== 'ENOENT') {
          throw new SandboxError('INVALID_PATH', `Unable to inspect parent path: ${nodeErr.code ?? 'unknown error'}`);
        }
        if (current === this.sandboxRealPath) {
          throw new SandboxError('NOT_FOUND', 'Sandbox root directory does not exist.');
        }
        missingTail.unshift(path.basename(current));
        current = path.dirname(current);
      }
    }
  }

  async logAudit(entry: Omit<AuditEntry, 'timestamp'>): Promise<void> {
    const fullEntry: AuditEntry = {
      timestamp: new Date().toISOString(),
      ...entry,
    };
    try {
      await fs.appendFile(this.auditLogPath, JSON.stringify(fullEntry) + '\n', {
        encoding: 'utf8',
        mode: 0o600,
      });
    } catch (err) {
      console.error('[audit] Failed to write audit log:', err);
    }
  }
}
