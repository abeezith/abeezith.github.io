"""A one-district rolling refresh must not drop any other district.

On a fresh GitHub Actions runner only the refreshed district's folder exists;
every other district lives only in the retained snapshot (from Drive) and in
the tracked status/summary CSVs. These tests replay that situation with
fixture data and check each step that writes all-district outputs.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd
import pytest

import collect_requested_provider_rows as collect
import rebuild_requested_district_summary as rebuild
import report_requested_district_status as report
import retention_policy
from connectivity_pipeline import google_sheets_sync

from fixtures import DISTRICTS, all_districts_rows, district_pairs, provider_rows, write_district_output

REFRESHED = ("Odisha", "Koraput")
OTHERS = {pair for pair in DISTRICTS if pair != REFRESHED}


@pytest.fixture
def runner(tmp_path, monkeypatch):
    """Fresh runner: retained weekly snapshot of all districts, plus one refreshed district folder."""
    district_root = tmp_path / "outputs" / "requested_districts"
    weekly_root = tmp_path / "outputs" / "retention" / "weekly"
    previous_week = weekly_root / "2026-W48"
    previous_week.mkdir(parents=True)
    all_districts_rows("Weak").to_csv(previous_week / "village_provider_signal_estimate.csv", index=False)
    (previous_week / "manifest.json").write_text(json.dumps({"captured_at_utc": "2026-11-28T21:30:00Z"}))

    write_district_output(district_root, *REFRESHED, provider_rows(*REFRESHED, score="Strong", tower_km=0.8))
    monkeypatch.setattr(collect, "WEEKLY_RETENTION_ROOT", weekly_root)
    return tmp_path


def run_collect(monkeypatch, root: Path) -> pd.DataFrame:
    output = root / "outputs" / "requested_district_provider_rows.csv.gz"
    monkeypatch.setattr(
        sys,
        "argv",
        ["collect", "--root", str(root / "outputs" / "requested_districts"), "--output", str(output)],
    )
    collect.main()
    return pd.read_csv(output)


def test_collect_keeps_other_districts_rows_and_coordinates(runner, monkeypatch):
    combined = run_collect(monkeypatch, runner)

    assert district_pairs(combined) == set(DISTRICTS)
    assert len(combined) == len(all_districts_rows())

    refreshed = combined[(combined["state"] == REFRESHED[0]) & (combined["district"] == REFRESHED[1])]
    assert set(refreshed["coverage_score"]) == {"Strong"}, "refreshed district should use the new estimates"

    previous = all_districts_rows("Weak")
    for state, district in OTHERS:
        kept = combined[(combined["state"] == state) & (combined["district"] == district)].reset_index(drop=True)
        expected = previous[(previous["state"] == state) & (previous["district"] == district)].reset_index(drop=True)
        assert set(kept["coverage_score"]) == {"Weak"}
        pd.testing.assert_series_equal(kept["latitude"], expected["latitude"], check_names=False)
        pd.testing.assert_series_equal(kept["longitude"], expected["longitude"], check_names=False)
        assert set(kept["snapshot_captured_at_utc"]) == {"2026-11-28T21:30:00Z"}, "carried rows keep their own timestamp"


def test_collect_without_previous_snapshot_still_writes_refreshed_district(tmp_path, monkeypatch):
    write_district_output(tmp_path / "outputs" / "requested_districts", *REFRESHED, provider_rows(*REFRESHED))
    monkeypatch.setattr(collect, "WEEKLY_RETENTION_ROOT", tmp_path / "missing")
    combined = run_collect(monkeypatch, tmp_path)
    assert district_pairs(combined) == {REFRESHED}


def test_retention_snapshot_and_rollup_keep_all_districts(runner, monkeypatch):
    run_collect(monkeypatch, runner)
    retention_root = runner / "outputs" / "retention"
    monkeypatch.setattr(retention_policy, "RETENTION_ROOT", retention_root)
    monkeypatch.setattr(retention_policy, "WEEKLY_ROOT", retention_root / "weekly")
    monkeypatch.setattr(retention_policy, "MONTHLY_ROOT", retention_root / "monthly")
    monkeypatch.setattr(retention_policy, "ANNUAL_ROOT", retention_root / "annual")
    monkeypatch.setattr(retention_policy, "RAW_OUTPUT_FILES", {})
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "retention",
            "--config",
            str(runner / "no_config.yaml"),
            "--provider-csv",
            str(runner / "outputs" / "requested_district_provider_rows.csv.gz"),
        ],
    )
    retention_policy.main()

    weekly_files = sorted((retention_root / "weekly").glob("*/village_provider_signal_estimate.csv"))
    latest = pd.read_csv(weekly_files[-1])  # plain CSV, not gzip bytes under a .csv name
    assert district_pairs(latest) == set(DISTRICTS)

    monthly_files = list((retention_root / "monthly").glob("*/monthly_district_provider_rollup.csv"))
    assert monthly_files
    assert district_pairs(pd.read_csv(monthly_files[0])) == set(DISTRICTS)


class FakeSpreadsheet:
    pass


def test_sheets_sync_writes_every_district_and_village(runner, monkeypatch):
    combined = run_collect(monkeypatch, runner)
    written: dict[str, pd.DataFrame] = {}
    monkeypatch.setenv("GOOGLE_SHEETS_SPREADSHEET_ID", "fixture-sheet")
    monkeypatch.setenv("GOOGLE_SERVICE_ACCOUNT_JSON", "{}")

    class FakeClient:
        def open_by_key(self, key):
            return FakeSpreadsheet()

    monkeypatch.setattr(google_sheets_sync, "build_client", lambda settings: FakeClient())
    monkeypatch.setattr(
        google_sheets_sync,
        "write_dataframe",
        lambda spreadsheet, tab, frame, clear=True: written.__setitem__(tab, frame.copy()),
    )

    google_sheets_sync.sync_pipeline_outputs(config={}, provider_rows=combined)

    assert district_pairs(written["connectivity_provider_rows"]) == set(DISTRICTS)
    villages = written["connectivity_village_summary"]
    expected_villages = sum(len(items) for items in DISTRICTS.values())
    assert len(villages) == expected_villages, "villages missing an LGD code or coordinates must not be dropped"
    assert district_pairs(villages) == set(DISTRICTS)
    assert int(written["connectivity_runs"]["village_count"].iloc[0]) == expected_villages


def write_requested_and_source(root: Path) -> tuple[Path, Path]:
    requested = pd.DataFrame(
        [
            {"requested_state": s, "requested_district": d, "matched_state": s, "matched_district": d}
            for s, d in DISTRICTS
        ]
    )
    requested_csv = root / "requested.csv"
    requested.to_csv(requested_csv, index=False)
    source = pd.DataFrame(
        [
            {
                "login_info-state_name": s,
                "login_info-district_name": d,
                "beneficiary_info-block": block,
                "beneficiary_info-village": village,
                "auto_gps-Latitude": 20.0,
                "auto_gps-Longitude": 80.0,
                "deviceid": "x",
            }
            for (s, d), villages in DISTRICTS.items()
            for block, village, *_ in villages
        ]
    )
    source_csv = root / "source.csv"
    source.to_csv(source_csv, index=False)
    return requested_csv, source_csv


def previous_status_frame() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "requested_state": s,
                "requested_district": d,
                "status": "completed_tower_enriched",
                "confidence_level": "high",
                "has_tower_enrichment": True,
                "has_opencellid_file": True,
                "opencellid_file_size_bytes": 785,
                "output_dir": rf"E:\old\{s.lower()}__{d.lower()}",
                "opencellid_data_as_of": "2026-07-11T16:03:14Z",
                "opencellid_recency_basis": "district_file_mtime",
                "ookla_data_as_of": "2026-07-11T16:07:33Z",
                "ookla_recency_basis": "state_cache_mtime",
                "data_as_of": "2026-07-11T16:03:14Z",
            }
            for s, d in DISTRICTS
        ]
    )


def test_status_report_keeps_other_districts_status(runner, monkeypatch):
    district_root = runner / "outputs" / "requested_districts"
    import enrich_requested_districts_from_stoptb as enrich

    monkeypatch.setattr(enrich, "DISTRICT_OUTPUT_ROOT", district_root)
    monkeypatch.setattr(report, "DISTRICT_OUTPUT_ROOT", district_root)
    requested_csv, source_csv = write_requested_and_source(runner)
    previous_csv = runner / "previous_status.csv"
    previous_status_frame().to_csv(previous_csv, index=False)

    status = report.district_status_rows(requested_csv, source_csv, previous_status_csv=previous_csv)

    by_district = {(r.requested_state, r.requested_district): r for r in status.itertuples(index=False)}
    assert set(by_district) == set(DISTRICTS)
    for pair in OTHERS:
        assert by_district[pair].status == "completed_tower_enriched", f"{pair} was reset to {by_district[pair].status}"
        assert by_district[pair].opencellid_data_as_of == "2026-07-11T16:03:14Z"
    assert by_district[REFRESHED].output_dir.endswith("odisha__koraput"), "refreshed district uses its new folder"


def test_summary_rebuild_keeps_other_districts(runner, monkeypatch):
    district_root = runner / "outputs" / "requested_districts"
    refreshed_dir = district_root / "odisha__koraput"
    status = previous_status_frame()
    status["matched_state"] = status["requested_state"]
    status["matched_district"] = status["requested_district"]
    status["source_row_count"] = 5
    status.loc[status["requested_district"] == REFRESHED[1], "output_dir"] = str(refreshed_dir)
    status_csv = district_root / "requested_district_status.csv"
    status.to_csv(status_csv, index=False)

    summary_csv = district_root / "requested_district_summary.csv"
    pd.DataFrame(
        [
            {"state": s, "district": d, "matched_state": s, "matched_district": d, "source_mode": "completed_tower_enriched", "village_count": 99}
            for s, d in DISTRICTS
        ]
    ).to_csv(summary_csv, index=False)

    monkeypatch.setattr(rebuild, "STATUS_CSV", status_csv)
    monkeypatch.setattr(rebuild, "SUMMARY_CSV", summary_csv)
    monkeypatch.setattr(rebuild, "SUMMARY_JSON", district_root / "requested_district_summary.json")
    monkeypatch.setattr(rebuild, "SITE_ROOT", runner / "outputs" / "requested_districts_site")
    monkeypatch.setattr(rebuild, "archive_existing_path", lambda path: None)

    rebuild.main()

    summary = pd.read_csv(summary_csv)
    assert district_pairs(summary) == set(DISTRICTS)
    refreshed = summary[summary["district"] == REFRESHED[1]].iloc[0]
    assert refreshed["village_count"] == len(DISTRICTS[REFRESHED]), "refreshed district is recomputed"
    assert set(summary[summary["district"] != REFRESHED[1]]["village_count"]) == {99}, "others are carried forward"


def test_single_district_enrich_leaves_other_district_folders_and_summary(tmp_path, monkeypatch):
    """The enrich step itself only replaces the refreshed district's folder and merges the summary."""
    import enrich_requested_districts_from_stoptb as enrich

    district_root = tmp_path / "outputs" / "requested_districts"
    other_files = {
        pair: write_district_output(district_root, *pair, provider_rows(*pair, score="Weak")) for pair in OTHERS
    }
    before = {pair: path.read_bytes() for pair, path in other_files.items()}
    pd.DataFrame(
        [{"state": s, "district": d, "source_mode": "completed_tower_enriched"} for s, d in DISTRICTS]
    ).to_csv(district_root / "requested_district_summary.csv", index=False)
    requested_csv, source_csv = write_requested_and_source(tmp_path)

    def fake_pipeline(base_config, villages, district_dir, ookla_path, opencellid_tower_path=None, force_refresh=False):
        provider_csv = write_district_output(district_dir.parent, *REFRESHED, provider_rows(*REFRESHED, score="Strong"))
        outputs = provider_csv.parent
        return {
            "provider_csv": str(provider_csv),
            "summary_xlsx": str(outputs / "village_connectivity_summary.xlsx"),
            "geojson": str(outputs / "village_connectivity.geojson"),
            "map_html": str(outputs / "village_connectivity_map.html"),
        }

    monkeypatch.setattr(enrich, "DISTRICT_OUTPUT_ROOT", district_root)
    monkeypatch.setattr(enrich, "STATUS_CSV", district_root / "requested_district_status.csv")
    monkeypatch.setattr(enrich, "SITE_ROOT", tmp_path / "outputs" / "requested_districts_site")
    monkeypatch.setattr(enrich, "STATE_CACHE_ROOT", district_root / "_state_cache")
    monkeypatch.setattr(enrich, "prepare_state_assets", lambda config, villages, state_dir: state_dir / "ookla_state.geojson")
    monkeypatch.setattr(enrich, "run_district_pipeline", fake_pipeline)
    monkeypatch.setattr(enrich, "build_site", lambda source_csv, requested_csv: None)
    monkeypatch.setattr(enrich, "archive_existing_tree", lambda path: None)
    monkeypatch.setattr(enrich, "archive_existing_path", lambda path: None)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "enrich",
            "--source-csv", str(source_csv),
            "--requested-districts-csv", str(requested_csv),
            "--ookla-parquet", str(tmp_path / "unused"),
            "--requested-state", REFRESHED[0],
            "--requested-district", REFRESHED[1],
            "--force-refresh",
        ],
    )

    enrich.main()

    for pair, path in other_files.items():
        assert path.read_bytes() == before[pair], f"{pair} provider file changed"
    summary = pd.read_csv(district_root / "requested_district_summary.csv")
    assert district_pairs(summary) == set(DISTRICTS)


