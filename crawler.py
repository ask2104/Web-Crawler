import logging
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urldefrag, urljoin, urlparse, urlunparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

from database import insert_page

log = logging.getLogger(__name__)
USER_AGENT = "WebCrawlerSearch/1.0 (+https://github.com/ask2104/Web-Crawler)"


def normalize_url(url):
    url, _ = urldefrag(url.strip())
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None
    path = parsed.path or "/"
    return urlunparse((parsed.scheme.lower(), parsed.netloc.lower(), path, "", parsed.query, ""))


def fetch_page(url, start_domain, session=None):
    client = session or requests
    try:
        response = client.get(url, timeout=(3, 10), headers={"User-Agent": USER_AGENT})
        response.raise_for_status()
        content_type = response.headers.get("Content-Type", "").lower()
        if "pdf" in content_type or urlparse(url).path.lower().endswith(".pdf"):
            try:
                from pypdf import PdfReader
                import io
                text = " ".join((page.extract_text() or "") for page in PdfReader(io.BytesIO(response.content)).pages)[:12000]
                return (url, url.rsplit("/", 1)[-1], text, "", [], "application/pdf"), []
            except ImportError:
                log.warning("Skipping PDF; install pypdf to index PDF content")
                return None, []
        if "html" not in content_type:
            return None, []
    except requests.RequestException as exc:
        log.warning("Unable to fetch %s: %s", url, exc)
        return None, []

    soup = BeautifulSoup(response.text, "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else url
    content = soup.get_text(" ", strip=True)[:12000]
    description_tag = soup.find("meta", attrs={"name": "description"})
    description = description_tag.get("content", "")[:1000] if description_tag else ""
    headings = [h.get_text(" ", strip=True)[:300] for h in soup.find_all(["h1", "h2", "h3"])][:40]
    links = set()
    for tag in soup.find_all("a", href=True):
        candidate = normalize_url(urljoin(url, tag["href"]))
        if not candidate:
            continue
        parsed = urlparse(candidate)
        if parsed.netloc != start_domain or parsed.path.lower().endswith((".jpg", ".png", ".zip")):
            continue
        links.add(candidate)
    return (url, title, content, description, headings, content_type), sorted(links)


def bfs_crawler(start_url, max_depth=1, max_pages=50, workers=5, delay=0.5, include="", progress=None):
    start_url = normalize_url(start_url)
    if not start_url:
        raise ValueError("start_url must be an absolute HTTP(S) URL")
    if max_pages < 1 or max_depth < 0 or workers < 1:
        raise ValueError("max_pages and workers must be positive; max_depth cannot be negative")
    domain = urlparse(start_url).netloc
    robots = RobotFileParser()
    robots.set_url(urljoin(start_url, "/robots.txt"))
    try:
        robots.read()
    except (OSError, requests.RequestException) as exc:
        log.warning("Could not read robots.txt for %s: %s", domain, exc)

    queue = deque([(start_url, 0)])
    queued = {start_url}
    crawled = 0
    last_request = 0.0
    with ThreadPoolExecutor(max_workers=workers) as executor:
        while queue and crawled < max_pages:
            batch = []
            while queue and len(batch) < min(workers, max_pages - crawled):
                url, depth = queue.popleft()
                if depth <= max_depth and robots.can_fetch(USER_AGENT, url) and (depth == 0 or not include or include.lower() in url.lower()):
                    batch.append((url, depth))
            if not batch:
                continue
            # Submit concurrently, then honor a per-host gap before the next batch.
            wait = delay - (time.monotonic() - last_request)
            if wait > 0:
                time.sleep(wait)
            futures = [(executor.submit(fetch_page, url, domain), url, depth) for url, depth in batch]
            last_request = time.monotonic()
            for future, url, depth in futures:
                result, links = future.result()
                crawled += 1
                if result:
                    insert_page(*result)
                    log.info("Saved %s", url)
                    if progress:
                        progress(crawled, max_pages, url)
                    for link in links:
                        if link not in queued and len(queued) < max_pages * 20:
                            queued.add(link)
                            queue.append((link, depth + 1))
