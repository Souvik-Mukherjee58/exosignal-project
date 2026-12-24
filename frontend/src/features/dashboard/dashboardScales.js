/** Colours, groupings and log-axis helpers shared by the discovery dashboard's charts. */

// Categorical hues for the census scatter, validated with the dataviz palette checker on the dark card surface
// (#0d132c, all pairs): only three hues pass, so every rarer method folds into a neutral "Other".
export const CENSUS_GROUPS = [
  { id: 'Transit', label: 'Transit', color: '#3987e5' },
  { id: 'Radial Velocity', label: 'Radial Velocity', color: '#d95926' },
  { id: 'Microlensing', label: 'Microlensing', color: '#199e70' },
  { id: 'Other', label: 'Imaging & other', color: '#64748b' },
];
const NAMED_GROUPS = new Set(CENSUS_GROUPS.slice(0, 3).map((g) => g.id));
export const censusGroupOf = (method) => (NAMED_GROUPS.has(method) ? method : 'Other');

// The four method cards, in the order of the reference layout.
export const METHOD_CARDS = ['Transit', 'Radial Velocity', 'Microlensing', 'Imaging'];

export const methodShares = (methods = []) => {
  const total = methods.reduce((sum, m) => sum + m.count, 0);
  const byName = Object.fromEntries(methods.map((m) => [m.method, m.count]));
  const pct = (count) => (total ? (100 * count) / total : 0);
  const cards = METHOD_CARDS.map((method) => ({
    method,
    count: byName[method] || 0,
    share: pct(byName[method] || 0),
  }));
  const others = methods.filter((m) => !METHOD_CARDS.includes(m.method));
  const otherCount = others.reduce((sum, m) => sum + m.count, 0);
  return { total, cards, others, otherCount, otherShare: pct(otherCount) };
};

// Rows of the API's compact [name, period, mass, method, year] arrays as objects.
export const censusRows = (census) =>
  (census?.points || []).map(([name, period, mass, method, year]) => ({
    name,
    period,
    mass,
    method,
    year,
    group: censusGroupOf(method),
  }));

export const hostStarRows = (hostStars) =>
  (hostStars?.stars || []).map(([name, teff, luminosity, radius, planets]) => ({
    name,
    teff,
    luminosity,
    radius,
    planets,
    spectralClass: spectralClassOf(teff),
  }));

// Harvard spectral classes by effective temperature (K): lower bound of each class.
export const SPECTRAL_CLASSES = [
  { id: 'O', min: 30000, color: '#7fb2ff' },
  { id: 'B', min: 10000, color: '#9cc3ff' },
  { id: 'A', min: 7500, color: '#c7dbff' },
  { id: 'F', min: 6000, color: '#eef2f8' },
  { id: 'G', min: 5200, color: '#ffe8b8' },
  { id: 'K', min: 3700, color: '#ffb46b' },
  { id: 'M', min: 0, color: '#ff7a45' },
];
export const spectralClassOf = (teff) =>
  (SPECTRAL_CLASSES.find((c) => teff >= c.min) || SPECTRAL_CLASSES.at(-1)).id;
export const spectralColor = (id) => SPECTRAL_CLASSES.find((c) => c.id === id)?.color;

/** Powers of ten spanning [min, max], for log-scale ticks. */
export const decadeTicks = (min, max) => {
  if (!(min > 0) || !(max > 0)) return [];
  const ticks = [];
  for (let e = Math.floor(Math.log10(min)); e <= Math.ceil(Math.log10(max)); e += 1) {
    ticks.push(10 ** e);
  }
  return ticks;
};

/** Domain of whole decades around the data, for a log axis. */
export const decadeDomain = (values) => {
  const positive = values.filter((v) => v > 0);
  if (!positive.length) return [1, 10];
  return [
    10 ** Math.floor(Math.log10(Math.min(...positive))),
    10 ** Math.ceil(Math.log10(Math.max(...positive))),
  ];
};

const SUPERSCRIPT = {
  '-': '⁻',
  0: '⁰',
  1: '¹',
  2: '²',
  3: '³',
  4: '⁴',
  5: '⁵',
  6: '⁶',
  7: '⁷',
  8: '⁸',
  9: '⁹',
};
const toSuperscript = (n) => [...String(n)].map((ch) => SUPERSCRIPT[ch]).join('');

/** 10⁻³, 0.01, 0.1, 1, 10, 100, 1k, 10k, 1M ... as compact tick labels. */
export const formatPow10 = (value) => {
  if (value >= 1e6) return `${+(value / 1e6).toPrecision(3)}M`;
  if (value >= 1e3) return `${+(value / 1e3).toPrecision(3)}k`;
  if (value >= 1) return `${+value.toPrecision(3)}`;
  if (value >= 0.01) return `${+value.toPrecision(2)}`;
  const exponent = Math.round(Math.log10(value));
  if (Math.abs(value / 10 ** exponent - 1) < 1e-9) return `10${toSuperscript(exponent)}`;
  return value.toExponential(1);
};

export const formatPercent = (share) => `${share.toFixed(1)}%`;
