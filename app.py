from flask import Flask, request, render_template_string
import logging
import pickle
import difflib
import re
from pathlib import Path
from time import perf_counter
from urllib.parse import urlencode
from search import search
from autocomplete import suggest
from semantic import search_semantic
from database import get_pages, filter_pages, search_fts5

logger = logging.getLogger(__name__)
STORAGE = Path(__file__).resolve().parent / "storage"


def load_pickle(name, default):
    try:
        with (STORAGE / name).open("rb") as stream:
            return pickle.load(stream)
    except (OSError, pickle.PickleError, EOFError) as exc:
        logger.warning("Index file %s unavailable: %s", name, exc)
        return default


index = load_pickle("index.pkl", {})
trie = load_pickle("trie.pkl", {})
embeddings, urls_list = load_pickle("semantic.pkl", ([], []))

app = Flask(__name__)

HTML = """
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>Academic Search Engine</title>
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<style>
body {
    font-family: Arial, sans-serif;
    background: #fdf6e3;
    margin: 0;
    padding: 0;
}

.container {
    max-width: 900px;
    margin: 40px auto;
    padding: 20px;
}

.title {
    font-size: 3rem;
    font-weight: 900;
    background: #ffcc00;
    display: inline-block;
    padding: 10px 20px;
    border: 4px solid black;
    box-shadow: 6px 6px 0 black;
}

.search-box {
    margin-top: 30px;
    display: flex;
    border: 4px solid black;
    box-shadow: 6px 6px 0 black;
}

.search-box input { min-width: 0; }
.search-mode { display:flex; align-items:center; gap:8px; padding:0 14px; white-space:nowrap; background:#fff; font-size:.9rem; font-weight:bold; }
.search-mode input { position:absolute; opacity:0; width:1px; height:1px; }
.switch { width:42px; height:24px; background:#bbb; border:2px solid #111; border-radius:20px; position:relative; cursor:pointer; }
.switch::after { content:""; width:18px; height:18px; position:absolute; top:1px; left:1px; background:#fff; border:1px solid #111; border-radius:50%; transition:transform .15s; }
.search-mode input:checked + .switch { background:#00cc99; }
.search-mode input:checked + .switch::after { transform:translateX(18px); }
.search-mode input:focus-visible + .switch { outline:3px solid #2463eb; }
.correction { margin:16px 0; font-size:1.05rem; }

input {
    flex: 1;
    padding: 15px;
    font-size: 1.1rem;
    border: none;
    outline: none;
}

button {
    background: #ff4d4d;
    border: none;
    padding: 15px 25px;
    font-weight: bold;
    cursor: pointer;
    border-left: 4px solid black;
}

button:hover {
    background: #ff1a1a;
}

.suggestions {
    border: 4px solid black;
    border-top: none;
    background: white;
    box-shadow: 6px 6px 0 black;
}

.suggestions div {
    padding: 10px;
    cursor: pointer;
}

.suggestions div:hover {
    background: #eee;
}

.results {
    margin-top: 40px;
}

.card {
    background: white;
    border: 4px solid black;
    margin-bottom: 20px;
    padding: 20px;
    box-shadow: 6px 6px 0 black;
    transition: 0.2s;
}

.card:hover {
    transform: translate(-3px, -3px);
    box-shadow: 9px 9px 0 black;
}

.card a {
    font-size: 1.3rem;
    font-weight: bold;
    text-decoration: none;
    color: black;
}

.card p {
    margin-top: 10px;
    color: #333;
}

.mode-toggle {
    margin-top: 20px;
    display: flex;
    gap: 10px;
}

.mode-toggle button {
    background: #00cc99;
    border: 4px solid black;
    box-shadow: 4px 4px 0 black;
}
</style>
</head>

<body>

<div class="container">
    <div class="title">Academic Search Engine</div>

    <form method="GET" action="{{search_path}}" id="searchForm">
        <div class="search-box">
            <input type="text" name="q" id="searchInput" value="{{q}}" placeholder="Search anything..." autocomplete="off">
            <button type="submit">Search</button>
            <label class="search-mode" title="Use semantic search to find related ideas">
                <span>Meaning</span>
                <input type="checkbox" id="semanticToggle" aria-label="Search by meaning" {% if semantic_mode %}checked{% endif %}>
                <span class="switch" aria-hidden="true"></span>
            </label>
        </div>
        <div id="suggestions" class="suggestions"></div>
    </form>

    <div class="results">
        {% if elapsed is not none %}<p>{{total}} results · {{"%.2f"|format(elapsed)}} ms</p>{% endif %}
        {% if correction %}<p class="correction">Did you mean: <a href="{{correction_url}}">{{correction}}</a>?</p>{% endif %}
        <form method="get" action="{{search_path}}" class="filters">
          <input type="hidden" name="q" value="{{q}}">
          <input name="domain" value="{{domain}}" placeholder="Filter domain (e.g. arxiv.org)">
          <input type="date" name="since" value="{{since}}">
          <button>Filter</button>
        </form>
        {% for r in results %}
        <div class="card">
            <a href="{{r.url}}" target="_blank" rel="noopener noreferrer">{{r.title}}</a>
            <small>{{r.content_type}} · indexed {{r.last_crawled}}</small>
            <p>{{r.description or r.content[:300]}}</p>
            {% if r.headings %}<small>{{r.headings[:3]|join(' · ')}}</small>{% endif %}
        </div>
        {% endfor %}
        {% if total > 10 %}<nav><a href="{{search_path}}?q={{q|urlencode}}&domain={{domain|urlencode}}&since={{since}}&page={{page-1}}">Previous</a> · Page {{page}} · <a href="{{search_path}}?q={{q|urlencode}}&domain={{domain|urlencode}}&since={{since}}&page={{page+1}}">Next</a></nav>{% endif %}
    </div>
</div>

<script>
const input = document.getElementById("searchInput");
const box = document.getElementById("suggestions");
const form = document.getElementById("searchForm");
const semanticToggle = document.getElementById("semanticToggle");
semanticToggle.addEventListener("change", () => { form.action = semanticToggle.checked ? "/semantic" : "/"; });

input.addEventListener("input", async () => {
    const q = input.value;
    if (!q) {
        box.innerHTML = "";
        return;
    }

    const res = await fetch(`/suggest?${new URLSearchParams({q})}`);
    const data = await res.json();

    box.innerHTML = "";
    data.suggestions.forEach(s => {
        const d = document.createElement("div");
        d.innerText = s;
        d.onclick = () => {
            input.value = s;
            box.innerHTML = "";
        };
        box.appendChild(d);
    });
});

</script>

</body>
</html>
"""


