import fs from 'node:fs/promises';
import path from 'node:path';
import type { McpServer } from '@modelcontextprotocol/sdk/server/mcp.js';
import type { CallToolResult } from '@modelcontextprotocol/sdk/types.js';
import { z } from 'zod';
import { SandboxError, type SandboxManager } from '../security/sandbox.js';

function hasScope(grantedScopes: string[], required: 'files:read' | 'files:write'): boolean {
  if (required === 'files:read') {
    return grantedScopes.includes('files:read') || grantedScopes.includes('files:write');
  }
  return grantedScopes.includes('files:write');
}

function globToRegExp(globPattern: string): RegExp {
  // Safe simple glob matcher supporting * and ? without catastrophic backtracking
  let regexStr = '^';
  for (const ch of globPattern) {
    if (ch === '*') {
      regexStr += '[^/]*';
    } else if (ch === '?') {
      regexStr += '[^/]';
    } else if ('\\^$.|+()[]{}'.includes(ch)) {
      regexStr += '\\' + ch;
    } else {
      regexStr += ch;
    }
  }
  regexStr += '$';
  return new RegExp(regexStr, 'i');
}

function textResult(data: unknown): CallToolResult {
  return {
    content: [
      {
        type: 'text',
        text: typeof data === 'string' ? data : JSON.stringify(data, null, 2),
      },
    ],
  };
}

function errorResult(message: string): CallToolResult {
  return {
    isError: true,
    content: [{ type: 'text', text: message }],
  };
}

