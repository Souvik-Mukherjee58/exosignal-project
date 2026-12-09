import React from 'react';
import { act, fireEvent, renderHook, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import Home from '../pages/Home';
import { useHomeData } from '../features/home/hooks/useHomeData';
import { ANALYTICS, BENCHMARK, FEATURE_IMPORTANCE, KNOWN_TARGETS, TARGETS } from './fixture_pages';
import { pending, renderPage } from './pageTestKit';

// Characterization of the Home page. All data is SYNTHETIC (see fixture_pages.js). The top targets and the analytics
// are the core of the page: while they load for the first time the page shows a loading screen, and if either fails
// it shows an error with a Retry. The other sources (evaluation, weights, labelled targets) have no screen of their
// own: each part that has no data yet shows a placeholder. The failure of the lazily loaded weights chart is covered
// by LazyLoadFailures.test.jsx.

const { planetsApi, modelsApi, analyticsApi } = vi.hoisted(() => ({
  planetsApi: { getTopTargets: vi.fn(), getKnownTargets: vi.fn() },
  modelsApi: { getBenchmark: vi.fn(), getFeatureImportance: vi.fn() },
  analyticsApi: { getAnalysis: vi.fn() },
}));
vi.mock('../services/api', () => ({ planetsApi, modelsApi, analyticsApi }));
vi.mock('../components/PlanetOrbitCanvas', () => ({ default: () => <div>Orbit canvas</div> }));
vi.mock('../components/ModelWeightsChart', () => ({
  default: ({ data }) => <div>Weights chart with {data.length} bars</div>,
}));

const serveEverything = () => {
  planetsApi.getTopTargets.mockResolvedValue(TARGETS);
  planetsApi.getKnownTargets.mockResolvedValue(KNOWN_TARGETS);
  modelsApi.getBenchmark.mockResolvedValue(BENCHMARK);
  modelsApi.getFeatureImportance.mockResolvedValue(FEATURE_IMPORTANCE);
  analyticsApi.getAnalysis.mockResolvedValue(ANALYTICS);
};
const section = (testId) => within(screen.getByTestId(testId));

beforeEach(() => {
  [planetsApi, modelsApi, analyticsApi].forEach((api) =>
    Object.values(api).forEach((fn) => fn.mockReset())
  );
  serveEverything();
  vi.spyOn(console, 'error').mockImplementation(() => {});
});

describe('Home: loaded state', () => {
  it('shows the hero with its links', async () => {
    renderPage(<Home />);
    expect(
      await screen.findByRole('heading', {
        level: 1,
        name: /Target Prioritization for\s*Exoplanet Spectroscopy/,
      })
    ).toBeInTheDocument();
    expect(await screen.findByRole('link', { name: /Explore 1,234\s*planets/ })).toHaveAttribute(
      'href',
      '/explorer'
    );
    expect(screen.getByRole('link', { name: 'Top targets' })).toHaveAttribute(
      'href',
      '/top-targets'
    );
    expect(screen.getByRole('link', { name: 'How it works' })).toHaveAttribute(
      'href',
      '/methodology'
    );
    // The orbit animation is a lazy chunk (c94af01): it renders after its import resolves.
    expect(await screen.findByText('Orbit canvas')).toBeInTheDocument();
  });

  it('shows the key numbers of the catalogue and the model', async () => {
    renderPage(<Home />);
    expect(await screen.findByRole('heading', { name: 'At a glance' })).toBeInTheDocument();
    expect(await screen.findByText('1,234')).toBeInTheDocument();
    expect(screen.getByText('Planets in the catalogue')).toBeInTheDocument();
    expect(await screen.findByText('0.5000 ± 0.2500')).toBeInTheDocument();
    expect(screen.getByText('Model quality (average precision)')).toBeInTheDocument();
    expect(
      screen.getByText(/Recall@50\s+0\.750\s+·\s+42 labels, not yet human-verified/)
    ).toBeInTheDocument();
    expect(screen.getByText('Inside the habitable zone')).toBeInTheDocument();
    expect(
      await screen.findByText(
        '1% of the catalogue. An orbital distance range, not evidence of water or life'
      )
    ).toBeInTheDocument();
    expect(screen.getByText('Features explained per planet')).toBeInTheDocument();
    expect(await screen.findByText('21')).toBeInTheDocument();
  });

  it('shows the model weights chart with a text alternative and a caption', async () => {
    renderPage(<Home />);
    expect(
      await screen.findByRole('heading', { name: 'What drives the ranking' })
    ).toBeInTheDocument();
    expect(await screen.findByText('Weights chart with 2 bars')).toBeInTheDocument();
    expect(
      screen.getByRole('img', {
        name: 'Bar chart of model weights: Planetary Radius +0.8, Distance -0.4',
      })
    ).toBeInTheDocument();
    expect(screen.getByText(/Planetary Radius has the largest weight/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'More charts in Analytics →' })).toHaveAttribute(
      'href',
      '/analytics'
    );
  });

  it('shows the labelled JWST targets with their out-of-fold rank and score', async () => {
    renderPage(<Home />);
    expect(
      await screen.findByRole('heading', {
        name: 'Labelled JWST targets: where our model ranks them',
      })
    ).toBeInTheDocument();
    const grid = section('golden-targets-grid');
    expect(await grid.findByRole('link', { name: 'SYN-8 b' })).toHaveAttribute(
      'href',
      '/planet/SYN-8%20b'
    );
    expect(grid.getByText('OOF Rank #7')).toBeInTheDocument();
    expect(grid.getByText('Out-of-fold score')).toBeInTheDocument();
    expect(grid.getByText('55.0')).toBeInTheDocument();
    expect(grid.getByText('2.00 R⊕')).toBeInTheDocument();
    expect(grid.getByText('9.0 days')).toBeInTheDocument();
    expect(
      grid.getByText('Super-Earth planet labelled as a JWST target (label not human-verified)')
    ).toBeInTheDocument();
  });

  it('shows the new recommendations, ranked, with a link to the leaderboard', async () => {
    renderPage(<Home />);
    expect(
      await screen.findByRole('heading', {
        name: 'New recommendations (not labelled as JWST targets)',
      })
    ).toBeInTheDocument();
    const grid = section('unobserved-targets-grid');
    expect(await grid.findByRole('link', { name: 'SYN-1 b' })).toBeInTheDocument();
    expect(grid.getByText('Rank #1')).toBeInTheDocument();
    expect(grid.getByText('90.0')).toBeInTheDocument();
    expect(grid.getAllByText('Why this rank →')).toHaveLength(4);
    expect(
      grid.getAllByText('Terrestrial planet that is not labelled as a JWST target').length
    ).toBeGreaterThan(0);
    expect(screen.getByRole('link', { name: 'Full leaderboard →' })).toHaveAttribute(
      'href',
      '/top-targets'
    );
  });

  it('explains how it works in five steps', async () => {
    renderPage(<Home />);
    expect(await screen.findByRole('heading', { name: 'How it works' })).toBeInTheDocument();
    ['Ingest', 'Derive features', 'Rank', 'Serve', 'Explain'].forEach((step) =>
      expect(screen.getByRole('heading', { level: 3, name: step })).toBeInTheDocument()
    );
    expect(screen.getByRole('link', { name: 'Full methodology →' })).toHaveAttribute(
      'href',
      '/methodology'
    );
  });
});

