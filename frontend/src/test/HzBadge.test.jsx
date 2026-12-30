import React from 'react';
import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import HzBadge, { HzStatusNote, hzBadgeTone } from '../components/HzBadge';
import { EXTRAPOLATED_NOTE, OUTSIDE_MODEL_RANGE_NOTE } from '../utils/hzStatus';

// One badge for the habitable-zone status (audit finding F-13): nine copies had drifted apart in colour and text.
describe('HzBadge', () => {
  it('gives each status one colour', () => {
    expect(hzBadgeTone('Inside HZ')).toContain('emerald');
    expect(hzBadgeTone('Near HZ')).toContain('amber');
    for (const other of ['Outside HZ', 'Insufficient data', undefined, 'something new']) {
      expect(hzBadgeTone(other)).toContain('slate');
    }
  });

  it('shows the status, or the fallback when there is none', () => {
    const { rerender } = render(<HzBadge status="Near HZ" />);
    expect(screen.getByText('Near HZ')).toBeInTheDocument();
    rerender(<HzBadge status={null} />);
    expect(screen.getByText('Insufficient data')).toBeInTheDocument();
    rerender(<HzBadge status="" fallback="Unknown" />);
    expect(screen.getByText('Unknown')).toBeInTheDocument();
  });

  it('uses exactly one size and adds layout classes', () => {
    render(<HzBadge status="Inside HZ" size="lg" className="font-mono" />);
    const badge = screen.getByText('Inside HZ');
    expect(badge.className).toContain('text-xs');
    expect(badge.className).not.toContain('text-[10px]');
    expect(badge.className).toContain('font-mono');
  });

  it('falls back to the small size for an unknown size', () => {
    render(<HzBadge status="Inside HZ" size="huge" />);
    expect(screen.getByText('Inside HZ').className).toContain('text-[10px]');
  });

  it('gives a star outside the model range its own colour and an explanation', () => {
    expect(hzBadgeTone('Outside model range')).toContain('violet');
    const { container } = render(
      <>
        <HzBadge status="Outside model range" />
        <HzStatusNote status="Outside model range" />
      </>
    );
    expect(screen.getByText('Outside model range')).toHaveAttribute(
      'title',
      OUTSIDE_MODEL_RANGE_NOTE
    );
    expect(container).toHaveTextContent('2600–7200 K');
  });

  it('marks a position that rests on an extrapolation and explains the mark', () => {
    for (const status of ['Inside HZ', 'Near HZ', 'Outside HZ']) {
      const { container, unmount } = render(
        <>
          <HzBadge status={status} extrapolated className="font-mono" />
          <HzStatusNote status={status} extrapolated />
        </>
      );
      expect(screen.getByText(status)).toHaveAttribute('title', EXTRAPOLATED_NOTE);
      expect(screen.getByText('extrapolated')).toHaveAttribute('title', EXTRAPOLATED_NOTE);
      expect(container.firstChild.className).toContain('font-mono');
      expect(screen.getByText(EXTRAPOLATED_NOTE)).toBeInTheDocument();
      unmount();
    }
    expect(EXTRAPOLATED_NOTE).toContain('does not show that it is correct');
  });

  it('shows no such mark without a position or without the flag', () => {
    render(
      <>
        <HzBadge status="Insufficient data" extrapolated />
        <HzBadge status="Outside model range" extrapolated />
        <HzBadge status="Inside HZ" extrapolated={false} />
        <HzBadge status="Near HZ" extrapolated={null} />
      </>
    );
    expect(screen.queryByText('extrapolated')).toBeNull();
  });

  it('explains no other status', () => {
    for (const status of ['Inside HZ', 'Near HZ', 'Outside HZ', 'Insufficient data', undefined]) {
      const { container, unmount } = render(
        <>
          <HzBadge status={status} />
          <HzStatusNote status={status} />
        </>
      );
      expect(container.querySelector('[title], p')).toBeNull();
      unmount();
    }
  });
});
