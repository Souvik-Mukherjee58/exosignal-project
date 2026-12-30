// Stars whose temperature the habitable-zone model was not fitted for (backend: app/habitable_zone.py, classify).
export const OUTSIDE_MODEL_RANGE = 'Outside model range';

const FITTED_FOR = '2600–7200 K the habitable-zone model was fitted for';

export const OUTSIDE_MODEL_RANGE_NOTE = `This star’s temperature is outside the ${FITTED_FOR}, and extrapolating the model gives no dependable position.`;

export const EXTRAPOLATED_NOTE = `Extrapolated: this star’s temperature is outside the ${FITTED_FOR}. The status is the same at the star’s temperature and at the nearest end of that range. That does not show that it is correct.`;

export const NO_EDGES_NOTE = `No edges are computed for this star: its temperature is outside the ${FITTED_FOR}.`;

const POSITIONS = ['Inside HZ', 'Near HZ', 'Outside HZ'];

/** Whether a position rests on an extrapolation. The API's flag is null when the catalog does not record it. */
export const isExtrapolatedPosition = (status, extrapolated) =>
  extrapolated === true && POSITIONS.includes(status);

/** The explanation shown with a status, or undefined for a status that explains itself. */
export const hzStatusNote = (status, extrapolated) => {
  if (status === OUTSIDE_MODEL_RANGE) return OUTSIDE_MODEL_RANGE_NOTE;
  return isExtrapolatedPosition(status, extrapolated) ? EXTRAPOLATED_NOTE : undefined;
};
