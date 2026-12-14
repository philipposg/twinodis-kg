# Local SPARQL endpoint

`pipeline/sparql_app.py` is a small Flask and RDFLib server for browsing and querying lifted graphs on your own
machine. It is meant for exploration, not for production load. For large graphs, load the Turtle files into
Oxigraph or QLever instead (see `pipeline/benchmark_store.py` and `pipeline/benchmark_qlever.py`).

## Serving the synthetic demo

```bash
python demo/run_demo.py --keep out           # writes out/demo_station.ttl and out/demo_layers.ttl
TWINODIS_KG_DIR=out \
TWINODIS_KG_EXTRA=demo_station.ttl,demo_layers.ttl \
python pipeline/sparql_app.py                 # http://127.0.0.1:5000
```

The server always loads `ontology/meteorology_v1.ttl`. It skips any default data file it cannot find and prints a warning.

## Settings (environment variables)

| Variable | Default | Meaning |
| :--- | :--- | :--- |
| `TWINODIS_KG_DIR` | `pipeline/` | directory holding the lifted Turtle files |
| `TWINODIS_KG_EXTRA` | empty | comma-separated extra Turtle files in that directory |
| `TWINODIS_HOST` | `127.0.0.1` | bind address |
| `TWINODIS_PORT` | `5000` | port |
| `TWINODIS_ALLOWED_NETS` | `127.0.0.0/8,::1/128` | client networks allowed (CIDRs); `any` disables the check |

## Querying

```bash
curl -s http://127.0.0.1:5000/sparql \
  --data-urlencode 'query=SELECT (COUNT(*) AS ?n) WHERE { ?s ?p ?o }' \
  -H 'Accept: application/sparql-results+json'
```

Any query in `queries/` can be sent the same way.
