# Web Crawler Search Engine

A Python academic search engine that crawls arXiv pages, indexes them in SQLite, and provides lexical and semantic search through a Flask interface.

## Features

* Same-domain breadth-first crawling with configurable URL, depth, page, worker, delay, and URL-match limits
* Crawl progress in the terminal; repeated runs refresh existing URLs in place
* `robots.txt` compliance, normalized/deduplicated URLs, timeouts, and request pacing
* SQLite storage with metadata, headings, crawl timestamps, and optional PDF text extraction
* SQLite FTS5/BM25 keyword search
* Semantic search using Sentence Transformers
* Autocomplete using a Trie
* Search filters by domain and crawl date, pagination, result snippets, and measured latency
* A reproducible 20-query search benchmark with graded relevance judgments

## Requirements

* Python 3.10+
* pip

Install dependencies:

```bash
pip install -r requirements.txt
```

## Usage

### 1. Build the index

This crawls pages, stores/refreshes them in the database, and rebuilds indexes.

```bash
python create_index.py
```

Example controls:

```bash
python create_index.py --url https://arxiv.org/list/cs/recent --depth 1 --pages 30 --workers 2 --delay 1
python create_index.py --url https://arxiv.org/list/cs/recent --pages 50 --include /abs/ --prune-days 90
```

Runs are resumable by repeating the same command: pages are upserted and failed
pages remain eligible on the next run. `--include` limits followed URLs. Set
`--prune-days` only when you want old, unrefreshed rows removed after crawling.

By default, the crawler starts from:

```text
https://arxiv.org/list/cs/recent
```

You can change the seed URL and limits in `create_index.py`. The semantic model
(`all-MiniLM-L6-v2`) is downloaded by Sentence Transformers the first time you
build semantic embeddings, so indexing needs network access unless the model is
already cached. Crawling follows the site's `robots.txt` rules.

If semantic search reports that the model is unavailable, activate the project
environment, run `python -m pip install -r requirements.txt`, and ensure that
environment can reach `huggingface.co`. Then rerun `python create_index.py` to
rebuild embeddings, and restart `python app.py`. For offline use, download/cache
`sentence-transformers/all-MiniLM-L6-v2` while online first; keyword search
works without the model.

### 2. Start the application

```bash
python app.py
```

The app can start before indexing; it will show an empty search page until index
files are generated. Open your browser and go to:

```text
http://localhost:5000
```

## Search Modes

### Normal Search

Uses SQLite FTS5 with BM25 ranking. Titles, descriptions, headings, and body
text are indexed, with title matches weighted most. The earlier TF-IDF index is
retained as a benchmark baseline.

### Semantic Search

Uses normalized sentence embeddings to find documents related to the query even
when exact keywords are not present. Semantic search needs the model available
locally or network access on first use.

## Benchmark

The current measured corpus contains **165 SQLite rows** and the benchmark uses
**20 queries** with graded relevance labels (3 = directly relevant, 2 = strongly
related, 1 = partially relevant). Labels are an initial single-reviewer set and
should be independently checked before treating the scores as formal evidence.

After canonicalizing arXiv version URLs so each paper is counted once, the
latest local lexical run measured:

| Method | Precision@5 | nDCG@10 | MRR@10 | Median ranking time | P95 |
|---|---:|---:|---:|---:|---:|
| TF-IDF baseline | 0.300 | 0.8579 | 0.8979 | 0.070 ms | 0.109 ms |
| SQLite FTS5/BM25 | 0.290 | 0.8742 | 0.9250 | 4.733 ms | 6.856 ms |

FTS5 ranks slightly better on nDCG and MRR in this run, while TF-IDF has a
higher P@5 and much lower measured latency on this 165-row corpus. These are
ranking-call timings, not end-to-end browser latency. The semantic scores from
the earlier terminal output counted versioned arXiv URLs as separate papers;
rerun the benchmark after canonicalization before comparing semantic quality.

Run the benchmark with the semantic model cached:

```powershell
python benchmark_search.py
```

Benchmark corpus size, query-set hash, relevance labels, and Python environment
should stay fixed when comparing a search change. See `benchmark_search.py` and
`benchmarks/academic_queries.json` for the evaluator and query set.

Results support domain/date filters and pagination. The indexer also extracts
page descriptions and headings; install `pypdf` (included in requirements) to
index linked PDF documents.

## Files

* `app.py` – Flask application and search interface
* `crawler.py` – Web crawler
* `database.py` – SQLite database operations
* `indexer.py` – TF-IDF index generation
* `search.py` – Keyword search
* `semantic.py` – Embedding generation and semantic search
* `autocomplete.py` – Trie construction and suggestions
* `create_index.py` – Crawling and index creation pipeline

## Development

Run `python app.py` to start the local development server. The crawler stores
pages in `search.db`; generated indexes are stored under `storage/`. These files
are local data and should not be committed.

## Notes

The following files are generated locally and are not tracked by Git:

* `storage/`
* `search.db`

## License

MIT License
