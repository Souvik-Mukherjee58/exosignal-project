import { useState, useEffect, useMemo } from 'react';
import { useTopTargets } from '../../../hooks/usePlanets';
import { useAnalytics } from '../../../hooks/useAnalytics';
import { formatPriority } from '../../../utils/formatters';
import { calculateHzPieData } from '../../../utils/hzDonut';
import { modelsApi, planetsApi } from '../../../services/api';
import { FEATURE_LABEL_MAP } from '../constants';
import { productionMetrics } from '../productionMetrics';

const formatRadius = (r) => (r ? `${Number(r).toFixed(2)} R⊕` : 'not in archive');
const formatPeriodDays = (p) => (p ? `${Number(p).toFixed(1)} days` : 'not in archive');

/** Everything the landing page loads, and the values derived from it. */
export const useHomeData = () => {
  const {
    planets: topPlanets,
    loading: topLoading,
    error: topError,
    refetch: refetchTop,
  } = useTopTargets(8);
  const [knownTargets, setKnownTargets] = useState([]);
  const { stats, loading: statsLoading, error: statsError, refetch: refetchStats } = useAnalytics();
  const [benchmark, setBenchmark] = useState(null);
  const [featureImportances, setFeatureImportances] = useState(null);

  useEffect(() => {
    modelsApi
      .getBenchmark('test')
      .then((res) => setBenchmark(res))
      .catch(() => null);

    modelsApi
      .getFeatureImportance()
      .then((res) => setFeatureImportances(res))
      .catch(() => null);

    planetsApi
      .getKnownTargets()
      .then((res) => setKnownTargets(Array.isArray(res) ? res : []))
      .catch(() => setKnownTargets([]));
  }, []);

  // The top targets and the analytics are the core of the page: the loading screen covers only their first load,
  // so a later refetch never blanks the page back to the spinner. The other sources show placeholders instead.
  const error = topError || statsError;
  const coreLoaded = !topLoading && !statsLoading && !error;
  const [loadedOnce, setLoadedOnce] = useState(false);
  useEffect(() => {
    if (coreLoaded) setLoadedOnce(true);
  }, [coreLoaded]);
  const retry = () => {
    refetchTop();
    refetchStats();
  };

  // Feature weights of the logistic regression (|standardized coefficient|), signed by direction
  const featureChartData = useMemo(() => {
    if (!Array.isArray(featureImportances?.top_features)) return [];
    return featureImportances.top_features
      .filter((f) => Number.isFinite(f.coefficient ?? f.gain))
      .slice(0, 8)
      .map((f) => {
        const coef = f.coefficient ?? f.gain;
        return {
          feature: FEATURE_LABEL_MAP[f.feature] || f.feature,
          coefficient: Number(Number(coef).toFixed(3)),
          abs_coefficient: Number(Math.abs(coef).toFixed(3)),
          direction: coef >= 0 ? 'positive' : 'negative',
        };
      });
  }, [featureImportances]);

  // Text alternative of the chart, generated from the same data
  const featureSummary = useMemo(
    () =>
      featureChartData
        .map((d) => `${d.feature} ${d.coefficient > 0 ? '+' : ''}${d.coefficient}`)
        .join(', '),
    [featureChartData]
  );

  const productionModel = useMemo(() => productionMetrics(benchmark), [benchmark]);

  // Planets labelled as JWST targets (labels are NOT human-verified), with out-of-fold rank
  const labelledTargets = useMemo(() => {
    if (!Array.isArray(knownTargets)) return [];
    return knownTargets
      .filter(
        (planet) =>
          Boolean(planet.is_jwst_target || planet.already_observed_jwst) &&
          planet.already_observed_jwst !== false
      )
      .slice(0, 4)
      .map((planet, index) => ({
        name: planet.planet_name || `Target ${index + 1}`,
        oofRank: planet.oof_ml_rank ?? planet.priority_rank ?? index + 1,
        radius: formatRadius(planet.planet_radius),
        period: formatPeriodDays(planet.orbital_period),
        hz: planet.hz_status || 'Insufficient data',
        hzExtrapolated: planet.hz_extrapolated,
        mlScore: formatPriority(
          planet.oof_priority_score ?? planet.ml_priority_score ?? planet.priority_score
        ),
        featureNote: `${
          planet.kempton_size_class || 'Spectroscopic'
        } planet labelled as a JWST target (label not human-verified)`,
      }));
  }, [knownTargets]);

  // Highly ranked planets that the label set does not list as JWST targets
  const newRecommendations = useMemo(() => {
    if (!Array.isArray(topPlanets)) return [];
    return topPlanets
      .filter((planet) => !planet.already_observed_jwst && !planet.is_jwst_target)
      .slice(0, 4)
      .map((planet, index) => ({
        name: planet.planet_name || `Candidate ${index + 1}`,
        rank: planet.unobserved_rank ?? planet.priority_rank ?? index + 1,
        radius: formatRadius(planet.planet_radius),
        period: formatPeriodDays(planet.orbital_period),
        hz: planet.hz_status || 'Insufficient data',
        hzExtrapolated: planet.hz_extrapolated,
        mlScore: formatPriority(planet.ml_priority_score ?? planet.priority_score),
        featureNote: `${
          planet.kempton_size_class || 'Spectroscopic'
        } planet that is not labelled as a JWST target`,
      }));
  }, [topPlanets]);

  const insideHz = useMemo(
    () =>
      calculateHzPieData(stats?.hz_distribution, stats?.total_planets).find(
        (d) => d.name === 'Inside HZ'
      ) || null,
    [stats?.hz_distribution, stats?.total_planets]
  );

  const apText =
    typeof productionModel?.ap === 'number'
      ? `${productionModel.ap.toFixed(4)} ± ${
          typeof productionModel.ap_std === 'number' ? productionModel.ap_std.toFixed(4) : '—'
        }`
      : '—';

  return {
    loading: !loadedOnce,
    error,
    retry,
    stats,
    benchmark,
    featureImportances,
    featureChartData,
    featureSummary,
    productionModel,
    labelledTargets,
    newRecommendations,
    insideHz,
    apText,
  };
};
