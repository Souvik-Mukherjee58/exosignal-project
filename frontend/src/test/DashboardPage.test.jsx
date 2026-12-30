import React from 'react';
import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import Dashboard from '../pages/Dashboard';
import { renderPage } from './pageTestKit';
import {
  censusGroupOf,
  decadeDomain,
  decadeTicks,
  formatPow10,
  methodShares,
  spectralClassOf,
} from '../features/dashboard/dashboardScales';
import { ringPath } from '../features/dashboard/PlanetTypesRings';
import { EXTRAPOLATED_NOTE, NO_EDGES_NOTE, OUTSIDE_MODEL_RANGE_NOTE } from '../utils/hzStatus';

// All data below is SYNTHETIC TEST DATA.
const SUMMARY = {
  total_planets: 100,
  latest_year: 2026,
  methods: [
    { method: 'Transit', count: 70 },
    { method: 'Radial Velocity', count: 20 },
    { method: 'Microlensing', count: 4 },
    { method: 'Imaging', count: 2 },
    { method: 'Astrometry', count: 4 },
  ],
  planet_types: [
    { type: 'Neptune-like', count: 40 },
    { type: 'Gas Giant', count: 30 },
    { type: 'Super Earth', count: 20 },
    { type: 'Terrestrial', count: 9 },
    { type: 'Unknown', count: 1 },
  ],
  spotlight: [
    {
      planet_name: 'SYN-1 b',
      discovery_year: 2026,
      discovery_method: 'Transit',
      planet_type: 'Terrestrial',
    },
    {
      planet_name: 'SYN-2 b',
      discovery_year: 2026,
      discovery_method: 'Imaging',
      planet_type: 'Gas Giant',
    },
  ],
};
const CENSUS = {
  fields: [],
  points: [
    ['SYN-1 b', 10, 1, 'Transit', 2026],
    ['SYN-3 b', 300, 500, 'Radial Velocity', 2010],
    ['SYN-4 b', 1000, 50, 'Astrometry', 2020],
  ],
  first_year: 2010,
  last_year: 2026,
};
const STARS = {
  fields: [],
  stars: [
    ['SYN-1', 5700, 1, 1, 1],
    ['SYN-3', 3300, 0.01, 0.3, 2],
  ],
};
const HZ = {
  planet_name: 'SYN-1 b',
  stellar_name: 'SYN-1',
  stellar_effective_temperature: 5780,
  stellar_luminosity: 1,
  semi_major_axis: 1,
  hz_status: 'Inside HZ',
  edges_au: {
    recent_venus: 0.75,
    runaway_greenhouse: 0.95,
    maximum_greenhouse: 1.68,
    early_mars: 1.77,
  },
};

const { dashboardApi, planetsApi } = vi.hoisted(() => ({
  dashboardApi: {
    getSummary: vi.fn(),
    getCensus: vi.fn(),
    getHostStars: vi.fn(),
    getHabitableZone: vi.fn(),
  },
  planetsApi: { getAll: vi.fn() },
}));
vi.mock('../services/api', () => ({ dashboardApi, planetsApi }));
vi.mock('recharts', async () => {
  const actual = await vi.importActual('recharts');
  return {
    ...actual,
    ResponsiveContainer: ({ children }) =>
      React.cloneElement(children, { width: 500, height: 300 }),
  };
});

beforeEach(() => {
  Object.values(dashboardApi).forEach((fn) => fn.mockReset());
  dashboardApi.getSummary.mockResolvedValue(SUMMARY);
  dashboardApi.getCensus.mockResolvedValue(CENSUS);
  dashboardApi.getHostStars.mockResolvedValue(STARS);
  dashboardApi.getHabitableZone.mockResolvedValue(HZ);
  planetsApi.getAll.mockResolvedValue([]);
  vi.spyOn(console, 'error').mockImplementation(() => {});
});

const panel = (name) => screen.getByRole('region', { name });

