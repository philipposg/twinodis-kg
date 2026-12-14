"""Lift the Mesochorio station archive into RDF.

Reads the canonical cleaned dataset (outputs/weather_clean_full.csv, the file every
experiment ran against) rather than the raw Excel: the raw sheet contains 379
duplicated timestamps that the cleaning step removes, and lifting it directly gave a
graph that did not match the published experiments.

    python pipeline/map_mesochorio_to_rdf.py                     # full archive
    python pipeline/map_mesochorio_to_rdf.py --limit 50000 \
        --out mesochorio_mapped.ttl                                    # sample
    python pipeline/map_mesochorio_to_rdf.py --variables temp_out,out_hum,rain  # 3 variables
    python pipeline/map_mesochorio_to_rdf.py --start 2023-01-01 --end 2023-02-01 \
        --out mesochorio_2023_01.ttl                                   # small slice for the endpoint
    python pipeline/map_mesochorio_to_rdf.py --out-dir kg_build  # write outside pipeline/
"""
import argparse

from station_lifting import (CLEAN_CSV, CLEAN_CSV_IRI, CLEAN_CSV_MD5, add_out_dir_arg, cli_variables,
                             lift_station_frame, load_clean_station, out_path)

SOURCE_FILE = "ΜΕΣΟΧΩΡΙΟ_ALL_YEARS.xlsx"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    add_out_dir_arg(parser)
    parser.add_argument("--out", default="mesochorio_mapped_full.ttl",
                        help="Output file name, inside --out-dir (default: mesochorio_mapped_full.ttl).")
    parser.add_argument("--limit", type=int, default=None, help="Lift only the first N timestamps.")
    parser.add_argument("--start", default=None, help="Keep timestamps >= this date (e.g. 2023-01-01).")
    parser.add_argument("--end", default=None, help="Keep timestamps < this date (e.g. 2023-02-01).")
    parser.add_argument("--variables", default=None,
                        help="Comma-separated CSV columns, or 'all' (default: all seven).")
    args = parser.parse_args()

    df = load_clean_station(SOURCE_FILE)
    if args.start:
        df = df[df["timestamp"] >= args.start]
    if args.end:
        df = df[df["timestamp"] < args.end]
    lift_station_frame(
        df, out_path(args.out_dir, args.out),
        station_id="mesochorio",
        station_label="Mesochorio",
        source_description=f"{CLEAN_CSV.relative_to(CLEAN_CSV.parents[1])} (source_file={SOURCE_FILE})",
        source_md5=CLEAN_CSV_MD5,
        variables=cli_variables(args.variables),
        limit=args.limit,
        source_iri=CLEAN_CSV_IRI,
        wkt="POINT(25.20 35.00)",
        altitude_m=300,
        location_note="Location from the WeatherLink climatological summary header.",
    )


if __name__ == "__main__":
    main()
