import React from 'react';
import DashboardPanel, { PanelIconButton, PanelState, RefreshIcon } from './DashboardPanel';

const CX = 262;
const CY = 168;
const INNER_R = 84;
const STEP = 17;
const MAX_SWEEP = 270; // degrees, for the largest class
const LEAD_X = 186; // where each row's connector leaves the label column
// Decorative steps from cyan to violet; each ring is identified by its written label, not its colour.
const RING_COLORS = ['#22d3ee', '#38bdf8', '#818cf8', '#a855f7', '#c084fc'];

/** SVG path of a ring's arc: from the ring's bottom, counter-clockwise through `sweepDeg` degrees. */
export const ringPath = (r, sweepDeg) => {
  const startY = CY + r;
  const sweep = Math.max(0.5, Math.min(sweepDeg, 359.9));
  const end = ((90 - sweep) * Math.PI) / 180;
  const ex = CX + r * Math.cos(end);
  const ey = CY + r * Math.sin(end);
  return `M ${CX} ${startY} A ${r} ${r} 0 ${sweep > 180 ? 1 : 0} 0 ${ex.toFixed(2)} ${ey.toFixed(
    2
  )}`;
};

/** Planets per size class as concentric arcs (largest class innermost), with the catalog total at the centre. */
const PlanetTypesRings = ({ summary }) => {
  const types = [...(summary.data?.planet_types || [])].sort((a, b) => b.count - a.count);
  const total = summary.data?.total_planets ?? 0;
  const max = Math.max(1, ...types.map((t) => t.count));

  return (
    <DashboardPanel
      title="Planet Types"
      titleId="dash-planet-types"
      action={
        <PanelIconButton label="Reload planet types" onClick={summary.refetch}>
          <RefreshIcon />
        </PanelIconButton>
      }
    >
      <PanelState resource={summary}>
        <svg
          viewBox="0 0 440 340"
          className="w-full h-auto max-h-96"
          role="img"
          aria-label={`${total} catalogued exoplanets by type: ${types
            .map((t) => `${t.type} ${t.count}`)
            .join(', ')}`}
        >
          {[0, 1, 2, 3, 4, 5, 6].map((i) => (
            <circle
              key={i}
              cx={CX}
              cy={CY}
              r={INNER_R - 30 + i * 22}
              fill="none"
              stroke="#1e293b"
              strokeOpacity={0.55 - i * 0.05}
              strokeWidth="10"
            />
          ))}
          <circle cx={CX} cy={CY} r={INNER_R - 16} fill="#141b38" />
          <text x={CX} y={CY + 6} textAnchor="middle" fontSize="34" fill="#fff" fontWeight="300">
            {total.toLocaleString()}
          </text>
          <text
            x={CX}
            y={CY + 24}
            textAnchor="middle"
            fontSize="8"
            fill="#94a3b8"
            letterSpacing="1.5"
          >
            CATALOGUED
          </text>
          <text
            x={CX}
            y={CY + 35}
            textAnchor="middle"
            fontSize="8"
            fill="#94a3b8"
            letterSpacing="1.5"
          >
            EXOPLANETS
          </text>
          {types.map((t, i) => {
            const r = INNER_R + i * STEP;
            const y = CY + r;
            return (
              <g key={t.type}>
                <line
                  x1={LEAD_X}
                  x2={CX}
                  y1={y}
                  y2={y}
                  stroke={RING_COLORS[i % RING_COLORS.length]}
                  strokeOpacity="0.35"
                  strokeWidth="1.5"
                />
                <path
                  d={ringPath(r, (MAX_SWEEP * t.count) / max)}
                  fill="none"
                  stroke={RING_COLORS[i % RING_COLORS.length]}
                  strokeWidth="11"
                  strokeLinecap="round"
                />
                <text x="34" y={y + 4} fontSize="13" fill="#f8fafc">
                  {t.type}
                </text>
                <text x="128" y={y + 4} fontSize="13" fill="#cbd5e1" className="tabular-nums">
                  {t.count.toLocaleString()}
                </text>
              </g>
            );
          })}
        </svg>
        <p className="mt-2 text-[11px] font-mono text-exosignal-text-subtle">
          Size class by radius (R⊕ &lt;1.25, &lt;2, &lt;6, larger), else by mass (M⊕ &lt;2, &lt;10,
          &lt;50, larger). Each arc&apos;s angle is proportional to its count.
        </p>
      </PanelState>
    </DashboardPanel>
  );
};

export default PlanetTypesRings;
