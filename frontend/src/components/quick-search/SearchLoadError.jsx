import React from 'react';

/** Shown instead of the quick search when its code cannot be downloaded; the page around it stays usable. */
const SearchLoadError = ({ retry, onClose }) => (
  <div
    role="alert"
    className="fixed top-24 left-1/2 -translate-x-1/2 z-50 glass-panel px-5 py-4 flex flex-col items-center gap-3 text-sm text-exosignal-text-muted"
  >
    <p>Quick search could not be loaded.</p>
    <div className="flex gap-3">
      <button type="button" onClick={retry} className="btn-secondary-glass text-xs">
        Try again
      </button>
      <button type="button" onClick={onClose} className="btn-secondary-glass text-xs">
        Close
      </button>
    </div>
  </div>
);

export default SearchLoadError;