export function registerFilesystemTools(
  server: McpServer,
  sandbox: SandboxManager,
  options: {
    allowDelete: boolean;
    clientId: string;
    scopes: string[];
  },
): void {
  const { allowDelete, clientId, scopes } = options;

  async function runAuditedTool<T>(
    toolName: string,
    rawPath: string,
    requiredScope: 'files:read' | 'files:write',
    fn: () => Promise<CallToolResult>,
  ): Promise<CallToolResult> {
    if (!hasScope(scopes, requiredScope)) {
      await sandbox.logAudit({
        tool: toolName,
        path: rawPath,
        clientId,
        status: 'denied',
        detail: `Missing required scope: ${requiredScope}`,
      });
      return errorResult(`Permission denied: token lacks required scope "${requiredScope}".`);
    }

    try {
      const result = await fn();
      await sandbox.logAudit({
        tool: toolName,
        path: rawPath,
        clientId,
        status: result.isError ? 'error' : 'success',
      });
      return result;
    } catch (err) {
      if (err instanceof SandboxError) {
        const isSecurityDenial =
          err.code === 'TRAVERSAL_DENIED' ||
          err.code === 'SYMLINK_ESCAPED' ||
          err.code === 'INVALID_PATH';
        await sandbox.logAudit({
          tool: toolName,
          path: rawPath,
          clientId,
          status: isSecurityDenial ? 'denied' : 'error',
          detail: `${err.code}: ${err.message}`,
        });
        return errorResult(`Access error (${err.code}): ${err.message}`);
      }
      const message = err instanceof Error ? err.message : 'Unexpected filesystem error';
      await sandbox.logAudit({
        tool: toolName,
        path: rawPath,
        clientId,
        status: 'error',
        detail: message,
      });
      return errorResult(`Tool failed: ${message}`);
    }
  }

  // 1. list_directory
  server.registerTool(
    'list_directory',
    {
      title: 'List Directory',
      description: 'List files and subdirectories inside a relative path in the Gemini sandbox workspace, including file sizes and modification timestamps.',
      inputSchema: {
        path: z
          .string()
          .optional()
          .default('.')
          .describe('Relative directory path inside the sandbox (defaults to "." for sandbox root).'),
      },
      annotations: {
        readOnlyHint: true,
        destructiveHint: false,
        idempotentHint: true,
        openWorldHint: false,
      },
    },
    async ({ path: relPath }) => {
      const targetPath = relPath ?? '.';
      return runAuditedTool('list_directory', targetPath, 'files:read', async () => {
        const resolvedDir = await sandbox.safeResolvePath(targetPath, {
          allowRoot: true,
          mustExist: true,
        });
        const dirStat = await fs.stat(resolvedDir);
        if (!dirStat.isDirectory()) {
          throw new SandboxError('NOT_DIRECTORY', 'Target path is not a directory.');
        }

        const dirents = await fs.readdir(resolvedDir, { withFileTypes: true });
        const entries: Array<{
          name: string;
          type: 'file' | 'directory' | 'other';
          sizeBytes: number;
          modifiedAt: string;
        }> = [];

        for (const dirent of dirents) {
          const entryAbs = path.join(resolvedDir, dirent.name);
          try {
            const realEntry = await fs.realpath(entryAbs);
            if (!sandbox.isEntryAllowed(realEntry)) {
              continue; // Skip escaping symlinks and protected/sensitive paths
            }
            const stat = await fs.stat(realEntry);
            entries.push({
              name: dirent.name,
              type: stat.isDirectory() ? 'directory' : stat.isFile() ? 'file' : 'other',
              sizeBytes: stat.isFile() ? stat.size : 0,
              modifiedAt: stat.mtime.toISOString(),
            });
          } catch {
            // Skip broken symlinks or unreadable entries
            continue;
          }
        }

        entries.sort((a, b) => {
          if (a.type === 'directory' && b.type !== 'directory') return -1;
          if (a.type !== 'directory' && b.type === 'directory') return 1;
          return a.name.localeCompare(b.name);
        });

        return textResult({
          directory: sandbox.toRelativePath(resolvedDir),
          count: entries.length,
          entries,
        });
      });
    },
  );

  // 2. read_file
  server.registerTool(
    'read_file',
    {
      title: 'Read File',
      description: 'Read UTF-8 text content of a file inside the sandbox, with optional 1-based startLine and endLine pagination.',
      inputSchema: {
        path: z.string().min(1).describe('Relative path to the file inside the sandbox.'),
        startLine: z
          .number()
          .int()
          .min(1)
          .optional()
          .describe('Optional 1-based starting line number (inclusive).'),
        endLine: z
          .number()
          .int()
          .min(1)
          .optional()
          .describe('Optional 1-based ending line number (inclusive).'),
      },
      annotations: {
        readOnlyHint: true,
        destructiveHint: false,
        idempotentHint: true,
        openWorldHint: false,
      },
    },
    async ({ path: relPath, startLine, endLine }) => {
      return runAuditedTool('read_file', relPath, 'files:read', async () => {
        if (startLine !== undefined && endLine !== undefined && endLine < startLine) {
          return errorResult('endLine must be greater than or equal to startLine.');
        }

        const resolvedFile = await sandbox.safeResolvePath(relPath, {
          allowRoot: false,
          mustExist: true,
        });
        const stat = await fs.stat(resolvedFile);
        if (stat.isDirectory()) {
          throw new SandboxError('IS_DIRECTORY', 'Cannot read a directory as a file.');
        }
        if (!stat.isFile()) {
          throw new SandboxError('INVALID_PATH', 'Target is not a regular file.');
        }
        if (stat.size > sandbox.maxFileSizeBytes) {
          throw new SandboxError(
            'SIZE_EXCEEDED',
            `File size (${stat.size} bytes) exceeds MAX_FILE_SIZE_BYTES (${sandbox.maxFileSizeBytes} bytes).`,
          );
        }

        const buf = await fs.readFile(resolvedFile);
        if (buf.includes(0)) {
          return errorResult('Binary files cannot be read as UTF-8 text.');
        }

        const text = buf.toString('utf8');
        const MAX_INLINE_READ_BYTES = 150_000;
        const DEFAULT_TRUNCATED_LINES = 300;

        if (startLine === undefined && endLine === undefined && stat.size <= MAX_INLINE_READ_BYTES) {
          console.log(`[mcp/tool] read_file path=${sandbox.toRelativePath(resolvedFile)} full bytes=${stat.size}`);
          return textResult({
            path: sandbox.toRelativePath(resolvedFile),
            sizeBytes: stat.size,
            content: text,
          });
        }

        const lines = text.split(/\r?\n/);
        const totalLines = lines.length;
        const from = Math.max(1, startLine ?? 1);
        const rawTo =
          startLine === undefined && endLine === undefined
            ? Math.min(totalLines, DEFAULT_TRUNCATED_LINES)
            : Math.min(totalLines, endLine ?? totalLines);
        const slice = from > totalLines ? [] : lines.slice(from - 1, rawTo);
        let joined = slice.join('\n');
        let autoTruncated = startLine === undefined && endLine === undefined && rawTo < totalLines;
        let actualTo = from > totalLines ? from - 1 : from + slice.length - 1;

        if (Buffer.byteLength(joined, 'utf8') > MAX_INLINE_READ_BYTES) {
          // Trim cleanly on line boundary so oversized ranges never overflow client context
          const bounded: string[] = [];
          let bytes = 0;
          for (const line of slice) {
            const lineBytes = Buffer.byteLength(line, 'utf8') + 1;
            if (bytes + lineBytes > MAX_INLINE_READ_BYTES && bounded.length > 0) {
              break;
            }
            bounded.push(line);
            bytes += lineBytes;
          }
          joined = bounded.join('\n');
          actualTo = from + bounded.length - 1;
          autoTruncated = true;
        }

        console.log(
          `[mcp/tool] read_file path=${sandbox.toRelativePath(resolvedFile)} lines=${from}-${actualTo}/${totalLines} bytes=${Buffer.byteLength(joined, 'utf8')} truncated=${autoTruncated}`,
        );
        return textResult({
          path: sandbox.toRelativePath(resolvedFile),
          sizeBytes: stat.size,
          totalLines,
          startLine: from,
          endLine: actualTo,
          ...(autoTruncated
            ? {
                truncated: true,
                note: `Output capped at ${actualTo < totalLines ? `lines ${from}-${actualTo} of ${totalLines}` : '150 KB'}. Pass smaller startLine/endLine or use search_files to inspect specific sections.`,
              }
            : {}),
          content: joined,
        });
      });
    },
  );

  // 3. search_files
  server.registerTool(
    'search_files',
    {
      title: 'Search Files',
      description: 'Search filenames or UTF-8 text content inside the sandbox using substring and optional glob matching.',
      inputSchema: {
        query: z.string().min(1).max(500).describe('Substring to search for in filenames and/or file contents.'),
        path: z
          .string()
          .optional()
          .default('.')
          .describe('Relative directory or file path to search within (defaults to ".").'),
        mode: z
          .enum(['filename', 'content', 'both'])
          .optional()
          .default('both')
          .describe('Whether to search filenames, file contents, or both.'),
        glob: z
          .string()
          .max(200)
          .optional()
          .describe('Optional simple filename glob filter (e.g. "*.ts", "*.md").'),
        caseSensitive: z
          .boolean()
          .optional()
          .default(false)
          .describe('Whether substring matching is case-sensitive (default false).'),
        maxResults: z
          .number()
          .int()
          .min(1)
          .max(200)
          .optional()
          .default(50)
          .describe('Maximum number of matches to return (1-200, default 50).'),
      },
      annotations: {
        readOnlyHint: true,
        destructiveHint: false,
        idempotentHint: true,
        openWorldHint: false,
      },
    },
    async ({ query, path: relPath, mode, glob, caseSensitive, maxResults }) => {
      const searchRootRel = relPath ?? '.';
      return runAuditedTool('search_files', searchRootRel, 'files:read', async () => {
        const resolvedRoot = await sandbox.safeResolvePath(searchRootRel, {
          allowRoot: true,
          mustExist: true,
        });
        const rootStat = await fs.stat(resolvedRoot);
        if (!rootStat.isDirectory() && !rootStat.isFile()) {
          throw new SandboxError('NOT_DIRECTORY', 'Search path must be a directory or regular file.');
        }

        const needle = caseSensitive ? query : query.toLowerCase();
        const globRegex = glob ? globToRegExp(glob) : null;
        const visitedDirs = new Set<string>();
        const matches: Array<{
          path: string;
          matchType: 'filename' | 'content';
          line?: number;
          preview?: string;
        }> = [];

        const MAX_FILES_SCANNED = 5000;
        let filesScanned = 0;

        async function scanFile(realEntry: string, fileSize: number): Promise<void> {
          if (matches.length >= maxResults || filesScanned >= MAX_FILES_SCANNED) {
            return;
          }
          filesScanned++;
          const relFile = sandbox.toRelativePath(realEntry);
          if (globRegex && !globRegex.test(path.basename(relFile))) {
            return;
          }

          if (mode === 'filename' || mode === 'both') {
            const hay = caseSensitive ? relFile : relFile.toLowerCase();
            if (hay.includes(needle)) {
              matches.push({ path: relFile, matchType: 'filename' });
              if (matches.length >= maxResults) return;
            }
          }

          if (mode === 'content' || mode === 'both') {
            if (fileSize > sandbox.maxFileSizeBytes) {
              return;
            }
            try {
              const buf = await fs.readFile(realEntry);
              if (buf.includes(0)) {
                return; // Skip binary files
              }
              const lines = buf.toString('utf8').split(/\r?\n/);
              for (let i = 0; i < lines.length; i++) {
                const line = lines[i];
                const hayLine = caseSensitive ? line : line.toLowerCase();
                if (hayLine.includes(needle)) {
                  matches.push({
                    path: relFile,
                    matchType: 'content',
                    line: i + 1,
                    preview: line.slice(0, 240),
                  });
                  if (matches.length >= maxResults) return;
                }
              }
            } catch {
              return;
            }
          }
        }

        async function walk(dirReal: string): Promise<void> {
          if (matches.length >= maxResults || filesScanned >= MAX_FILES_SCANNED) {
            return;
          }
          if (visitedDirs.has(dirReal)) {
            return;
          }
          visitedDirs.add(dirReal);

          const dirents = await fs.readdir(dirReal, { withFileTypes: true }).catch(() => null);
          if (!dirents) {
            return;
          }
          for (const dirent of dirents) {
            if (matches.length >= maxResults || filesScanned >= MAX_FILES_SCANNED) {
              break;
            }
            if (dirent.isDirectory() && (dirent.name === 'node_modules' || dirent.name === '.git')) {
              continue;
            }
            const candidate = path.join(dirReal, dirent.name);
            let realEntry: string;
            try {
              realEntry = await fs.realpath(candidate);
            } catch {
              continue;
            }
            if (!sandbox.isEntryAllowed(realEntry)) {
              continue;
            }

            let stat: Awaited<ReturnType<typeof fs.stat>>;
            try {
              stat = await fs.stat(realEntry);
            } catch {
              continue;
            }

            if (stat.isDirectory()) {
              await walk(realEntry);
              continue;
            }
            if (!stat.isFile()) {
              continue;
            }

            await scanFile(realEntry, stat.size);
          }
        }

        if (rootStat.isFile()) {
          if (sandbox.isEntryAllowed(resolvedRoot)) {
            await scanFile(resolvedRoot, rootStat.size);
          }
        } else {
          await walk(resolvedRoot);
        }

        return textResult({
          root: sandbox.toRelativePath(resolvedRoot),
          query,
          count: matches.length,
          truncated: matches.length >= maxResults || filesScanned >= MAX_FILES_SCANNED,
          matches,
        });
      });
    },
  );

  // 4. write_file
  server.registerTool(
    'write_file',
    {
      title: 'Write File',
      description: 'Create or overwrite a UTF-8 text file inside the sandbox, creating intermediate subdirectories as needed.',
      inputSchema: {
        path: z.string().min(1).describe('Relative path to the file inside the sandbox.'),
        content: z.string().describe('UTF-8 text content to write.'),
      },
      annotations: {
        readOnlyHint: false,
        destructiveHint: true,
        idempotentHint: true,
        openWorldHint: false,
      },
    },
    async ({ path: relPath, content }) => {
      return runAuditedTool('write_file', relPath, 'files:write', async () => {
        const byteLength = Buffer.byteLength(content, 'utf8');
        if (byteLength > sandbox.maxFileSizeBytes) {
          throw new SandboxError(
            'SIZE_EXCEEDED',
            `Content size (${byteLength} bytes) exceeds MAX_FILE_SIZE_BYTES (${sandbox.maxFileSizeBytes} bytes).`,
          );
        }

        const resolvedFile = await sandbox.safeResolvePath(relPath, {
          allowRoot: false,
          mustExist: false,
        });

        try {
          const existingStat = await fs.lstat(resolvedFile);
          if (existingStat.isDirectory()) {
            throw new SandboxError('IS_DIRECTORY', 'Cannot overwrite a directory with a file.');
          }
          if (existingStat.isSymbolicLink()) {
            throw new SandboxError('SYMLINK_ESCAPED', 'Refusing to write through a symbolic link.');
          }
        } catch (err) {
          if (err instanceof SandboxError) throw err;
          if ((err as NodeJS.ErrnoException).code !== 'ENOENT') throw err;
        }

        const parentDir = path.dirname(resolvedFile);
        await fs.mkdir(parentDir, { recursive: true });
        const realParent = await fs.realpath(parentDir);
        if (!sandbox.isInsideSandbox(realParent)) {
          throw new SandboxError('SYMLINK_ESCAPED', 'Parent directory resolved outside sandbox.');
        }

        const finalTarget = path.join(realParent, path.basename(resolvedFile));
        await fs.writeFile(finalTarget, content, 'utf8');

        return textResult({
          path: sandbox.toRelativePath(finalTarget),
          bytesWritten: byteLength,
          status: 'written',
        });
      });
    },
  );

  // 5. append_file
  server.registerTool(
    'append_file',
    {
      title: 'Append File',
      description: 'Append UTF-8 text to an existing file inside the sandbox, or create it if it does not exist.',
      inputSchema: {
        path: z.string().min(1).describe('Relative path to the file inside the sandbox.'),
        content: z.string().describe('UTF-8 text content to append.'),
      },
      annotations: {
        readOnlyHint: false,
        destructiveHint: false,
        idempotentHint: false,
        openWorldHint: false,
      },
    },
    async ({ path: relPath, content }) => {
      return runAuditedTool('append_file', relPath, 'files:write', async () => {
        const appendBytes = Buffer.byteLength(content, 'utf8');
        if (appendBytes > sandbox.maxFileSizeBytes) {
          throw new SandboxError(
            'SIZE_EXCEEDED',
            `Append size (${appendBytes} bytes) exceeds MAX_FILE_SIZE_BYTES (${sandbox.maxFileSizeBytes} bytes).`,
          );
        }

        const resolvedFile = await sandbox.safeResolvePath(relPath, {
          allowRoot: false,
          mustExist: false,
        });

        let existingSize = 0;
        try {
          const existingStat = await fs.lstat(resolvedFile);
          if (existingStat.isDirectory()) {
            throw new SandboxError('IS_DIRECTORY', 'Cannot append to a directory.');
          }
          if (existingStat.isSymbolicLink()) {
            throw new SandboxError('SYMLINK_ESCAPED', 'Refusing to append through a symbolic link.');
          }
          existingSize = existingStat.size;
        } catch (err) {
          if (err instanceof SandboxError) throw err;
          if ((err as NodeJS.ErrnoException).code !== 'ENOENT') throw err;
        }

        if (existingSize + appendBytes > sandbox.maxFileSizeBytes) {
          throw new SandboxError(
            'SIZE_EXCEEDED',
            `Resulting file size (${existingSize + appendBytes} bytes) would exceed MAX_FILE_SIZE_BYTES (${sandbox.maxFileSizeBytes} bytes).`,
          );
        }

        const parentDir = path.dirname(resolvedFile);
        await fs.mkdir(parentDir, { recursive: true });
        const realParent = await fs.realpath(parentDir);
        if (!sandbox.isInsideSandbox(realParent)) {
          throw new SandboxError('SYMLINK_ESCAPED', 'Parent directory resolved outside sandbox.');
        }

        const finalTarget = path.join(realParent, path.basename(resolvedFile));
        await fs.appendFile(finalTarget, content, 'utf8');
        const newStat = await fs.stat(finalTarget);

        return textResult({
          path: sandbox.toRelativePath(finalTarget),
          bytesAppended: appendBytes,
          totalBytes: newStat.size,
          status: 'appended',
        });
      });
    },
  );

  // 6. Optional delete_file (ONLY registered if ALLOW_DELETE=true)
  if (allowDelete) {
    server.registerTool(
      'delete_file',
      {
        title: 'Delete File',
        description: 'Delete a regular file inside the sandbox (enabled only because ALLOW_DELETE=true).',
        inputSchema: {
          path: z.string().min(1).describe('Relative path to the file inside the sandbox.'),
        },
        annotations: {
          readOnlyHint: false,
          destructiveHint: true,
          idempotentHint: true,
          openWorldHint: false,
        },
      },
      async ({ path: relPath }) => {
        return runAuditedTool('delete_file', relPath, 'files:write', async () => {
          const resolvedFile = await sandbox.safeResolvePath(relPath, {
            allowRoot: false,
            mustExist: true,
          });
          const stat = await fs.lstat(resolvedFile);
          if (stat.isDirectory()) {
            throw new SandboxError('IS_DIRECTORY', 'delete_file only removes files, not directories.');
          }
          if (!stat.isFile()) {
            throw new SandboxError('INVALID_PATH', 'Target is not a regular file.');
          }
          await fs.unlink(resolvedFile);
          return textResult({
            path: sandbox.toRelativePath(resolvedFile),
            status: 'deleted',
          });
        });
      },
    );
  }
}

