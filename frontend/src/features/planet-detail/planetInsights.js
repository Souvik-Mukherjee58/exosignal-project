import { formatPriority, formatDistance } from '../../utils/formatters';
import { OUTSIDE_MODEL_RANGE, hzStatusNote } from '../../utils/hzStatus';

// Text and presets derived from one planet record, for the Ranking Summary, the follow-up methods and the orbit view.
export const getDynamicExplanation = (planet) => {
  if (planet.explanation) return planet.explanation;
  if (!planet.priority_components) return 'Detailed breakdown unavailable for this target.';

  const hzNote = hzStatusNote(planet.hz_status, planet.hz_extrapolated);
  const hzPosition =
    planet.hz_status === 'Inside HZ'
      ? 'Its orbit lies inside the model habitable zone of its host star (an orbital distance range; it says nothing about surface conditions).'
      : planet.hz_status === 'Near HZ'
        ? 'It orbits near the model habitable zone boundary.'
        : planet.hz_status === 'Outside HZ'
          ? 'It orbits outside the model habitable zone.'
          : planet.hz_status === OUTSIDE_MODEL_RANGE
            ? 'Its habitable zone position is not modelled.'
            : 'Its habitable zone position is unknown (insufficient data).';
  const hzDesc = hzNote ? `${hzPosition} ${hzNote}` : hzPosition;

  const teqDesc = planet.equilibrium_temperature
    ? `an equilibrium temperature of ~${Math.round(planet.equilibrium_temperature)} K`
    : 'no equilibrium temperature in the archive';

  if (planet.priority_score != null) {
    return `${planet.planet_name} has a ranking score of ${formatPriority(
      planet.priority_score
    )}/100 (not a probability). ${hzDesc} Its estimated distance is ${formatDistance(
      planet.distance
    )} with ${teqDesc}.`;
  }
  return `${planet.planet_name} is currently not eligible for priority ranking (${
    planet.exclusion_reason || 'non-transiting or missing parameter'
  }). ${hzDesc} Its estimated distance is ${formatDistance(planet.distance)} with ${teqDesc}.`;
};

export const getSuggestedObservations = (planet) => {
  const list = [];
  const isTransiting = planet.is_transiting === true;
  const sma = planet.semi_major_axis;
  const teq = planet.equilibrium_temperature;

  if (isTransiting) {
    list.push({
      title: 'Transmission Spectroscopy (JWST NIRSpec / HST WFC3)',
      desc: `Because ${planet.planet_name} transits its host star, transmission spectroscopy during primary transit is geometrically possible. Detectability depends on the atmosphere, which this catalogue does not model.`,
    });
  }

  if (teq && teq > 600) {
    list.push({
      title: 'Secondary Eclipse / Thermal Emission',
      desc: `With an equilibrium temperature of ~${Math.round(
        teq
      )} K, secondary eclipse measurements can probe dayside thermal emission and atmospheric albedo.`,
    });
  }

  list.push({
    title: 'High-Precision Radial Velocity (ESPRESSO / HARPS-N)',
    desc: 'High-resolution Doppler spectroscopy to refine dynamical planetary mass, constrain orbital eccentricity, and verify multi-planet architecture.',
  });

  if (sma && sma > 1.5 && planet.distance) {
    // Small-angle relation: 1 AU at 1 pc subtends 1 arcsec.
    const separationMas = (sma / planet.distance) * 1000;
    list.push({
      title: 'Direct Imaging (feasibility not assessed)',
      desc: `A semi-major axis of ${sma.toFixed(2)} AU at ${planet.distance.toFixed(
        1
      )} pc corresponds to at most ~${separationMas.toFixed(
        0
      )} mas for a circular orbit. Contrast and instrument limits are not modelled here.`,
    });
  }

  return list;
};

export const getPresetForPlanet = (planet) => {
  const name = (planet.planet_name || '').toLowerCase();
  if (name.includes('trappist')) return 'trappist1e';
  if (name.includes('toi-700') || name.includes('toi 700')) return 'toi700d';
  if (name.includes('k2-18') || name.includes('k2 18')) return 'k218b';
  if (name.includes('lhs-1140') || name.includes('lhs 1140')) return 'lhs1140b';
  if (name.includes('wasp') || (planet.planet_radius && planet.planet_radius > 6)) return 'wasp96b';
  if (planet.hz_status === 'Inside HZ') return 'trappist1e';
  if (planet.planet_radius && planet.planet_radius > 2.0) return 'k218b';
  return 'lhs1140b';
};
