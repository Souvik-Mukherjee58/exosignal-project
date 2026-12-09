import React, { Suspense } from 'react';
import { Link } from 'react-router-dom';
import ErrorBoundary from '../../components/ErrorBoundary';
import { lazyWithRetry } from '../../utils/lazyWithRetry';
import { OrbitError, OrbitPlaceholder } from './OrbitFallbacks';

// Not needed for the first paint: its own chunk, so the index chunk stays smaller.
const PlanetOrbitCanvas = lazyWithRetry(() => import('../../components/PlanetOrbitCanvas'));
const ORBIT_SIZE = 320;

/** Heading, summary and the main links. */
const HeroSection = ({ stats }) => (
  <section className="relative pt-6 pb-4 overflow-hidden">
    <div className="absolute top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2 w-[800px] h-[450px] bg-gradient-to-tr from-exosignal-cyan/15 via-exosignal-purple/10 to-transparent blur-3xl pointer-events-none rounded-full"></div>

    <div className="relative max-w-7xl mx-auto grid grid-cols-1 lg:grid-cols-12 gap-8 items-center">
      <div className="lg:col-span-7 space-y-6 text-center lg:text-left">
        <div className="inline-flex flex-wrap items-center justify-center gap-x-2 px-3.5 py-1.5 rounded-2xl sm:rounded-full bg-space-surface/90 border border-exosignal-cyan/40 text-xs font-orbitron text-exosignal-cyan">
          <span>NASA EXOPLANET ARCHIVE</span>
          <span className="text-exosignal-cyan/50">•</span>
          <span>RANKING MODEL</span>
          <span className="text-exosignal-cyan/50">•</span>
          <span>EXPLAINED SCORES</span>
        </div>

        <h1 className="text-3xl sm:text-5xl lg:text-6xl font-black text-white tracking-tight leading-[1.1] font-display">
          Target Prioritization for{' '}
          <span className="planet-font-animated font-orbitron block mt-2 text-2xl sm:text-4xl lg:text-5xl">
            Exoplanet Spectroscopy
          </span>
        </h1>

        <p className="text-base sm:text-lg text-exosignal-text-secondary max-w-2xl leading-relaxed">
          Telescope time on JWST is scarce. ExoSignal ranks known transiting planets by how
          promising they look for transmission spectroscopy, and shows which planet properties drive
          each rank. It is an exploratory ranking: no score is a probability of life.
        </p>

        <div className="flex flex-wrap items-center justify-center lg:justify-start gap-4 pt-2">
          <Link to="/explorer" className="btn-primary-glow font-orbitron text-sm">
            <span>
              Explore {stats?.total_planets ? `${stats.total_planets.toLocaleString()} ` : ''}
              planets
            </span>
          </Link>
          <Link to="/top-targets" className="btn-secondary-glass font-orbitron text-xs">
            <span>Top targets</span>
          </Link>
          <Link
            to="/methodology"
            className="text-sm text-exosignal-text-secondary hover:text-white underline-offset-4 hover:underline"
          >
            How it works
          </Link>
        </div>
      </div>

      <div className="lg:col-span-5 flex justify-center">
        <div className="divided-compartment p-5 w-full max-w-md bg-space-inset border-exosignal-cyan/30">
          <ErrorBoundary
            label="Orbit animation"
            onRetry={PlanetOrbitCanvas.retry}
            fallback={(props) => <OrbitError {...props} size={ORBIT_SIZE} />}
          >
            <Suspense fallback={<OrbitPlaceholder size={ORBIT_SIZE} />}>
              <PlanetOrbitCanvas
                initialPlanet="trappist1e"
                size={ORBIT_SIZE}
                showControls={true}
                interactive={true}
              />
            </Suspense>
          </ErrorBoundary>
        </div>
      </div>
    </div>
  </section>
);

export default HeroSection;
