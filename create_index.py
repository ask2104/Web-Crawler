import argparse
import logging
import os
import pickle
import time
from pathlib import Path

from autocomplete import build_trie
from crawler import bfs_crawler
from database import get_all_pages
from indexer import build_index
from semantic import build_embeddings

ROOT = Path(__file__).resolve().parent
STORAGE = ROOT / "storage"


def save_pickle(name, value):
    destination = STORAGE / name
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    with temporary.open("wb") as stream:
        pickle.dump(value, stream, protocol=pickle.HIGHEST_PROTOCOL)
    os.replace(temporary, destination)


def main():
    parser = argparse.ArgumentParser(description="Crawl a site and build its search indexes")
    parser.add_argument("--url", default="https://arxiv.org/list/cs/recent")
    parser.add_argument("--depth", type=int, default=1)
    parser.add_argument("--pages", type=int, default=30)
    parser.add_argument("--workers", type=int, default=5)
    parser.add_argument("--delay", type=float, default=1.0, help="minimum seconds between crawl batches")
    parser.add_argument("--include", default="", help="only follow URLs containing this text")
    parser.add_argument("--prune-days", type=int, default=0, help="remove pages not refreshed in this many days")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    STORAGE.mkdir(exist_ok=True)
    started = time.monotonic()
    def progress(done, limit, url):
        logging.info("Progress %d/%d: %s", done, limit, url)

    bfs_crawler(args.url, max_depth=args.depth, max_pages=args.pages, workers=args.workers,
                delay=args.delay, include=args.include, progress=progress)
    pages = get_all_pages()
    if not pages:
        parser.error("No pages were crawled; check the URL and network connection")

    if args.prune_days > 0:
        from database import prune_stale
        logging.info("Removed %d stale pages", prune_stale(args.prune_days))
        pages = get_all_pages()
    index = build_index(pages)
    save_pickle("index.pkl", index)
    save_pickle("trie.pkl", build_trie(index.keys()))
    save_pickle("semantic.pkl", build_embeddings(pages))
    logging.info("Indexed %d pages in %.1f seconds", len(pages), time.monotonic() - started)


if __name__ == "__main__":
    main()
