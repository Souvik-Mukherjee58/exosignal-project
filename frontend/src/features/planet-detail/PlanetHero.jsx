import React from 'react';
import { Link } from 'react-router-dom';
import HzBadge, { HzStatusNote } from '../../components/HzBadge';
import PlanetOrbitCanvas from '../../components/PlanetOrbitCanvas';
import {
  formatDistance,
  formatPriority,
  formatRawScore,
  getCleanHostStar,
  getIneligibleTooltip,
} from '../../utils/formatters';
import { getPresetForPlanet } from './planetInsights';

/** Name, rank, score and the orbit view. */
const PlanetHero = ({ planet, currentRank, currentScore, heurScore }) => (
  <div className="divided-compartment">
    <div className="p-8 bg-gradient-to-br from-space-card to-exosignal-cyan/5">
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-center">
        {/* Left specs & Title */}
        <div className="lg:col-span-8">
          <div className="flex items-center space-x-3 mb-2">
            <HzBadge
              status={planet.hz_status}
              extrapolated={planet.hz_extrapolated}
              size="lg"
              className="font-mono"
            />
            <span className="text-xs font-mono text-exosignal-text-muted">
              Discovery: {planet.discovery_method || 'not in archive'}
            </span>
          </div>
          <HzStatusNote
            status={planet.hz_status}
            extrapolated={planet.hz_extrapolated}
            className="mb-2"
          />

          {/* Planetary Animated Title */}
          <h1 className="text-3xl sm:text-5xl font-black font-orbitron normal-case planet-font-animated tracking-wider">
            {planet.planet_name}
          </h1>
          <p className="text-xs font-mono text-exosignal-cyan mt-1">
            Host Star: {getCleanHostStar(planet)} • Distance: {formatDistance(planet.distance)}
          </p>

          {/* Quick Metrics Badge */}
          <div className="flex flex-wrap items-center gap-4 bg-space-inset p-4 rounded-2xl border border-exosignal-cyan/25 mt-5">
            <div>
              <span className="text-[10px] font-mono text-exosignal-text-muted block uppercase">
                Priority Percentile
              </span>
              <div
                className="text-2xl sm:text-3xl font-black font-mono text-exosignal-cyan cursor-help"
                title={
                  currentScore != null ? `Raw score: ${formatRawScore(currentScore)}` : undefined
                }
              >
                {currentScore != null ? (
                  planet.percentile_rank_string || 'Percentile not available'
                ) : (
                  <span className="cursor-help text-slate-400" title={getIneligibleTooltip(planet)}>
                    -
                  </span>
                )}
              </div>
              {currentScore != null && (
                <span
                  className="text-[10px] font-mono text-slate-400 block cursor-help mt-0.5"
                  title={`Raw score: ${formatRawScore(currentScore)}`}
                >
                  Score: {formatPriority(currentScore)}
                </span>
              )}
            </div>
            {currentRank ? (
              <div className="border-l border-exosignal-cyan/20 pl-4">
                <span className="text-[10px] font-mono text-exosignal-text-muted block uppercase">
                  Priority Rank
                </span>
                <div className="text-2xl font-bold font-mono text-white">
                  #{currentRank}{' '}
                  {planet.rank_delta != null && (
                    <span
                      className={`text-xs ${
                        planet.rank_delta >= 0 ? 'text-emerald-400' : 'text-rose-400'
                      }`}
                    >
                      (
                      {planet.rank_delta >= 0
                        ? `▲ +${planet.rank_delta}`
                        : `▼ ${planet.rank_delta}`}
                      )
                    </span>
                  )}
                </div>
              </div>
            ) : (
              <div className="border-l border-exosignal-cyan/20 pl-4">
                <span className="text-[10px] font-mono text-exosignal-text-muted block uppercase">
                  Eligibility
                </span>
                <div className="text-sm font-bold font-mono text-amber-400">
                  Unranked ({planet.exclusion_reason || 'Ineligible'})
                </div>
              </div>
            )}
            {heurScore !== undefined && heurScore !== null && (
              <div className="border-l border-exosignal-cyan/20 pl-4">
                <span
                  className="text-[10px] font-mono text-exosignal-text-muted block uppercase"
                  title="Habitability heuristic (not used for ranking)"
                >
                  Habitability heuristic (not used for ranking)
                </span>
                <div
                  className="text-xl font-bold font-mono text-emerald-400 cursor-help"
                  title={`Raw score: ${formatRawScore(heurScore)}`}
                >
                  {formatPriority(heurScore)}
                </div>
              </div>
            )}
            <div className="border-l border-exosignal-cyan/20 pl-4">
              <Link
                to={`/compare?planet_a=${encodeURIComponent(planet.planet_name)}`}
                className="btn-secondary-glass text-xs py-1.5 px-3 block text-center"
              >
                Compare
              </Link>
            </div>
          </div>
        </div>

        {/* Right: Real 3D Rotating Planet Sphere */}
        <div className="lg:col-span-4 flex justify-center">
          <PlanetOrbitCanvas
            initialPlanet={getPresetForPlanet(planet)}
            customPlanet={{
              name: planet.planet_name,
              type:
                planet.hz_status === 'Inside HZ'
                  ? 'Inside model HZ'
                  : planet.planet_radius > 6
                    ? 'Gas Giant'
                    : planet.planet_radius > 1.8
                      ? 'Sub-Neptune'
                      : planet.planet_radius > 0
                        ? 'Terrestrial size'
                        : 'Size unknown',
              radius: planet.planet_radius
                ? `${planet.planet_radius.toFixed(2)} R⊕`
                : 'not in archive',
              teq: planet.equilibrium_temperature
                ? `${Math.round(planet.equilibrium_temperature)} K`
                : 'not in archive',
              period: planet.orbital_period
                ? `${planet.orbital_period.toFixed(1)} days`
                : 'not in archive',
              transitDepth:
                planet.planet_radius && planet.stellar_radius
                  ? `${(
                      (planet.planet_radius / (planet.stellar_radius * 109.1)) ** 2 *
                      100
                    ).toFixed(3)}%`
                  : 'not computable',
              atmosphereColor:
                planet.hz_status === 'Inside HZ'
                  ? 'rgba(16, 185, 129, 0.45)'
                  : planet.equilibrium_temperature > 800
                    ? 'rgba(245, 158, 11, 0.55)'
                    : 'rgba(56, 189, 248, 0.45)',
              baseColor:
                planet.hz_status === 'Inside HZ'
                  ? '#083344'
                  : planet.equilibrium_temperature > 800
                    ? '#7c2d12'
                    : planet.planet_radius > 2.0
                      ? '#1e1b4b'
                      : '#312e81',
              landColor:
                planet.hz_status === 'Inside HZ'
                  ? '#1d5a3a'
                  : planet.equilibrium_temperature > 800
                    ? '#b45309'
                    : '#451a03',
              cloudColor: 'rgba(255, 255, 255, 0.65)',
              rings: Boolean(planet.planet_radius && planet.planet_radius > 8),
              banding: Boolean(planet.planet_radius && planet.planet_radius > 2.0),
              glowHex:
                planet.hz_status === 'Inside HZ'
                  ? '#10b981'
                  : planet.equilibrium_temperature > 800
                    ? '#f97316'
                    : '#00d4ff',
            }}
            size={220}
            showControls={false}
            interactive={true}
          />
        </div>
      </div>
    </div>
  </div>
);

export default PlanetHero;