describe('Home: while the evaluation, weights and labelled targets are loading', () => {
  it('shows placeholders instead of numbers and cards', async () => {
    modelsApi.getBenchmark.mockReturnValue(pending());
    modelsApi.getFeatureImportance.mockReturnValue(pending());
    planetsApi.getKnownTargets.mockReturnValue(pending());
    renderPage(<Home />);
    await screen.findByRole('link', { name: /Explore 1,234\s*planets/ });
    expect(screen.getByText('Loading model weights…')).toBeInTheDocument();
    expect(screen.getByText('Evaluation results not loaded')).toBeInTheDocument();
    expect(section('golden-targets-grid').queryAllByRole('link')).toHaveLength(0);
  });
});

describe('Home: when the evaluation, weights and labelled targets fail', () => {
  it('keeps the page and shows the same placeholders', async () => {
    const down = () => Promise.reject(new Error('network down'));
    modelsApi.getBenchmark.mockImplementation(down);
    modelsApi.getFeatureImportance.mockImplementation(down);
    planetsApi.getKnownTargets.mockImplementation(down);
    renderPage(<Home />);
    await waitFor(() => expect(planetsApi.getKnownTargets).toHaveBeenCalled());
    await waitFor(() => expect(analyticsApi.getAnalysis).toHaveBeenCalled());
    expect(
      await screen.findByRole('heading', { level: 1, name: /Target Prioritization for/ })
    ).toBeInTheDocument();
    expect(screen.getByText('Evaluation results not loaded')).toBeInTheDocument();
    expect(screen.getByText('Loading model weights…')).toBeInTheDocument();
  });
});

