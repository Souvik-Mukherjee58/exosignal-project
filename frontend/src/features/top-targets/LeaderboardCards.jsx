import React from 'react';
import { Link } from 'react-router-dom';
import HzBadge from '../../components/HzBadge';
import {
  formatRadius,
  formatPeriod,
  formatPriority,
  formatRawScore,
  getCleanHostStar,
} from '../../utils/formatters';
import { renderKemptonThreshold } from './renderKemptonThreshold';

/** The leaderboard as cards on small screens. */
const LeaderboardCards = ({
  activePlanets,
  activeTab,
  includeObserved,
  isFavorite,
  toggleFavorite,
}) => (
  <ol className="md:hidden divide-y divide-exosignal-cyan/10">
    {activePlanets.map((planet, index) => {
      const pRank =
        activeTab === 'validation'
          ? planet.oof_ml_rank ?? index + 1
          : includeObserved
            ? planet.priority_rank ?? index + 1
            : planet.unobserved_rank ?? planet.priority_rank ?? index + 1;
      const currentScore =
        activeTab === 'validation'
          ? planet.oof_priority_score ?? planet.priority_score
          : planet.priority_score ?? planet.ml_priority_score;
      const isFav = isFavorite(planet.planet_name);
      return (
        <li key={planet.planet_name} className="px-4 py-3 space-y-1">
          <div className="flex items-center justify-between gap-2 text-xs">
            <span className="font-mono min-w-0 truncate">
              <span className="font-bold text-amber-400">#{pRank}</span>
              <span className="text-exosignal-text-muted"> · {getCleanHostStar(planet)}</span>
            </span>
            <HzBadge
              status={planet.hz_status}
              extrapolated={planet.hz_extrapolated}
              size="md"
              className="shrink-0"
            />
          </div>
          <div className="flex items-center justify-between gap-2">
            <Link
              to={`/planet/${encodeURIComponent(planet.planet_name)}`}
              className="min-w-0 font-mono font-bold text-white hover:text-exosignal-cyan break-words"
            >
              {planet.planet_name}
            </Link>
            <div className="flex shrink-0 items-center gap-2">
              <button
                type="button"
                onClick={() => toggleFavorite(planet)}
                aria-label={
                  isFav
                    ? `Remove ${planet.planet_name} from the watchlist`
                    : `Add ${planet.planet_name} to the watchlist`
                }
                className="w-8 h-8 text-lg leading-none"
              >
                {isFav ? '★' : '☆'}
              </button>
              <Link
                to={`/planet/${encodeURIComponent(planet.planet_name)}`}
                className="whitespace-nowrap px-2.5 py-1.5 rounded bg-exosignal-cyan/10 text-exosignal-cyan border border-exosignal-cyan/30 text-xs"
              >
                Why this rank
              </Link>
            </div>
          </div>
          <div className="text-xs">
            <span
              className="font-bold text-cyan-300"
              title={`Raw score: ${formatRawScore(currentScore)}`}
            >
              {planet.percentile_rank_string || 'Percentile not available'}
            </span>
            <span className="font-mono text-exosignal-text-muted">
              {' '}
              · Score {formatPriority(currentScore)}
            </span>
          </div>
          <div className="text-xs text-exosignal-text-secondary">
            TSM{' '}
            <span className="font-mono text-amber-300">
              {planet.tsm != null ? planet.tsm.toFixed(1) : '—'}
            </span>{' '}
            (cutoff {renderKemptonThreshold(planet)}) ·{' '}
            <span className="font-mono text-white">{formatRadius(planet.planet_radius)}</span> ·{' '}
            <span className="font-mono text-white">{formatPeriod(planet.orbital_period)}</span>
          </div>
        </li>
      );
    })}
  </ol>
);

export default LeaderboardCards;
