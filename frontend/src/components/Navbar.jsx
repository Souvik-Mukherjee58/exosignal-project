import React, { Suspense, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { useFavorites } from '../context/FavoritesContext';
import ErrorBoundary from './ErrorBoundary';
import SearchLoadError from './quick-search/SearchLoadError';
import { lazyWithRetry } from '../utils/lazyWithRetry';
import { NAV_ITEMS } from './navbar/navItems';
import StatusChip from './navbar/StatusChip';
import { useQuickSearchShortcuts } from './navbar/useQuickSearchShortcuts';
import { useSystemStatus } from './navbar/useSystemStatus';
import MobileDrawer from './navbar/MobileDrawer';

// Downloaded the first time search is opened: its own chunk, so the index chunk stays smaller.
const QuickSearchModal = lazyWithRetry(() => import('./QuickSearchModal'));

const Navbar = () => {
  const location = useLocation();
  const { favorites } = useFavorites();
  const systemStatus = useSystemStatus();
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [quickSearchOpen, setQuickSearchOpen] = useState(false);

  // Global keyboard shortcut: Ctrl+K or / to open Quick Search
  useQuickSearchShortcuts(setQuickSearchOpen);

  return (
    <header className="sticky top-0 z-50 backdrop-blur-md bg-space-overlay border-b border-exosignal-cyan/20 shadow-2xl">
      <div className="max-w-7xl 2xl:max-w-[1800px] mx-auto px-4 sm:px-6 lg:px-8">
        <div className="flex items-center justify-between h-20">
          {/* Logo & Brand */}
          <div className="flex items-center space-x-3">
            <Link to="/" className="flex items-center space-x-3 group">
              <div className="relative w-10 h-10 flex items-center justify-center rounded-xl bg-gradient-to-br from-exosignal-cyan/20 to-exosignal-purple/30 border border-exosignal-cyan/40 shadow-neon-cyan transition-transform group-hover:scale-105">
                <svg
                  className="w-6 h-6 text-exosignal-cyan"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                >
                  <circle
                    cx="12"
                    cy="12"
                    r="5"
                    fill="currentColor"
                    fillOpacity="0.3"
                    stroke="currentColor"
                  />
                  <ellipse
                    cx="12"
                    cy="12"
                    rx="10"
                    ry="4"
                    stroke="currentColor"
                    strokeDasharray="2 2"
                    transform="rotate(-25 12 12)"
                  />
                </svg>
                <span className="absolute -top-1 -right-1 w-2.5 h-2.5 rounded-full bg-emerald-400 animate-ping"></span>
                <span className="absolute -top-1 -right-1 w-2.5 h-2.5 rounded-full bg-emerald-400"></span>
              </div>
              <div className="flex flex-col">
                <div className="flex items-center space-x-2">
                  <span className="font-orbitron text-lg min-[380px]:text-xl sm:text-2xl font-black tracking-wider text-white group-hover:text-exosignal-cyan transition-colors">
                    EXO<span className="planet-font-animated">SIGNAL</span>
                  </span>

                  <span className="hidden sm:inline lg:hidden whitespace-nowrap text-[10px] font-mono tracking-widest uppercase px-2 py-0.5 rounded-full bg-exosignal-cyan/15 text-exosignal-cyan border border-exosignal-cyan/30">
                    ML RANKER
                  </span>
                </div>
                <span className="text-[11px] font-mono text-exosignal-text-muted hidden sm:inline xl:hidden">
                  Atmospheric Spectroscopy Prioritization
                </span>
              </div>
            </Link>
          </div>

          {/* Desktop Navigation Links */}
          <nav className="hidden xl:flex items-center space-x-1" aria-label="Main Navigation">
            {NAV_ITEMS.map((item) => {
              const isActive = location.pathname === item.path;
              return (
                <Link
                  key={item.path}
                  to={item.path}
                  aria-current={isActive ? 'page' : undefined}
                  className={`relative px-1.5 2xl:px-2.5 py-2 rounded-xl text-[13px] 2xl:text-sm font-semibold whitespace-nowrap transition-all duration-200 flex items-center space-x-1.5 ${
                    isActive
                      ? 'text-white bg-exosignal-cyan/15 border border-exosignal-cyan/40 shadow-neon-cyan'
                      : 'text-exosignal-text-secondary hover:text-white hover:bg-space-card'
                  }`}
                >
                  <span className="text-xs hidden min-[2100px]:inline" aria-hidden="true">
                    {item.icon}
                  </span>
                  <span>{item.label}</span>
                </Link>
              );
            })}
          </nav>

          {/* Telemetry Chip, Quick Search & Favorites (Desktop) */}
          <div className="hidden xl:flex items-center space-x-2 whitespace-nowrap">
            {/* Quick Search Trigger Pill */}
            <button
              onClick={() => setQuickSearchOpen(true)}
              aria-label="Search Ctrl+K: find targets and launch SHAP (or press /)"
              className="glass-pill hover:border-exosignal-cyan/60 text-xs font-mono text-exosignal-text-secondary hover:text-white transition-all flex items-center space-x-1.5 cursor-pointer bg-space-inset"
              title="Search targets & launch SHAP (Ctrl+K or /)"
            >
              <span className="text-exosignal-cyan" aria-hidden="true">
                🔍
              </span>
              <span className="hidden 2xl:inline">Search</span>
              <kbd className="text-[10px] bg-space-card px-1.5 py-0.5 rounded border border-slate-700 text-slate-400 font-mono">
                Ctrl+K
              </kbd>
            </button>

            {/* Live System Telemetry */}
            <StatusChip
              ok={systemStatus.ok}
              textClass="text-exosignal-cyan sr-only 2xl:not-sr-only"
            />

            {/* Favorites Counter Pill */}
            <Link
              to="/favorites"
              aria-label={`Saved Watchlist Targets, ${favorites?.length || 0} targets`}
              className="glass-pill hover:border-exosignal-purple/60 text-xs font-mono text-exosignal-text-secondary transition-colors"
              title="Saved Watchlist Targets"
            >
              <span className="text-amber-400" aria-hidden="true">
                ★
              </span>
              <span className="hidden 2xl:inline">Watchlist</span>
              {favorites && favorites.length > 0 && (
                <span className="px-1.5 py-0.2 rounded-full bg-amber-500/20 text-amber-300 font-bold text-[11px]">
                  {favorites.length}
                </span>
              )}
            </Link>
          </div>

          {/* Quick Search & Favorites on Tablet/Mobile */}
          <div className="flex xl:hidden items-center space-x-2 ml-auto mr-2">
            <button
              onClick={() => setQuickSearchOpen(true)}
              aria-label="Quick Search Targets"
              className="glass-pill text-xs font-mono text-exosignal-cyan flex items-center space-x-1"
              title="Quick Search"
            >
              <span aria-hidden="true">🔍</span>
              <span className="hidden sm:inline">Search</span>
            </button>
            <Link
              to="/favorites"
              aria-label={`Watchlist with ${favorites?.length || 0} items`}
              className="hidden sm:flex glass-pill text-xs font-mono text-amber-300"
            >
              ★ Watchlist {favorites && favorites.length > 0 && `(${favorites.length})`}
            </Link>
          </div>

          {/* Mobile Menu Button */}
          <div className="xl:hidden flex items-center">
            <button
              onClick={() => setMobileMenuOpen(!mobileMenuOpen)}
              aria-label={mobileMenuOpen ? 'Close navigation menu' : 'Open navigation menu'}
              aria-expanded={mobileMenuOpen}
              className="p-2 rounded-lg bg-space-card border border-exosignal-cyan/30 text-exosignal-cyan"
            >
              <svg
                className="w-6 h-6"
                fill="none"
                stroke="currentColor"
                viewBox="0 0 24 24"
                aria-hidden="true"
              >
                {mobileMenuOpen ? (
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    strokeWidth="2"
                    d="M6 18L18 6M6 6l12 12"
                  />
                ) : (
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    strokeWidth="2"
                    d="M4 6h16M4 12h16M4 18h16"
                  />
                )}
              </svg>
            </button>
          </div>
        </div>
      </div>

      {/* Mobile Drawer */}
      {mobileMenuOpen && (
        <MobileDrawer
          location={location}
          favorites={favorites}
          systemStatus={systemStatus}
          setMobileMenuOpen={setMobileMenuOpen}
        />
      )}

      {/* Quick Search Modal: mounted only while open */}
      {quickSearchOpen && (
        <ErrorBoundary
          label="Quick search"
          onRetry={QuickSearchModal.retry}
          fallback={(props) => (
            <SearchLoadError {...props} onClose={() => setQuickSearchOpen(false)} />
          )}
        >
          <Suspense fallback={null}>
            <QuickSearchModal isOpen onClose={() => setQuickSearchOpen(false)} />
          </Suspense>
        </ErrorBoundary>
      )}
    </header>
  );
};

export default Navbar;
