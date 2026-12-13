"""Small synthetic fixtures. No live APIs, Drive, Sheets or OpenCellID calls."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

PROVIDERS = ["Airtel", "Jio"]

# (state, district, villages as (block, village, lgd_code, lat, lon))
DISTRICTS = {
    ("Odisha", "Koraput"): [
        ("Jeypore", "Badaput", 1001, 18.85, 82.57),
        ("Jeypore", "Kotpad", np.nan, 19.14, 82.32),  # no LGD code
    ],
    ("Karnataka", "Bidar"): [
        ("Aurad", "Chintaki", 2001, 18.25, 77.42),
        ("Aurad", "Santpur", 2002, np.nan, np.nan),  # no coordinates
    ],
    ("Maharashtra", "Dhule"): [
        ("Sakri", "Pimpalner", 3001, 21.25, 74.13),
    ],
}


def provider_rows(state: str, district: str, score: str = "Moderate", tower_km: float = 2.5) -> pd.DataFrame:
    rows = []
    for index, (block, village, lgd, lat, lon) in enumerate(DISTRICTS[(state, district)], start=1):
        for provider in PROVIDERS:
            rows.append(
                {
                    "village_id": index,  # restarts per district, as in the pipeline
                    "state": state,
                    "district": district,
                    "block": block,
                    "village": village,
                    "lgd_code": lgd,
                    "latitude": lat,
                    "longitude": lon,
                    "coordinate_source": "input" if pd.notna(lat) else "",
                    "provider": provider,
                    "coverage_score": score,
                    "nearest_tower_km": tower_km,
                    "strongest_signal_dbm": -85.0,
                    "village_ookla_download_mbps": 12.0,
                    "village_ookla_upload_mbps": 4.0,
                    "village_ookla_tests": 3,
                    "provider_ookla_download_mbps": 10.0,
                    "provider_ookla_upload_mbps": 3.0,
                    "provider_ookla_tests": 9,
                    "data_as_of": "2026-11-01T00:00:00Z",
                }
            )
    return pd.DataFrame(rows)


def all_districts_rows(score: str = "Moderate") -> pd.DataFrame:
    return pd.concat([provider_rows(s, d, score) for s, d in DISTRICTS], ignore_index=True)


def district_pairs(frame: pd.DataFrame) -> set[tuple[str, str]]:
    return set(frame[["state", "district"]].drop_duplicates().itertuples(index=False, name=None))


def write_district_output(root: Path, state: str, district: str, frame: pd.DataFrame) -> Path:
    slug = f"{state.lower()}__{district.lower()}"
    path = root / slug / "outputs" / "village_provider_signal_estimate.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(path, index=False)
    return path
