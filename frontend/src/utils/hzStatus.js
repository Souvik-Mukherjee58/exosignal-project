// The habitable-zone status of a star whose temperature the model does not cover (backend: app/habitable_zone.py).
export const OUTSIDE_MODEL_RANGE = 'Outside model range';

export const OUTSIDE_MODEL_RANGE_NOTE =
  'This star’s temperature is outside the range the habitable-zone model was fitted for, 2600–7200 K.';

/** The explanation shown with a status, or undefined for a status that explains itself. */
export const hzStatusNote = (status) =>
  status === OUTSIDE_MODEL_RANGE ? OUTSIDE_MODEL_RANGE_NOTE : undefined;
