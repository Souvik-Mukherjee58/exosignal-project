"""Display names, units and plain-English sentences for the model's features (moved from app.ml.explainability)."""

from typing import Dict

FEATURE_METADATA: Dict[str, Dict[str, str]] = {
    "transmission_snr_proxy": {
        "display_name": "Transmission Spectroscopic SNR",
        "description": "Composite observational signal-to-noise ratio for transit spectroscopy",
        "unit": "SNR index",
    },
    "planet_radius": {
        "display_name": "Planetary Radius",
        "description": "Physical radius of the planet relative to Earth",
        "unit": "R⊕",
    },
    "k_magnitude": {
        "display_name": "2MASS K-band Brightness",
        "description": "Infrared stellar apparent magnitude (lower = brighter host star)",
        "unit": "mag",
    },
    "j_magnitude": {
        "display_name": "2MASS J-band Brightness",
        "description": "Near-infrared stellar apparent magnitude",
        "unit": "mag",
    },
    "bulk_density_proxy": {
        "display_name": "Planetary Bulk Density",
        "description": "Mean density proxy (M / R^3) governing atmospheric retention",
        "unit": "ρ⊕",
    },
    "planet_mass": {
        "display_name": "Planetary Mass",
        "description": "Total mass (from the archive, or estimated from the radius; provenance not recorded)",
        "unit": "M⊕",
    },
    "stellar_radius": {
        "display_name": "Stellar Host Radius",
        "description": "Radius of host star (smaller stars amplify transit depth)",
        "unit": "R☉",
    },
    "distance": {
        "display_name": "System Distance",
        "description": "Distance to planetary system from Earth",
        "unit": "pc",
    },
    "transit_depth_proxy": {
        "display_name": "Geometric Transit Depth",
        "description": "(R_p / R_*)^2 fractional transit dip amplitude",
        "unit": "ratio",
    },
    "scale_height_proxy": {
        "display_name": "Atmospheric Scale Height",
        "description": "Characteristic atmospheric thickness (T_eq * R^2 / M)",
        "unit": "km index",
    },
    "insolation_flux": {
        "display_name": "Insolation Flux",
        "description": "Stellar radiative flux incident on planet relative to Solar constant",
        "unit": "S⊕",
    },
    "distance_attenuation": {
        "display_name": "Proximity Factor",
        "description": "Geometric signal accessibility scaling with 1 / (1 + d / 100)",
        "unit": "factor",
    },
    "infrared_brightness_proxy": {
        "display_name": "Infrared Photon Flux",
        "description": "Direct photon collection efficiency in 2MASS infrared band",
        "unit": "flux index",
    },
    "earth_similarity": {
        "display_name": "Earth Similarity Index (ESI)",
        "description": "Published similarity to Earth physical parameters (Schulze-Makuch 2011)",
        "unit": "0-1 index",
    },
    "hz_proximity_score": {
        "display_name": "Habitable Zone Proximity",
        "description": "Continuous alignment with Kopparapu et al. insolation boundaries",
        "unit": "HZ score",
    },
    "orbital_period": {
        "display_name": "Orbital Period",
        "description": "Time to complete one orbit around host star",
        "unit": "days",
    },
    "semi_major_axis": {
        "display_name": "Semi-Major Axis",
        "description": "Average orbital distance from host star",
        "unit": "AU",
    },
    "equilibrium_temperature": {
        "display_name": "Equilibrium Temperature",
        "description": "Estimated planetary blackbody temperature under stellar illumination",
        "unit": "K",
    },
    "stellar_effective_temperature": {
        "display_name": "Stellar Teff",
        "description": "Effective surface temperature of the host star",
        "unit": "K",
    },
    "stellar_mass": {
        "display_name": "Stellar Host Mass",
        "description": "Mass of host star relative to the Sun",
        "unit": "M☉",
    },
    "stellar_metallicity": {
        "display_name": "Stellar Metallicity",
        "description": "[Fe/H] iron-to-hydrogen ratio of the host star",
        "unit": "dex",
    },
}

PLAIN_ENGLISH_TEMPLATES = {
    "distance": lambda val: (
        f"Nearby planetary system at {val} minimizes atmospheric photon attenuation"
        if val and val != "N/A"
        else "Close proximity to Earth minimizes atmospheric photon attenuation"
    ),
    "stellar_radius": lambda val: (
        f"Compact host star ({val}) amplifies transit depth and spectroscopic SNR"
        if val and val != "N/A"
        else "Compact host star amplifies transit depth and spectroscopic SNR"
    ),
    "scale_height_proxy": lambda val: (
        f"Extensive atmospheric scale height ({val}) enhances transmission feature amplitude"
        if val and val != "N/A"
        else "Extensive atmospheric scale height enhances transmission feature amplitude"
    ),
    "transit_depth_proxy": lambda val: (
        f"Deep transit geometry ({val}) produces prominent atmospheric absorption signal"
        if val and val != "N/A"
        else "Deep transit geometry produces prominent atmospheric absorption signal"
    ),
    "planet_radius": lambda val: (
        f"Favorable planetary radius ({val}) for transmission spectroscopy"
        if val and val != "N/A"
        else "Favorable planetary radius for transmission spectroscopy"
    ),
    "planet_mass": lambda val: (
        f"Low planetary bulk density allows extended, puffy atmospheric envelope ({val})"
        if val and val != "N/A"
        else "Low planetary bulk density allows extended, puffy atmospheric envelope"
    ),
    "semi_major_axis": lambda val: (
        f"Close-in orbit ({val}) yields high geometric transit probability"
        if val and val != "N/A"
        else "Close-in orbit yields high geometric transit probability"
    ),
    "orbital_period": lambda val: (
        f"Short orbital period ({val}) enables rapid transit observation stacking"
        if val and val != "N/A"
        else "Short orbital period enables rapid transit observation stacking"
    ),
    "equilibrium_temperature": lambda val: (
        f"Equilibrium temperature ({val}) provides high thermal scale height without extreme photochemical haze"
        if val and val != "N/A"
        else "Favorable equilibrium temperature provides high thermal scale height"
    ),
    "transmission_snr_proxy": lambda val: (
        "High predicted transmission SNR index indicates excellent spectroscopic accessibility"
    ),
    "infrared_brightness_proxy": lambda val: (
        "Bright infrared host magnitude provides strong photon throughput for NIRSpec/MIRI"
    ),
    "distance_attenuation": lambda val: "Close proximity to Earth enhances photon collection efficiency",
    "hz_proximity_score": lambda val: (
        "Orbit lies within or near the circumstellar habitable zone"
        if float(val.split()[0]) >= 0.65  # app.habitable_zone.STATUS_SCORES: Inside HZ 1.0, Near HZ 0.65
        else "Habitable-zone position is not known; the model uses its value for missing data"
        if float(val.split()[0]) > 0.15
        else "Orbit lies outside the circumstellar habitable zone, or the habitable-zone model cannot place it"
    ),
    "earth_similarity": lambda val: (
        f"High Earth Similarity Index ({val}) marks a prime terrestrial atmospheric analog"
        if val and val != "N/A"
        else "High Earth Similarity Index marks a prime terrestrial atmospheric analog"
    ),
}


def format_plain_english_reason(feature: str, display_name: str, raw_value: str) -> str:
    template_fn = PLAIN_ENGLISH_TEMPLATES.get(feature)
    if template_fn:
        try:
            return template_fn(raw_value)
        except (ValueError, TypeError, IndexError, KeyError):
            pass  # an unexpected value format: use the generic sentence below
    return f"{display_name} ({raw_value}) is a primary positive driver for spectroscopic follow-up"
