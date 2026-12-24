import React, { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import DashboardPanel, { PanelIconButton, PanelState, SearchIcon } from './DashboardPanel';

// Decorative surface colours per size class (illustration only; the type is always written beside it).
const PLANET_LOOKS = {
  Terrestrial: ['#c45a8a', '#7b2f63', '#e08aae'],
  'Super Earth': ['#4f8fc0', '#24476b', '#8cc4e8'],
  'Neptune-like': ['#3fb6c9', '#1d5d7a', '#9de3ec'],
  'Gas Giant': ['#d9925a', '#7a4426', '#f2c08d'],
  Unknown: ['#8b93a7', '#3f4659', '#c3c9d6'],
};

export const PlanetIllustration = ({ type }) => {
  const [base, shade, light] = PLANET_LOOKS[type] || PLANET_LOOKS.Unknown;
  const banded = type === 'Gas Giant' || type === 'Neptune-like';
  return (
    <svg viewBox="0 0 200 200" className="w-40 h-40 sm:w-44 sm:h-44" aria-hidden="true">
      <defs>
        <radialGradient id="nd-body" cx="38%" cy="35%" r="70%">
          <stop offset="0%" stopColor={light} />
          <stop offset="55%" stopColor={base} />
          <stop offset="100%" stopColor={shade} />
        </radialGradient>
        <radialGradient id="nd-glow" cx="50%" cy="50%" r="50%">
          <stop offset="70%" stopColor={base} stopOpacity="0.35" />
          <stop offset="100%" stopColor={base} stopOpacity="0" />
        </radialGradient>
        <clipPath id="nd-clip">
          <circle cx="100" cy="100" r="72" />
        </clipPath>
      </defs>
      <circle cx="100" cy="100" r="96" fill="url(#nd-glow)" />
      <circle cx="100" cy="100" r="72" fill="url(#nd-body)" />
      <g clipPath="url(#nd-clip)" fill={shade} opacity="0.45">
        {banded ? (
          <>
            <rect x="20" y="70" width="160" height="10" rx="5" />
            <rect x="20" y="100" width="160" height="16" rx="8" opacity="0.7" />
            <rect x="20" y="132" width="160" height="8" rx="4" />
          </>
        ) : (
          <>
            <path d="M48 78c14-12 34-6 40 6s-8 22-22 20-30-14-18-26z" />
            <path d="M110 120c18-8 40 0 42 14s-20 20-34 14-20-22-8-28z" />
            <path d="M98 52c10-6 26-2 26 8s-14 12-22 8-10-12-4-16z" />
          </>
        )}
      </g>
      <circle cx="100" cy="100" r="72" fill="none" stroke="#000" strokeOpacity="0.25" />
    </svg>
  );
};

const Field = ({ label, value }) => (
  <div>
    <dt className="text-[10px] font-mono uppercase tracking-widest text-exosignal-text-muted">
      {label}
    </dt>
    <dd className="text-lg text-white">{value ?? '—'}</dd>
  </div>
);

/** The latest year's discoveries, one at a time, with the planet drawn by size class. */
const NewDiscoveryCard = ({ summary }) => {
  const navigate = useNavigate();
  const [index, setIndex] = useState(0);
  const spotlight = summary.data?.spotlight || [];
  const planet = spotlight[Math.min(index, spotlight.length - 1)];
  const step = (delta) => setIndex((i) => (i + delta + spotlight.length) % spotlight.length);

  return (
    <DashboardPanel
      title="New Discovery"
      titleId="dash-new-discovery"
      action={
        <PanelIconButton label="Search planets" onClick={() => navigate('/explorer')}>
          <SearchIcon />
        </PanelIconButton>
      }
    >
      <PanelState resource={summary}>
        {planet ? (
          <div className="flex flex-col sm:flex-row items-center gap-6">
            <PlanetIllustration type={planet.planet_type} />
            <div className="flex-1 text-center sm:text-left space-y-3">
              <dl className="space-y-2">
                <Field label="Planet name" value={planet.planet_name} />
                <Field label="Discovery year" value={planet.discovery_year} />
                <Field label="Planet type" value={planet.planet_type} />
                <Field label="Detection method" value={planet.discovery_method} />
              </dl>
              <div className="flex items-center justify-center sm:justify-start gap-2 pt-1 font-mono text-xs">
                <button
                  type="button"
                  onClick={() => step(-1)}
                  aria-label="Previous discovery"
                  className="px-2 py-1 rounded border border-slate-700 hover:border-exosignal-cyan text-exosignal-text-secondary"
                >
                  ‹
                </button>
                <span className="text-exosignal-text-muted whitespace-nowrap">
                  {index + 1} / {spotlight.length}
                </span>
                <button
                  type="button"
                  onClick={() => step(1)}
                  aria-label="Next discovery"
                  className="px-2 py-1 rounded border border-slate-700 hover:border-exosignal-cyan text-exosignal-text-secondary"
                >
                  ›
                </button>
                <Link
                  to={`/planet/${encodeURIComponent(planet.planet_name)}`}
                  className="ml-2 text-exosignal-cyan hover:underline whitespace-nowrap"
                >
                  Details →
                </Link>
              </div>
            </div>
          </div>
        ) : (
          <p className="py-10 text-center font-mono text-xs text-exosignal-text-muted">
            No discoveries in the catalog.
          </p>
        )}
      </PanelState>
    </DashboardPanel>
  );
};

export default NewDiscoveryCard;
