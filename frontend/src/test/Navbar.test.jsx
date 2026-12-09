import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import Navbar from '../components/Navbar';
import { FavoritesProvider } from '../context/FavoritesContext';
import { renderPage } from './pageTestKit';

// Characterization of the Navbar. The quick search modal is replaced by a stand-in that shows whether it is open: the
// modal has its own tests. The desktop and the mobile parts are both in the DOM (the breakpoints are CSS), so the
// tests reach each through its own landmark or button. All data is SYNTHETIC.

const { healthApi } = vi.hoisted(() => ({ healthApi: { check: vi.fn() } }));
vi.mock('../services/api', () => ({ healthApi }));
vi.mock('../components/QuickSearchModal', () => ({
  default: ({ isOpen, onClose }) =>
    isOpen ? (
      <div>
        Quick search is open <button onClick={onClose}>close the stand-in</button>
      </div>
    ) : null,
}));

const NAV = [
  ['Home', '/'],
  ['Explorer', '/explorer'],
  ['Top Targets', '/top-targets'],
  ['Compare', '/compare'],
  ['Analytics', '/analytics'],
  ['Model Registry', '/registry'],
  ['Methodology', '/methodology'],
];
const renderAt = (route) => renderPage(<Navbar />, { path: '*', route });
const desktopNav = () => within(screen.getByRole('navigation', { name: 'Main Navigation' }));
const openMenu = () =>
  fireEvent.click(screen.getByRole('button', { name: 'Open navigation menu' }));
// The drawer is the container of the watchlist link that starts with a star.
const drawer = () =>
  within(screen.getByRole('link', { name: /^★ Watchlist \(\d+\)/ }).parentElement);
const stand = () => screen.queryByText(/Quick search is open/);
// The modal's code is a lazy chunk: the first open renders it asynchronously.
const opened = () => screen.findByText(/Quick search is open/);

beforeEach(() => {
  healthApi.check.mockReset();
  healthApi.check.mockResolvedValue({ status: 'ok', artifact_version: 'syn-v2' });
});

describe('Navbar: the API status below the desktop width', () => {
  // The desktop chip is hidden below the xl breakpoint, so the mobile drawer must show the status too.
  const openDrawer = () => {
    fireEvent.click(screen.getByRole('button', { name: 'Open navigation menu' }));
    return within(screen.getByRole('link', { name: /^★ Watchlist \(0\)/ }).parentElement);
  };

  it('shows "API online" in the mobile drawer when the API answers', async () => {
    renderPage(<Navbar />);
    const drawer = openDrawer();
    await waitFor(() => expect(drawer.getByText('API online')).toBeInTheDocument());
  });

  it('shows "API unknown" in the mobile drawer when the API does not answer', async () => {
    healthApi.check.mockRejectedValue(new Error('network down'));
    renderPage(<Navbar />);
    const drawer = openDrawer();
    await waitFor(() => expect(healthApi.check).toHaveBeenCalled());
    expect(drawer.getByText('API unknown')).toBeInTheDocument();
  });
});

describe('Navbar: links and the active page', () => {
  it('links to every page from the main navigation', () => {
    renderAt('/');
    NAV.forEach(([label, path]) =>
      expect(desktopNav().getByRole('link', { name: label })).toHaveAttribute('href', path)
    );
    expect(screen.getByRole('link', { name: /EXOSIGNAL/ })).toHaveAttribute('href', '/');
  });

  // The page being shown is marked by its styling only: the links carry no aria-current.
  it('marks the link of the current page, and only that one', () => {
    renderAt('/explorer');
    expect(desktopNav().getByRole('link', { name: 'Explorer' })).toHaveClass(
      'bg-exosignal-cyan/15'
    );
    NAV.filter(([label]) => label !== 'Explorer').forEach(([label]) =>
      expect(desktopNav().getByRole('link', { name: label })).not.toHaveClass(
        'bg-exosignal-cyan/15'
      )
    );
  });

  it('marks nothing for a page that is not in the navigation', () => {
    renderAt('/favorites');
    NAV.forEach(([label]) =>
      expect(desktopNav().getByRole('link', { name: label })).not.toHaveClass(
        'bg-exosignal-cyan/15'
      )
    );
  });

  it('tells assistive technology which link is the current page, and only that one', () => {
    renderAt('/explorer');
    expect(desktopNav().getByRole('link', { name: 'Explorer' })).toHaveAttribute(
      'aria-current',
      'page'
    );
    NAV.filter(([label]) => label !== 'Explorer').forEach(([label]) =>
      expect(desktopNav().getByRole('link', { name: label })).not.toHaveAttribute('aria-current')
    );
  });

  it('sets aria-current on no link for a page outside the navigation, nested pages included', () => {
    ['/favorites', '/planet/SYN-1%20b'].forEach((path) => {
      const { unmount } = renderAt(path);
      NAV.forEach(([label]) =>
        expect(desktopNav().getByRole('link', { name: label })).not.toHaveAttribute('aria-current')
      );
      unmount();
    });
  });
});

