"""Synthetic fixtures for the reporting scripts.

Every test runs in an isolated tmp workspace: module-level output paths are
redirected there and outbound sockets are blocked, so no OpenCellID/Ookla,
Sheets, Drive or Pages call can happen and tracked outputs are never touched.
"""

from __future__ import annotations

import gzip
import socket
import sys
from pathlib import Path

import pandas as pd
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import archive_utils  # noqa: E402
import enrich_requested_districts_from_stoptb as enrich  # noqa: E402
import generate_connectivity_history as history  # noqa: E402
import generate_requested_districts_site as site  # noqa: E402
import report_requested_district_status as report  # noqa: E402

PROVIDER_COLUMNS = [
    "village_id", "provider", "state", "district", "block", "village", "lgd_code",
    "latitude", "longitude", "coordinate_source", "tower_count", "nearest_tower_km",
    "strongest_signal_dbm", "village_ookla_download_mbps", "village_ookla_upload_mbps",
    "village_ookla_tests", "village_ookla_distance_km", "provider_ookla_download_mbps",
    "provider_ookla_upload_mbps", "provider_ookla_tests", "coverage_score", "assessment_note",
]

# (state, district, has_source_rows, opencellid_file, provider_csv) -> expected status
SCENARIOS = {
    ("Odisha", "Koraput"): dict(source=True, ocid=True, provider="towers", expected="completed_tower_enriched"),
    ("Odisha", "Rayagada"): dict(source=False, ocid=True, provider="towers", expected="fallback_tower_enriched"),
    ("Karnataka", "Bidar"): dict(source=True, ocid=True, provider="no_towers", expected="fetched_no_tower_evidence"),
    ("Karnataka", "Raichur"): dict(source=False, ocid=True, provider=None, expected="fallback_no_tower_evidence"),
    ("Maharashtra", "Dhule"): dict(source=True, ocid=False, provider=None, expected="pending_fetch"),
    ("Gujarat", "Valsad"): dict(source=False, ocid=False, provider=None, expected="source_missing"),
}


def slug(value: str) -> str:
    return enrich.slugify(value)


