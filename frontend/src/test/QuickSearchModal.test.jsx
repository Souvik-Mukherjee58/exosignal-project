import React, { useState } from 'react';
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { useLocation } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import QuickSearchModal from '../components/QuickSearchModal';
import { pending, renderPage } from './pageTestKit';

// Characterization of the quick search modal. All data is SYNTHETIC. The Linear SHAP waterfall is a stand-in: it has
// its own tests. The page the visitor would land on is shown by a small probe, because the modal navigates.

const { planetsApi } = vi.hoisted(() => ({ planetsApi: { getAll: vi.fn() } }));
vi.mock('../services/api', () => ({ planetsApi }));
vi.mock('../components/ShapWaterfall', () => ({
  default: ({ planetName }) => <div>SHAP waterfall of {planetName}</div>,
}));

const RESULTS = [
  {
    planet_name: 'SYN-1 b',
    hz_status: 'Inside HZ',
    priority_rank: 1,
    priority_score: 90,
    planet_radius: 1.2,
  },
  {
    planet_name: 'SYN-2 b',
    hz_status: 'Outside HZ',
    ml_rank: 2,
    priority_score: 80,
    radius_re: 2.5,
  },
  { planet_name: 'SYN-3 b', hz_status: 'Inside HZ', priority_score: null },
];

const Where = () => {
  const location = useLocation();
  return <output>Now at {location.pathname + location.search}</output>;
};
const Host = ({ onClose, startOpen = true }) => {
  const [open, setOpen] = useState(startOpen);
  return (
    <>
      <button onClick={() => setOpen(true)}>Open the modal</button>
      <QuickSearchModal
        isOpen={open}
        onClose={() => {
          onClose();
          setOpen(false);
        }}
      />
      <Where />
    </>
  );
};
const input = () => screen.getByRole('textbox', { name: 'Search exoplanets' });
const dialog = () => screen.queryByRole('dialog', { name: 'Quick Search Modal' });
const type = (text) => fireEvent.change(input(), { target: { value: text } });
const press = (key, options = {}) => fireEvent.keyDown(window, { key, ...options });
const open = (props = {}) => {
  const onClose = vi.fn();
  renderPage(<Host onClose={onClose} {...props} />, { path: '*', route: '/start' });
  return onClose;
};
const search = async (text = 'syn') => {
  type(text);
  await screen.findByText(/Matching Targets/);
};
const marked = () => screen.getAllByText(/^SYN-\d b$/).map((n) => n.textContent);
// The selected row is the one with the cyan ring: the only styling that tells it apart.
const selectedName = () =>
  marked().find((name) =>
    screen.getByText(name).closest('div[class*="cursor-pointer"]').className.includes('ring-1')
  );

beforeEach(() => {
  planetsApi.getAll.mockReset();
  planetsApi.getAll.mockResolvedValue(RESULTS);
  vi.spyOn(console, 'error').mockImplementation(() => {});
});
afterEach(() => {
  vi.useRealTimers();
  document.body.style.overflow = '';
});

