import React from 'react';
import { useDashboardData } from '../features/dashboard/hooks/useDashboardData';
import NewDiscoveryCard from '../features/dashboard/NewDiscoveryCard';
import MethodCards from '../features/dashboard/MethodCards';
import CensusScatter from '../features/dashboard/CensusScatter';
import PlanetTypesRings from '../features/dashboard/PlanetTypesRings';
import HrDiagram from '../features/dashboard/HrDiagram';
import GoldilocksCalculator from '../features/dashboard/GoldilocksCalculator';

/** Discovery dashboard: the whole NASA Exoplanet Archive catalog, not only the transiting planets ExoSignal ranks. */
const Dashboard = () => {
  const { summary, census, hostStars, censusPoints, stars } = useDashboardData();

  return (
    <div className="space-y-6">
      <header className="space-y-1">
        <h1 className="text-3xl sm:text-4xl font-bold text-white font-display">
          Exoplanet Discoveries Dashboard
        </h1>
        <p className="text-sm font-mono text-exosignal-text-muted">
          Every confirmed planet in the served NASA Exoplanet Archive catalog
          {summary.data ? ` (${summary.data.total_planets.toLocaleString()} planets)` : ''}.
        </p>
      </header>

      <div className="grid grid-cols-1 lg:grid-cols-[2fr_3fr] gap-6">
        <NewDiscoveryCard summary={summary} />
        <MethodCards summary={summary} />
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-[3fr_2fr] gap-6">
        <CensusScatter census={census} points={censusPoints} />
        <PlanetTypesRings summary={summary} />
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-[3fr_2fr] gap-6 items-start">
        <HrDiagram hostStars={hostStars} stars={stars} />
        <GoldilocksCalculator />
      </div>
    </div>
  );
};

export default Dashboard;
