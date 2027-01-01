"""Which file the JWST labels come from. Kept apart from app.config because it is part of the 15-label rule.

app.ml.ground_truth uses this module only. It does not use app.config, so that no other setting can change the label file.
"""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class LabelSource(BaseSettings):
    """The label file, with the environment variables and the .env file that app.config.Settings read for it before."""

    BASE_DIR: Path = Path(__file__).resolve().parent.parent
    JWST_TARGETS_PATH: Path = Path("data/reference/jwst_transmission_targets.csv")

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    def get_jwst_targets_path(self) -> Path:
        """The label file: as given, else below BASE_DIR, else below its parent. The order is that of Settings.resolve_path."""
        path = self.JWST_TARGETS_PATH
        for candidate in (path, self.BASE_DIR / path, self.BASE_DIR.parent / path):
            if candidate.exists():
                return candidate
        return self.BASE_DIR / path


label_source: LabelSource = LabelSource()
