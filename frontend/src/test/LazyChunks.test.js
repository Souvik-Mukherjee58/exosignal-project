import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

// The quick search modal and the hero's orbit animation are not needed for the first paint, so they are imported
// lazily (their own chunks) instead of being part of the index chunk. These checks read the source: a static import
// would put the module back into the index chunk without failing any behavioural test.
const SRC = resolve(__dirname, '..');
const source = (path) => readFileSync(resolve(SRC, path), 'utf-8');

describe('code that the first paint does not need is loaded lazily', () => {
  it.each([
    ['components/Navbar.jsx', 'QuickSearchModal', './QuickSearchModal'],
    ['features/home/HeroSection.jsx', 'PlanetOrbitCanvas', '../../components/PlanetOrbitCanvas'],
  ])('%s imports %s lazily', (file, name, path) => {
    const text = source(file);
    expect(text).not.toMatch(new RegExp(`^import\\s+${name}\\s+from`, 'm'));
    expect(text).toContain(`const ${name} = lazyWithRetry(() => import('${path}'));`);
  });
});
