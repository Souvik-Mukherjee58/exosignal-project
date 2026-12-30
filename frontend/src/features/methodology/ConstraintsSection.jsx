import React from 'react';
import SectionDivider from '../../components/SectionDivider';

/** Section 04: the scientific guardrails. */
const ConstraintsSection = () => (
  <div className="space-y-4">
    <SectionDivider
      number="04"
      title="Scientific Constraints & Guardrails"
      subtitle="Caveats and methodological boundaries"
      badge="GUARDRAILS"
      accent="amber"
    />

    <div className="divided-compartment p-6">
      <div className="space-y-4 text-xs font-mono">
        <div className="p-4 rounded-xl bg-space-inset border border-emerald-500/20">
          <span className="text-emerald-400 font-bold block mb-1">
            01 // No Extraterrestrial Claims
          </span>
          <p className="text-exosignal-text-secondary leading-relaxed">
            Priority scores indicate suitability for atmospheric characterization with current
            spectroscopic hardware. A high priority score is not a probability of life. A high
            anomaly score means that a planet is a statistical outlier in the catalogue, often
            because of unusual or uncertain data; it is not evidence of extraterrestrial activity.
          </p>
        </div>

        <div className="p-4 rounded-xl bg-space-inset border border-exosignal-cyan/20">
          <span className="text-exosignal-cyan font-bold block mb-1">02 // Missing Data</span>
          <p className="text-exosignal-text-secondary leading-relaxed">
            Missing values are shown as missing. Inside the models they are handled by an empirical
            mass estimate, by median imputation (ranking and anomaly models) or by a neutral default
            (heuristic score). These substitutes are modelling assumptions, not measurements.
          </p>
        </div>

        <div className="p-4 rounded-xl bg-space-inset border border-amber-500/20">
          <span className="text-amber-400 font-bold block mb-1">
            03 // Habitable Zone Approximations
          </span>
          <p className="text-exosignal-text-secondary leading-relaxed">
            Circumstellar habitable zone boundaries follow Kopparapu et al. (2014) 1D
            radiative-convective models for a planet of 1 Earth mass, fitted for host stars of
            2600–7200 K. For a star outside that range the position is computed at its own
            temperature and at the nearest end of the range. If both agree, it is shown and marked
            “extrapolated”, which does not show that it is correct; if not, the status is “Outside
            model range”. Lying inside the zone does not show that a planet is habitable.
          </p>
        </div>
      </div>
    </div>
  </div>
);

export default ConstraintsSection;