describe('Home: the loading screen', () => {
  const overviewHeading = () => screen.queryByRole('heading', { level: 1 });

  it('shows while the top targets load and replaces the page', () => {
    planetsApi.getTopTargets.mockReturnValue(pending());
    renderPage(<Home />);
    expect(screen.getByText('Loading ExoSignal overview…')).toBeInTheDocument();
    expect(overviewHeading()).toBeNull();
    expect(screen.queryByRole('link', { name: 'Explore planets' })).toBeNull();
    expect(screen.queryByText('Habitable zone data not loaded')).toBeNull();
  });

  it('shows while the analytics load', () => {
    analyticsApi.getAnalysis.mockReturnValue(pending());
    renderPage(<Home />);
    expect(screen.getByText('Loading ExoSignal overview…')).toBeInTheDocument();
    expect(overviewHeading()).toBeNull();
  });

  it('goes away once both have loaded', async () => {
    renderPage(<Home />);
    expect(await screen.findByRole('heading', { level: 1 })).toBeInTheDocument();
    expect(screen.queryByText('Loading ExoSignal overview…')).toBeNull();
  });

  it('does not come back when the core sources are requested again', async () => {
    const { result } = renderHook(() => useHomeData());
    await waitFor(() => expect(result.current.loading).toBe(false));
    planetsApi.getTopTargets.mockReturnValue(pending());
    analyticsApi.getAnalysis.mockReturnValue(pending());
    act(() => result.current.retry());
    await waitFor(() => expect(planetsApi.getTopTargets).toHaveBeenCalledTimes(2));
    expect(result.current.loading).toBe(false);
  });
});

describe('Home: the error screen', () => {
  it('shows when the top targets fail, with a Retry Overview button, and replaces the page', async () => {
    planetsApi.getTopTargets.mockRejectedValue(new Error('network down'));
    renderPage(<Home />);
    expect(
      await screen.findByText('Failed to load the overview: Failed to load top targets')
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry Overview' })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { level: 1 })).toBeNull();
    expect(screen.queryByTestId('new-recommendations-section')).toBeNull();
    expect(screen.queryByText('Loading ExoSignal overview…')).toBeNull();
  });

  it('shows when the analytics fail', async () => {
    analyticsApi.getAnalysis.mockRejectedValue(new Error('network down'));
    renderPage(<Home />);
    expect(
      await screen.findByText('Failed to load the overview: Failed to load analytics data')
    ).toBeInTheDocument();
    expect(screen.queryByRole('heading', { level: 1 })).toBeNull();
  });

  it('loads both sources again when Retry Overview is clicked, and shows the page', async () => {
    planetsApi.getTopTargets.mockRejectedValueOnce(new Error('network down'));
    renderPage(<Home />);
    fireEvent.click(await screen.findByRole('button', { name: 'Retry Overview' }));
    expect(
      await screen.findByRole('link', { name: /Explore 1,234\s*planets/ })
    ).toBeInTheDocument();
    expect(screen.queryByText(/Failed to load the overview/)).toBeNull();
    expect(screen.queryByRole('button', { name: 'Retry Overview' })).toBeNull();
    expect(planetsApi.getTopTargets).toHaveBeenCalledTimes(2);
    expect(analyticsApi.getAnalysis).toHaveBeenCalledTimes(2);
  });
});

describe('Home: placeholders that depend on the analytics', () => {
  it('offers a plain "Explore planets" link when the analytics have no total', async () => {
    analyticsApi.getAnalysis.mockResolvedValue({ hz_distribution: ANALYTICS.hz_distribution });
    renderPage(<Home />);
    expect(await screen.findByRole('link', { name: 'Explore planets' })).toHaveAttribute(
      'href',
      '/explorer'
    );
  });

  it('says the habitable zone data is not loaded when the analytics have none', async () => {
    analyticsApi.getAnalysis.mockResolvedValue({ total_planets: ANALYTICS.total_planets });
    renderPage(<Home />);
    expect(await screen.findByText('Habitable zone data not loaded')).toBeInTheDocument();
  });
});

describe('Home: empty data', () => {
  it('shows no target cards when there are no planets', async () => {
    planetsApi.getTopTargets.mockResolvedValue([]);
    planetsApi.getKnownTargets.mockResolvedValue([]);
    renderPage(<Home />);
    await waitFor(() => expect(planetsApi.getKnownTargets).toHaveBeenCalled());
    expect(
      screen.getByRole('heading', { name: 'New recommendations (not labelled as JWST targets)' })
    ).toBeInTheDocument();
    expect(section('golden-targets-grid').queryAllByRole('link')).toHaveLength(0);
    expect(section('unobserved-targets-grid').queryAllByRole('link')).toHaveLength(0);
  });
});
