import React from 'react';
import SectionDivider from '../../components/SectionDivider';

/** Section 03: the scoring framework with the live weights. */
const FrameworkSection = ({ weightsData }) => (
  <div className="space-y-4">
    <SectionDivider
      number="03"
      title="Scoring Framework & Feature Weighting"
      subtitle="The heuristic composite. The ranking itself comes from the supervised model"
      badge="FORMULATION"
      accent="emerald"
    />

    <div className="divided-compartment">
      <div className="compartment-header">
        <div>
          <h3 className="text-base font-bold text-white font-display">
            Mathematical Component Hierarchy (0–100 Scale)
          </h3>
          <span className="text-[11px] font-mono text-exosignal-text-muted">
            Dynamic weights synchronized from priority_scorer.py config via GET
            /api/v1/methodology/weights
          </span>
        </div>
        <span className="text-xs font-mono text-emerald-400">
          {weightsData ? '● Live Scorer Config' : 'Loading Scorer Config...'}
        </span>
      </div>
      <div className="p-6">
        {/* Category Weight Pills */}
        <div className="grid grid-cols-2 sm:grid-cols-5 gap-3 mb-5 font-mono text-xs">
          <div className="bg-space-inset p-3 rounded-xl border border-exosignal-cyan/30 text-center">
            <span className="text-[10px] text-exosignal-text-muted block uppercase">Planetary</span>
            <span className="text-lg font-bold text-exosignal-cyan">
              {weightsData?.percentages?.planetary_relevance ?? '—'}%
            </span>
          </div>
          <div className="bg-space-inset p-3 rounded-xl border border-blue-500/30 text-center">
            <span className="text-[10px] text-exosignal-text-muted block uppercase">
              Accessibility
            </span>
            <span className="text-lg font-bold text-blue-400">
              {weightsData?.percentages?.observational_accessibility ?? '—'}%
            </span>
          </div>
          <div className="bg-space-inset p-3 rounded-xl border border-amber-500/30 text-center">
            <span className="text-[10px] text-exosignal-text-muted block uppercase">Stellar</span>
            <span className="text-lg font-bold text-amber-400">
              {weightsData?.percentages?.stellar_characteristics ?? '—'}%
            </span>
          </div>
          <div className="bg-space-inset p-3 rounded-xl border border-purple-500/30 text-center">
            <span className="text-[10px] text-exosignal-text-muted block uppercase">
              Completeness
            </span>
            <span className="text-lg font-bold text-purple-400">
              {weightsData?.percentages?.data_quality ?? '—'}%
            </span>
          </div>
          <div className="bg-space-inset p-3 rounded-xl border border-rose-500/30 text-center col-span-2 sm:col-span-1">
            <span className="text-[10px] text-exosignal-text-muted block uppercase">Anomaly</span>
            <span className="text-lg font-bold text-rose-400">
              {weightsData?.percentages?.anomaly_score ?? '—'}%
            </span>
          </div>
        </div>

        <div className="bg-space-inset rounded-xl p-5 border border-exosignal-cyan/20">
          <pre
            className="text-xs font-mono text-exosignal-cyan leading-relaxed overflow-x-auto"
            tabIndex={0}
          >
            {`Heuristic Composite Score (0–100; not used for the ranking)
├── Planetary Relevance (${weightsData?.percentages?.planetary_relevance ?? '—'}%)
│   ├── Earth Similarity Index (ESI) (Schulze-Makuch et al. 2011)
│   ├── Circumstellar Habitable Zone Position (Kopparapu et al. 2014)
│   └── Planetary Radius Envelope (Terrestrial / Super-Earth regime)
├── Observational Accessibility (${weightsData?.percentages?.observational_accessibility ?? '—'}%)
│   ├── Distance
│   ├── 2MASS K (or J) Magnitude
│   └── Transit Depth and Period Proxy
├── Stellar Characteristics (${weightsData?.percentages?.stellar_characteristics ?? '—'}%)
│   ├── Host Star Effective Temperature (Teff)
│   ├── Stellar Radius (R☉) — smaller dwarfs maximize transit depth
│   └── Stellar Metallicity
├── Data Quality & Completeness (${weightsData?.percentages?.data_quality ?? '—'}%)
│   └── Non-missing parameter coverage across critical orbital elements
└── Anomaly Index (${weightsData?.percentages?.anomaly_score ?? '—'}%)
    ├── Isolation Forest Outlier Score
    └── Local Outlier Factor (LOF) density deviation`}
          </pre>
        </div>
      </div>
    </div>
  </div>
);

export default FrameworkSection;
