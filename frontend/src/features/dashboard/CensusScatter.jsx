import React, { useMemo, useState } from 'react';
import {
  CartesianGrid,
  ResponsiveContainer,
  Scatter,
  ScatterChart,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import DashboardPanel, { PanelState } from './DashboardPanel';
import { CENSUS_GROUPS, decadeDomain, decadeTicks, formatPow10 } from './dashboardScales';

const AXIS_TICK = { fill: '#94a3b8', fontSize: 11, fontFamily: 'JetBrains Mono' };
const SURFACE = '#0d132c';

const Dot = ({ cx, cy, fill }) =>
  cx == null || cy == null ? null : (
    <circle
      cx={cx}
      cy={cy}
      r={3}
      fill={fill}
      fillOpacity={0.75}
      stroke={SURFACE}
      strokeWidth={0.75}
    />
  );

const PointTooltip = ({ active, payload }) => {
  const p = active && payload?.[0]?.payload;
  if (!p) return null;
  return (
    <div className="rounded-lg border border-slate-600 bg-[#070a16] px-3 py-2 font-mono text-xs text-white shadow-lg">
      <p className="font-bold">{p.name}</p>
      <p className="text-exosignal-text-secondary">
        {p.method} · {p.year ?? 'year unknown'}
      </p>
      <p className="text-exosignal-text-muted">
        Period {formatPow10(p.period)} d · Mass {formatPow10(p.mass)} M⊕
      </p>
    </div>
  );
};

/** Planet mass against orbital period for every planet with both, by discovery method, through a chosen year. */
const CensusScatter = ({ census, points }) => {
  const last = census.data?.last_year;
  const first = census.data?.first_year;
  const [year, setYear] = useState(null);
  const [isolated, setIsolated] = useState(null);
  const throughYear = year ?? last;

  const visible = useMemo(
    () => points.filter((p) => p.year == null || throughYear == null || p.year <= throughYear),
    [points, throughYear]
  );
  const byGroup = useMemo(
    () =>
      Object.fromEntries(CENSUS_GROUPS.map((g) => [g.id, visible.filter((p) => p.group === g.id)])),
    [visible]
  );
  const xDomain = useMemo(() => decadeDomain(points.map((p) => p.period)), [points]);
  const yDomain = useMemo(() => decadeDomain(points.map((p) => p.mass)), [points]);
  const years = [];
  for (let y = last; y >= first; y -= 1) years.push(y);

  const yearSelect = (
    <label className="flex items-center gap-2 font-mono text-xs text-exosignal-text-muted">
      <span className="sr-only">Discovered up to</span>
      <select
        value={throughYear ?? ''}
        onChange={(e) => setYear(Number(e.target.value))}
        className="rounded-md border border-slate-700 bg-[#070a16] px-3 py-1.5 text-white focus:border-exosignal-cyan focus:outline-none"
      >
        {years.map((y) => (
          <option key={y} value={y}>
            {y}
          </option>
        ))}
      </select>
    </label>
  );

  return (
    <DashboardPanel
      title="Exoplanet Census"
      titleId="dash-census"
      action={census.data ? yearSelect : null}
    >
      <PanelState resource={census} loadingText="Loading the census…">
        <ul className="flex flex-wrap gap-x-5 gap-y-1 mb-2" aria-label="Detection methods">
          {CENSUS_GROUPS.map((g) => {
            const dimmed = isolated && isolated !== g.id;
            return (
              <li key={g.id}>
                <button
                  type="button"
                  aria-pressed={isolated === g.id}
                  onClick={() => setIsolated(isolated === g.id ? null : g.id)}
                  className={`flex items-center gap-2 font-mono text-xs text-exosignal-text-secondary ${
                    dimmed ? 'opacity-40' : ''
                  }`}
                >
                  <span className="w-2.5 h-2.5 rounded-full" style={{ background: g.color }} />
                  {g.label} ({byGroup[g.id].length.toLocaleString()})
                </button>
              </li>
            );
          })}
        </ul>
        <div className="h-80 w-full">
          <ResponsiveContainer width="100%" height="100%">
            <ScatterChart margin={{ top: 8, right: 16, bottom: 28, left: 8 }}>
              <CartesianGrid stroke="#1e293b" strokeDasharray="2 4" />
              <XAxis
                type="number"
                dataKey="period"
                name="Orbital period"
                scale="log"
                domain={xDomain}
                ticks={decadeTicks(...xDomain)}
                tickFormatter={formatPow10}
                allowDataOverflow
                tick={AXIS_TICK}
                axisLine={{ stroke: '#334155' }}
                label={{
                  value: 'ORBIT PERIOD (EARTH DAYS)',
                  position: 'bottom',
                  offset: 8,
                  ...AXIS_TICK,
                }}
              />
              <YAxis
                type="number"
                dataKey="mass"
                name="Planet mass"
                scale="log"
                domain={yDomain}
                ticks={decadeTicks(...yDomain)}
                tickFormatter={formatPow10}
                allowDataOverflow
                tick={AXIS_TICK}
                axisLine={{ stroke: '#334155' }}
                label={{
                  value: 'PLANET MASS (EARTH MASSES)',
                  angle: -90,
                  position: 'insideLeft',
                  offset: 4,
                  dy: 80,
                  ...AXIS_TICK,
                }}
              />
              <Tooltip content={<PointTooltip />} cursor={false} isAnimationActive={false} />
              {CENSUS_GROUPS.filter((g) => !isolated || isolated === g.id).map((g) => (
                <Scatter
                  key={g.id}
                  name={g.label}
                  data={byGroup[g.id]}
                  fill={g.color}
                  shape={<Dot />}
                  isAnimationActive={false}
                />
              ))}
            </ScatterChart>
          </ResponsiveContainer>
        </div>
        <div className="flex justify-center gap-8 mt-1 font-mono">
          <p className="text-xs text-exosignal-text-muted">
            YEAR <span className="ml-2 text-xl font-bold text-white">{throughYear ?? '—'}</span>
          </p>
          <p className="text-xs text-exosignal-text-muted">
            DISCOVERIES{' '}
            <span className="ml-2 text-xl font-bold text-white">
              {visible.length.toLocaleString()}
            </span>
          </p>
        </div>
        <p className="mt-2 text-[11px] font-mono text-exosignal-text-subtle">
          Planets with a known mass and period, discovered up to the selected year. Many archive
          masses are estimated from radius.
        </p>
      </PanelState>
    </DashboardPanel>
  );
};

export default CensusScatter;
