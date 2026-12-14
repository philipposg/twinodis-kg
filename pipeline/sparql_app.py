from flask import Flask, request, jsonify, render_template_string, send_file, Response
from pyparsing import ParseException
from rdflib import Graph
import ipaddress
import os

app = Flask(__name__)
g = Graph()

# Who may use the server. Requests from outside these networks get 403. Comma-separated CIDRs
# (e.g. TWINODIS_ALLOWED_NETS=127.0.0.0/8,10.0.0.0/8); "any" disables the check. Default: this machine only.
_nets = os.environ.get("TWINODIS_ALLOWED_NETS", "127.0.0.0/8,::1/128")
ALLOWED_NETS = None if _nets.strip() == "any" else [ipaddress.ip_network(n.strip()) for n in _nets.split(",") if n.strip()]


@app.before_request
def restrict_to_allowed_networks():
    if ALLOWED_NETS is None:
        return None
    try:
        addr = ipaddress.ip_address(request.remote_addr or "")
    except ValueError:
        return Response("Forbidden\n", status=403, mimetype="text/plain")
    if getattr(addr, "ipv4_mapped", None):
        addr = addr.ipv4_mapped
    if not any(addr in n for n in ALLOWED_NETS if n.version == addr.version):
        return Response("Forbidden: this endpoint is not available from this network.\n",
                        status=403, mimetype="text/plain")
    return None

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# Schema files (meteorology_v1.ttl, ontology_viz.svg) are read from ../ontology.
ONTOLOGY_DIR = os.path.join(os.path.dirname(BASE_DIR), "ontology")
# Mapped data (TTL) directory; set TWINODIS_KG_DIR=kg_build to serve mapper output written
# with --out-dir. Default: this directory.
DATA_DIR = os.path.abspath(os.environ.get("TWINODIS_KG_DIR", BASE_DIR))

# Load data
files_to_load = [
    "meteorology_v1.ttl",
    "agri_impact_mapped.ttl",
    "xai_explanations_mapped.ttl"
]
# Station observation graphs are large and are not loaded by default. Add them with
# e.g. TWINODIS_KG_EXTRA=papadogiannaki_meteo_mapped.ttl,roymata_mapped.ttl
files_to_load += [f.strip() for f in os.environ.get("TWINODIS_KG_EXTRA", "").split(",") if f.strip()]
print("Loading Knowledge Graph...")
for f in files_to_load:
    path = os.path.join(ONTOLOGY_DIR if f == "meteorology_v1.ttl" else DATA_DIR, f)
    if not os.path.exists(path):
        print(f"WARNING: {f} not found, skipped")
        continue
    print(f"Loading {f}...")
    g.parse(path, format="turtle")
print(f"Graph loaded with {len(g)} triples.")

