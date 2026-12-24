import React from 'react';

/** A dashboard card: a title row with an optional action on the right, then the body. */
const DashboardPanel = ({ title, action, children, className = '', titleId }) => (
  <section
    aria-labelledby={titleId}
    className={`rounded-2xl border border-slate-700/40 bg-[#0d132c]/90 p-5 sm:p-6 shadow-lg flex flex-col ${className}`}
  >
    <div className="flex items-center justify-between gap-3 mb-4">
      <h2 id={titleId} className="text-lg font-bold font-display text-white">
        {title}
      </h2>
      {action}
    </div>
    <div className="flex-1 min-h-0">{children}</div>
  </section>
);

/** The icon button in a panel's title row (refresh, search). */
export const PanelIconButton = ({ label, onClick, children }) => (
  <button
    type="button"
    onClick={onClick}
    aria-label={label}
    title={label}
    className="w-8 h-8 grid place-items-center rounded-lg text-exosignal-cyan hover:bg-exosignal-cyan/10 focus:outline-none focus-visible:ring-2 focus-visible:ring-exosignal-cyan"
  >
    {children}
  </button>
);

export const RefreshIcon = () => (
  <svg viewBox="0 0 24 24" className="w-5 h-5" fill="none" stroke="currentColor" strokeWidth="2">
    <path d="M20 12a8 8 0 1 1-2.34-5.66" strokeLinecap="round" />
    <path d="M20 4v5h-5" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
);

export const SearchIcon = () => (
  <svg viewBox="0 0 24 24" className="w-5 h-5" fill="none" stroke="currentColor" strokeWidth="2">
    <circle cx="11" cy="11" r="7" />
    <path d="m20 20-3.5-3.5" strokeLinecap="round" />
  </svg>
);

/** Loading, error (with retry) or the content, for one panel's dataset. */
export const PanelState = ({ resource, children, loadingText = 'Loading…' }) => {
  if (resource.loading) {
    return (
      <p role="status" className="py-10 text-center font-mono text-xs text-exosignal-text-muted">
        {loadingText}
      </p>
    );
  }
  if (resource.error) {
    return (
      <div role="alert" className="py-10 text-center font-mono text-xs space-y-3">
        <p className="text-rose-400">{resource.error}</p>
        <button type="button" onClick={resource.refetch} className="btn-secondary-glass text-xs">
          Retry
        </button>
      </div>
    );
  }
  return children;
};

export default DashboardPanel;
