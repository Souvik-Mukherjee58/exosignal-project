import React from 'react';
import { formatPow10 } from './dashboardScales';

const W = 460;
const H = 96;
const PAD = 16;
const AXIS_Y = 62;

/** Log-scale position of `au` between `lo` and `hi`, in SVG units. */
export const auToX = (au, lo, hi) =>
  PAD + ((Math.log10(au) - Math.log10(lo)) / (Math.log10(hi) - Math.log10(lo))) * (W - 2 * PAD);

/** The star's optimistic and conservative habitable zones on a log AU axis, with the planet's orbit marked. */
const HabitableZoneBar = ({ edges, semiMajorAxis }) => {
  const known = [edges.recent_venus, edges.early_mars, semiMajorAxis].filter((v) => v > 0);
  const lo = Math.min(...known) / 2.5;
  const hi = Math.max(...known) * 2.5;
  const x = (au) => auToX(au, lo, hi);
  const ticks = [];
  for (let e = Math.ceil(Math.log10(lo)); e <= Math.floor(Math.log10(hi)); e += 1)
    ticks.push(10 ** e);

  return (
    <svg
      viewBox={`0 0 ${W} ${H}`}
      className="w-full h-auto"
      role="img"
      aria-label={`Habitable zone ${edges.runaway_greenhouse.toFixed(
        2
      )} to ${edges.maximum_greenhouse.toFixed(2)} AU (optimistic ${edges.recent_venus.toFixed(
        2
      )} to ${edges.early_mars.toFixed(2)} AU)${
        semiMajorAxis ? `; planet at ${semiMajorAxis.toFixed(3)} AU` : ''
      }`}
    >
      <defs>
        <linearGradient id="hz-star" x1="0" x2="1">
          <stop offset="0%" stopColor="#f97362" stopOpacity="0.5" />
          <stop offset="100%" stopColor="#f97362" stopOpacity="0" />
        </linearGradient>
      </defs>
      <rect
        x={PAD}
        y="22"
        width={Math.max(0, x(edges.recent_venus) - PAD)}
        height="30"
        fill="url(#hz-star)"
      />
      <rect
        x={x(edges.recent_venus)}
        y="22"
        width={x(edges.early_mars) - x(edges.recent_venus)}
        height="30"
        rx="4"
        fill="#10b981"
        fillOpacity="0.22"
      />
      <rect
        x={x(edges.runaway_greenhouse)}
        y="22"
        width={x(edges.maximum_greenhouse) - x(edges.runaway_greenhouse)}
        height="30"
        rx="4"
        fill="#10b981"
        fillOpacity="0.6"
      />
      <text
        x={(x(edges.runaway_greenhouse) + x(edges.maximum_greenhouse)) / 2}
        y="16"
        textAnchor="middle"
        fontSize="10"
        fill="#6ee7b7"
      >
        Habitable zone
      </text>
      <line x1={PAD} x2={W - PAD} y1={AXIS_Y} y2={AXIS_Y} stroke="#334155" />
      {ticks.map((t) => (
        <g key={t}>
          <line x1={x(t)} x2={x(t)} y1={AXIS_Y} y2={AXIS_Y + 4} stroke="#475569" />
          <text x={x(t)} y={AXIS_Y + 16} textAnchor="middle" fontSize="10" fill="#94a3b8">
            {formatPow10(t)} AU
          </text>
        </g>
      ))}
      {semiMajorAxis > 0 && (
        <g>
          <line
            x1={x(semiMajorAxis)}
            x2={x(semiMajorAxis)}
            y1="18"
            y2={AXIS_Y}
            stroke="#fff"
            strokeDasharray="3 2"
          />
          <circle
            cx={x(semiMajorAxis)}
            cy="37"
            r="7"
            fill="#a5f3fc"
            stroke="#0d132c"
            strokeWidth="2"
          />
          <text x={x(semiMajorAxis)} y={H - 2} textAnchor="middle" fontSize="10" fill="#fff">
            planet {semiMajorAxis.toFixed(3)} AU
          </text>
        </g>
      )}
    </svg>
  );
};

export default HabitableZoneBar;
