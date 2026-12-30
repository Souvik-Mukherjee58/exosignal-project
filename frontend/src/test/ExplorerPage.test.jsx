import React from 'react';
import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import Explorer from '../pages/Explorer';
import { MANY_PLANETS, PLANETS } from './fixture_pages';
import { pending, planetLinkNames, renderPage } from './pageTestKit';
import { OUTSIDE_MODEL_RANGE_NOTE } from '../utils/hzStatus';

// Characterization of the Explorer page: what a visitor sees, pinned before the page is split into components.
// All data is SYNTHETIC (see fixture_pages.js). The API module is replaced; the hooks and favourites are real.

const { planetsApi } = vi.hoisted(() => ({ planetsApi: { getAll: vi.fn() } }));
vi.mock('../services/api', () => ({ planetsApi }));
vi.mock('../components/ShapWaterfall', () => ({
  default: ({ planetName }) => <div>SHAP waterfall of {planetName}</div>,
}));

const openExplorer = async (planets = PLANETS) => {
  planetsApi.getAll.mockResolvedValue(planets);
  renderPage(<Explorer />);
  // The badge reads "0 MATCHING TARGETS" before the (debounced) request answers: wait for the request and for the
  // end of loading, not for the badge, or the next assertion races the data (seen on CI run 48406806161).
  await waitFor(() => expect(planetsApi.getAll).toHaveBeenCalled());
  await waitFor(() => expect(screen.queryByText(/Querying DuckDB/)).not.toBeInTheDocument());
  await screen.findByText(/MATCHING TARGETS|MATCHES LOADED/);
};
const names = () => planetLinkNames(screen);

beforeEach(() => {
  planetsApi.getAll.mockReset();
  vi.spyOn(console, 'error').mockImplementation(() => {});
});
afterEach(() => vi.restoreAllMocks());

describe('Explorer: loaded state', () => {
  it('shows the headings and the filter controls', async () => {
    await openExplorer();
    expect(
      screen.getByRole('heading', { level: 1, name: 'Exoplanet Target Database' })
    ).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Search and filter' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Catalog Targets' })).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Target name' })).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'Habitable zone status' })).toHaveValue('All');
    expect(screen.getByRole('slider', { name: 'Minimum priority' })).toHaveValue('0');
  });

  it('shows one card per planet with its rank, score and physical parameters', async () => {
    await openExplorer();
    expect(screen.getByText('5 MATCHING TARGETS')).toBeInTheDocument();
    expect(names()).toEqual(['SYN-1 b', 'SYN-2 b', 'SYN-3 b', 'SYN-4 b', 'SYN-5 b']);
    expect(screen.getByText('Rank #1')).toBeInTheDocument();
    expect(screen.getByText('Not ranked')).toBeInTheDocument();
    expect(screen.getByText('1.20 R⊕')).toBeInTheDocument();
    expect(screen.getByText('10.0 days')).toBeInTheDocument();
    expect(screen.getByText('280 K')).toBeInTheDocument();
    expect(screen.getByText('Inside HZ', { selector: 'span' })).toBeInTheDocument();
    expect(screen.getByText('Host: SYN-1')).toBeInTheDocument();
  });

  it('links each card to its dossier and to the comparison', async () => {
    await openExplorer();
    expect(screen.getAllByRole('link', { name: 'VS' })[0]).toHaveAttribute(
      'href',
      '/compare?planet_a=SYN-1%20b'
    );
    expect(screen.getAllByRole('link', { name: 'Details' })[0]).toHaveAttribute(
      'href',
      '/planet/SYN-1%20b'
    );
  });
});

