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
import { SPECTRAL_CLASSES, decadeDomain, decadeTicks, formatPow10 } from './dashboardScales';

const AXIS_TICK = { fill: '#94a3b8', fontSize: 11, fontFamily: 'JetBrains Mono' };

const StarDot = ({ cx, cy, fill }) =>
  cx == null || cy == null ? null : (
    <circle
      cx={cx}
      cy={cy}
      r={3.5}
      fill={fill}
      fillOpacity={0.8}
      stroke="#0d132c"
      strokeWidth={0.75}
    />
  );

const StarTooltip = ({ active, payload }) => {
  const s = active && payload?.[0]?.payload;
  if (!s) return null;
  return (
    <div className="rounded-lg border border-slate-600 bg-[#070a16] px-3 py-2 font-mono text-xs text-white shadow-lg">
      <p className="font-bold">{s.name}</p>
      <p className="text-exosignal-text-secondary">
        Class {s.spectralClass} · {Math.round(s.teff).toLocaleString()} K
      </p>
      <p className="text-exosignal-text-muted">
        {formatPow10(s.luminosity)} L☉ · {s.planets} planet{s.planets === 1 ? '' : 's'}
      </p>
    </div>
  );
};

/** Hertzsprung–Russell diagram of the host stars: temperature (hot on the left) against luminosity. */
const HrDiagram = ({ hostStars, stars }) => {
  const [hidden, setHidden] = useState(() => new Set());
  const toggle = (id) =>
    setHidden((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const byClass = useMemo(
    () =>
      Object.fromEntries(
        SPECTRAL_CLASSES.map((c) => [c.id, stars.filter((s) => s.spectralClass === c.id)])
      ),
    [stars]
  );
  const yDomain = useMemo(() => decadeDomain(stars.map((s) => s.luminosity)), [stars]);
  const xMax = useMemo(
    () => Math.ceil(Math.max(10000, ...stars.map((s) => s.teff)) / 5000) * 5000,
    [stars]
  );
  const xTicks = [];
  for (let t = 0; t <= xMax; t += xMax > 20000 ? 5000 : 2000) xTicks.push(t);
  const shown = SPECTRAL_CLASSES.filter((c) => !hidden.has(c.id));
  const shownCount = shown.reduce((n, c) => n + byClass[c.id].length, 0);

  return (
    <DashboardPanel title="Hertzsprung–Russell Diagram" titleId="dash-hr">
      <PanelState resource={hostStars} loadingText="Loading host stars…">
        <div
          className="flex flex-wrap items-center gap-2 mb-2"
          role="group"
          aria-label="Spectral classes"
        >
          {SPECTRAL_CLASSES.map((c) => (
            <button
              key={c.id}
              type="button"
              aria-pressed={!hidden.has(c.id)}
              onClick={() => toggle(c.id)}
              className={`flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 font-mono text-xs ${
                hidden.has(c.id)
                  ? 'border-slate-800 text-exosignal-text-subtle'
                  : 'border-slate-600 text-exosignal-text-secondary'
              }`}
            >
              <span className="w-2 h-2 rounded-full" style={{ background: c.color }} />
              {c.id} ({byClass[c.id].length.toLocaleString()})
            </button>
          ))}
        </div>
        <div className="h-80 w-full">
          <ResponsiveContainer width="100%" height="100%">
            <ScatterChart margin={{ top: 8, right: 16, bottom: 28, left: 8 }}>
              <CartesianGrid stroke="#1e293b" strokeDasharray="2 4" />
              <XAxis
                type="number"
                dataKey="teff"
                name="Effective temperature"
                domain={[0, xMax]}
                ticks={xTicks}
                reversed
                tickFormatter={(t) => (t >= 1000 ? `${t / 1000}k` : t)}
                tick={AXIS_TICK}
                axisLine={{ stroke: '#334155' }}
                label={{
                  value: 'EFFECTIVE TEMPERATURE (K)',
                  position: 'bottom',
                  offset: 8,
                  ...AXIS_TICK,
                }}
              />
              <YAxis
                type="number"
                dataKey="luminosity"
                name="Luminosity"
                scale="log"
                domain={yDomain}
                ticks={decadeTicks(...yDomain)}
                tickFormatter={formatPow10}
                allowDataOverflow
                tick={AXIS_TICK}
                axisLine={{ stroke: '#334155' }}
                label={{
                  value: 'LUMINOSITY (L☉)',
                  angle: -90,
                  position: 'insideLeft',
                  offset: 4,
                  dy: 50,
                  ...AXIS_TICK,
                }}
              />
              <Tooltip content={<StarTooltip />} cursor={false} isAnimationActive={false} />
              {shown.map((c) => (
                <Scatter
                  key={c.id}
                  name={`Class ${c.id}`}
                  data={byClass[c.id]}
                  fill={c.color}
                  shape={<StarDot />}
                  isAnimationActive={false}
                />
              ))}
            </ScatterChart>
          </ResponsiveContainer>
        </div>
        <p className="mt-2 text-[11px] font-mono text-exosignal-text-subtle">
          {shownCount.toLocaleString()} host stars of known exoplanets, coloured by spectral class
          (the colour repeats the temperature). Planet hosts are mostly main-sequence stars, so this
          is not a full H–R diagram.
        </p>
      </PanelState>
    </DashboardPanel>
  );
};

export default HrDiagram;
