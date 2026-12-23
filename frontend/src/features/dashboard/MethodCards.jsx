import React from 'react';
import DashboardPanel, { PanelIconButton, PanelState, RefreshIcon } from './DashboardPanel';
import { METHOD_ILLUSTRATIONS } from './MethodIllustrations';
import { formatPercent, methodShares } from './dashboardScales';

/** Share of the catalog found by each of the four main detection methods, each beside its diagram. */
const MethodCards = ({ summary }) => {
  const { total, cards, others, otherCount, otherShare } = methodShares(summary.data?.methods);
  return (
    <DashboardPanel
      title="Method"
      titleId="dash-method"
      action={
        <PanelIconButton label="Reload method shares" onClick={summary.refetch}>
          <RefreshIcon />
        </PanelIconButton>
      }
    >
      <PanelState resource={summary}>
        <ul className="grid grid-cols-1 sm:grid-cols-2 gap-x-6 gap-y-4">
          {cards.map(({ method, count, share }) => {
            const Illustration = METHOD_ILLUSTRATIONS[method];
            return (
              <li key={method} className="grid grid-cols-[1fr_auto] items-center gap-4">
                <Illustration />
                <div className="text-right min-w-[6.5rem]">
                  <p className="text-3xl font-light text-white tabular-nums">
                    {formatPercent(share)}
                  </p>
                  <p className="text-[11px] font-mono uppercase tracking-widest text-exosignal-text-muted">
                    {method}
                  </p>
                  <p className="text-[11px] font-mono text-exosignal-text-subtle">
                    {count.toLocaleString()} planets
                  </p>
                </div>
              </li>
            );
          })}
        </ul>
        {otherCount > 0 && (
          <p
            className="mt-4 text-[11px] font-mono text-exosignal-text-muted"
            title={others.map((m) => `${m.method}: ${m.count}`).join(' · ')}
          >
            Other methods: {formatPercent(otherShare)} ({otherCount.toLocaleString()} of{' '}
            {total.toLocaleString()}; {others.map((m) => m.method).join(', ')})
          </p>
        )}
      </PanelState>
    </DashboardPanel>
  );
};

export default MethodCards;
