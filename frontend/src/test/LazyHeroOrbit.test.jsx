import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import HeroSection from '../features/home/HeroSection';

// The orbit animation's chunk cannot be downloaded: the hero keeps its heading and links and explains the gap.
// SYNTHETIC TEST DATA: the stats below are made up.
vi.mock('../components/PlanetOrbitCanvas', () => {
  throw new TypeError('Failed to fetch dynamically imported module: PlanetOrbitCanvas.js');
});
vi.spyOn(console, 'error').mockImplementation(() => {});

const STATS = { total_planets: 12, eligible_planets: 7 };

describe('the hero when its orbit animation fails to load', () => {
  it('keeps the heading and offers to try again', async () => {
    render(
      <MemoryRouter>
        <HeroSection stats={STATS} />
      </MemoryRouter>
    );
    expect(await screen.findByText('The orbit animation could not be loaded.')).toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 1 })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('The orbit animation could not be loaded.')).toBeInTheDocument();
  });
});