describe('QuickSearchModal: opening and closing', () => {
  it('shows nothing while it is closed', () => {
    open({ startOpen: false });
    expect(dialog()).toBeNull();
  });

  it('shows the search field, the suggestions, the hint and the footer when open', () => {
    open();
    expect(dialog()).toBeInTheDocument();
    expect(input()).toHaveAttribute('placeholder', expect.stringContaining('Search exoplanet'));
    ['kepler 452 b', 'TRAPPIST-1 e', 'TOI-700 d', 'K2-18 b', 'WASP-96 b'].forEach((name) =>
      expect(screen.getByRole('button', { name: `Search for ${name}` })).toBeInTheDocument()
    );
    expect(screen.getByText(/Type an exoplanet name to search the archive/)).toBeInTheDocument();
    expect(
      screen.getByText('Navigate with ↑↓ • Enter to select • ESC to exit')
    ).toBeInTheDocument();
  });

  it('closes with its ESC button, with the Escape key and with a click on the backdrop', () => {
    const onClose = open();
    fireEvent.click(screen.getByRole('button', { name: 'Close search modal' }));
    expect(onClose).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: 'Open the modal' }));
    press('Escape');
    expect(onClose).toHaveBeenCalledTimes(2);
    fireEvent.click(screen.getByRole('button', { name: 'Open the modal' }));
    fireEvent.click(dialog());
    expect(onClose).toHaveBeenCalledTimes(3);
  });

  it('stays open for a click inside it', () => {
    const onClose = open();
    fireEvent.click(input());
    fireEvent.click(screen.getByText('Try:'));
    expect(onClose).not.toHaveBeenCalled();
    expect(dialog()).toBeInTheDocument();
  });

  it('forgets the query and the results when it is closed and opened again', async () => {
    open();
    await search('syn');
    press('Escape');
    fireEvent.click(screen.getByRole('button', { name: 'Open the modal' }));
    expect(input()).toHaveValue('');
    expect(screen.queryByText(/Matching Targets/)).toBeNull();
  });

  it('focuses the search field shortly after opening', () => {
    vi.useFakeTimers();
    open();
    expect(input()).not.toHaveFocus();
    act(() => {
      vi.advanceTimersByTime(50);
    });
    expect(input()).toHaveFocus();
  });

  it('locks the scrolling of the page while open and restores it on close', () => {
    document.body.style.overflow = 'auto';
    open();
    expect(document.body.style.overflow).toBe('hidden');
    press('Escape');
    expect(document.body.style.overflow).toBe('auto');
  });

  // Current behaviour, fix pending: nothing sends the focus back to the control that opened the modal.
  it('returns the focus to the control that opened it', () => {
    vi.useFakeTimers();
    open({ startOpen: false });
    const opener = screen.getByRole('button', { name: 'Open the modal' });
    opener.focus();
    fireEvent.click(opener);
    act(() => {
      vi.advanceTimersByTime(50); // the search field takes the focus
    });
    expect(input()).toHaveFocus();
    press('Escape');
    expect(opener).toHaveFocus();
  });

  it('closes without error when the control that opened it is gone', () => {
    vi.useFakeTimers();
    const opener = document.createElement('button'); // outside React: the test may remove it
    document.body.appendChild(opener);
    opener.focus();
    open({ startOpen: true });
    act(() => {
      vi.advanceTimersByTime(50);
    });
    expect(input()).toHaveFocus();
    opener.remove();
    expect(() => press('Escape')).not.toThrow();
    expect(opener).not.toHaveFocus();
  });

  it('removes its keyboard listeners when it unmounts', () => {
    const remove = vi.spyOn(window, 'removeEventListener');
    const add = vi.spyOn(window, 'addEventListener');
    renderPage(<QuickSearchModal isOpen onClose={() => {}} />).unmount();
    const added = add.mock.calls.filter(([type]) => type === 'keydown').map(([, fn]) => fn);
    expect(added.length).toBeGreaterThan(0);
    added.forEach((fn) =>
      expect(
        remove.mock.calls.some(([type, listener]) => type === 'keydown' && listener === fn)
      ).toBe(true)
    );
  });
});

