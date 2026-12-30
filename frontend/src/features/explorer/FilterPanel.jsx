import React from 'react';
import SectionDivider from '../../components/SectionDivider';
import { HzStatusNote } from '../../components/HzBadge';
import { HZ_OPTIONS } from './constants';

/** Section 01: quick presets, name search, habitable zone, minimum priority and sort controls. */
const FilterPanel = ({
  filters,
  setFilters,
  handleFilterChange,
  handleQuickPreset,
  setInspectingPlanet,
  filteredAndSortedPlanets,
}) => (
  <div className="space-y-4">
    <SectionDivider
      number="01"
      title="Search and filter"
      subtitle="Filter by name, habitable zone status and minimum score"
      badge="QUERY FILTERS"
      accent="cyan"
    />

    <div className="divided-compartment p-6 space-y-4">
      {/* Quick Filter Presets */}
      <div className="flex flex-wrap items-center gap-2 pb-2 border-b border-exosignal-cyan/15">
        <span className="text-xs font-mono text-exosignal-text-muted uppercase">
          Quick Presets:
        </span>
        <button
          onClick={() => handleQuickPreset('hz')}
          className="px-2.5 py-1 rounded-full text-xs font-mono bg-emerald-500/15 text-emerald-300 border border-emerald-500/30 hover:bg-emerald-500/25 transition-colors"
        >
          🌟 Habitable Zone (Inside HZ)
        </button>
        <button
          onClick={() => handleQuickPreset('superEarth')}
          className="px-2.5 py-1 rounded-full text-xs font-mono bg-exosignal-cyan/15 text-exosignal-cyan border border-exosignal-cyan/30 hover:bg-exosignal-cyan/25 transition-colors"
        >
          🌍 Rocky Super-Earths (&le; 1.8 R⊕)
        </button>
        <button
          onClick={() => handleQuickPreset('top')}
          className="px-2.5 py-1 rounded-full text-xs font-mono bg-amber-500/15 text-amber-300 border border-amber-500/30 hover:bg-amber-500/25 transition-colors"
        >
          🏆 Top Tier Targets (&gt; 80)
        </button>
        <button
          onClick={() => {
            setFilters((prev) => ({ ...prev, name: 'Kepler-452 b' }));
            setInspectingPlanet('Kepler-452 b');
          }}
          className="px-2.5 py-1 rounded-full text-xs font-mono bg-purple-500/15 text-purple-300 border border-purple-500/30 hover:bg-purple-500/25 transition-colors"
        >
          🌲 Kepler-452 b (SHAP)
        </button>
        <button
          onClick={() => handleQuickPreset('reset')}
          className="px-2.5 py-1 rounded-full text-xs font-mono bg-space-inset text-exosignal-text-muted border border-slate-700 hover:text-white transition-colors"
        >
          Reset Filters
        </button>
      </div>

      {/* Inputs Grid */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-4">
        {/* Search Input with 1-click SHAP Waterfall launch */}
        <div className="lg:col-span-2">
          <label className="block text-xs font-mono text-exosignal-text-muted mb-1">
            Target Name (e.g. "Kepler-452 b" or "kepler 452 b")
          </label>
          <div className="relative">
            <input
              type="text"
              name="name"
              aria-label="Target name"
              value={filters.name}
              onChange={handleFilterChange}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && filters.name.trim()) {
                  const match = filteredAndSortedPlanets[0]?.planet_name || filters.name.trim();
                  setInspectingPlanet(match);
                }
              }}
              placeholder="e.g. kepler 452 b, TOI-700, TRAPPIST..."
              className="w-full bg-space-inset border border-exosignal-cyan/30 rounded-xl pl-3 pr-28 py-2 text-xs font-mono text-white placeholder-slate-500 focus:outline-none focus:border-exosignal-cyan"
            />
            {filters.name && (
              <button
                type="button"
                onClick={() => {
                  const match = filteredAndSortedPlanets[0]?.planet_name || filters.name.trim();
                  setInspectingPlanet(match);
                }}
                className="absolute right-1.5 top-1.5 bottom-1.5 px-2.5 rounded-lg bg-purple-500/20 hover:bg-purple-500/30 text-purple-300 border border-purple-500/40 text-[11px] font-mono flex items-center space-x-1 transition-colors"
                title="Inspect SHAP Waterfall for this target"
              >
                <span>🌲 SHAP</span>
              </button>
            )}
          </div>
        </div>

        {/* HZ Status */}
        <div>
          <label className="block text-xs font-mono text-exosignal-text-muted mb-1">
            Habitable Zone Status
          </label>
          <select
            name="hzStatus"
            aria-label="Habitable zone status"
            value={filters.hzStatus}
            onChange={handleFilterChange}
            className="w-full bg-space-inset border border-exosignal-cyan/30 rounded-xl px-3 py-2 text-xs font-mono text-white focus:outline-none focus:border-exosignal-cyan"
          >
            {HZ_OPTIONS.map((opt) => (
              <option key={opt} value={opt}>
                {opt}
              </option>
            ))}
          </select>
          <HzStatusNote status={filters.hzStatus} className="mt-1" />
        </div>

        {/* Min Priority */}
        <div>
          <div className="flex justify-between items-center text-xs font-mono text-exosignal-text-muted mb-1">
            <span>Min Priority</span>
            <span className="text-exosignal-cyan font-bold">{filters.minPriority}</span>
          </div>
          <input
            type="range"
            min="0"
            max="100"
            name="minPriority"
            aria-label="Minimum priority"
            value={filters.minPriority}
            onChange={handleFilterChange}
            className="w-full accent-exosignal-cyan cursor-pointer"
          />
        </div>

        {/* Sort Field */}
        <div>
          <label className="block text-xs font-mono text-exosignal-text-muted mb-1">
            Sort Field
          </label>
          <div className="flex space-x-1">
            <select
              name="sortBy"
              aria-label="Sort field"
              value={filters.sortBy}
              onChange={handleFilterChange}
              className="w-full bg-space-inset border border-exosignal-cyan/30 rounded-xl px-3 py-2 text-xs font-mono text-white focus:outline-none focus:border-exosignal-cyan"
            >
              <option value="priority">Priority Score</option>
              <option value="anomaly">Anomaly Score</option>
            </select>
            <button
              type="button"
              onClick={() =>
                setFilters((prev) => ({
                  ...prev,
                  sortOrder: prev.sortOrder === 'asc' ? 'desc' : 'asc',
                }))
              }
              className="px-3 bg-space-inset border border-exosignal-cyan/30 rounded-xl text-exosignal-cyan font-mono hover:bg-space-card"
              title="Toggle Sort Direction"
            >
              {filters.sortOrder === 'asc' ? '↑' : '↓'}
            </button>
          </div>
        </div>
      </div>
    </div>
  </div>
);

export default FilterPanel;
