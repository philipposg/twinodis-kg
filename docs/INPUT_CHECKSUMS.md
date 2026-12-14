# Input checksums

The raw station readings belong to the station owners and are not published with this resource.
Anyone who obtains the files from the owners can check that they hold the same data, then rebuild
the identical graph with the mappers in `pipeline/`.

| File | MD5 | Used by |
| :--- | :--- | :--- |
| `data/ΜΕΣΟΧΩΡΙΟ_ALL_YEARS.xlsx` | `e3ed4e0555f236bfd2e477594d7751a9` | cleaned CSV → `map_mesochorio_to_rdf.py` |
| `data/JULY-SEPTEMBER_ROYMATA.xlsx` | `14c564de3fdc624d67de7ec02f408638` | cleaned CSV → `map_generic_weather.py` |
| `data/MARCH_APRIL_MAY_2023.xlsx` (Evangelismos) | `f3d095883288f0e321328a51adf6eb44` | cleaned CSV → `map_generic_weather.py` |
| `data/Μετεωρολογικά_Παπαδογιαννάκη_2023-2026.xlsx` | `3668b5ad5c9c5f609c58ebb5b817f3e0` | `map_papadogiannaki_meteo.py` |
| `outputs/weather_clean_full.csv` (derived) | `09c3991c61ee96d703338f69663b74f6` | station mappers, `bridge_xai_ontology.py` |

## Rebuild

The cleaned CSV is produced from the three station workbooks by the cleaning step of the
TwinODIS analysis code, which is not part of this release. Check it with
`md5sum outputs/weather_clean_full.csv`; it must match the value above. Then:

```bash
for m in map_mesochorio_to_rdf map_generic_weather map_papadogiannaki_meteo; do
  python pipeline/$m.py --out-dir kg_build
done

# optional: show that the result does not depend on row order, time zone or locale
python pipeline/check_iri_determinism.py --out kg_build/iri_check
```

Verified 2026-11-05 (pandas 2.3.3, Python 3.10.12): the cleaning step reproduces the CSV MD5
exactly, and the mappers give byte-identical files across rebuilds apart from the
`prov:generatedAtTime` line.