def test_rotation_spelling_matches_aliased_district():
    import enrich_requested_districts_from_stoptb as enrich

    item = {"requested_state": "Andhra Pradesh", "requested_district": "Alluri Sitarama Raju"}
    assert enrich.requested_matches_filter(item, "Andhra Pradesh", "Alluri Sita Ramaraju")
    parvathipuram = {"requested_state": "Andhra Pradesh", "requested_district": "Parvathipuram Manyam"}
    assert enrich.requested_matches_filter(parvathipuram, "andhra pradesh", "Parvathipuram")
    assert not enrich.requested_matches_filter(item, "Andhra Pradesh", "Koraput")


def test_site_uses_carried_rows_when_district_folder_missing(tmp_path, monkeypatch):
    import generate_requested_districts_site as site

    site_root = tmp_path / "outputs" / "requested_districts_site"
    site_root.mkdir(parents=True)
    monkeypatch.setattr(site, "SITE_ROOT", site_root)
    present = site_root / "koraput.csv"
    provider_rows("Odisha", "Koraput").to_csv(present, index=False)
    combined = tmp_path / "combined.csv.gz"
    pd.concat([provider_rows("Karnataka", "Bidar")], ignore_index=True).to_csv(combined, index=False, compression="gzip")
    summary = pd.DataFrame(
        [
            {"state": "Odisha", "district": "Koraput", "relative_provider_csv": "koraput.csv", "row_count": 4, "gps_village_count": 2},
            {"state": "Karnataka", "district": "Bidar", "relative_provider_csv": "missing/bidar.csv", "row_count": 4, "gps_village_count": 1},
            {"state": "Maharashtra", "district": "Dhule", "relative_provider_csv": "missing/dhule.csv", "row_count": 2, "gps_village_count": 1},
        ]
    )
    features = site.load_combined_features(summary, combined)
    districts = {feature["properties"].get("district") for feature in features}
    assert {"Koraput", "Bidar"} <= districts
    assert "Dhule" not in districts


def test_coverage_check_flags_districts_missing_from_combined_table(tmp_path):
    import check_district_coverage as coverage

    summary = tmp_path / "summary.csv"
    pd.DataFrame([{"state": "Odisha", "district": "Koraput"}, {"state": "Karnataka", "district": "Bidar"}]).to_csv(summary, index=False)
    partial = tmp_path / "partial.csv.gz"
    provider_rows("Odisha", "Koraput").to_csv(partial, index=False, compression="gzip")
    assert coverage.missing_districts(partial, summary) == [("karnataka", "bidar")]
    full = tmp_path / "full.csv.gz"
    pd.concat([provider_rows("Odisha", "Koraput"), provider_rows("Karnataka", "Bidar")]).to_csv(full, index=False, compression="gzip")
    assert coverage.missing_districts(full, summary) == []
