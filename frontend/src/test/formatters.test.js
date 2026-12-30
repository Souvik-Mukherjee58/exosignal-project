import { describe, it, expect } from 'vitest';
import {
  formatNumber,
  formatRadius,
  formatMass,
  formatDistance,
  formatPriority,
  formatRawScore,
  getHZColor,
  getHZText,
  getIneligibleTooltip,
} from '../utils/formatters';

describe('formatters', () => {
  describe('formatNumber', () => {
    it('formats numbers with given decimal places', () => {
      expect(formatNumber(3.14159, 2)).toBe('3.14');
      expect(formatNumber(3.14159, 0)).toBe('3');
    });

    it('handles null, undefined, and NaN gracefully', () => {
      expect(formatNumber(null)).toBe('—');
      expect(formatNumber(undefined)).toBe('—');
      expect(formatNumber(NaN)).toBe('—');
    });
  });

  describe('formatRadius and formatMass', () => {
    it('formats radius with Earth radius unit', () => {
      expect(formatRadius(1.23)).toBe('1.23 R⊕');
      expect(formatRadius(null)).toBe('— R⊕');
    });

    it('formats mass with Earth mass unit', () => {
      expect(formatMass(5.67)).toBe('5.67 M⊕');
    });
  });

  describe('formatDistance', () => {
    it('treats the API value as parsecs and also shows light-years', () => {
      expect(formatDistance(12.43)).toBe('12.4 pc (40.5 ly)'); // TRAPPIST-1
      expect(formatDistance(null)).toBe('—');
    });
  });

  describe('formatPriority', () => {
    it('formats priority to 1 decimal place and never rounds to 100.0', () => {
      expect(formatPriority(84.37)).toBe('84.4');
      expect(formatPriority(99.98)).toBe('99.9');
      expect(formatPriority(100.0)).toBe('99.9');
      expect(formatPriority(null)).toBe('—');
    });
  });

  describe('formatRawScore', () => {
    it('formats raw score with exactly 4 decimal places for tooltips', () => {
      expect(formatRawScore(99.9842)).toBe('99.9842');
      expect(formatRawScore(84.3)).toBe('84.3000');
      expect(formatRawScore(null)).toBe('—');
    });
  });

  describe('getIneligibleTooltip', () => {
    it('formats ineligible tooltip using exclusion reason', () => {
      expect(getIneligibleTooltip({ exclusion_reason: 'Non-transiting geometry' })).toBe(
        'not eligible: Non-transiting geometry'
      );
      expect(getIneligibleTooltip({})).toBe('not eligible: non-transiting or missing parameter');
      expect(getIneligibleTooltip(null)).toBe('not eligible: non-transiting or missing parameter');
    });
  });

  describe('getHZColor and getHZText', () => {
    it('maps HZ statuses to appropriate badge classes', () => {
      expect(getHZColor('Inside HZ')).toBe('bg-emerald-500');
      expect(getHZColor('Near HZ')).toBe('bg-yellow-500');
      expect(getHZColor('Outside HZ')).toBe('bg-gray-400');
      expect(getHZColor('Insufficient data')).toBe('bg-gray-400');
      expect(getHZColor('Outside model range')).toBe('bg-violet-400');
      expect(getHZColor('Unknown')).toBe('bg-gray-400');
    });

    it('returns valid display text for HZ status', () => {
      expect(getHZText('Inside HZ')).toBe('Inside HZ');
      expect(getHZText('')).toBe('Insufficient data');
      expect(getHZText(null)).toBe('Insufficient data');
    });
  });
});
