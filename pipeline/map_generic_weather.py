"""Lift the Roymata and March-May 2023 station files into RDF.

Like map_mesochorio_to_rdf.py, this reads the canonical cleaned dataset
(outputs/weather_clean_full.csv) so the graph matches what the experiments used.

    python pipeline/map_generic_weather.py [--variables all]
"""
import argparse

from station_lifting import (CLEAN_CSV, CLEAN_CSV_IRI, CLEAN_CSV_MD5, add_out_dir_arg, cli_variables,
                             lift_station_frame, load_clean_station, out_path)

PAPER_LOCATION = ("Location as stated in the ESI paper station table "
                  "(ESI/Camera ready/source_latex_files/Data.tex); not checked against logger metadata.")

# (source_file in the cleaned CSV, output file, station id, label, extra lift_station_frame kwargs)
STATIONS = [
    ("JULY-SEPTEMBER_ROYMATA.xlsx", "roymata_mapped.ttl", "roymata", "Roymata",
     dict(wkt="POINT(23.78 35.40)", altitude_m=115, location_note=PAPER_LOCATION)),
    # The ESI paper's station table names the Mar-May 2023 station Evangelismos.
    ("MARCH_APRIL_MAY_2023.xlsx", "march_may_mapped.ttl", "march_may",
     "Evangelismos (MARCH_APRIL_MAY_2023.xlsx)",
     dict(wkt="POINT(25.33 35.19)", altitude_m=337, location_note=PAPER_LOCATION,
          sensor_note="Humidity readings look faulty: winter means 37-55% against 70-79% at Mesohori, "
                      "and 6,183 records stuck at 42%.")),
]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--variables", default=None,
                        help="Comma-separated CSV columns, or 'all' (default: all seven).")
    add_out_dir_arg(parser)
    args = parser.parse_args()

    for source_file, out_name, station_id, label, extra in STATIONS:
        df = load_clean_station(source_file)
        lift_station_frame(
            df, out_path(args.out_dir, out_name),
            station_id=station_id,
            station_label=label,
            source_description=f"{CLEAN_CSV.relative_to(CLEAN_CSV.parents[1])} (source_file={source_file})",
            source_md5=CLEAN_CSV_MD5,
            variables=cli_variables(args.variables),
            source_iri=CLEAN_CSV_IRI,
            **extra,
        )


if __name__ == "__main__":
    main()
