"""Optional semantic indexing. The model is loaded only when requested."""
from functools import lru_cache
import re

import numpy as np


@lru_cache(maxsize=1)
def get_model():
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer("all-MiniLM-L6-v2")


@lru_cache(maxsize=512)
def _encode_query(normalized_query):
    vector = get_model().encode([normalized_query], normalize_embeddings=True)[0]
    vector = np.asarray(vector, dtype=np.float32)
    vector.setflags(write=False)
    return vector


def query_cache_info():
    """Return cache counters for diagnostics and benchmarks."""
    return _encode_query.cache_info()._asdict()


def build_embeddings(pages):
    texts, urls = [], []
    for url, title, content in pages:
        texts.append(f"{title or ''} {content or ''}"[:2000])
        urls.append(url)
    if not texts:
        return np.empty((0, 0), dtype=np.float32), []
    embeddings = get_model().encode(texts, show_progress_bar=True, normalize_embeddings=True)
    return np.asarray(embeddings, dtype=np.float32), urls


def search_semantic(query, embeddings, urls, top_k=10):
    vectors = np.asarray(embeddings)
    if not query.strip() or vectors.ndim != 2 or vectors.shape[0] == 0:
        return []
    count = min(vectors.shape[0], len(urls))
    normalized_query = re.sub(r"\s+", " ", query).strip().casefold()
    query_vec = _encode_query(normalized_query)
    scores = vectors[:count] @ query_vec
    top_k = min(max(0, int(top_k)), count)
    if top_k == 0:
        return []
    candidates = np.argpartition(scores, count - top_k)[count - top_k:] if top_k < count else np.arange(count)
    ranked = candidates[np.argsort(scores[candidates])[::-1]]
    return [urls[i] for i in ranked]
