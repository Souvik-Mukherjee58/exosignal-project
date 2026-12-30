import React from 'react';
import { Link } from 'react-router-dom';
import HzBadge from '../../components/HzBadge';
import ShapWaterfall from '../../components/ShapWaterfall';
import { PriorityScoreDisplay } from '../../components/PriorityBadge';
import { formatRadius, formatPeriod } from '../../utils/formatters';
import { normalizeStr } from './constants';

/** The SHAP waterfall inspector view. */
const ShapInspector = ({
  shapTarget,
  setShapTarget,
  shapSearchInput,
  setShapSearchInput,
  planets,
  filters,
  activeShapPlanet,
}) => (
  <div className="space-y-6">
    <div className="glass-panel p-6 border-purple-500/30 space-y-4">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-purple-500/20 pb-4">
        <div>
          <div className="inline-flex items-center space-x-1.5 text-xs font-mono text-purple-400 font-bold uppercase tracking-wider mb-1">
            <span>🌲 Subfeature: SHAP Model Interpretability</span>
          </div>
          <h3 className="text-xl font-black text-white font-display">
            Linear SHAP Waterfall Feature Attribution Inspector
          </h3>
          <p className="text-xs text-exosignal-text-secondary font-mono mt-1">
            Search any exoplanet (e.g. "kepler 452 b", "TRAPPIST-1 e") to inspect its exact SHAP
            attribution waterfall and ranking drivers.
          </p>
        </div>

        {/* Quick Benchmark Chips */}
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="text-[10px] font-mono text-exosignal-text-muted uppercase mr-1">
            Benchmarks:
          </span>
          {['Kepler-452 b', 'TRAPPIST-1 e', 'TOI-700 d', 'K2-18 b', 'WASP-96 b'].map((name) => (
            <button
              key={name}
              type="button"
              onClick={() => {
                setShapTarget(name);
                setShapSearchInput(name);
              }}
              className={`px-2.5 py-1 rounded-lg text-xs font-mono font-semibold transition-all ${
                shapTarget.toLowerCase().replace(/[-\s_]/g, '') ===
                name.toLowerCase().replace(/[-\s_]/g, '')
                  ? 'bg-purple-500 text-white shadow-[0_0_12px_rgba(168,85,247,0.5)]'
                  : 'bg-space-inset text-purple-300 border border-purple-500/30 hover:border-purple-400'
              }`}
            >
              {name}
            </button>
          ))}
        </div>
      </div>

      {/* Target Selector & Search Input */}
      <div className="grid grid-cols-1 md:grid-cols-12 gap-4 items-center">
        <div className="md:col-span-8 relative">
          <label className="block text-xs font-mono text-exosignal-text-muted mb-1">
            Exoplanet Search (supports "kepler 452 b", "toi 700 d", etc.)
          </label>
          <input
            type="text"
            value={shapSearchInput}
            onChange={(e) => {
              setShapSearchInput(e.target.value);
              if (e.target.value.trim().length >= 2) {
                const matched = planets.find((p) =>
                  normalizeStr(p.planet_name).includes(normalizeStr(e.target.value))
                );
                if (matched) {
                  setShapTarget(matched.planet_name);
                }
              }
            }}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && shapSearchInput.trim()) {
                const matched = planets.find((p) =>
                  normalizeStr(p.planet_name).includes(normalizeStr(shapSearchInput))
                );
                if (matched) {
                  setShapTarget(matched.planet_name);
                } else {
                  setShapTarget(shapSearchInput.trim());
                }
              }
            }}
            placeholder="Type an exoplanet name (e.g. kepler 452 b)..."
            className="w-full bg-space-inset border border-purple-500/40 rounded-xl px-4 py-2.5 text-xs font-mono text-white placeholder-slate-500 focus:outline-none focus:border-purple-400"
          />
        </div>

        <div className="md:col-span-4 flex items-end">
          <button
            type="button"
            onClick={() => {
              const matched = planets.find((p) =>
                normalizeStr(p.planet_name).includes(normalizeStr(shapSearchInput || filters.name))
              );
              if (matched) {
                setShapTarget(matched.planet_name);
              } else if (shapSearchInput.trim()) {
                setShapTarget(shapSearchInput.trim());
              }
            }}
            className="w-full py-2.5 px-4 rounded-xl bg-purple-500/20 hover:bg-purple-500/30 text-purple-300 border border-purple-500/50 font-mono text-xs font-bold transition-all shadow-sm"
          >
            🔍 Inspect Attribution
          </button>
        </div>
      </div>

      {/* Currently Active Planet Badge */}
      {activeShapPlanet && (
        <div className="flex flex-wrap items-center justify-between gap-3 bg-space-inset p-4 rounded-xl border border-purple-500/20 font-mono text-xs">
          <div className="flex items-center space-x-3">
            <span className="text-white font-bold text-sm">{activeShapPlanet.planet_name}</span>
            <HzBadge
              status={activeShapPlanet.hz_status}
              extrapolated={activeShapPlanet.hz_extrapolated}
            />
            <span className="text-exosignal-text-muted">
              Radius: {formatRadius(activeShapPlanet.planet_radius)} • Period:{' '}
              {formatPeriod(activeShapPlanet.orbital_period)}
            </span>
          </div>
          <div className="flex items-center space-x-3">
            <span className="text-purple-400 font-bold">
              Score: <PriorityScoreDisplay planet={activeShapPlanet} />
              /100
            </span>
            {activeShapPlanet.priority_rank && (
              <span className="text-amber-400 font-bold">
                Rank: #{activeShapPlanet.priority_rank}
              </span>
            )}
            <Link
              to={`/planet/${encodeURIComponent(activeShapPlanet.planet_name)}`}
              className="text-exosignal-cyan hover:underline text-[11px]"
            >
              Open Dossier →
            </Link>
          </div>
        </div>
      )}
    </div>

    {/* Embedded Linear SHAP Waterfall Component */}
    <div className="divided-compartment p-6">
      <ShapWaterfall planetName={shapTarget} />
    </div>
  </div>
);

export default ShapInspector;
