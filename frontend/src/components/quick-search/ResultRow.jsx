import React from 'react';
import HzBadge from '../HzBadge';
import { formatPriority, getIneligibleTooltip } from '../../utils/formatters';

/** One matching target: its facts and its two actions. */
const ResultRow = ({ planet, isSelected, onSelect, onShap, onDossier }) => (
  <div
    onClick={onSelect}
    className={`flex flex-wrap items-center justify-between gap-2 p-3 rounded-xl transition-all cursor-pointer ${
      isSelected
        ? 'bg-space-inset border-2 border-exosignal-cyan shadow-neon-cyan ring-1 ring-exosignal-cyan'
        : 'bg-space-inset border border-exosignal-cyan/20 hover:border-exosignal-cyan/50 hover:bg-space-inset'
    }`}
  >
    <div className="space-y-1">
      <div className="flex items-center space-x-2">
        <span className="font-orbitron normal-case font-bold text-sm text-white">
          {planet.planet_name}
        </span>
        <HzBadge
          status={planet.hz_status}
          extrapolated={planet.hz_extrapolated}
          fallback="Unknown"
          className="font-mono"
        />
      </div>
      <div className="text-xs font-mono text-exosignal-text-muted flex flex-wrap items-center gap-x-3">
        {(planet.priority_rank ?? planet.ml_rank) && (
          <span>
            Rank:{' '}
            <strong className="text-exosignal-cyan">
              #{planet.priority_rank ?? planet.ml_rank}
            </strong>
          </span>
        )}
        <span>
          Score:{' '}
          {planet.priority_score != null ? (
            <strong className="text-amber-300">{formatPriority(planet.priority_score)}</strong>
          ) : (
            <span className="text-slate-400 cursor-help" title={getIneligibleTooltip(planet)}>
              -
            </span>
          )}
        </span>
        {(planet.planet_radius ?? planet.radius_re) && (
          <span>
            R: <strong>{Number(planet.planet_radius ?? planet.radius_re).toFixed(2)} R⊕</strong>
          </span>
        )}
      </div>
    </div>

    <div className="flex items-center space-x-2">
      <button
        type="button"
        aria-label={`View Linear SHAP for ${planet.planet_name}`}
        onClick={(e) => {
          e.stopPropagation();
          onShap();
        }}
        className="px-3 py-1.5 rounded-lg bg-purple-500/20 hover:bg-purple-500/30 text-purple-300 border border-purple-500/40 text-xs font-mono flex items-center space-x-1.5 transition-colors shadow-[0_0_10px_rgba(168,85,247,0.2)]"
      >
        <span>🌲</span>
        <span>Linear SHAP</span>
      </button>
      <button
        type="button"
        aria-label={`Open dossier for ${planet.planet_name}`}
        onClick={(e) => {
          e.stopPropagation();
          onDossier();
        }}
        className="px-3 py-1.5 rounded-lg bg-exosignal-cyan/15 hover:bg-exosignal-cyan/25 text-exosignal-cyan border border-exosignal-cyan/30 text-xs font-mono transition-colors"
      >
        Dossier
      </button>
    </div>
  </div>
);

export default ResultRow;
