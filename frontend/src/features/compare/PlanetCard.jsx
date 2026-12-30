import React from 'react';
import { Link } from 'react-router-dom';
import HzBadge, { HzStatusNote } from '../../components/HzBadge';
import { PriorityScoreDisplay } from '../../components/PriorityBadge';
import { formatRadius, formatMass, formatPeriod, getCleanHostStar } from '../../utils/formatters';

/** One side-by-side card. */
const PlanetCard = ({ planet, idx }) => (
  <div key={planet.planet_name} className="divided-compartment p-5 flex flex-col justify-between">
    <div>
      <div className="flex items-center justify-between mb-2">
        <span className="text-[10px] font-mono font-bold px-2 py-0.5 rounded-full bg-space-inset border border-exosignal-cyan/30 text-exosignal-cyan">
          Target #{idx + 1}
        </span>
        <HzBadge
          status={planet.hz_status}
          extrapolated={planet.hz_extrapolated}
          className="font-mono"
        />
      </div>
      <HzStatusNote
        status={planet.hz_status}
        extrapolated={planet.hz_extrapolated}
        className="mb-2"
      />

      <Link
        to={`/planet/${encodeURIComponent(planet.planet_name)}`}
        className="block font-display text-xl font-bold text-white hover:text-exosignal-cyan transition-colors truncate"
      >
        {planet.planet_name}
      </Link>

      <div className="text-[11px] font-mono text-exosignal-text-muted mb-3 truncate">
        Host: {getCleanHostStar(planet)}
      </div>

      <div className="space-y-1.5 text-xs font-mono bg-space-inset p-2.5 rounded-xl border border-exosignal-cyan/15 mb-3">
        <div className="flex justify-between">
          <span className="text-exosignal-text-muted">Radius:</span>
          <span className="text-white font-bold">{formatRadius(planet.planet_radius)}</span>
        </div>
        <div className="flex justify-between">
          <span className="text-exosignal-text-muted">Mass:</span>
          <span className="text-white font-bold">{formatMass(planet.planet_mass)}</span>
        </div>
        <div className="flex justify-between">
          <span className="text-exosignal-text-muted">Period:</span>
          <span className="text-white font-bold">{formatPeriod(planet.orbital_period)}</span>
        </div>
        <div className="flex justify-between">
          <span className="text-exosignal-text-muted">Distance:</span>
          <span className="text-white font-bold">
            {planet.distance ? `${planet.distance.toFixed(1)} pc` : '—'}
          </span>
        </div>
      </div>
    </div>

    <div className="pt-2 border-t border-exosignal-cyan/15">
      <div className="flex justify-between text-xs font-mono mb-1">
        <span className="text-exosignal-text-muted">
          Priority Score {planet.priority_rank ? `(#${planet.priority_rank})` : ''}
        </span>
        <PriorityScoreDisplay planet={planet} className="text-exosignal-cyan font-bold" />
      </div>
      <div className="w-full bg-space-inset rounded-full h-1.5 overflow-hidden">
        <div
          className="bg-gradient-to-r from-exosignal-cyan to-exosignal-purple h-full rounded-full"
          style={{
            width: `${
              planet.priority_score != null ? Math.min(Math.max(planet.priority_score, 5), 100) : 0
            }%`,
          }}
        ></div>
      </div>
    </div>
  </div>
);

export default PlanetCard;
