import React from 'react';
import { Link } from 'react-router-dom';
import { NAV_ITEMS } from './navItems';
import StatusChip from './StatusChip';

/** The navigation menu below the xl breakpoint. */
const MobileDrawer = ({ location, favorites, systemStatus, setMobileMenuOpen }) => (
  <div className="xl:hidden border-t border-exosignal-cyan/20 bg-space-inset px-4 pt-3 pb-4 space-y-2">
    {NAV_ITEMS.map((item) => (
      <Link
        key={item.path}
        to={item.path}
        onClick={() => setMobileMenuOpen(false)}
        aria-current={location.pathname === item.path ? 'page' : undefined}
        className={`block px-3 py-2 rounded-lg text-sm font-medium ${
          location.pathname === item.path
            ? 'bg-exosignal-cyan/20 text-exosignal-cyan font-bold'
            : 'text-exosignal-text hover:bg-space-card'
        }`}
      >
        {item.icon} {item.label}
      </Link>
    ))}
    <Link
      to="/favorites"
      onClick={() => setMobileMenuOpen(false)}
      className="block px-3 py-2 rounded-lg text-sm font-medium text-amber-300 hover:bg-space-card"
    >
      ★ Watchlist ({favorites?.length || 0})
    </Link>
    <div className="px-3 pt-1">
      <StatusChip ok={systemStatus.ok} textClass="text-exosignal-cyan" />
    </div>
  </div>
);

export default MobileDrawer;
