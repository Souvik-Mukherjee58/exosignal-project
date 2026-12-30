import { expect, test } from '@playwright/test';
import { WEB_WITHOUT_API } from '../playwright.config';

// No mocks: every expected value is read from the running API in the test itself.

const api = async (request, path) => {
  const response = await request.get(`/api/v1${path}`);
  expect(response.ok()).toBe(true);
  return response.json();
};

const openCatalogTable = async (page) => {
  await page.goto('/explorer');
  await page.getByRole('button', { name: 'Data Table' }).click();
  return page.getByRole('row').filter({ has: page.getByRole('cell') });
};

let crashes;
test.beforeEach(({ page }) => {
  crashes = [];
  page.on('pageerror', (error) => crashes.push(error.message));
});
test.afterEach(() => expect(crashes).toEqual([]));

test('the catalog shows the planets of the API, best first', async ({ page, request }) => {
  const planets = await api(request, '/planets?limit=500&min_priority=0&max_priority=100');
  const rows = await openCatalogTable(page);
  await expect(rows).toHaveCount(24);
  await expect(rows.first().getByRole('link').first()).toHaveText(planets[0].planet_name);
});

test('filters narrow the catalog to what the API returns for them', async ({ page, request }) => {
  const inside = await api(
    request,
    '/planets?limit=500&hz_status=Inside%20HZ&min_priority=0&max_priority=100'
  );
  const rows = await openCatalogTable(page);
  await page.getByLabel('Habitable zone status').selectOption('Inside HZ');
  await expect(page.getByText(`${inside.length} MATCHING TARGETS`)).toBeVisible();
  await expect(rows).toHaveCount(Math.min(24, inside.length));

  await page.getByLabel('Habitable zone status').selectOption('All');
  await page.getByLabel('Target name').fill('trappist 1 e');
  await expect(rows).toHaveCount(1);
  await expect(rows.getByRole('link', { name: 'TRAPPIST-1 e' }).first()).toBeVisible();
});

test('a planet opens from the catalog and shows its rank and its explanation', async ({
  page,
  request,
}) => {
  const planet = await api(request, '/planets/TRAPPIST-1%20e');
  const rows = await openCatalogTable(page);
  await page.getByLabel('Target name').fill('TRAPPIST-1 e');
  await expect(rows).toHaveCount(1);
  await rows.getByRole('link', { name: 'TRAPPIST-1 e' }).first().click();

  await expect(page).toHaveURL(/\/planet\/TRAPPIST-1%20e$/);
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('TRAPPIST-1 e');
  const explanation = page.getByRole('button', { name: /Linear SHAP Attribution/ });
  await expect(explanation).toContainText(`#${planet.priority_rank}`);
  await explanation.click();
  const { top_positive_drivers: drivers } = await api(request, '/planets/TRAPPIST-1%20e/explain');
  for (const { display_name: name } of drivers.slice(0, 3)) {
    await expect(page.getByText(name, { exact: true }).first()).toBeVisible();
  }
});

test('the dashboard draws every panel from the served catalog', async ({ page, request }) => {
  const summary = await api(request, '/dashboard/summary');
  await page.goto('/dashboard');
  await expect(
    page.getByText(`(${summary.total_planets.toLocaleString('en-US')} planets)`)
  ).toBeVisible();
  for (const title of ['New Discovery', 'Method', 'Exoplanet Census', 'Planet Types']) {
    await expect(page.getByRole('heading', { name: title, exact: true })).toBeVisible();
  }
  await expect(page.getByRole('img', { name: /catalogued exoplanets by type/ })).toBeVisible();
  await expect(page.getByRole('status')).toHaveCount(0); // nothing is still loading
  await expect(page.getByRole('alert')).toHaveCount(0);

  // Not TRAPPIST-1: its star (2566 K) is outside the range of the habitable-zone model, so it has no zone to draw.
  const zone = await api(request, '/dashboard/habitable-zone/TOI-700%20d');
  const calculator = page.getByRole('region', { name: 'Goldilocks Zone Calculator' });
  await calculator.getByLabel('Planet name').fill('TOI-700 d');
  await calculator.getByRole('button', { name: 'Calculate' }).click();
  await expect(calculator.getByText(zone.hz_status, { exact: true })).toBeVisible();
  await expect(calculator.getByRole('img', { name: /^Habitable zone/ })).toBeVisible();
});

test('a star outside the range of the habitable-zone model is explained', async ({
  page,
  request,
}) => {
  const note = /temperature is outside the 2600–7200 K the habitable-zone model was fitted for/;
  const status = 'Outside model range';
  const outside = await api(
    request,
    `/planets?limit=500&hz_status=${encodeURIComponent(status)}&min_priority=0&max_priority=100`
  );
  await openCatalogTable(page);
  await page.getByLabel('Habitable zone status').selectOption(status);
  await expect(page.getByText(`${outside.length} MATCHING TARGETS`)).toBeVisible();
  await expect(page.getByText(note)).toBeVisible();

  const zone = await api(request, '/dashboard/habitable-zone/TRAPPIST-1%20e');
  expect(zone.stellar_effective_temperature).toBeLessThan(2600);
  expect(zone.edges_au).toBeNull();
  await page.goto('/dashboard');
  const calculator = page.getByRole('region', { name: 'Goldilocks Zone Calculator' });
  await calculator.getByLabel('Planet name').fill('TRAPPIST-1 e');
  await calculator.getByRole('button', { name: 'Calculate' }).click();
  await expect(calculator.getByText(note)).toBeVisible();
  await expect(calculator.getByText(zone.hz_status, { exact: true })).toBeVisible();
  // Null in a catalog built before the flag existed: then there is no mark.
  const marks = zone.hz_extrapolated === true && zone.hz_status !== status ? 1 : 0;
  await expect(calculator.getByText('extrapolated', { exact: true })).toHaveCount(marks);
  await expect(calculator.getByRole('img', { name: /^Habitable zone/ })).toHaveCount(0);
});

test.describe('when the API is down', () => {
  test.use({ baseURL: WEB_WITHOUT_API });

  test('the catalog says so and offers to try again', async ({ page }) => {
    await page.goto('/explorer');
    await expect(page.getByText(/^Failed to query catalog:/)).toBeVisible();
    const asked = page.waitForRequest(/\/api\/v1\/planets/);
    await page.getByRole('button', { name: 'Retry Query' }).click();
    await asked;
    await expect(page.getByText(/^Failed to query catalog:/)).toBeVisible();
  });

  test('the dashboard reports each panel that has no data and the page stays usable', async ({
    page,
  }) => {
    await page.goto('/dashboard');
    await expect(page.getByRole('alert').first()).toBeVisible();
    await expect(page.getByRole('button', { name: 'Retry' }).first()).toBeEnabled();
    await expect(
      page.getByRole('heading', { name: 'Exoplanet Discoveries Dashboard' })
    ).toBeVisible();
  });
});
