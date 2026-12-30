import React from 'react';
import { Link } from 'react-router-dom';
import { useFavorites } from '../context/FavoritesContext';
import { formatAnomaly, formatDistance, getHZColor, getCleanHostStar } from '../utils/formatters';
import { HzExtrapolatedBadge } from '../components/HzBadge';
import { hzStatusNote } from '../utils/hzStatus';
import { motion } from 'framer-motion';
import { PriorityScoreDisplay } from '../components/PriorityBadge';

const Favorites = () => {
  const { favorites, removeFavorite } = useFavorites();

  if (favorites.length === 0) {
    return (
      <div className="text-center py-16">
        <div className="text-6xl mb-4">⭐</div>
        <h1 className="text-2xl font-bold text-exosignal-text mb-2">No favorites yet</h1>
        <p className="text-exosignal-text/70 mb-6">
          Start exploring and bookmark your favorite exoplanets!
        </p>
        <Link
          to="/top-targets"
          className="inline-block bg-exosignal-accent text-space-dark px-6 py-3 rounded-lg font-semibold hover:bg-exosignal-cyan transition"
        >
          Explore Top Targets
        </Link>
      </div>
    );
  }

  return (
    <div>
      <h1 className="text-3xl font-bold text-exosignal-text mb-4">Your Favorites</h1>
      <p className="text-exosignal-text/70 mb-6">Your bookmarked exoplanets for quick access.</p>

      <div className="bg-space-darker rounded-lg border border-exosignal-cyan/20 overflow-x-auto">
        <table className="min-w-full divide-y divide-exosignal-cyan/10">
          <thead className="bg-space-dark">
            <tr>
              <th className="px-6 py-3 text-left text-xs font-medium text-exosignal-text/70 uppercase">
                Planet
              </th>
              <th className="px-6 py-3 text-left text-xs font-medium text-exosignal-text/70 uppercase">
                Host Star
              </th>
              <th className="px-6 py-3 text-left text-xs font-medium text-exosignal-text/70 uppercase">
                Distance
              </th>
              <th className="px-6 py-3 text-left text-xs font-medium text-exosignal-text/70 uppercase">
                Priority
              </th>
              <th className="px-6 py-3 text-left text-xs font-medium text-exosignal-text/70 uppercase">
                Anomaly
              </th>
              <th className="px-6 py-3 text-left text-xs font-medium text-exosignal-text/70 uppercase">
                HZ Status
              </th>
              <th className="px-6 py-3 text-left text-xs font-medium text-exosignal-text/70 uppercase">
                Actions
              </th>
            </tr>
          </thead>
          <tbody className="divide-y divide-exosignal-cyan/10">
            {favorites.map((planet, index) => (
              <motion.tr
                key={planet.planet_name}
                initial={{ opacity: 0, y: 20 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ delay: index * 0.05 }}
                className="hover:bg-space-dark/50"
              >
                <td className="px-6 py-4 text-exosignal-text font-medium">
                  <Link
                    to={`/planet/${encodeURIComponent(planet.planet_name)}`}
                    className="hover:text-exosignal-accent-light"
                  >
                    {planet.planet_name}
                  </Link>
                </td>
                <td className="px-6 py-4 text-exosignal-text/70">{getCleanHostStar(planet)}</td>
                <td className="px-6 py-4 text-exosignal-text/70">
                  {formatDistance(planet.distance)}
                </td>
                <td className="px-6 py-4 text-exosignal-accent-light font-semibold">
                  <PriorityScoreDisplay planet={planet} />
                  {planet.priority_rank ? ` (#${planet.priority_rank})` : ''}
                </td>
                <td className="px-6 py-4 text-exosignal-text/70">
                  {formatAnomaly(planet.anomaly_score)}
                </td>
                <td className="px-6 py-4">
                  <span
                    title={hzStatusNote(planet.hz_status, planet.hz_extrapolated)}
                    className={`inline-block whitespace-nowrap text-xs px-2 py-1 rounded-full font-semibold text-space-void
                    ${getHZColor(planet.hz_status)}`}
                  >
                    {planet.hz_status || 'Insufficient data'}
                  </span>{' '}
                  <HzExtrapolatedBadge
                    status={planet.hz_status}
                    extrapolated={planet.hz_extrapolated}
                  />
                </td>
                <td className="px-6 py-4">
                  <button
                    onClick={() => removeFavorite(planet.planet_name)}
                    className="text-exosignal-red hover:text-red-400 transition"
                    title="Remove from favorites"
                  >
                    ✕
                  </button>
                </td>
              </motion.tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
};

export default Favorites;
