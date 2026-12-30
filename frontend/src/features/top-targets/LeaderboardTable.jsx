import React from 'react';
import { Link } from 'react-router-dom';
import HzBadge from '../../components/HzBadge';
import {
  formatDistance,
  formatRadius,
  formatPeriod,
  formatPriority,
  formatRawScore,
  getCleanHostStar,
} from '../../utils/formatters';
import { renderKemptonThreshold } from './renderKemptonThreshold';

/** The leaderboard table for larger screens. */
const LeaderboardTable = ({
  activePlanets,
  activeTab,
  includeObserved,
  isFavorite,
  toggleFavorite,
}) => (
  <div className="hidden md:block overflow-x-auto">
    <table className="w-full text-xs font-mono">
      <thead>
        <tr className="border-b border-exosignal-cyan/20 bg-space-inset text-exosignal-text-muted text-left">
          <th className="py-3.5 px-4">{activeTab === 'validation' ? 'OOF Rank' : 'Rank'}</th>
          <th className="py-3.5 px-4">Planet Name</th>
          <th className="py-3.5 px-4">Percentile Rank</th>
          <th className="py-3.5 px-4">TSM / Kempton Threshold</th>
          <th className="py-3.5 px-4">Radius (R⊕)</th>
          <th className="py-3.5 px-4">Period (days)</th>
          <th className="py-3.5 px-4">Host Star</th>
          <th className="py-3.5 px-4">Distance (ly)</th>
          <th className="py-3.5 px-4">Habitable Zone</th>
          <th className="py-3.5 px-4 text-center">Watchlist</th>
          <th className="py-3.5 px-4 text-right">Attribution</th>
        </tr>
      </thead>
      <tbody className="divide-y divide-exosignal-cyan/10">
        {activePlanets.map((planet, index) => {
          const isFav = isFavorite(planet.planet_name);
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

          return (
            <tr key={planet.planet_name} className="hover:bg-space-card-hover transition-colors">
              <td className="py-3.5 px-4 font-bold text-amber-400">#{pRank}</td>
              <td className="py-3.5 px-4">
                <Link
                  to={`/planet/${encodeURIComponent(planet.planet_name)}`}
                  className="font-bold text-white hover:text-exosignal-cyan transition-colors"
                >
                  {planet.planet_name}
                </Link>
                {planet.already_observed_jwst && (
                  <span className="ml-2 px-1.5 py-0.5 rounded text-[9px] bg-purple-500/20 text-purple-300 border border-purple-500/30">
                    JWST
                  </span>
                )}
              </td>
              <td className="py-3.5 px-4">
                <div
                  className="font-bold text-cyan-300 cursor-help"
                  title={`Raw score: ${formatRawScore(currentScore)}`}
                >
                  {planet.percentile_rank_string || 'Percentile not available'}
                </div>
                <div
                  className="text-[10px] font-mono text-exosignal-text-muted cursor-help"
                  title={`Raw score: ${formatRawScore(currentScore)}`}
                >
                  Score: {formatPriority(currentScore)}
                </div>
              </td>
              <td className="py-3.5 px-4">
                <div className="font-bold text-amber-300">
                  TSM: {planet.tsm != null ? planet.tsm.toFixed(1) : '—'}
                </div>
                <div className="text-[10px] text-exosignal-text-muted">
                  Threshold: {renderKemptonThreshold(planet)}{' '}
                  {!(Number(planet.planet_radius) > 10.0) &&
                    `(${planet.kempton_size_class || 'Terrestrial'})`}
                </div>
              </td>
              <td className="py-3.5 px-4 text-exosignal-text-secondary">
                {formatRadius(planet.planet_radius)}
              </td>
              <td className="py-3.5 px-4 text-exosignal-text-secondary">
                {formatPeriod(planet.orbital_period)}
              </td>
              <td className="py-3.5 px-4 text-exosignal-text-muted">{getCleanHostStar(planet)}</td>
              <td className="py-3.5 px-4 text-exosignal-text-secondary">
                {formatDistance(planet.distance)}
              </td>
              <td className="py-3.5 px-4">
                <HzBadge status={planet.hz_status} extrapolated={planet.hz_extrapolated} />
              </td>
              <td className="py-3.5 px-4 text-center">
                <button
                  type="button"
                  onClick={() => toggleFavorite(planet)}
                  aria-label={
                    isFav
                      ? `Remove ${planet.planet_name} from the watchlist`
                      : `Add ${planet.planet_name} to the watchlist`
                  }
                  className="hover:scale-125 transition-transform"
                >
                  {isFav ? '★' : '☆'}
                </button>
              </td>
              <td className="py-3.5 px-4 text-right">
                <Link
                  to={`/planet/${encodeURIComponent(planet.planet_name)}`}
                  className="inline-block whitespace-nowrap px-2.5 py-1 rounded bg-exosignal-cyan/10 hover:bg-exosignal-cyan/25 text-exosignal-cyan border border-exosignal-cyan/30 text-[11px] transition-colors"
                >
                  SHAP Waterfall
                </Link>
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  </div>
);

export default LeaderboardTable;