def provider_frame(state: str, district: str, with_towers: bool, base_id: int = 1) -> pd.DataFrame:
    rows = []
    for offset, (provider, score, km) in enumerate(
        [("Airtel", "Strong", 1.2), ("Jio", "Moderate", 3.4), ("BSNL", "Weak", 7.9), ("Vi", "Unknown", None)]
    ):
        rows.append({
            "village_id": base_id + offset // 2,
            "provider": provider,
            "state": state,
            "district": district,
            "block": f"{district} Block",
            "village": f"Village {base_id + offset // 2}",
            "lgd_code": 100000 + base_id + offset // 2,
            "latitude": 18.5 + offset * 0.01,
            "longitude": 82.5 + offset * 0.01,
            "coordinate_source": "lgd_master",
            "tower_count": 3 if with_towers and km else None,
            "nearest_tower_km": km if with_towers else None,
            "strongest_signal_dbm": -85 if with_towers and km else None,
            "village_ookla_download_mbps": 10.5,
            "village_ookla_upload_mbps": 2.1,
            "village_ookla_tests": 4,
            "village_ookla_distance_km": 0.4,
            "provider_ookla_download_mbps": None,
            "provider_ookla_upload_mbps": None,
            "provider_ookla_tests": None,
            "coverage_score": score if with_towers else "Unknown",
            "assessment_note": "synthetic fixture",
            "opencellid_data_as_of": "2026-11-30T00:00:00Z",
            "opencellid_recency_basis": "fixture",
            "ookla_data_as_of": "2026-10-01T00:00:00Z",
            "ookla_recency_basis": "fixture",
            "data_as_of": "2026-11-30T00:00:00Z",
        })
    return pd.DataFrame(rows)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def blocked(*_args, **_kwargs):
        raise RuntimeError("Network access is blocked in tests")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """Redirect every module-level path into tmp_path and build synthetic inputs."""
    district_root = tmp_path / "outputs" / "requested_districts"
    site_root = tmp_path / "outputs" / "requested_districts_site"
    district_root.mkdir(parents=True)

    monkeypatch.setattr(archive_utils, "ROOT", tmp_path)
    monkeypatch.setattr(archive_utils, "ARCHIVE_ROOT", tmp_path / "outputs" / "_archive")
    monkeypatch.setattr(enrich, "DISTRICT_OUTPUT_ROOT", district_root)
    monkeypatch.setattr(report, "DISTRICT_OUTPUT_ROOT", district_root)
    monkeypatch.setattr(report, "STATUS_CSV", district_root / "requested_district_status.csv")
    monkeypatch.setattr(report, "STATUS_MD", district_root / "requested_district_status.md")
    monkeypatch.setattr(report, "STATUS_JSON", district_root / "requested_district_status.json")
    monkeypatch.setattr(site, "SUMMARY_CSV", district_root / "requested_district_summary.csv")
    monkeypatch.setattr(site, "STATUS_CSV", district_root / "requested_district_status.csv")
    monkeypatch.setattr(site, "SUMMARY_JSON", district_root / "requested_district_summary.json")
    monkeypatch.setattr(site, "SITE_ROOT", site_root)
    monkeypatch.setattr(site, "OUTPUT_HTML", site_root / "index.html")
    monkeypatch.setattr(site, "PAGES_OUTPUT_HTML", tmp_path / "docs" / "networkmap" / "index.html")
    monkeypatch.setattr(history, "RETENTION_ROOT", tmp_path / "outputs" / "retention")
    monkeypatch.setattr(history, "OUTPUT", site_root / "history.html")
    monkeypatch.setattr(history, "PAGES_OUTPUT", tmp_path / "docs" / "networkmap" / "history.html")

    requested_rows, source_rows, summary_rows = [], [], []
    for index, ((state, district), spec) in enumerate(SCENARIOS.items()):
        requested_rows.append({
            "requested_state": state, "requested_district": district,
            "matched_state": state, "matched_district": district,
        })
        if spec["source"]:
            for village in ["Alpha", "Beta", "Beta", ""]:
                source_rows.append({
                    "login_info-state_name": state.upper(),
                    "login_info-district_name": district,
                    "beneficiary_info-village": village,
                })
        district_dir = district_root / f"{slug(state)}__{slug(district)}"
        if spec["ocid"]:
            (district_dir / "data").mkdir(parents=True, exist_ok=True)
            with gzip.open(district_dir / "data" / "opencellid_district.csv.gz", "wt") as handle:
                handle.write("radio,mcc,net,lat,lon\nLTE,404,10,18.5,82.5\n")
        if spec["provider"]:
            (district_dir / "outputs").mkdir(parents=True, exist_ok=True)
            frame = provider_frame(state, district, spec["provider"] == "towers", base_id=index * 10 + 1)
            frame.to_csv(district_dir / "outputs" / "village_provider_signal_estimate.csv", index=False)
            summary_rows.append({
                "state": state, "district": district, "matched_state": state, "matched_district": district,
                "source_mode": spec["expected"], "confidence_level": "", "row_count": 4,
                "village_count": frame["village_id"].nunique(), "gps_village_count": frame["village_id"].nunique(),
                "opencellid_data_as_of": "", "opencellid_recency_basis": "", "ookla_data_as_of": "",
                "ookla_recency_basis": "", "data_as_of": "",
                "relative_map_html": f"../requested_districts/{district_dir.name}/outputs/village_connectivity_map.html",
                "relative_provider_csv": f"../requested_districts/{district_dir.name}/outputs/village_provider_signal_estimate.csv",
            })
    # A source row for a district nobody requested must not leak into the report.
    source_rows.append({"login_info-state_name": "Bihar", "login_info-district_name": "Gaya", "beneficiary_info-village": "X"})

    inputs = tmp_path / "inputs"
    inputs.mkdir()
    requested_csv = inputs / "requested_districts.csv"
    source_csv = inputs / "source_screening.csv"
    pd.DataFrame(requested_rows).to_csv(requested_csv, index=False)
    pd.DataFrame(source_rows).to_csv(source_csv, index=False)
    pd.DataFrame(summary_rows).to_csv(district_root / "requested_district_summary.csv", index=False)

    return {
        "root": tmp_path,
        "district_root": district_root,
        "site_root": site_root,
        "requested_csv": requested_csv,
        "source_csv": source_csv,
    }
