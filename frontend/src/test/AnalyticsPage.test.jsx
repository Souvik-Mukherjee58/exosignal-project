import React from 'react';
import { fireEvent, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import Analytics from '../pages/Analytics';
import { ANALYTICS, PCA } from './fixture_pages';
import { pending, renderPage } from './pageTestKit';

// Characterization of the Analytics page. All data is SYNTHETIC (see fixture_pages.js). Recharts measures its
// container, which jsdom cannot; the container is replaced by one with a fixed size so that chart text is rendered.

const { analyticsApi } = vi.hoisted(() => ({
  analyticsApi: { getAnalysis: vi.fn(), getAnomalyPCA: vi.fn() },
}));
vi.mock('../services/api', () => ({ analyticsApi }));
vi.mock('recharts', async () => {
  const actual = await vi.importActual('recharts');
  return {
    ...actual,
    ResponsiveContainer: ({ children }) =>
      React.cloneElement(children, { width: 500, height: 300 }),
  };
});

const openAnalytics = async () => {
  renderPage(<Analytics />);
  await screen.findByRole('heading', { level: 1, name: 'Exoplanet Population' });
};
const tab = (name) => fireEvent.click(screen.getByRole('button', { name }));
const heading = (name) => screen.queryByRole('heading', { name });

beforeEach(() => {
  analyticsApi.getAnalysis.mockReset();
  analyticsApi.getAnomalyPCA.mockReset();
  analyticsApi.getAnalysis.mockResolvedValue(ANALYTICS);
  analyticsApi.getAnomalyPCA.mockResolvedValue(PCA);
  vi.spyOn(console, 'error').mockImplementation(() => {});
});

describe('Analytics: loaded state', () => {
  it('shows the heading, the source and the tabs with their badges', async () => {
    await openAnalytics();
    expect(screen.getByText('Source: NASA Exoplanet Archive')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Population Overview\s*1,234/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Score Histograms/ })).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: /Habitability & Methods\s*5 Classes/ })
    ).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: /PCA Outlier Clustering\s*3 Points/ })
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Full Analytics View/ })).toBeInTheDocument();
  });

  it('shows the summary statistics of the catalogue on the overview', async () => {
    await openAnalytics();
    expect(screen.getByRole('heading', { name: 'Catalogue overview' })).toBeInTheDocument();
    expect(screen.getByText('Total Catalog')).toBeInTheDocument();
    expect(screen.getAllByText('1,234')).toHaveLength(2); // the statistic, and the badge of the first tab
    expect(screen.getByText('1.5–98.5')).toBeInTheDocument();
    expect(screen.getByText('Mean Heuristic Score')).toBeInTheDocument();
    expect(screen.getByText('40.3')).toBeInTheDocument();
    expect(screen.getByText('Median Heuristic Score')).toBeInTheDocument();
    expect(screen.getByText('38.5')).toBeInTheDocument();
    expect(screen.getByText('Standard Dev')).toBeInTheDocument();
    expect(screen.getByText('12.5')).toBeInTheDocument();
  });

  it('shows the score histogram on the overview, and only the histogram on its own tab', async () => {
    await openAnalytics();
    expect(
      screen.getByRole('heading', { name: 'Heuristic Score Distribution' })
    ).toBeInTheDocument();
    expect(screen.getByText('5 Bins (0–100)')).toBeInTheDocument();
    tab(/Score Histograms/);
    expect(
      screen.getByRole('heading', { name: 'Heuristic Score Distribution' })
    ).toBeInTheDocument();
    expect(heading('Catalogue overview')).toBeNull();
    expect(heading('Habitable zone and discovery methods')).toBeNull();
  });

  it('shows the habitable zone classes and the discovery methods', async () => {
    await openAnalytics();
    tab(/Habitability & Methods/);
    expect(
      screen.getByRole('heading', { name: 'Habitable zone and discovery methods' })
    ).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Habitable Zone Alignment' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Detection Methods' })).toBeInTheDocument();
    expect(screen.getByText('Inside HZ: 1%')).toBeInTheDocument();
    expect(screen.getByText('Outside HZ: 81%')).toBeInTheDocument();
    expect(heading('Catalogue overview')).toBeNull();
  });

  it('shows the PCA projection with the number of points', async () => {
    await openAnalytics();
    expect(heading('PCA Feature Space & Outlier Projection')).toBeNull();
    tab(/PCA Outlier Clustering/);
    expect(
      screen.getByRole('heading', { name: 'PCA Feature Space & Outlier Projection' })
    ).toBeInTheDocument();
    expect(screen.getByText('3 Project Targets')).toBeInTheDocument();
  });

  it('shows every section in the full view', async () => {
    await openAnalytics();
    tab(/Full Analytics View/);
    [
      'Catalogue overview',
      'Heuristic Score Distribution',
      'Habitable zone and discovery methods',
      'PCA Feature Space & Outlier Projection',
    ].forEach((name) => expect(screen.getByRole('heading', { name })).toBeInTheDocument());
  });
});

describe('Analytics: parts without data', () => {
  it('says so when there is no score histogram', async () => {
    analyticsApi.getAnalysis.mockResolvedValue({ ...ANALYTICS, priority_histogram: [] });
    await openAnalytics();
    expect(screen.getByText('No priority distribution data available')).toBeInTheDocument();
  });

  it('leaves out the detection methods when there are none', async () => {
    analyticsApi.getAnalysis.mockResolvedValue({ ...ANALYTICS, discovery_method_distribution: {} });
    await openAnalytics();
    tab(/Habitability & Methods/);
    expect(heading('Habitable Zone Alignment')).toBeInTheDocument();
    expect(heading('Detection Methods')).toBeNull();
  });

  it('leaves out the PCA section when the projection cannot be loaded', async () => {
    analyticsApi.getAnomalyPCA.mockRejectedValue(new Error('network down'));
    await openAnalytics();
    expect(screen.getByRole('button', { name: /PCA Outlier Clustering/ })).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: /PCA Outlier Clustering\s*\d+ Points/ })
    ).toBeNull();
    tab(/PCA Outlier Clustering/);
    expect(heading('PCA Feature Space & Outlier Projection')).toBeNull();
  });
});

describe('Analytics: loading, error and empty states', () => {
  it('shows a loading message while the statistics load', () => {
    analyticsApi.getAnalysis.mockReturnValue(pending());
    renderPage(<Analytics />);
    expect(
      screen.getByText('Computing population distributions & PCA projections...')
    ).toBeInTheDocument();
  });

  it('shows the same loading message while only the projection loads', () => {
    analyticsApi.getAnomalyPCA.mockReturnValue(pending());
    renderPage(<Analytics />);
    expect(
      screen.getByText('Computing population distributions & PCA projections...')
    ).toBeInTheDocument();
  });

  it('shows the error with a Retry button that asks again', async () => {
    analyticsApi.getAnalysis.mockRejectedValueOnce(new Error('network down'));
    renderPage(<Analytics />);
    expect(
      await screen.findByText('Failed to load analytics: Failed to load analytics data')
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry Analysis' }));
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Exoplanet Population' })
    ).toBeInTheDocument();
    expect(analyticsApi.getAnalysis).toHaveBeenCalledTimes(2);
  });

  it('says so when the API returns no statistics', async () => {
    analyticsApi.getAnalysis.mockResolvedValue(null);
    renderPage(<Analytics />);
    expect(await screen.findByText('No target analytics data available.')).toBeInTheDocument();
    await waitFor(() => expect(analyticsApi.getAnomalyPCA).toHaveBeenCalled());
  });
});
