# Synthetic demo fixture

Run it with one command. It takes under a minute and about 370 MB on CPU:

    python demo/run_demo.py            # exits 0 when every check passes
    python demo/run_demo.py --keep out # also keeps the CSV, the exports and the TTL layers
    python -m unittest tests.test_demo_fixture

All values are generated from a fixed seed (`SEED` in `run_demo.py`). Nothing is fitted to, or derived from, any real station.

The fixture covers:
- **Logging gaps**, so lag features are older than their nominal age.
- **The spring DST jump**, so local time 02:00–02:50 does not exist on 2023-03-26.
- **A precipitation-rate spike**, which is masked as an input (`"masked"` in the export).
- **A derived feature** (`recent_rain_flag`) and **calendar features** (`hour_sin`, `hour_cos`, which have no sources).
- **Two models**: a logistic model (`linear-logit`) and XGBoost (TreeSHAP), at horizons k=1 and k=6.

The script runs this pipeline:

    generate → lift station (SOSA + DQV) → export attributions (mfao-attributions/1) → lift layers
    → Oxigraph in memory → signature CQs S1, S2, S3, S3b → competency queries D1–D6b

The D queries as published name one Mesochorio reference time, instant and run pair. The script substitutes the demo's first
positive precipitation case at k=1, as `pipeline/dwd_station.py` does for DWD, and compares the row counts with counts computed
from the frame and the exports.

It checks three things:
- the SPARQL answers (S rows and D row counts) equal the pandas answers computed on the frames;
- both equal `expected_answers.json`;
- the facts hold: triple, record and observation counts, masked sources, and observation links.

After an intentional change, regenerate the expected answers with `--write-expected` and review the diff.