describe('Dashboard page', () => {
  it('shows the method shares, with rarer methods summarised', async () => {
    renderPage(<Dashboard />);
    const methods = await waitFor(() => within(panel('Method')).getByText('70.0%'));
    expect(methods).toBeTruthy();
    expect(within(panel('Method')).getByText('20.0%')).toBeTruthy();
    expect(within(panel('Method')).getByText(/Other methods: 4\.0%/)).toBeTruthy();
  });

  it('steps through the latest discoveries', async () => {
    renderPage(<Dashboard />);
    const card = panel('New Discovery');
    await within(card).findByText('SYN-1 b');
    fireEvent.click(within(card).getByRole('button', { name: 'Next discovery' }));
    expect(within(card).getByText('SYN-2 b')).toBeTruthy();
    expect(within(card).getByText('Imaging')).toBeTruthy();
  });

  it('counts census discoveries up to the chosen year', async () => {
    renderPage(<Dashboard />);
    const census = panel('Exoplanet Census');
    await within(census).findByText('Transit (1)');
    expect(within(census).getByText('Imaging & other (1)')).toBeTruthy();
    fireEvent.change(within(census).getByRole('combobox'), { target: { value: '2015' } });
    expect(within(census).getByText('Transit (0)')).toBeTruthy();
    expect(within(census).getByText('Radial Velocity (1)')).toBeTruthy();
  });

  it('labels every planet type with its count', async () => {
    renderPage(<Dashboard />);
    const types = panel('Planet Types');
    await within(types).findByText('Neptune-like');
    expect(within(types).getByRole('img').getAttribute('aria-label')).toContain('Terrestrial 9');
  });

  it('calculates the habitable zone of a named planet', async () => {
    renderPage(<Dashboard />);
    const calc = panel('Goldilocks Zone Calculator');
    fireEvent.change(within(calc).getByRole('combobox'), { target: { value: 'SYN-1 b' } });
    fireEvent.click(within(calc).getByRole('button', { name: 'Calculate' }));
    await within(calc).findByText('Inside HZ');
    expect(dashboardApi.getHabitableZone).toHaveBeenCalledWith('SYN-1 b', expect.anything());
    expect(within(calc).getByText('0.950–1.680 AU')).toBeTruthy();
    expect(within(calc).getByText(/does not mean the planet is habitable/)).toBeTruthy();
    expect(within(calc).getByText(/not evidence of life/)).toBeTruthy();
  });

  it('explains why a star outside the fitted range has no zone', async () => {
    dashboardApi.getHabitableZone.mockResolvedValue({
      ...HZ,
      stellar_effective_temperature: 2566,
      hz_status: 'Outside model range',
      edges_au: null,
    });
    renderPage(<Dashboard />);
    const calc = panel('Goldilocks Zone Calculator');
    fireEvent.change(within(calc).getByRole('combobox'), { target: { value: 'SYN-1 b' } });
    fireEvent.click(within(calc).getByRole('button', { name: 'Calculate' }));
    await within(calc).findByText('Outside model range');
    expect(within(calc).getByText(OUTSIDE_MODEL_RANGE_NOTE)).toBeTruthy();
    expect(within(calc).queryByText(/no usable temperature/)).toBeNull();
  });

  it.each([
    [true, EXTRAPOLATED_NOTE, 1],
    [null, NO_EDGES_NOTE, 0], // a catalog that does not record the flag
  ])('shows an extrapolated status without edges (flag %s)', async (flag, note, badges) => {
    dashboardApi.getHabitableZone.mockResolvedValue({
      ...HZ,
      stellar_effective_temperature: 2566,
      hz_status: 'Inside HZ',
      hz_extrapolated: flag,
      edges_au: null,
    });
    renderPage(<Dashboard />);
    const calc = panel('Goldilocks Zone Calculator');
    fireEvent.change(within(calc).getByRole('combobox'), { target: { value: 'SYN-1 b' } });
    fireEvent.click(within(calc).getByRole('button', { name: 'Calculate' }));
    expect(await within(calc).findByText('Inside HZ')).toBeTruthy();
    expect(within(calc).getByText(note)).toBeTruthy();
    expect(within(calc).queryAllByText('extrapolated')).toHaveLength(badges);
  });

  it('says that data is missing when the temperature is unknown', async () => {
    dashboardApi.getHabitableZone.mockResolvedValue({
      ...HZ,
      stellar_effective_temperature: null,
      hz_status: 'Insufficient data',
      edges_au: null,
    });
    renderPage(<Dashboard />);
    const calc = panel('Goldilocks Zone Calculator');
    fireEvent.change(within(calc).getByRole('combobox'), { target: { value: 'SYN-1 b' } });
    fireEvent.click(within(calc).getByRole('button', { name: 'Calculate' }));
    expect(await within(calc).findByText(/no usable temperature and luminosity/)).toBeTruthy();
    expect(within(calc).queryByText(OUTSIDE_MODEL_RANGE_NOTE)).toBeNull();
  });

  it('keeps the other panels when one dataset fails, and retries it', async () => {
    dashboardApi.getHostStars.mockRejectedValueOnce(new Error('down'));
    renderPage(<Dashboard />);
    const hr = panel('Hertzsprung–Russell Diagram');
    await within(hr).findByText('Could not load the host stars.');
    await within(panel('Method')).findByText('70.0%');
    fireEvent.click(within(hr).getByRole('button', { name: 'Retry' }));
    await within(hr).findByText(/2 host stars/);
  });
});

describe('dashboard scales', () => {
  it('folds methods beyond the three validated hues into Other', () => {
    expect(censusGroupOf('Transit')).toBe('Transit');
    expect(censusGroupOf('Imaging')).toBe('Other');
    expect(censusGroupOf(null)).toBe('Other');
  });

  it('computes shares of the whole catalog', () => {
    const { cards, otherCount } = methodShares(SUMMARY.methods);
    expect(cards.map((c) => c.share)).toEqual([70, 20, 4, 2]);
    expect(otherCount).toBe(4);
    expect(methodShares([]).cards[0].share).toBe(0);
  });

  it('builds whole-decade log axes', () => {
    expect(decadeDomain([0.3, 0, 4500])).toEqual([0.1, 10000]);
    expect(decadeTicks(0.1, 100)).toEqual([0.1, 1, 10, 100]);
    expect([1e-7, 0.001, 0.1, 1, 1000, 1e6].map(formatPow10)).toEqual([
      '10⁻⁷',
      '10⁻³',
      '0.1',
      '1',
      '1k',
      '1M',
    ]);
  });

  it('classifies stars by temperature', () => {
    expect([40000, 12000, 8000, 6500, 5780, 4500, 3000].map(spectralClassOf).join('')).toBe(
      'OBAFGKM'
    );
  });

  it('draws a large arc only past half a turn', () => {
    expect(ringPath(100, 90)).toMatch(/A 100 100 0 0 0/);
    expect(ringPath(100, 270)).toMatch(/A 100 100 0 1 0/);
  });
});
