import React from 'react';
import { Link } from 'react-router-dom';
import HzBadge from '../../components/HzBadge';
import { PriorityScoreDisplay } from '../../components/PriorityBadge';
import {
  formatRadius,
  formatPeriod,
  formatTemperature,
  formatAnomaly,
} from '../../utils/formatters';

/** The card grid view. */
const PlanetGrid = ({ paginatedPlanets, isFavorite, toggleFavorite, setInspectingPlanet }) => (
  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-5">
    {paginatedPlanets.map((planet) => {
      const isFav = isFavorite(planet.planet_name);
      return (
        <div
          key={planet.planet_name}
          className="glass-panel glass-panel-hover p-5 border-exosignal-cyan/20 flex flex-col justify-between card-shine group"
        >
          <div>
            <div className="flex items-center justify-between mb-2">
              <HzBadge
                status={planet.hz_status}
                extrapolated={planet.hz_extrapolated}
                className="font-mono"
              />
              <button
                onClick={() => toggleFavorite(planet)}
                className="text-base transition-transform hover:scale-125"
                title={isFav ? 'Remove from Watchlist' : 'Add to Watchlist'}
              >
                {isFav ? '★' : '☆'}
              </button>
            </div>

            <Link
              to={`/planet/${encodeURIComponent(planet.planet_name)}`}
              className="block font-display text-lg font-bold text-white group-hover:text-exosignal-cyan transition-colors truncate"
            >
              {planet.planet_name}
            </Link>

            <div className="text-[11px] font-mono text-exosignal-text-muted mb-3 truncate">
              Host:{' '}
              {planet.hostname ||
                planet.stellar_name ||
                planet.planet_name?.replace(/\s+[a-z]$/i, '') ||
                '—'}
            </div>

            {/* Physical Parameters Pill Grid */}
            <div className="grid grid-cols-2 gap-2 text-xs font-mono bg-space-inset p-2.5 rounded-xl border border-exosignal-cyan/10 mb-4">
              <div>
                <span className="text-[10px] text-exosignal-text-muted block">Radius</span>
                <span className="text-white font-semibold">
                  {formatRadius(planet.planet_radius)}
                </span>
              </div>
              <div>
                <span className="text-[10px] text-exosignal-text-muted block">Period</span>
                <span className="text-white font-semibold">
                  {formatPeriod(planet.orbital_period)}
                </span>
              </div>
              <div>
                <span className="text-[10px] text-exosignal-text-muted block">Temp</span>
                <span className="text-white font-semibold">
                  {formatTemperature(planet.equilibrium_temperature)}
                </span>
              </div>
              <div>
                <span className="text-[10px] text-exosignal-text-muted block">Anomaly</span>
                <span className="text-amber-400 font-semibold">
                  {formatAnomaly(planet.anomaly_score)}
                </span>
              </div>
            </div>
          </div>

          {/* Score Bar & Actions */}
          <div className="space-y-3 pt-2 border-t border-exosignal-cyan/10">
            <div className="flex items-baseline justify-between text-xs font-mono">
              <span className="text-sm font-bold text-white">
                {planet.priority_rank ? `Rank #${planet.priority_rank}` : 'Not ranked'}
              </span>
              <span className="text-exosignal-text-muted">
                Score{' '}
                <PriorityScoreDisplay planet={planet} className="text-exosignal-cyan font-bold" />
              </span>
            </div>
            <div className="w-full bg-space-inset rounded-full h-1.5 overflow-hidden">
              <div
                className="bg-gradient-to-r from-exosignal-cyan to-exosignal-purple h-full rounded-full"
                style={{
                  width: `${
                    planet.priority_score != null
                      ? Math.min(Math.max(planet.priority_score, 5), 100)
                      : 0
                  }%`,
                }}
              ></div>
            </div>

            <div className="flex items-center justify-between gap-2 pt-1">
              <button
                type="button"
                onClick={() => setInspectingPlanet(planet.planet_name)}
                className="w-full text-center py-1.5 rounded-lg bg-purple-500/15 hover:bg-purple-500/25 text-purple-300 text-xs font-mono font-semibold transition-colors border border-purple-500/30"
              >
                🌲 SHAP
              </button>
              <Link
                to={`/planet/${encodeURIComponent(planet.planet_name)}`}
                className="px-2.5 py-1.5 rounded-lg bg-exosignal-cyan/15 hover:bg-exosignal-cyan/25 text-exosignal-cyan text-xs font-mono font-semibold transition-colors border border-exosignal-cyan/30"
                title="Open full dossier"
              >
                Details
              </Link>
              <Link
                to={`/compare?planet_a=${encodeURIComponent(planet.planet_name)}`}
                className="px-2 py-1.5 rounded-lg bg-space-inset hover:bg-space-card text-exosignal-purple-light text-xs font-mono font-semibold transition-colors border border-exosignal-purple/30"
                title="Compare target"
              >
                VS
              </Link>
            </div>
          </div>
        </div>
      );
    })}
  </div>
);

export default PlanetGrid;
