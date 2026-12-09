import React from 'react';
import { reloadPage } from '../../components/ErrorBoundary';

/** Holds the orbit animation's place (its canvas is `size` pixels square) while its code downloads. */
export const OrbitPlaceholder = ({ size }) => (
  <div
    className="w-full flex items-center justify-center text-sm text-exosignal-text-muted"
    style={{ minHeight: size }}
  >
    Loading the orbit animation…
  </div>
);

/** The rest of the hero stays usable when the animation's code cannot be downloaded or the animation fails. */
export const OrbitError = ({ retry, size }) => (
  <div
    role="alert"
    className="w-full flex flex-col items-center justify-center gap-3 text-sm text-exosignal-text-muted text-center px-4"
    style={{ minHeight: size }}
  >
    <p>The orbit animation could not be loaded.</p>
    <div className="flex flex-wrap justify-center gap-3">
      <button type="button" onClick={retry} className="btn-secondary-glass text-xs">
        Try again
      </button>
      <button type="button" onClick={reloadPage} className="btn-secondary-glass text-xs">
        Reload page
      </button>
    </div>
  </div>
);
