// npm audit --audit-level=high must pass on the committed lock (policy: no audit ignore list).
// cross-spawn comes in only through eslint 8.57.1 (which asks for ^7.0.2), and the lock had resolved 7.0.6, so
// package.json overrides it to the FIRST version that fixes every advisory npm audit reported on 2026-12-10:
// GHSA-ghv9-86vm-4v8m (<7.1.0), GHSA-m6qr-m48x-3xhh (<7.1.0) and GHSA-w3gc-668g-rf8f (<7.1.1) -> 7.1.1.
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

const frontend = resolve(__dirname, '../..');
const readJson = (name) => JSON.parse(readFileSync(resolve(frontend, name), 'utf-8'));
const FIRST_FIXED = '7.1.1';

describe('dependency overrides', () => {
  it('pins cross-spawn exactly to the first version that fixes every audited advisory', () => {
    expect(readJson('package.json').overrides).toEqual({ 'cross-spawn': FIRST_FIXED });
  });

  it('resolves every cross-spawn in the lock to that version', () => {
    const { packages } = readJson('package-lock.json');
    const versions = Object.entries(packages)
      .filter(([path]) => path.endsWith('node_modules/cross-spawn'))
      .map(([, entry]) => entry.version);
    expect(versions.length).toBeGreaterThan(0);
    expect(new Set(versions)).toEqual(new Set([FIRST_FIXED]));
  });
});
