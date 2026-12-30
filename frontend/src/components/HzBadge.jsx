import React from 'react';
import {
  EXTRAPOLATED_NOTE,
  OUTSIDE_MODEL_RANGE,
  hzStatusNote,
  isExtrapolatedPosition,
} from '../utils/hzStatus';

/** Habitable-zone position of a planet's orbit (an orbital distance range; it says nothing about surface conditions). */
const TONES = {
  'Inside HZ': 'bg-emerald-500/20 text-emerald-400 border-emerald-500/40',
  'Near HZ': 'bg-amber-500/20 text-amber-300 border-amber-500/40',
  [OUTSIDE_MODEL_RANGE]: 'bg-violet-500/20 text-violet-300 border-violet-500/40',
};
const OTHER_TONE = 'bg-slate-700/30 text-slate-400 border-slate-600/30';

// Tailwind resolves conflicting utilities by stylesheet order, not class order, so sizes are fixed sets.
const SIZES = {
  sm: 'px-2 py-0.5 text-[10px]',
  md: 'px-2 py-0.5 text-[11px]',
  lg: 'px-2.5 py-1 text-xs',
};

export const hzBadgeTone = (status) => TONES[status] || OTHER_TONE;

/** The mark next to a position that rests on an extrapolation; nothing for any other status. */
export const HzExtrapolatedBadge = ({ status, extrapolated }) =>
  isExtrapolatedPosition(status, extrapolated) ? (
    <span
      title={EXTRAPOLATED_NOTE}
      className="inline-block whitespace-nowrap rounded-full border border-dashed border-violet-500/50 px-2 py-0.5 text-[10px] text-violet-300"
    >
      extrapolated
    </span>
  ) : null;

/**
 * The badge for a planet's habitable-zone status: one colour per status everywhere in the app.
 * A status that needs an explanation carries it as a tooltip; pages with room for it also show <HzStatusNote>.
 * `className` adds layout or font classes only (for example `font-mono`, `shrink-0`), never sizes or colours.
 */
const HzBadge = ({
  status,
  extrapolated,
  fallback = 'Insufficient data',
  size = 'sm',
  className = '',
}) => {
  const badge = (layout) => (
    <span
      title={hzStatusNote(status, extrapolated)}
      className={`inline-block whitespace-nowrap rounded-full font-bold border ${
        SIZES[size] || SIZES.sm
      } ${hzBadgeTone(status)} ${layout}`.trim()}
    >
      {status || fallback}
    </span>
  );
  if (!isExtrapolatedPosition(status, extrapolated)) return badge(className);
  return (
    <span className={`inline-flex flex-wrap items-center gap-1 ${className}`.trim()}>
      {badge('')}
      <HzExtrapolatedBadge status={status} extrapolated={extrapolated} />
    </span>
  );
};

/** The explanation of a status in full, or nothing when the status explains itself. */
export const HzStatusNote = ({ status, extrapolated, className = '' }) => {
  const note = hzStatusNote(status, extrapolated);
  return note ? (
    <p className={`text-xs font-mono text-violet-300 ${className}`.trim()}>{note}</p>
  ) : null;
};

export default HzBadge;
