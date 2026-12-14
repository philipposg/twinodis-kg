"""Lift the Papadogiannaki (Biocoop) station sheet into RDF.

This sheet is not part of outputs/weather_clean_full.csv, so it is read from the raw
Excel. Despite the 2023-2026 file name it holds hourly rows for November 2023 only.
Units are taken from the Greek column headers.

    python pipeline/map_papadogiannaki_meteo.py
"""
import argparse

import pandas as pd

from station_lifting import REPO_ROOT, add_out_dir_arg, file_md5, lift_station_frame, out_path

EXCEL = REPO_ROOT / "data" / "Μετεωρολογικά_Παπαδογιαννάκη_2023-2026.xlsx"
OUT_NAME = "papadogiannaki_meteo_mapped.ttl"

# Excel column header -> station_lifting.VARIABLES key
COLUMNS = {
    "Εξωτερική Θερμοκρασία (°C)": "temp_out",
    "Σχετική Υγρασία (%)": "out_hum",
    "Βροχόπτωση (mm)": "rain",
    "Ατμοσφαιρική Πίεση (mbar)": "bar",
    "Μέσος όρος ταχύτητας ανέμου (km/h)": "wind_speed",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    add_out_dir_arg(parser)
    args = parser.parse_args()

    raw = pd.read_excel(EXCEL)
    missing = [c for c in COLUMNS if c not in raw.columns]
    if missing:
        raise SystemExit(f"Expected columns not found in {EXCEL.name}: {missing}")

    df = raw.iloc[1:]  # row 0 holds sub-headers ("Ημερομηνία", "10cm", ...)
    df = df[[raw.columns[0], *COLUMNS]].rename(columns={raw.columns[0]: "timestamp", **COLUMNS})
    df["timestamp"] = pd.to_datetime(df["timestamp"], errors="coerce")
    bad = int(df["timestamp"].isna().sum())
    if bad:
        print(f"papadogiannaki: {bad} rows with unparseable timestamps dropped")
    for col in COLUMNS.values():
        df[col] = pd.to_numeric(df[col], errors="coerce")

    lift_station_frame(
        df, out_path(args.out_dir, OUT_NAME),
        station_id="papadogiannaki",
        station_label="Papadogiannaki (Biocoop)",
        source_description=f"data/{EXCEL.name}",
        source_md5=file_md5(EXCEL),
        variables=tuple(COLUMNS.values()),
    )


if __name__ == "__main__":
    main()
