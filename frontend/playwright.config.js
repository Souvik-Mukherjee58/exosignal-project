import { defineConfig, devices } from '@playwright/test';

// The built frontend against the real backend (docs/design/frontend-e2e.md). Build first: `npm run test:e2e` does both.
const API_PORT = 8010;
const CLOSED_PORT = 8011; // nothing listens here: what the frontend sees when the API is down
export const WEB = 'http://localhost:4173';
export const WEB_WITHOUT_API = 'http://localhost:4174';

const preview = (port, apiPort) => ({
  command: `npx vite preview --port ${port} --strictPort`,
  url: `http://localhost:${port}`,
  env: { API_PROXY_TARGET: `http://127.0.0.1:${apiPort}` },
});

export default defineConfig({
  testDir: './e2e',
  testMatch: '*.e2e.js',
  fullyParallel: true,
  // Playwright's default is half the logical cores: 8 on a 16-thread computer, where the dashboard test then ran into the
  // 5 s limit of an assertion (docs/design/frontend-e2e.md).
  workers: 2,
  forbidOnly: Boolean(process.env.CI),
  retries: 0, // a flaky test is a bug to fix, not to retry
  reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
  use: { baseURL: WEB, trace: 'retain-on-failure' },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  webServer: [
    {
      command: `"${process.env.PYTHON || 'python'}" -m uvicorn app.main:app --port ${API_PORT}`,
      cwd: '../backend',
      url: `http://127.0.0.1:${API_PORT}/ready`,
      env: { RATE_LIMIT_PER_MINUTE: '0', PYTHONIOENCODING: 'utf-8' }, // every test is the same client
      timeout: 120_000,
    },
    preview(4173, API_PORT),
    preview(4174, CLOSED_PORT),
  ],
});
