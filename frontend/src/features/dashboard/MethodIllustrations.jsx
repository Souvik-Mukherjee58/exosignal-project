import React from 'react';

// Decorative diagrams of each detection method; the method's name and share are always written beside them.
const STAR = '#f97362';
const STAR_RIM = '#fcd4c7';
const LINE = '#cbd5e1';
const BOX = 'rounded-md border border-slate-500/50';

const Star = ({ cx, cy, r }) => (
  <>
    <circle cx={cx} cy={cy} r={r + 3} fill={STAR} opacity="0.25" />
    <circle cx={cx} cy={cy} r={r} fill={STAR} stroke={STAR_RIM} strokeWidth="1.5" />
  </>
);

const Arrow = ({ id }) => (
  <marker
    id={id}
    viewBox="0 0 10 10"
    refX="8"
    refY="5"
    markerWidth="6"
    markerHeight="6"
    orient="auto"
  >
    <path d="M0 0 10 5 0 10z" fill={LINE} />
  </marker>
);

export const TransitIllustration = () => (
  <svg viewBox="0 0 160 90" className="w-full h-24" aria-hidden="true">
    <defs>
      <Arrow id="mi-transit" />
    </defs>
    <ellipse cx="80" cy="45" rx="70" ry="12" fill="none" stroke={LINE} strokeOpacity="0.6" />
    <Star cx={80} cy={45} r={28} />
    <circle cx="92" cy="54" r="8" fill="#0b0f1f" />
    <path d="M125 54 138 50" stroke={LINE} markerEnd="url(#mi-transit)" />
  </svg>
);

export const RadialVelocityIllustration = () => (
  <svg viewBox="0 0 160 90" className="w-full h-24" aria-hidden="true">
    <defs>
      <Arrow id="mi-rv" />
    </defs>
    <ellipse cx="72" cy="45" rx="62" ry="24" fill="none" stroke={LINE} strokeOpacity="0.6" />
    <circle cx="12" cy="40" r="5" fill="#a5f3fc" stroke="#fff" strokeWidth="1" />
    <Star cx={72} cy={45} r={18} />
    <path d="M52 45h-8" stroke={LINE} markerEnd="url(#mi-rv)" />
    <path
      d="M100 45q4-6 8 0t8 0 8 0 8 0 8 0"
      fill="none"
      stroke={LINE}
      strokeWidth="1.5"
      markerEnd="url(#mi-rv)"
    />
  </svg>
);

export const MicrolensingIllustration = () => (
  <svg viewBox="0 0 160 90" className={`w-full h-24 ${BOX}`} aria-hidden="true">
    <defs>
      <Arrow id="mi-ml" />
    </defs>
    <g stroke={LINE} strokeOpacity="0.35" fill="none">
      {[15, 30, 45, 60, 75].map((y) => (
        <path key={y} d={`M0 ${y} Q80 ${y + (y < 45 ? 10 : y > 45 ? -10 : 0)} 160 ${y}`} />
      ))}
      {[20, 45, 70, 95, 120, 145].map((x) => (
        <path key={x} d={`M${x} 0 Q${x + (x < 80 ? 8 : -8)} 45 ${x} 90`} />
      ))}
    </g>
    <Star cx={78} cy={48} r={18} />
    <path d="M58 48h-14" stroke={LINE} markerEnd="url(#mi-ml)" />
    <circle cx="104" cy="28" r="8" fill="#a5f3fc" stroke="#fff" />
    <path d="M114 28h14" stroke={LINE} markerEnd="url(#mi-ml)" />
    <circle cx="112" cy="66" r="6" fill="#2dd4bf" opacity="0.7" />
  </svg>
);

const ImagingFrame = ({ label, x, moved }) => (
  <g transform={`translate(${x} 0)`}>
    <rect x="1" y="1" width="74" height="88" rx="4" fill="none" stroke={LINE} strokeOpacity="0.5" />
    <text x="66" y="12" fontSize="8" fill={LINE}>
      {label}
    </text>
    <circle cx={moved ? 42 : 30} cy="26" r="7" fill="none" stroke="#e879f9" strokeWidth="2" />
    <circle cx={moved ? 42 : 30} cy="26" r="2.5" fill="#a5f3fc" />
    <path d="M38 46v6M35 49h6" stroke={LINE} />
    <text x="6" y="80" fontSize="7" fill={LINE}>
      0.5″
    </text>
    <path d="M62 66v-10M62 76h-10" stroke={LINE} />
    <text x="60" y="54" fontSize="6" fill={LINE}>
      N
    </text>
    <text x="45" y="79" fontSize="6" fill={LINE}>
      E
    </text>
  </g>
);

export const ImagingIllustration = () => (
  <svg viewBox="0 0 160 90" className="w-full h-24" aria-hidden="true">
    <ImagingFrame label="A" x={2} />
    <ImagingFrame label="B" x={84} moved />
  </svg>
);

export const METHOD_ILLUSTRATIONS = {
  Transit: TransitIllustration,
  'Radial Velocity': RadialVelocityIllustration,
  Microlensing: MicrolensingIllustration,
  Imaging: ImagingIllustration,
};