HTML_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <title>TwinODIS Agro-Meteorological & XAI Knowledge Graph Explorer</title>
    <style>
        body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; margin: 0; padding: 20px; background: #f8f9fa; color: #212529; }
        .container { max-width: 1250px; margin: 0 auto; background: #ffffff; padding: 30px; border-radius: 8px; box-shadow: 0 4px 12px rgba(0,0,0,0.08); }
        h1 { margin-top: 0; color: #0d47a1; font-size: 26px; border-bottom: 2px solid #e3f2fd; padding-bottom: 12px; }
        h2 { color: #1565c0; font-size: 20px; margin-top: 25px; margin-bottom: 15px; }
        .badge { background: #e3f2fd; color: #0d47a1; padding: 4px 10px; border-radius: 12px; font-size: 13px; font-weight: 600; display: inline-block; margin-bottom: 15px; }
        
        /* Resource Links Drawer */
        .resources-box { background: #f1f8e9; border: 1px solid #c8e6c9; border-radius: 6px; padding: 18px; margin-bottom: 25px; }
        .resources-box h3 { margin-top: 0; color: #2e7d32; font-size: 16px; margin-bottom: 10px; }
        .resource-links { display: flex; flex-wrap: wrap; gap: 12px; font-size: 13px; }
        .resource-links a { color: #1b5e20; text-decoration: none; background: #ffffff; padding: 6px 12px; border-radius: 4px; border: 1px solid #a5d6a7; font-weight: 500; transition: all 0.2s; }
        .resource-links a:hover { background: #2e7d32; color: #ffffff; border-color: #2e7d32; }

        /* Ontology & Tools Toolbar */
        .toolbar { background: #e8eaf6; border: 1px solid #c5cae9; border-radius: 6px; padding: 15px; margin-bottom: 25px; display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
        .btn { padding: 9px 18px; font-size: 14px; font-weight: 600; border-radius: 5px; cursor: pointer; border: none; transition: background 0.2s; }
        .btn-primary { background: #1976d2; color: white; }
        .btn-primary:hover { background: #1565c0; }
        .btn-success { background: #388e3c; color: white; }
        .btn-success:hover { background: #2e7d32; }
        .btn-purple { background: #7b1fa2; color: white; }
        .btn-purple:hover { background: #6a1b9a; }
        .btn-secondary { background: #607d8b; color: white; }
        .btn-secondary:hover { background: #455a64; }

        /* Visualization Pane */
        #viz_container { display: none; margin-top: 15px; border: 1px solid #b0bec5; padding: 20px; background: #ffffff; text-align: center; border-radius: 6px; }
        #viz_host { height: 620px; border: 1px solid #eceff1; border-radius: 4px; overflow: hidden; background: #fff; }
        .zoombar { display: flex; gap: 6px; justify-content: center; align-items: center; margin-bottom: 10px; font-size: 13px; color: #546e7a; }
        .zoombar button { padding: 4px 12px; font-size: 15px; border: 1px solid #b0bec5; background: #fff; border-radius: 4px; cursor: pointer; }
        .zoombar button:hover { background: #e3f2fd; }

        /* Query Section */
        select { width: 100%; padding: 10px; font-size: 15px; border-radius: 5px; border: 1px solid #ced4da; margin-bottom: 12px; background: #ffffff; }
        textarea { width: 100%; height: 230px; font-family: "Fira Code", "Consolas", monospace; font-size: 13.5px; padding: 12px; border: 1px solid #ced4da; border-radius: 5px; box-sizing: border-box; background: #fafafa; }
        pre { background: #263238; color: #eceff1; padding: 16px; border-radius: 6px; overflow-x: auto; min-height: 80px; font-size: 13px; line-height: 1.45; }
        .results-header { display: flex; justify-content: space-between; align-items: center; margin-top: 25px; }
    </style>
</head>
<body>
    <div class="container">
        <h1>TwinODIS Knowledge Graph & SPARQL Service</h1>
        <div class="badge">EU Horizon Europe Project No. 101160009</div>

        <!-- Step 2: Linked Resources Directory -->
        <div class="resources-box">
            <h3>TwinODIS Linked Data Hub & Literature</h3>
            <div class="resource-links">
                <a href="https://github.com/twinodis" target="_blank">Organization Git</a>
                <a href="https://w3id.org/twinodis/mfao" target="_blank">MFAO Ontology</a>
                <a href="https://spl.ics.forth.gr/twinodis/" target="_blank">TwinODIS Software Portal</a>
                <a href="https://doi.org/10.1007/978-3-031-11609-4_19" target="_blank">Meteo-France Paper (WeKG-MF, ESWC 2022)</a>
                <a href="https://github.com/Wimmics/weather-kg" target="_blank">WeKG-MF Git</a>
                <a href="https://www.w3.org/TR/vocab-ssn/" target="_blank">W3C SOSA/SSN</a>
                <a href="https://www.w3.org/TR/owl-time/" target="_blank">W3C OWL-Time</a>
                <a href="http://www.opengis.net/doc/IS/geosparql/1.0" target="_blank">OGC GeoSPARQL</a>
                <a href="https://qudt.org/" target="_blank">QUDT Units</a>
                <a href="/download/schema">Download Schema (.ttl)</a>
                <a href="/download/agri">Download Agri Triples (.ttl)</a>
                <a href="/download/xai">Download XAI Triples (.ttl)</a>
            </div>
        </div>

        <!-- Ontology Schema Tools -->
        <div class="toolbar">
            <span style="font-weight: 600; color: #283593; margin-right: 5px;">Ontology Schema:</span>
            <button class="btn btn-primary" onclick="toggleViz()">Visualize Schema (Full UML + Metadata)</button>
            <a href="/download/schema"><button class="btn btn-success" type="button">Download Schema (TTL)</button></a>
            <a href="/schema" target="_blank"><button class="btn btn-purple" type="button">Open Schema Viewer in Tab</button></a>
            <span style="color: #546e7a; font-size: 13px; margin-left: auto;">API Endpoint: <code>POST /sparql</code></span>
        </div>

        <div id="viz_container">
            <h3 style="margin-top: 0; color: #0d47a1;">MFAO & XAI Unified Knowledge Graph Schema</h3>
            <p style="color: #546e7a; font-size: 13px; margin-bottom: 15px;">
                Complete UML representation showing classes, object properties, and <b>datatype metadata</b> (e.g. <code>hasImpactValue</code>, <code>comment/variety</code>, <code>xai:FeatureInfluence</code>, <code>contributionValue</code>, <code>hasLag</code>, <code>inXSDDateTimeStamp</code>).
            </p>
            <div class="zoombar">
                <button type="button" onclick="schemaZoom.zoomIn()" title="Zoom in">+</button>
                <button type="button" onclick="schemaZoom.zoomOut()" title="Zoom out">&minus;</button>
                <button type="button" onclick="schemaZoom.fit()" title="Fit to view">Fit</button>
                <span>Mouse wheel to zoom, drag to pan</span>
            </div>
            <div id="viz_host"></div>
        </div>

        <!-- Competency Queries GUI -->
        <h2>Competency Queries Explorer</h2>
        <label for="querySelect" style="font-weight: 600; display: block; margin-bottom: 6px;">Select a Competency Query Template:</label>
        <select id="querySelect" onchange="updateQuery()">
            <option value="">-- Choose a Query Template --</option>
            <option value="q1">1. Simple Direct Retrieval: Agricultural Harvest Impacts (Yield & Variety)</option>
            <option value="q2">2. Utilizing Metadata: Impacts & Standardized OWL-Time Timestamps</option>
            <option value="q3">3. Deep Exploration (XAI): Dominant Feature Influences (|contribution| > 5)</option>
            <option value="q4">4. Cross-Domain Fusion: Humidity Influences Preceding Each Avocado Harvest</option>
            <option value="q5">5. Negative Evidence Mining: Features that Reduced Prediction Likelihood</option>
            <option value="q6">6. Global Feature Analytics: Mean Attribution Importance (AVG / GROUP BY)</option>
        </select>

        <textarea id="queryText" placeholder="Write or edit your SPARQL query here..."></textarea>
        <br/>
        <button class="btn btn-primary" onclick="executeQuery()" style="margin-top: 12px; font-size: 15px; padding: 10px 24px;">Execute SPARQL Query</button>

        <div class="results-header">
            <h3 style="margin: 0; color: #37474f;">Query Results:</h3>
            <span id="exec_status" style="font-size: 13px; color: #78909c;">Ready</span>
        </div>
        <pre id="results">Select a template above and click "Execute SPARQL Query"...</pre>
    </div>

    <script src="/zoom.js"></script>
    <script>
        let schemaZoom = null;
        const queries = {
            "q1": `PREFIX mfao: <https://w3id.org/twinodis/mfao#>\\nPREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>\\n\\nSELECT ?impact ?crop ?value ?variety\\nWHERE {\\n  ?impact a mfao:AgriculturalImpact ;\\n          mfao:impactsCrop ?crop ;\\n          mfao:hasImpactValue ?value .\\n  OPTIONAL { ?impact rdfs:comment ?variety }\\n}\\nLIMIT 10`,
            "q2": `PREFIX mfao: <https://w3id.org/twinodis/mfao#>\\nPREFIX time: <http://www.w3.org/2006/time#>\\n\\nSELECT ?impact ?val ?date\\nWHERE {\\n  ?impact a mfao:AgriculturalImpact ;\\n          mfao:hasImpactValue ?val ;\\n          mfao:validTime ?timeObj .\\n  ?timeObj time:inXSDDateTimeStamp ?date .\\n}\\nLIMIT 10`,
            "q3": `PREFIX xai: <https://w3id.org/twinodis/xai#>\\nPREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>\\n\\n# Top-10 attributions first (subquery), then their case labels: same answer as joining\\n# everything and sorting, but the sort runs before the joins (0.4 s vs 18 s on the full graph).\\nSELECT ?caseLabel ?feature ?contribution\\nWHERE {\\n    { SELECT ?inf ?feature ?contribution WHERE {\\n        ?inf xai:contributionValue ?contribution ;\\n             xai:hasFeature ?feature .\\n        FILTER(ABS(?contribution) > 5)\\n      } ORDER BY DESC(ABS(?contribution)) LIMIT 10 }\\n    ?inf a xai:FeatureInfluence ;\\n         xai:influences ?case .\\n    ?case rdfs:label ?caseLabel .\\n}\\nORDER BY DESC(ABS(?contribution))`,
            "q4": `PREFIX xai: <https://w3id.org/twinodis/xai#>\\nPREFIX mfao: <https://w3id.org/twinodis/mfao#>\\nPREFIX time: <http://www.w3.org/2006/time#>\\nPREFIX xsd: <http://www.w3.org/2001/XMLSchema#>\\n\\nSELECT ?harvest ?hDate ?harvestVal (COUNT(?inf) AS ?humidityInfluences) (AVG(?cVal) AS ?meanHumidityContribution)\\nWHERE {\\n    ?harvest a mfao:AgriculturalImpact ;\\n             mfao:hasImpactValue ?harvestVal ;\\n             mfao:validTime/time:inXSDDateTimeStamp ?hStamp .\\n    ?case a mfao:MeteorologicalForecast ;\\n          mfao:validTime/time:inXSDDateTimeStamp ?cStamp .\\n    ?inf a xai:FeatureInfluence ;\\n         xai:influences ?case ;\\n         xai:hasFeature mfao:Humidity ;\\n         xai:contributionValue ?cVal .\\n    # cast: rdflib has no comparison/YEAR() support for xsd:dateTimeStamp\\n    BIND(xsd:dateTime(STR(?hStamp)) AS ?hDate)\\n    BIND(xsd:dateTime(STR(?cStamp)) AS ?cDate)\\n    FILTER(?cDate < ?hDate && YEAR(?hDate) - YEAR(?cDate) <= 1)\\n}\\nGROUP BY ?harvest ?hDate ?harvestVal\\nORDER BY ?hDate`,
            "q5": `PREFIX xai: <https://w3id.org/twinodis/xai#>\\nPREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>\\n\\n# The 10 most negative attributions first (subquery), then their case labels.\\nSELECT ?caseLabel ?feature ?contribution\\nWHERE {\\n    { SELECT ?inf ?feature ?contribution WHERE {\\n        ?inf xai:contributionValue ?contribution ;\\n             xai:hasFeature ?feature .\\n        FILTER(?contribution < 0)\\n      } ORDER BY ASC(?contribution) LIMIT 10 }\\n    ?inf a xai:FeatureInfluence ;\\n         xai:influences ?case .\\n    ?case rdfs:label ?caseLabel .\\n}\\nORDER BY ASC(?contribution)`,
            "q6": `PREFIX xai: <https://w3id.org/twinodis/xai#>\\n\\nSELECT ?feature (AVG(ABS(?contribution)) AS ?avg_abs_contribution) (COUNT(?case) AS ?occurrences)\\nWHERE {\\n    ?inf a xai:FeatureInfluence ;\\n         xai:influences ?case ;\\n         xai:hasFeature ?feature ;\\n         xai:contributionValue ?contribution .\\n}\\nGROUP BY ?feature\\nORDER BY DESC(?avg_abs_contribution)\\nLIMIT 10`
        };

        function toggleViz() {
            const container = document.getElementById("viz_container");
            container.style.display = (container.style.display === "block") ? "none" : "block";
            if (container.style.display === "block" && !schemaZoom) {
                schemaZoom = mountZoomableSvg(document.getElementById("viz_host"), "/schema.svg");
            }
        }

        function updateQuery() {
            const select = document.getElementById("querySelect");
            const text = document.getElementById("queryText");
            if (select.value && queries[select.value]) {
                text.value = queries[select.value];
            } else {
                text.value = "";
            }
        }

        async function executeQuery() {
            const query = document.getElementById("queryText").value;
            const resBox = document.getElementById("results");
            const statusBox = document.getElementById("exec_status");
            if (!query.trim()) {
                resBox.innerText = "Please enter or select a SPARQL query.";
                return;
            }
            resBox.innerText = "Running SPARQL query against Knowledge Graph...";
            statusBox.innerText = "Executing...";
            
            try {
                const response = await fetch('/sparql', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
                    body: new URLSearchParams({ query: query })
                });
                
                const ctype = response.headers.get("Content-Type") || "";
                if (response.ok && !ctype.includes("json")) {
                    // CONSTRUCT / DESCRIBE return Turtle
                    resBox.innerText = await response.text();
                    statusBox.innerText = "Graph result (Turtle)";
                } else if (response.ok) {
                    const data = await response.json();
                    if (typeof data.boolean === "boolean") {
                        resBox.innerText = "ASK result: " + data.boolean;
                        statusBox.innerText = "Success";
                        return;
                    }
                    if (data.results && data.results.bindings) {
                        const bindings = data.results.bindings;
                        if (bindings.length === 0) {
                            resBox.innerText = "Query completed successfully. Result set is empty (0 matches).";
                            statusBox.innerText = "0 Results";
                            return;
                        }
                        const vars = data.head.vars;
                        let colWidths = {};
                        vars.forEach(v => { colWidths[v] = v.length; });
                        
                        bindings.forEach(b => {
                            vars.forEach(v => {
                                let val = b[v] ? b[v].value : "NULL";
                                if(!isNaN(val) && val.indexOf('.') !== -1 && val.length > 8) {
                                    val = parseFloat(val).toFixed(4);
                                }
                                colWidths[v] = Math.max(colWidths[v], val.length);
                            });
                        });

                        let headerRow = vars.map(v => v.padEnd(colWidths[v] + 3)).join("");
                        let divider = "-".repeat(headerRow.length) + "\\n";
                        let table = headerRow + "\\n" + divider;
                        
                        bindings.forEach(b => {
                            let row = vars.map(v => {
                                let val = b[v] ? b[v].value : "NULL";
                                if(!isNaN(val) && val.indexOf('.') !== -1 && val.length > 8) {
                                    val = parseFloat(val).toFixed(4);
                                }
                                return val.padEnd(colWidths[v] + 3);
                            }).join("");
                            table += row + "\\n";
                        });
                        resBox.innerText = table;
                        statusBox.innerText = `${bindings.length} results returned`;
                    } else {
                        resBox.innerText = JSON.stringify(data, null, 2);
                        statusBox.innerText = "Success";
                    }
                } else {
                    resBox.innerText = "SPARQL Error:\\n" + await response.text();
                    statusBox.innerText = "Error";
                }
            } catch (err) {
                resBox.innerText = "Network / Fetch Error: " + err.message;
                statusBox.innerText = "Failed";
            }
        }
    </script>
</body>
</html>
"""

# Vanilla-JS zoom/pan for an inline SVG: wheel zooms around the cursor, drag pans,
# and zoomIn/zoomOut/fit are exposed for buttons. Works by rewriting the viewBox.
ZOOM_JS = """
function mountZoomableSvg(host, url) {
    const api = { zoomIn() {}, zoomOut() {}, fit() {} };
    fetch(url).then(r => r.text()).then(text => {
        host.innerHTML = text;
        const svg = host.querySelector("svg");
        const vb = svg.viewBox.baseVal;
        const full = { x: vb.x, y: vb.y, w: vb.width, h: vb.height };
        let v = Object.assign({}, full);
        svg.removeAttribute("width");
        svg.removeAttribute("height");
        svg.style.width = "100%";
        svg.style.height = "100%";
        svg.style.display = "block";
        svg.style.cursor = "grab";
        svg.setAttribute("preserveAspectRatio", "xMidYMid meet");
        const apply = () => svg.setAttribute("viewBox", `${v.x} ${v.y} ${v.w} ${v.h}`);
        const toSvg = (cx, cy) => {
            const pt = svg.createSVGPoint();
            pt.x = cx; pt.y = cy;
            return pt.matrixTransform(svg.getScreenCTM().inverse());
        };
        const zoomAt = (factor, px, py) => {
            v.x = px - (px - v.x) * factor;
            v.y = py - (py - v.y) * factor;
            v.w *= factor;
            v.h *= factor;
            apply();
        };
        const zoomCenter = factor => zoomAt(factor, v.x + v.w / 2, v.y + v.h / 2);
        svg.addEventListener("wheel", e => {
            e.preventDefault();
            const p = toSvg(e.clientX, e.clientY);
            zoomAt(e.deltaY < 0 ? 0.85 : 1 / 0.85, p.x, p.y);
        }, { passive: false });
        let drag = null;
        svg.addEventListener("pointerdown", e => {
            drag = toSvg(e.clientX, e.clientY);
            svg.setPointerCapture(e.pointerId);
            svg.style.cursor = "grabbing";
        });
        svg.addEventListener("pointermove", e => {
            if (!drag) return;
            const p = toSvg(e.clientX, e.clientY);
            v.x -= p.x - drag.x;
            v.y -= p.y - drag.y;
            apply();
        });
        const endDrag = () => { drag = null; svg.style.cursor = "grab"; };
        svg.addEventListener("pointerup", endDrag);
        svg.addEventListener("pointercancel", endDrag);
        api.zoomIn = () => zoomCenter(0.8);
        api.zoomOut = () => zoomCenter(1.25);
        api.fit = () => { v = Object.assign({}, full); apply(); };
    }).catch(err => { host.innerText = "Could not load schema diagram: " + err.message; });
    return api;
}
"""

SCHEMA_VIEWER = """<!DOCTYPE html>
<html>
<head>
    <title>TwinODIS Schema Viewer</title>
    <style>
        html, body { margin: 0; height: 100%; overflow: hidden; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; background: #f8f9fa; }
        .bar { display: flex; gap: 8px; align-items: center; padding: 8px 14px; background: #e8eaf6; border-bottom: 1px solid #c5cae9; font-size: 13px; color: #37474f; }
        .bar b { color: #283593; margin-right: 8px; }
        .bar button { padding: 4px 12px; font-size: 15px; border: 1px solid #9fa8da; background: #fff; border-radius: 4px; cursor: pointer; }
        .bar button:hover { background: #e3f2fd; }
        .bar a { margin-left: auto; color: #1565c0; }
        #host { position: absolute; top: 44px; bottom: 0; left: 0; right: 0; background: #fff; }
    </style>
</head>
<body>
    <div class="bar">
        <b>MFAO &amp; XAI Schema</b>
        <button onclick="z.zoomIn()" title="Zoom in">+</button>
        <button onclick="z.zoomOut()" title="Zoom out">&minus;</button>
        <button onclick="z.fit()" title="Fit to window">Fit</button>
        <span>Mouse wheel to zoom, drag to pan</span>
        <a href="/schema.svg" download="twinodis_schema.svg">Download SVG</a>
    </div>
    <div id="host"></div>
    <script src="/zoom.js"></script>
    <script>const z = mountZoomableSvg(document.getElementById("host"), "/schema.svg");</script>
</body>
</html>
"""


@app.route('/zoom.js')
def zoom_js():
    return Response(ZOOM_JS, mimetype="application/javascript")


@app.route('/schema')
def schema_viewer():
    return SCHEMA_VIEWER


@app.route('/')
def index():
    return render_template_string(HTML_TEMPLATE)

@app.route('/schema.svg')
def serve_schema_svg():
    svg_path = os.path.join(ONTOLOGY_DIR, 'ontology_viz.svg')
    if os.path.exists(svg_path):
        return send_file(svg_path, mimetype='image/svg+xml')
    return "Visualization not found", 404

@app.route('/download/schema')
def download_schema():
    schema_path = os.path.join(ONTOLOGY_DIR, 'meteorology_v1.ttl')
    if os.path.exists(schema_path):
        return send_file(schema_path, as_attachment=True, download_name='twinodis_meteorology_schema.ttl')
    return "Schema file not found", 404

@app.route('/download/agri')
def download_agri():
    path = os.path.join(DATA_DIR, 'agri_impact_mapped.ttl')
    if os.path.exists(path):
        return send_file(path, as_attachment=True, download_name='agri_impact_mapped.ttl')
    return "File not found", 404

@app.route('/download/xai')
def download_xai():
    path = os.path.join(DATA_DIR, 'xai_explanations_mapped.ttl')
    if os.path.exists(path):
        return send_file(path, as_attachment=True, download_name='xai_explanations_mapped.ttl')
    return "File not found", 404

@app.route('/sparql', methods=['GET', 'POST'])
def sparql_endpoint():
    """SPARQL 1.1 Protocol query operation. SELECT/ASK -> application/sparql-results+json
    (with term types and datatypes); CONSTRUCT/DESCRIBE -> text/turtle."""
    query = request.values.get('query')
    if not query:
        return Response("Missing 'query' parameter", status=400, mimetype="text/plain")

    try:
        results = g.query(query)
    except ParseException as e:
        return Response(f"Malformed query: {e}", status=400, mimetype="text/plain")
    except Exception as e:
        return Response(f"Query failed: {e}", status=400, mimetype="text/plain")

    if results.type in ("SELECT", "ASK"):
        return Response(results.serialize(format="json"),
                        mimetype="application/sparql-results+json")
    return Response(results.serialize(format="turtle"), mimetype="text/turtle")

if __name__ == '__main__':
    # Data policy: the endpoint serves raw station readings, so it
    # listens on this machine only; reach it through an SSH tunnel (ssh -L 5000:localhost:5000 ...).
    # TWINODIS_HOST=0.0.0.0 overrides; the network allowlist above still applies then.
    app.run(host=os.environ.get("TWINODIS_HOST", "127.0.0.1"), port=int(os.environ.get("TWINODIS_PORT", "5000")),
            debug=False)