def suggest_correction(query, result_count):
    if result_count > 2 or not query.strip():
        return ""
    vocabulary = list(index.keys())
    corrected = query
    changed = False
    for token in re.findall(r"[A-Za-z]{4,}", query):
        normalized = token.lower()
        if normalized in index:
            continue
        match = difflib.get_close_matches(normalized, vocabulary, n=1, cutoff=0.76)
        if match:
            candidate = match[0]
            if len(candidate) < 4 or abs(len(candidate) - len(normalized)) > 2:
                continue
            corrected = re.sub(rf"\b{re.escape(token)}\b", candidate, corrected, count=1, flags=re.IGNORECASE)
            changed = True
    return corrected if changed and corrected.lower() != query.lower() else ""

@app.route("/")
def home():
    q = request.args.get("q", "")
    domain, since = request.args.get("domain", ""), request.args.get("since", "")
    page = max(1, request.args.get("page", 1, type=int))
    start = perf_counter()
    urls = search_fts5(q) if q else []
    results = filter_pages(get_pages(urls), domain, since)
    elapsed = (perf_counter() - start) * 1000 if q else None
    total = len(results)
    correction = suggest_correction(q, total)
    correction_url = "?" + urlencode({"q": correction, "domain": domain, "since": since}) if correction else ""
    return render_template_string(HTML, q=q, results=results[(page-1)*10:page*10], elapsed=elapsed,
                                  total=total, page=page, domain=domain, since=since, search_path="/",
                                  semantic_mode=False, correction=correction, correction_url=correction_url)

@app.route("/semantic")
def semantic_route():
    q = request.args.get("q", "")
    domain, since = request.args.get("domain", ""), request.args.get("since", "")
    page = max(1, request.args.get("page", 1, type=int))
    results = []
    start = perf_counter()
    if q:
        try:
            urls = search_semantic(q, embeddings, urls_list)
            results = filter_pages(get_pages(urls), domain, since)
        except Exception:
            logger.exception("Semantic search unavailable")
            return "Semantic search needs the Sentence Transformers model; it is not available offline.", 503
    elapsed = (perf_counter() - start) * 1000 if q else None
    total = len(results)
    correction = suggest_correction(q, total)
    correction_url = "/semantic?" + urlencode({"q": correction, "domain": domain, "since": since}) if correction else ""
    return render_template_string(HTML, q=q, results=results[(page-1)*10:page*10], elapsed=elapsed,
                                  total=total, page=page, domain=domain, since=since, search_path="/semantic",
                                  semantic_mode=True, correction=correction, correction_url=correction_url)

@app.route("/suggest")
def suggest_api():
    q = request.args.get("q", "")
    return {"suggestions": suggest(trie, q)}

if __name__ == "__main__":
    app.run(debug=False)