describe('Explorer: loading, error and empty states', () => {
  it('shows a loading message while the catalogue is queried', () => {
    planetsApi.getAll.mockReturnValue(pending());
    renderPage(<Explorer />);
    expect(screen.getByText('Querying DuckDB In-Memory Parquet Database...')).toBeInTheDocument();
    expect(names()).toEqual([]);
  });

  it('shows the error with a Retry button that asks again', async () => {
    planetsApi.getAll.mockRejectedValueOnce(new Error('network down'));
    planetsApi.getAll.mockResolvedValue(PLANETS);
    renderPage(<Explorer />);
    expect(
      await screen.findByText('Failed to query catalog: Failed to load exoplanet data')
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry Query' }));
    expect(await screen.findByText('5 MATCHING TARGETS')).toBeInTheDocument();
    expect(planetsApi.getAll).toHaveBeenCalledTimes(2);
  });

  it('shows no cards and a zero count for an empty catalogue', async () => {
    await openExplorer([]);
    expect(screen.getByText('0 MATCHING TARGETS')).toBeInTheDocument();
    expect(names()).toEqual([]);
  });
});

describe('Explorer: filters and sorting', () => {
  it('filters by name, ignoring case, dashes and spaces', async () => {
    await openExplorer();
    fireEvent.change(screen.getByRole('textbox', { name: 'Target name' }), {
      target: { value: 'syn 2' },
    });
    expect(names()).toEqual(['SYN-2 b']);
    expect(screen.getByText('1 MATCHING TARGETS')).toBeInTheDocument();
  });

  it('filters by habitable zone status', async () => {
    await openExplorer();
    fireEvent.change(screen.getByRole('combobox', { name: 'Habitable zone status' }), {
      target: { value: 'Inside HZ' },
    });
    // A new status is a new query, so the cards come back after a moment of loading.
    await waitFor(() => expect(names()).toEqual(['SYN-1 b']));
  });

  it('offers the status of stars outside the model range and explains it', async () => {
    await openExplorer();
    expect(screen.queryByText(OUTSIDE_MODEL_RANGE_NOTE)).toBeNull();
    const filter = screen.getByRole('combobox', { name: 'Habitable zone status' });
    fireEvent.change(filter, { target: { value: 'Outside model range' } });
    expect(filter).toHaveValue('Outside model range');
    expect(await screen.findByText(OUTSIDE_MODEL_RANGE_NOTE)).toBeInTheDocument();
  });

  it('filters by minimum priority; planets without a score drop out', async () => {
    await openExplorer();
    fireEvent.change(screen.getByRole('slider', { name: 'Minimum priority' }), {
      target: { value: '60' },
    });
    expect(names()).toEqual(['SYN-1 b', 'SYN-2 b']);
  });

  it('applies the quick presets and resets them', async () => {
    await openExplorer();
    fireEvent.click(screen.getByRole('button', { name: /Rocky Super-Earths/ }));
    expect(names()).toEqual(['SYN-1 b', 'SYN-2 b']);
    fireEvent.click(screen.getByRole('button', { name: /Habitable Zone \(Inside HZ\)/ }));
    await waitFor(() => expect(names()).toEqual(['SYN-1 b']));
    fireEvent.click(screen.getByRole('button', { name: 'Reset Filters' }));
    await waitFor(() => expect(names()).toHaveLength(5));
  });

  it('sorts by priority, highest first, and the direction button reverses it', async () => {
    await openExplorer();
    expect(names()[0]).toBe('SYN-1 b');
    fireEvent.click(screen.getByRole('button', { name: '↓' }));
    expect(screen.getByRole('button', { name: '↑' })).toBeInTheDocument();
    // A planet without a score always sorts last, in either direction.
    expect(names()).toEqual(['SYN-4 b', 'SYN-3 b', 'SYN-2 b', 'SYN-1 b', 'SYN-5 b']);
  });

  it('can sort by anomaly score', async () => {
    await openExplorer();
    fireEvent.change(screen.getByRole('combobox', { name: 'Sort field' }), {
      target: { value: 'anomaly' },
    });
    expect(names()).toEqual(['SYN-5 b', 'SYN-4 b', 'SYN-2 b', 'SYN-3 b', 'SYN-1 b']);
  });
});

describe('Explorer: views', () => {
  it('switches to a data table with a row per planet', async () => {
    await openExplorer();
    fireEvent.click(screen.getByRole('button', { name: /Data Table/ }));
    const table = screen.getByRole('table');
    expect(within(table).getByRole('columnheader', { name: 'Priority Score' })).toBeInTheDocument();
    expect(
      within(table).getByRole('columnheader', { name: 'Equilibrium Temp' })
    ).toBeInTheDocument();
    expect(within(table).getAllByRole('row')).toHaveLength(6); // header and five planets
    expect(within(table).getByText('#1')).toBeInTheDocument();
  });

  it('switches to the SHAP inspector and inspects a benchmark planet', async () => {
    await openExplorer();
    fireEvent.click(screen.getByRole('button', { name: /SHAP Waterfall/ }));
    expect(
      screen.getByRole('heading', { name: 'Linear SHAP Model Interpretability Subfeature' })
    ).toBeInTheDocument();
    expect(
      screen.getByRole('heading', { name: 'Linear SHAP Waterfall Feature Attribution Inspector' })
    ).toBeInTheDocument();
    expect(screen.getByText('SHAP waterfall of Kepler-452 b')).toBeInTheDocument();
    expect(screen.getByText('SHAP INSPECTOR: Kepler-452 b')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'TRAPPIST-1 e' }));
    expect(screen.getByText('SHAP waterfall of TRAPPIST-1 e')).toBeInTheDocument();
  });

  it('opens the quick SHAP inspection for a card and closes it again', async () => {
    await openExplorer();
    fireEvent.click(screen.getAllByRole('button', { name: '🌲 SHAP' })[0]);
    expect(
      screen.getByRole('heading', { name: 'Linear SHAP Waterfall — SYN-1 b' })
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Full Target Dossier →' })).toHaveAttribute(
      'href',
      '/planet/SYN-1%20b'
    );
    fireEvent.click(screen.getByRole('button', { name: '✕' }));
    expect(screen.queryByRole('heading', { name: /Linear SHAP Waterfall — / })).toBeNull();
  });
});

describe('Explorer: pagination and favourites', () => {
  it('shows 24 planets a page and moves between pages', async () => {
    await openExplorer(MANY_PLANETS);
    expect(names()).toHaveLength(24);
    expect(screen.getByText(/30 total targets/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '← Previous' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Next →' }));
    expect(names()).toHaveLength(6);
    expect(names()).toContain('SYN-30 b');
    expect(screen.getByRole('button', { name: 'Next →' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: '← Previous' }));
    expect(names()).toHaveLength(24);
  });

  it('adds a planet to the watchlist and removes it again', async () => {
    await openExplorer();
    expect(screen.queryAllByRole('button', { name: '★' })).toHaveLength(0);
    fireEvent.click(screen.getAllByRole('button', { name: '☆' })[0]);
    expect(screen.getAllByRole('button', { name: '★' })).toHaveLength(1);
    fireEvent.click(screen.getByRole('button', { name: '★' }));
    expect(screen.queryAllByRole('button', { name: '★' })).toHaveLength(0);
  });
});