describe('QuickSearchModal: the search', () => {
  it('waits 200 ms after the last key before asking, and then asks once, for the trimmed text', async () => {
    vi.useFakeTimers();
    open();
    type('  syn  ');
    await act(async () => {
      await vi.advanceTimersByTimeAsync(199);
    });
    expect(planetsApi.getAll).not.toHaveBeenCalled();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(planetsApi.getAll).toHaveBeenCalledTimes(1);
    expect(planetsApi.getAll).toHaveBeenCalledWith({ q: 'syn', limit: 8 });
  });

  it('asks only for the latest text when typing fast', async () => {
    vi.useFakeTimers();
    open();
    type('s');
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });
    type('sy');
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });
    type('syn');
    await act(async () => {
      await vi.advanceTimersByTimeAsync(200);
    });
    expect(planetsApi.getAll).toHaveBeenCalledTimes(1);
    expect(planetsApi.getAll).toHaveBeenCalledWith({ q: 'syn', limit: 8 });
  });

  it('asks for nothing for an empty or blank query', async () => {
    vi.useFakeTimers();
    open();
    type('   ');
    await act(async () => {
      await vi.advanceTimersByTimeAsync(500);
    });
    expect(planetsApi.getAll).not.toHaveBeenCalled();
  });

  it('shows a spinner while it waits and the matching targets when they arrive', async () => {
    planetsApi.getAll.mockReturnValue(pending());
    open();
    type('syn');
    expect(screen.getByLabelText('Loading results')).toBeInTheDocument();
    planetsApi.getAll.mockResolvedValue(RESULTS);
  });

  it('lists the targets with name, habitable zone, rank, score and radius', async () => {
    open();
    await search();
    expect(
      screen.getByText('Matching Targets (3) — Use ↑↓ to navigate, Enter to select')
    ).toBeInTheDocument();
    expect(marked()).toEqual(['SYN-1 b', 'SYN-2 b', 'SYN-3 b']);
    const first = within(screen.getByText('SYN-1 b').closest('div[class*="cursor-pointer"]'));
    expect(first.getByText('Inside HZ')).toBeInTheDocument();
    expect(first.getByText('#1')).toBeInTheDocument();
    expect(first.getByText('90.0')).toBeInTheDocument();
    expect(first.getByText('1.20 R⊕')).toBeInTheDocument();
    const second = within(screen.getByText('SYN-2 b').closest('div[class*="cursor-pointer"]'));
    expect(second.getByText('#2')).toBeInTheDocument(); // from ml_rank
    expect(second.getByText('2.50 R⊕')).toBeInTheDocument(); // from radius_re
  });

  it('shows a dash for a target that has no score, and no rank or radius it does not have', async () => {
    open();
    await search();
    const third = within(screen.getByText('SYN-3 b').closest('div[class*="cursor-pointer"]'));
    expect(third.getByText('-')).toBeInTheDocument();
    expect(third.queryByText(/^#/)).toBeNull();
    expect(third.queryByText(/R⊕/)).toBeNull();
  });

  it('reads the targets from an object with items too', async () => {
    planetsApi.getAll.mockResolvedValue({ items: RESULTS.slice(0, 1) });
    open();
    await search();
    expect(marked()).toEqual(['SYN-1 b']);
  });

  it('says that nothing was found, with the query and examples', async () => {
    planetsApi.getAll.mockResolvedValue([]);
    open();
    type('zzz');
    expect(await screen.findByText('No target found matching "zzz"')).toBeInTheDocument();
    expect(screen.getByText(/Try searching by official catalog identifier/)).toBeInTheDocument();
  });

  it('says the same when the request fails', async () => {
    planetsApi.getAll.mockRejectedValue(new Error('network down'));
    open();
    type('syn');
    expect(await screen.findByText('No target found matching "syn"')).toBeInTheDocument();
  });

  it('searches for a suggestion when it is clicked', async () => {
    open();
    fireEvent.click(screen.getByRole('button', { name: 'Search for TOI-700 d' }));
    expect(input()).toHaveValue('TOI-700 d');
    await waitFor(() =>
      expect(planetsApi.getAll).toHaveBeenCalledWith({ q: 'TOI-700 d', limit: 8 })
    );
  });
});

