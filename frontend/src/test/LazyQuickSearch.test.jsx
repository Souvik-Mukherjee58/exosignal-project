import React from 'react';
import { fireEvent, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import Navbar from '../components/Navbar';
import { renderPage } from './pageTestKit';

// The quick search chunk cannot be downloaded: opening search explains it, the navigation keeps working.
const { healthApi } = vi.hoisted(() => ({
  healthApi: { check: vi.fn(() => new Promise(() => {})) },
}));
vi.mock('../services/api', () => ({ healthApi }));
vi.mock('../components/QuickSearchModal', () => {
  throw new TypeError('Failed to fetch dynamically imported module: QuickSearchModal.js');
});
vi.spyOn(console, 'error').mockImplementation(() => {});

describe('quick search when its code fails to load', () => {
  it('says so instead of failing silently, and the navigation stays', async () => {
    renderPage(<Navbar />, { path: '*', route: '/' });
    fireEvent.keyDown(window, { key: 'k', ctrlKey: true });
    expect(await screen.findByText('Quick search could not be loaded.')).toBeInTheDocument();
    expect(screen.getByRole('navigation', { name: 'Main Navigation' })).toBeInTheDocument();
  });
});
