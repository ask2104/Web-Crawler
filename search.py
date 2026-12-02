import re
from collections import defaultdict


def search(query, index, limit=50):
    words = set(re.findall(r"\b[a-z]{2,}\b", query.lower()))
    scores = defaultdict(float)
    for word in words:
        for url, score in index.get(word, {}).items():
            scores[url] += float(score)
    return [url for url, _ in sorted(scores.items(), key=lambda item: (-item[1], item[0]))[:limit]]
