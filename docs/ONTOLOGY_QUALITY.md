# Ontology quality checks: FOOPS! and OOPS! (2026-11-06)

Only the ontology file `meteorology_v1.ttl` was sent to
these services (no data). Raw responses are not included, except the FOOPS! report for the released
version 1.6.0 (`foops_1.6.0_file.json`).

## FOOPS! (FAIR assessment), file mode

Run through `POST https://foops.linkeddata.es/assessOntologyFile` (multipart field `file`, API
version 1.0.0). In file mode FOOPS! cannot test whether the IRI resolves, content negotiation, or
the presence of the ontology in registries; those tests apply once the w3id redirect is live, so
**re-run FOOPS! by URI (`POST /assessOntology`) after the release**.

| Check | Before (ontology 1.5.0 as moved to w3id) | After (metadata and descriptions added) |
| :--- | :--- | :--- |
| **Overall score** | **0.462** | **0.672** |
| PURL1 persistent URI | ok | ok |
| RDF1 available in RDF | ok | ok |
| OM1 minimum metadata | 2/6 (no title, licence, author, namespace URI) | 4/6 (no licence, author) |
| OM2 recommended metadata | 1/4 | 3/4 (no citation) |
| OM3 detailed metadata | 0/6 | 1/6 (no DOI, publisher, logo, source, issued) |
| OM4.1 / OM4.2 licence | fail | fail |
| OM5.1 basic provenance | 0/2 | 1/2 (no author) |
| OM5.2 detailed provenance | 0/2 | 0/2 (no issued date, publisher) |
| FIND1 prefix declared | fail | ok (`vann:preferredNamespacePrefix "mfao"`) |
| VOC1, VOC2 vocabulary reuse | ok | ok |
| VOC3 labels | 35/35 | 35/35 |
| VOC4 descriptions | 12/35 | 35/35 |
| VER1 version IRI and info | ok | ok |

Added in the ontology header: `dcterms:title`, `vann:preferredNamespacePrefix`,
`vann:preferredNamespaceUri`, `dcterms:created` (2026-10-13, the file's first commit),
`dcterms:modified`, `bibo:status` draft. Added `rdfs:comment` to the 26 terms that had none (terms
declared for future use say so).

**Still failing, all need decisions or the release:** licence (`dcterms:license`), author
(`dcterms:creator`), publisher, citation (`dcterms:bibliographicCitation`), DOI (`bibo:doi`, from
Zenodo), issued date (`dcterms:issued`, at release), logo, source. See `W3ID_AND_RELEASE.md`.

### Released version 1.6.0 (2026-12-17), file mode

Overall score **0.967**. 14 of the 15 checks run in file mode pass in full (OM1 6/6, OM2 4/4, OM4.1, OM4.2,
OM5.1 2/2, OM5.2 2/2, FIND1, VOC1-VOC4 with 35/35 labels and descriptions, VER1, PURL1, RDF1). OM3 (detailed
metadata) passes 3/6: no DOI, logo or source. The DOI is added when the Zenodo release is made. The
resolution and registry tests still need the run by URI after the w3id redirect is live.
Raw response: `foops_1.6.0_file.json`.

### Version 1.6.1 (2026-12-18), file mode

Overall score **1.0**: all 15 checks pass, including OM3 6/6 after the header gained `bibo:doi` (the Zenodo
concept DOI 10.5281/zenodo.25349279), `dcterms:source` and `foaf:logo`. Raw response: `foops_1.6.1_file.json`.

## OOPS! (pitfall scanner)

Not run. The REST service (`POST https://oops.linkeddata.es/rest`) returned HTTP 500 on 2026-11-06,
also for a three-triple test ontology, so the fault is on the service side; a request with an empty
`OntologyUrl` element returned HTTP 200 with "OOPS! something went wrong". Retry later, or submit
`meteorology_v1.ttl` through the web form at https://oops.linkeddata.es/.
