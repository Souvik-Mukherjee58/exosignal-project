import { useMemo } from 'react';
import { dashboardApi } from '../../../services/api';
import { useApiResource } from '../../../hooks/useApiResource';
import { censusRows, hostStarRows } from '../dashboardScales';

/** The dashboard's three datasets, each loaded and retried on its own so one failure leaves the rest visible. */
export function useDashboardData() {
  const summary = useApiResource((signal) => dashboardApi.getSummary({ signal }), 'summary', {
    initialData: null,
    errorMessage: 'Could not load the discovery summary.',
  });
  const census = useApiResource((signal) => dashboardApi.getCensus({ signal }), 'census', {
    initialData: null,
    errorMessage: 'Could not load the exoplanet census.',
  });
  const hostStars = useApiResource((signal) => dashboardApi.getHostStars({ signal }), 'stars', {
    initialData: null,
    errorMessage: 'Could not load the host stars.',
  });

  const censusPoints = useMemo(() => censusRows(census.data), [census.data]);
  const stars = useMemo(() => hostStarRows(hostStars.data), [hostStars.data]);

  return { summary, census, hostStars, censusPoints, stars };
}
