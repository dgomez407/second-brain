"""Sparse term vectors for overlap and two-step distributional retrieval."""
from collections import Counter, defaultdict
from math import log, sqrt
import re

from wiki_references import prose

STOP = set("the an and for this that with from of is to in on a are was by as or it be".split())


def terms(text):
    return [t for t in re.findall(r"[^\W_]+", text.casefold()) if t not in STOP]


class Corpus:
    def __init__(self, vault):
        self.postings = defaultdict(dict)
        self.vectors = {}
        self.bodies = {}
        self.meta = vault.meta
        counts, frequency = {}, Counter()
        for name, body in sorted(vault.notes.items()):
            self.bodies[name] = " ".join(body.split())
            content = re.sub(r"\[\[(?:raw|inbox)/[^\]]+\]\]", "", "\n".join(prose(body)))
            counts[name] = Counter(terms(content))
            frequency.update(counts[name].keys())
        for name, count in counts.items():
            weights = {t: (1 + log(n)) * (1 + log((1 + len(counts)) / (1 + frequency[t])))
                       for t, n in count.items()}
            norm = sqrt(sum(w*w for w in weights.values()))
            self.vectors[name] = {t: w/norm for t, w in weights.items()}
            for t, weight in self.vectors[name].items():
                self.postings[t][name] = weight

    def duplicates(self, threshold):
        if not 0 < threshold <= 1:
            raise ValueError("Use a threshold above zero and at most one")
        matches, first = [], {}
        for name, vector in self.vectors.items():
            body = self.bodies[name]
            if not body:
                continue
            if body in first:
                matches.append(dict(left=first[body], right=name, kind="exact", score=1))
                continue
            first[body] = name
            scores = Counter()
            for term, w in vector.items():
                for other, weight in self.postings[term].items():
                    if other < name and first.get(self.bodies[other]) == other:
                        scores[other] += w * weight
            for other, score in scores.items():
                if score + 1e-12 >= threshold:
                    matches.append(dict(left=other, right=name, kind="overlap", score=round(score, 5)))
        return sorted(matches, key=lambda m: (-m["score"], m["kind"], m["left"], m["right"]))

    def search(self, query, limit):
        tokens = set(terms(query))
        if not tokens or not 1 <= limit <= 500:
            raise ValueError("Provide search terms and a limit from 1 to 500")
        direct, related = Counter(), Counter()
        reasons = defaultdict(set)
        for name, vector in self.vectors.items():
            metadata = self.meta[name]
            labels = set(terms(metadata.get("title", "") + " " + metadata.get("tags", "")))
            for term in sorted(tokens & (vector.keys() | labels)):
                direct[name] += vector.get(term, 0) + int(term in labels)
                reasons[name].add(term)
        for seed, strength in direct.most_common(20):
            for term, w in Counter(self.vectors[seed]).most_common(40):
                if term in tokens:
                    continue
                for name, weight in self.postings[term].items():
                    if name not in direct:
                        related[name] += strength * w * weight
                        reasons[name].add(term)
        return [dict(path=n, score=round(score, 6), kind=kind, terms=sorted(reasons[n]))
                for kind, scores in (("direct", direct), ("related", related))
                for n, score in scores.most_common(limit)][:limit]
