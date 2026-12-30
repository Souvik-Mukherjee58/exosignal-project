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

/** The data table view. */
const PlanetTable = ({ paginatedPlanets, setInspectingPlanet }) => (
  <div className="glass-panel overflow-hidden border-exosignal-cyan/20">
    <div className="overflow-x-auto">
      <table className="w-full text-xs font-mono">
        <thead>
          <tr className="border-b border-exosignal-cyan/20 bg-space-inset text-exosignal-text-muted text-left">
            <th className="py-3 px-4">Rank</th>
            <th className="py-3 px-4">Planet</th>
            <th className="py-3 px-4">Radius (R⊕)</th>
            <th className="py-3 px-4">Period (days)</th>
            <th className="py-3 px-4">Equilibrium Temp</th>
            <th className="py-3 px-4">Habitable Zone</th>
            <th className="py-3 px-4">Anomaly Score</th>
            <th className="py-3 px-4">Priority Score</th>
            <th className="py-3 px-4 text-right">Actions</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-exosignal-cyan/10">
          {paginatedPlanets.map((planet) => (
            <tr key={planet.planet_name} className="hover:bg-space-card-hover transition-colors">
              <td className="py-3 px-4 font-mono font-bold text-amber-400">
                {planet.priority_rank ? `#${planet.priority_rank}` : '—'}
              </td>
              <td className="py-3 px-4">
                <Link
                  to={`/planet/${encodeURIComponent(planet.planet_name)}`}
                  className="text-white font-bold hover:text-exosignal-cyan transition-colors"
                >
                  {planet.planet_name}
                </Link>
              </td>
              <td className="py-3 px-4 text-exosignal-text-secondary">
                {formatRadius(planet.planet_radius)}
              </td>
              <td className="py-3 px-4 text-exosignal-text-secondary">
                {formatPeriod(planet.orbital_period)}
              </td>
              <td className="py-3 px-4 text-exosignal-text-secondary">
                {formatTemperature(planet.equilibrium_temperature)}
              </td>
              <td className="py-3 px-4">
                <HzBadge status={planet.hz_status} extrapolated={planet.hz_extrapolated} />
              </td>
              <td className="py-3 px-4 text-amber-400 font-semibold">
                {formatAnomaly(planet.anomaly_score)}
              </td>
              <td className="py-3 px-4 text-exosignal-cyan font-bold text-sm">
                <PriorityScoreDisplay planet={planet} />
              </td>
              <td className="py-3 px-4 text-right space-x-2 whitespace-nowrap">
                <button
                  type="button"
                  onClick={() => setInspectingPlanet(planet.planet_name)}
                  className="px-2 py-1 rounded bg-purple-500/15 hover:bg-purple-500/25 text-purple-300 border border-purple-500/30 text-[11px] transition-colors"
                >
                  🌲 SHAP
                </button>
                <Link
                  to={`/planet/${encodeURIComponent(planet.planet_name)}`}
                  className="px-2.5 py-1 rounded bg-exosignal-cyan/10 hover:bg-exosignal-cyan/20 text-exosignal-cyan border border-exosignal-cyan/30 text-[11px] transition-colors"
                >
                  Details
                </Link>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  </div>
);

export default PlanetTable;
