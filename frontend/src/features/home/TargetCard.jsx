import React from 'react';
import { Link } from 'react-router-dom';
import HzBadge from '../../components/HzBadge';

/** One planet card, used for both the labelled targets and the new recommendations. */
const TargetCard = ({ target, rankLabel, scoreLabel, accentText, accentBorder, testId }) => (
  <div
    data-testid={testId}
    className={`glass-panel glass-panel-hover p-5 ${accentBorder} flex flex-col justify-between group`}
  >
    <div>
      <div className="flex items-center justify-between gap-2 mb-3">
        <span className={`text-xs font-mono font-bold ${accentText}`}>{rankLabel}</span>
        <HzBadge status={target.hz} extrapolated={target.hzExtrapolated} size="md" />
      </div>
      <Link
        to={`/planet/${encodeURIComponent(target.name)}`}
        className="block text-lg font-bold font-mono text-white hover:underline"
      >
        {target.name}
      </Link>
      <dl className="grid grid-cols-2 gap-2 my-3 text-xs bg-space-inset p-2.5 rounded-lg">
        <div>
          <dt className="text-exosignal-text-muted">Radius</dt>
          <dd className="text-white font-mono font-semibold">{target.radius}</dd>
        </div>
        <div>
          <dt className="text-exosignal-text-muted">Period</dt>
          <dd className="text-white font-mono font-semibold">{target.period}</dd>
        </div>
      </dl>
      <p className="text-xs text-exosignal-text-secondary leading-relaxed">{target.featureNote}</p>
    </div>
    <div className="pt-3 mt-4 border-t border-slate-800 flex items-center justify-between">
      <div className="text-xs text-exosignal-text-muted">
        {scoreLabel} <span className={`font-mono font-bold ${accentText}`}>{target.mlScore}</span>
      </div>
      <Link
        to={`/planet/${encodeURIComponent(target.name)}`}
        className={`text-xs font-semibold ${accentText} hover:underline`}
      >
        Why this rank →
      </Link>
    </div>
  </div>
);

export default TargetCard;
