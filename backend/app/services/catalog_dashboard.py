"""Discovery-dashboard queries over the served catalog: census, method shares, planet types, host stars."""

from typing import TYPE_CHECKING, Any, Dict, Optional

import duckdb
import pandas as pd

from app.habitable_zone import edges_au

# Size classes, by radius (Earth radii) when the archive has one, else by mass (Earth masses). Bounds follow the
# common convention of the NASA Exoplanet Archive's planet-type pages; they are labels, not physical boundaries.
PLANET_TYPE_SQL = """
    CASE
        WHEN planet_radius > 0 THEN
            CASE WHEN planet_radius < 1.25 THEN 'Terrestrial'
                 WHEN planet_radius < 2.0 THEN 'Super Earth'
                 WHEN planet_radius < 6.0 THEN 'Neptune-like'
                 ELSE 'Gas Giant' END
        WHEN planet_mass > 0 THEN
            CASE WHEN planet_mass < 2.0 THEN 'Terrestrial'
                 WHEN planet_mass < 10.0 THEN 'Super Earth'
                 WHEN planet_mass < 50.0 THEN 'Neptune-like'
                 ELSE 'Gas Giant' END
        ELSE 'Unknown'
    END
"""
PLANET_TYPES = ("Neptune-like", "Gas Giant", "Super Earth", "Terrestrial", "Unknown")
SPOTLIGHT_LIMIT = 12


def _num(value: Any) -> Optional[float]:
    return None if value is None else float(value)


def _flag(value: Any) -> Optional[bool]:
    return None if value is None or pd.isna(value) else bool(value)


class CatalogDashboard:
    """The dashboard's aggregates; CatalogQueryEngine inherits them."""

    if TYPE_CHECKING:  # provided by the subclass; declared for the type checker only

        def get_cursor(self) -> duckdb.DuckDBPyConnection: ...

        def get_planet_by_name(self, planet_name: str) -> Optional[Dict[str, Any]]: ...

    def get_dashboard_summary(self) -> Dict[str, Any]:
        """Totals, method counts, planet-type counts and the planets of the latest discovery year."""
        cursor = self.get_cursor()
        total_row = cursor.execute("SELECT COUNT(*), max(discovery_year) FROM planets").fetchone()
        total, latest_year = (int(total_row[0]), total_row[1]) if total_row else (0, None)

        methods = cursor.execute("""
            SELECT discovery_method, COUNT(*) FROM planets
            WHERE discovery_method IS NOT NULL
            GROUP BY 1 ORDER BY 2 DESC, 1
        """).fetchall()

        type_sql = f"SELECT {PLANET_TYPE_SQL} AS t, COUNT(*) FROM planets GROUP BY t"
        type_counts = dict(cursor.execute(type_sql).fetchall())

        spotlight_rows = cursor.execute(
            f"""
            SELECT planet_name, discovery_year, discovery_method, {PLANET_TYPE_SQL},
                   planet_radius, planet_mass, orbital_period, equilibrium_temperature, stellar_name, distance
            FROM planets WHERE discovery_year = ?
            ORDER BY planet_name LIMIT {SPOTLIGHT_LIMIT}
            """,
            [latest_year],
        ).fetchall()

        return {
            "total_planets": total,
            "latest_year": None if latest_year is None else int(latest_year),
            "methods": [{"method": m, "count": int(c)} for m, c in methods],
            "planet_types": [{"type": t, "count": int(type_counts.get(t, 0))} for t in PLANET_TYPES],
            "spotlight": [
                {
                    "planet_name": r[0],
                    "discovery_year": None if r[1] is None else int(r[1]),
                    "discovery_method": r[2],
                    "planet_type": r[3],
                    "planet_radius": _num(r[4]),
                    "planet_mass": _num(r[5]),
                    "orbital_period": _num(r[6]),
                    "equilibrium_temperature": _num(r[7]),
                    "stellar_name": r[8],
                    "distance": _num(r[9]),
                }
                for r in spotlight_rows
            ],
        }

    def get_census_points(self) -> Dict[str, Any]:
        """Every planet with a positive mass and orbital period: [name, period d, mass M_earth, method, year]."""
        rows = (
            self.get_cursor()
            .execute("""
            SELECT planet_name, orbital_period, planet_mass, discovery_method, discovery_year
            FROM planets
            WHERE orbital_period > 0 AND planet_mass > 0
            ORDER BY planet_name
        """)
            .fetchall()
        )
        years = [int(r[4]) for r in rows if r[4] is not None]
        return {
            "fields": ["planet_name", "orbital_period", "planet_mass", "discovery_method", "discovery_year"],
            "points": [[r[0], float(r[1]), float(r[2]), r[3], None if r[4] is None else int(r[4])] for r in rows],
            "first_year": min(years) if years else None,
            "last_year": max(years) if years else None,
        }

    def get_host_stars(self) -> Dict[str, Any]:
        """One point per host star with a temperature and luminosity: [host, Teff K, L L_sun, R R_sun, planets]."""
        rows = (
            self.get_cursor()
            .execute("""
            SELECT hostname,
                   median(stellar_effective_temperature),
                   median(stellar_luminosity),
                   median(stellar_radius),
                   COUNT(*)
            FROM planets
            WHERE hostname IS NOT NULL AND stellar_effective_temperature > 0 AND stellar_luminosity > 0
            GROUP BY hostname
            ORDER BY hostname
        """)
            .fetchall()
        )
        return {
            "fields": ["hostname", "effective_temperature", "luminosity", "radius", "planet_count"],
            "stars": [[r[0], float(r[1]), float(r[2]), _num(r[3]), int(r[4])] for r in rows],
        }

    def get_habitable_zone(self, planet_name: str) -> Optional[Dict[str, Any]]:
        """The host star's habitable-zone edges and where the planet orbits, or None if the planet is unknown."""
        row = self.get_planet_by_name(planet_name)
        if row is None:
            return None
        teff = _num(row.get("stellar_effective_temperature"))
        luminosity = _num(row.get("stellar_luminosity"))
        edges = edges_au(teff, luminosity) if teff is not None and luminosity is not None else {}
        return {
            "planet_name": row["planet_name"],
            "stellar_name": row.get("stellar_name"),
            "stellar_effective_temperature": teff,
            "stellar_luminosity": luminosity,
            "semi_major_axis": _num(row.get("semi_major_axis")),
            "hz_status": row.get("hz_status"),
            "hz_extrapolated": _flag(row.get("hz_extrapolated")),
            "edges_au": edges or None,
        }