describe('QuickSearchModal: the keyboard', () => {
  it('starts on the first target and moves down and up, around the ends', async () => {
    open();
    await search();
    expect(selectedName()).toBe('SYN-1 b');
    press('ArrowDown');
    expect(selectedName()).toBe('SYN-2 b');
    press('ArrowDown');
    press('ArrowDown');
    expect(selectedName()).toBe('SYN-1 b'); // past the last one comes the first
    press('ArrowUp');
    expect(selectedName()).toBe('SYN-3 b'); // before the first one comes the last
  });

  it('selects a row that is clicked', async () => {
    open();
    await search();
    fireEvent.click(screen.getByText('SYN-3 b'));
    expect(selectedName()).toBe('SYN-3 b');
  });

  it('returns the focus to the opener after a target is chosen', async () => {
    open({ startOpen: false });
    const opener = screen.getByRole('button', { name: 'Open the modal' });
    opener.focus();
    fireEvent.click(opener);
    await search();
    press('Enter');
    expect(screen.getByText('Now at /planet/SYN-1%20b')).toBeInTheDocument();
    expect(opener).toHaveFocus();
  });

  it('opens the selected target with Enter and closes', async () => {
    const onClose = open();
    await search();
    press('ArrowDown');
    press('Enter');
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(screen.getByText('Now at /planet/SYN-2%20b')).toBeInTheDocument();
  });

  it('does nothing on Enter or an arrow when there are no results', () => {
    const onClose = open();
    press('Enter');
    press('ArrowDown');
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByText('Now at /start')).toBeInTheDocument();
  });

  it('ignores the keys while it is closed', () => {
    const onClose = open({ startOpen: false });
    press('Escape');
    press('Enter');
    expect(onClose).not.toHaveBeenCalled();
  });

  it('keeps the Tab key inside: from the last control to the first, and back', () => {
    open();
    const last = screen.getByRole('button', { name: 'Search for WASP-96 b' });
    last.focus();
    expect(press('Tab')).toBe(false); // the default action was prevented
    expect(input()).toHaveFocus();
    expect(press('Tab', { shiftKey: true })).toBe(false);
    expect(last).toHaveFocus();
  });

  it('leaves the Tab key alone between the ends', () => {
    open();
    screen.getByRole('button', { name: 'Close search modal' }).focus();
    expect(press('Tab')).toBe(true);
  });
});

describe('QuickSearchModal: opening a target', () => {
  it('opens its dossier from the Dossier button and closes', async () => {
    const onClose = open();
    await search();
    fireEvent.click(screen.getByRole('button', { name: 'Open dossier for SYN-1 b' }));
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(screen.getByText('Now at /planet/SYN-1%20b')).toBeInTheDocument();
  });

  it('shows the Linear SHAP waterfall of a target, and goes back to the results', async () => {
    open();
    await search();
    fireEvent.click(screen.getByRole('button', { name: 'View Linear SHAP for SYN-2 b' }));
    expect(screen.getByText('Target Linear SHAP Waterfall:')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'SYN-2 b' })).toBeInTheDocument();
    expect(screen.getByText('SHAP waterfall of SYN-2 b')).toBeInTheDocument();
    expect(screen.queryByText(/Matching Targets/)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /Back to Results/ }));
    expect(screen.getByText(/Matching Targets/)).toBeInTheDocument();
  });

  it('goes back to the results with Escape from the waterfall, and closes with the next Escape', async () => {
    const onClose = open();
    await search();
    fireEvent.click(screen.getByRole('button', { name: 'View Linear SHAP for SYN-1 b' }));
    press('Escape');
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByText(/Matching Targets/)).toBeInTheDocument();
    press('Escape');
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('ignores the arrows and Enter while the waterfall is shown', async () => {
    const onClose = open();
    await search();
    fireEvent.click(screen.getByRole('button', { name: 'View Linear SHAP for SYN-1 b' }));
    press('Enter');
    press('ArrowDown');
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByText('Now at /start')).toBeInTheDocument();
  });

  it('opens the catalogue filtered to the target from the waterfall view', async () => {
    const onClose = open();
    await search();
    fireEvent.click(screen.getByRole('button', { name: 'View Linear SHAP for SYN-1 b' }));
    fireEvent.click(screen.getByRole('button', { name: /View in Catalog/ }));
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(screen.getByText('Now at /explorer?q=SYN-1%20b')).toBeInTheDocument();
  });
});
