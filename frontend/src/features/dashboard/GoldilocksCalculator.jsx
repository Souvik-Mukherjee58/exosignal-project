import React, { useState } from 'react';
import { dashboardApi, planetsApi } from '../../services/api';
import { useApiResource } from '../../hooks/useApiResource';
import { useDebouncedValue } from '../../hooks/useDebouncedValue';
import DashboardPanel from './DashboardPanel';
import HabitableZoneBar from './HabitableZoneBar';
import { HzExtrapolatedBadge } from '../../components/HzBadge';
import { NO_EDGES_NOTE, OUTSIDE_MODEL_RANGE, hzStatusNote } from '../../utils/hzStatus';

const STATUS_STYLES = {
  'Inside HZ': 'text-emerald-300 border-emerald-500/40',
  'Near HZ': 'text-amber-300 border-amber-500/40',
  'Outside HZ': 'text-slate-300 border-slate-500/40',
  [OUTSIDE_MODEL_RANGE]: 'text-violet-300 border-violet-500/40',
};

// The API returns no edges for such a star; its temperature says why.
const isOutsideFit = (teff) => teff != null && (teff < 2600 || teff > 7200);

const NO_DATA_NOTE =
  'The host star has no usable temperature and luminosity, so its habitable zone cannot be computed.';

/** Why there is no zone to draw. */
const missingZoneNote = (hz) =>
  hzStatusNote(hz.hz_status, hz.hz_extrapolated) ||
  (isOutsideFit(hz.stellar_effective_temperature) ? NO_EDGES_NOTE : NO_DATA_NOTE);

const Row = ({ label, value }) => (
  <div className="flex justify-between gap-3">
    <dt className="text-exosignal-text-muted">{label}</dt>
    <dd className="text-white tabular-nums">{value}</dd>
  </div>
);

/** Kopparapu et al. (2014) habitable zone of a planet's host star, and whether the planet orbits inside it. */
const GoldilocksCalculator = () => {
  const [query, setQuery] = useState('');
  const [selected, setSelected] = useState('');
  const term = useDebouncedValue(query.trim(), 250);

  const suggestions = useApiResource(
    (signal) => planetsApi.getAll({ q: term, limit: 8 }, { signal }),
    `suggest:${term}`,
    { initialData: [], errorMessage: 'Could not search planets.', enabled: term.length >= 2 }
  );
  const result = useApiResource(
    (signal) => dashboardApi.getHabitableZone(selected, { signal }),
    `hz:${selected}`,
    {
      initialData: null,
      errorMessage: `Could not calculate a habitable zone for “${selected}”: check the planet name.`,
      enabled: !!selected,
    }
  );
  const hz = selected ? result.data : null;

  const submit = (e) => {
    e.preventDefault();
    if (query.trim()) setSelected(query.trim());
  };

  return (
    <DashboardPanel title="Goldilocks Zone Calculator" titleId="dash-goldilocks">
      <form onSubmit={submit} className="flex gap-3">
        <label className="flex-1">
          <span className="sr-only">Planet name</span>
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            list="goldilocks-planets"
            placeholder="Planet name, e.g. Kepler-442 b"
            className="w-full rounded-xl border border-slate-700 bg-[#070a16] px-4 py-2.5 text-sm text-white placeholder:text-exosignal-text-subtle focus:border-exosignal-cyan focus:outline-none"
          />
        </label>
        <datalist id="goldilocks-planets">
          {(term.length >= 2 ? suggestions.data : []).map((p) => (
            <option key={p.planet_name} value={p.planet_name} />
          ))}
        </datalist>
        <button
          type="submit"
          disabled={!query.trim()}
          className="rounded-xl bg-exosignal-purple px-5 py-2.5 text-sm font-semibold text-white shadow-neon-purple disabled:opacity-50"
        >
          Calculate
        </button>
      </form>

      <div className="mt-4 font-mono text-xs" aria-live="polite">
        {selected && result.loading && <p className="text-exosignal-text-muted">Calculating…</p>}
        {selected && result.error && <p className="text-rose-400">{result.error}</p>}
        {hz && !result.loading && !result.error && (
          <div className="space-y-3">
            <div className="flex items-center justify-between gap-3">
              <p className="text-sm text-white">
                {hz.planet_name}{' '}
                <span className="text-exosignal-text-muted">orbiting {hz.stellar_name}</span>
              </p>
              <span className="flex flex-wrap items-center justify-end gap-1">
                <span
                  className={`rounded-full border px-2.5 py-0.5 ${
                    STATUS_STYLES[hz.hz_status] || 'text-slate-400 border-slate-600'
                  }`}
                >
                  {hz.hz_status}
                </span>
                <HzExtrapolatedBadge status={hz.hz_status} extrapolated={hz.hz_extrapolated} />
              </span>
            </div>
            {hz.edges_au ? (
              <>
                <HabitableZoneBar edges={hz.edges_au} semiMajorAxis={hz.semi_major_axis} />
                <dl className="grid grid-cols-1 sm:grid-cols-2 gap-x-6 gap-y-1">
                  <Row
                    label="Star temperature"
                    value={`${Math.round(hz.stellar_effective_temperature).toLocaleString()} K`}
                  />
                  <Row
                    label="Star luminosity"
                    value={`${hz.stellar_luminosity.toPrecision(3)} L☉`}
                  />
                  <Row
                    label="Conservative HZ"
                    value={`${hz.edges_au.runaway_greenhouse.toFixed(
                      3
                    )}–${hz.edges_au.maximum_greenhouse.toFixed(3)} AU`}
                  />
                  <Row
                    label="Optimistic HZ"
                    value={`${hz.edges_au.recent_venus.toFixed(3)}–${hz.edges_au.early_mars.toFixed(
                      3
                    )} AU`}
                  />
                  <Row
                    label="Planet orbit"
                    value={hz.semi_major_axis ? `${hz.semi_major_axis.toFixed(3)} AU` : 'unknown'}
                  />
                </dl>
              </>
            ) : (
              <p className="text-exosignal-text-muted">{missingZoneNote(hz)}</p>
            )}
          </div>
        )}
        <p className="mt-3 text-exosignal-text-subtle">
          Habitable-zone edges from Kopparapu et al. (2014), for a planet of 1 Earth mass:
          conservative (runaway to maximum greenhouse) and optimistic (recent Venus to early Mars).
          &ldquo;Inside HZ&rdquo; describes only the orbit: at that distance, the star&apos;s light
          could allow liquid surface water on a suitable planet. It does not mean the planet is
          habitable (its atmosphere and composition are not considered) and is not evidence of life.
        </p>
      </div>
    </DashboardPanel>
  );
};

export default GoldilocksCalculator;