describe('Navbar: the watchlist', () => {
  const renderWith = (saved) => {
    localStorage.setItem('exosignal_favorites', JSON.stringify(saved));
    return render(
      <FavoritesProvider>
        <MemoryRouter>
          <Navbar />
        </MemoryRouter>
      </FavoritesProvider>
    );
  };

  it('counts the saved targets and links to the watchlist', () => {
    renderWith([{ planet_name: 'SYN-1 b' }, { planet_name: 'SYN-2 b' }]);
    expect(
      screen.getByRole('link', { name: 'Saved Watchlist Targets, 2 targets' })
    ).toHaveAttribute('href', '/favorites');
    expect(screen.getByRole('link', { name: 'Watchlist with 2 items' })).toBeInTheDocument();
  });

  it('shows no count when nothing is saved', () => {
    renderWith([]);
    expect(
      screen.getByRole('link', { name: 'Saved Watchlist Targets, 0 targets' })
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Watchlist with 0 items' })).toBeInTheDocument();
  });
});

describe('Navbar: the mobile menu', () => {
  it('is closed at first', () => {
    renderAt('/');
    expect(screen.getByRole('button', { name: 'Open navigation menu' })).toHaveAttribute(
      'aria-expanded',
      'false'
    );
    expect(screen.queryByRole('link', { name: /Watchlist \(0\)/ })).toBeNull();
  });

  it('opens with every page and the watchlist, and closes with its button', () => {
    renderAt('/');
    openMenu();
    expect(screen.getByRole('button', { name: 'Close navigation menu' })).toHaveAttribute(
      'aria-expanded',
      'true'
    );
    NAV.forEach(([label, path]) =>
      expect(drawer().getByRole('link', { name: new RegExp(`${label}$`) })).toHaveAttribute(
        'href',
        path
      )
    );
    expect(drawer().getByRole('link', { name: /Watchlist \(0\)/ })).toHaveAttribute(
      'href',
      '/favorites'
    );
    fireEvent.click(screen.getByRole('button', { name: 'Close navigation menu' }));
    expect(screen.queryByRole('link', { name: /Watchlist \(0\)/ })).toBeNull();
  });

  it('marks the current page in the drawer', () => {
    renderAt('/analytics');
    openMenu();
    expect(drawer().getByRole('link', { name: /Analytics$/ })).toHaveClass('text-exosignal-cyan');
    expect(drawer().getByRole('link', { name: /Compare$/ })).not.toHaveClass('text-exosignal-cyan');
  });

  it('sets aria-current="page" on the current page in the drawer, and only there', () => {
    renderAt('/analytics');
    openMenu();
    expect(drawer().getByRole('link', { name: /Analytics$/ })).toHaveAttribute(
      'aria-current',
      'page'
    );
    NAV.filter(([label]) => label !== 'Analytics').forEach(([label]) =>
      expect(drawer().getByRole('link', { name: new RegExp(`${label}$`) })).not.toHaveAttribute(
        'aria-current'
      )
    );
  });

  it('closes when a page is chosen', () => {
    renderAt('/');
    openMenu();
    fireEvent.click(drawer().getByRole('link', { name: /Methodology$/ }));
    expect(screen.getByRole('button', { name: 'Open navigation menu' })).toBeInTheDocument();
  });
});

describe('Navbar: quick search', () => {
  it('opens from the search button of the mobile bar and closes again', async () => {
    renderAt('/');
    expect(stand()).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Quick Search Targets' }));
    expect(await opened()).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'close the stand-in' }));
    expect(stand()).toBeNull();
  });

  it('opens from the desktop search button', async () => {
    renderAt('/');
    fireEvent.click(screen.getByRole('button', { name: /^Search Ctrl\+K/ }));
    expect(await opened()).toBeInTheDocument();
  });

  it('opens with Ctrl+K and with Cmd+K', async () => {
    renderAt('/');
    fireEvent.keyDown(window, { key: 'k', ctrlKey: true });
    expect(await opened()).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'close the stand-in' }));
    fireEvent.keyDown(window, { key: 'K', metaKey: true });
    expect(await opened()).toBeInTheDocument();
  });

  it('opens with the slash key', async () => {
    renderAt('/');
    fireEvent.keyDown(window, { key: '/' });
    expect(await opened()).toBeInTheDocument();
  });

  it('ignores other keys', () => {
    renderAt('/');
    fireEvent.keyDown(window, { key: 'k' });
    fireEvent.keyDown(window, { key: 'a', ctrlKey: true });
    expect(stand()).toBeNull();
  });

  it('does not open from a slash or Ctrl+K typed into a text field', () => {
    renderAt('/');
    const field = document.createElement('input');
    document.body.appendChild(field);
    field.focus();
    fireEvent.keyDown(field, { key: '/', bubbles: true });
    fireEvent.keyDown(field, { key: 'k', ctrlKey: true, bubbles: true });
    expect(stand()).toBeNull();
    field.remove();
  });

  it('removes its keyboard shortcut when it unmounts', () => {
    const { unmount } = renderAt('/');
    unmount();
    fireEvent.keyDown(window, { key: '/' });
    expect(stand()).toBeNull();
  });
});

describe('Navbar: the API status in the desktop group', () => {
  it('says "API online" when the health check answers', async () => {
    renderAt('/');
    expect(await screen.findAllByText('API online')).toHaveLength(1);
  });

  it('says "API unknown" until it answers, and when it fails', async () => {
    healthApi.check.mockRejectedValue(new Error('network down'));
    renderAt('/');
    await waitFor(() => expect(healthApi.check).toHaveBeenCalled());
    expect(screen.getAllByText('API unknown')).toHaveLength(1);
  });
});
