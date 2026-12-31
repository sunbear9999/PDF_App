"""Embed many texts without losing the good ones, and long texts without cutting them.

* :func:`embed_each` finds the text a model refuses by halving the batch, so one bad text costs
  itself and not its 63 neighbours. A server that does not answer is tried again, then reported.
* :func:`split_text` divides a text at sentence ends into parts that overlap by a sentence or two
  and carry their character range in the original.
* :func:`one_vector_each` is for callers that need exactly one vector per text (queries, names):
  a too-long text becomes the average of its parts. Search passages are stored part by part instead
  (``ArtifactEmbeddingService``), because an average blurs what a long text says at its end.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Callable, List, Optional, Sequence, Union

from core.backends.embedding_errors import EmbeddingError, EmbeddingServerUnavailable, EmbeddingTextTooLong
from core.services.extraction.sentence_boundaries import split_sentences

SPLIT_VERSION = "1"            # raise when parts would be cut elsewhere: long texts are then embedded again
DEFAULT_TOKEN_LIMIT = 2048
CHARS_PER_TOKEN = 2            # cautious: tables, numbers and references need far more tokens than prose
OVERLAP_CHARS = 200
SMALLEST_PART = 200            # a model that refuses this has another problem than length
RETRIES = 2
RETRY_SECONDS = 1.5
MAX_REFUSALS = 5               # this many texts refused for other reasons than length: the model is broken

Vector = List[float]
Outcome = Union[Vector, EmbeddingError]


@dataclass(frozen=True)
class Part:
    text: str
    start: int
    end: int


def embed_each(embed_batch: Callable[[List[str]], Optional[List[Vector]]], texts: Sequence[str],
               cancelled: Callable[[], bool] = lambda: False) -> List[Outcome]:
    """One vector or one error per text, in order. Raises only when the server or model as a whole fails."""
    refusals = 0

    def run(batch: List[str]) -> List[Outcome]:
        nonlocal refusals
        if cancelled():
            return [EmbeddingError("cancelled")] * len(batch)
        try:
            return _request(embed_batch, batch)
        except EmbeddingServerUnavailable:
            raise
        except Exception as exc:
            if len(batch) > 1:
                middle = len(batch) // 2
                return run(batch[:middle]) + run(batch[middle:])
            error = exc if isinstance(exc, EmbeddingError) else EmbeddingError(str(exc))
            if not isinstance(error, EmbeddingTextTooLong):
                refusals += 1
                if refusals >= MAX_REFUSALS:
                    raise error from exc
            return [error]
    return run(list(texts)) if texts else []


def _request(embed_batch, batch: List[str]) -> List[Vector]:
    for attempt in range(RETRIES + 1):
        try:
            vectors = embed_batch(batch)
        except EmbeddingServerUnavailable:
            if attempt == RETRIES:
                raise
            time.sleep(RETRY_SECONDS * (attempt + 1))
            continue
        if not vectors or len(vectors) != len(batch):
            raise EmbeddingError(f"the model returned {len(vectors or [])} vectors for {len(batch)} texts")
        return list(vectors)
    raise EmbeddingServerUnavailable("no answer")      # not reached


def split_text(text: str, limit: int, overlap: int = OVERLAP_CHARS) -> List[Part]:
    """Parts of at most ``limit`` characters that together cover the whole text."""
    limit = max(SMALLEST_PART, int(limit))
    overlap = min(overlap, limit // 4)
    if len(text) <= limit:
        return [Part(text, 0, len(text))]
    stops, position = [], 0
    for sentence in split_sentences(text):
        found = text.find(sentence, position)
        if found >= 0:
            position = found + len(sentence)
            stops.append(position)
    parts, start = [], 0
    while start < len(text):
        end = _cut(text, stops, start, limit)
        parts.append(Part(text[start:end], start, end))
        if end >= len(text):
            break
        start = _resume(text, stops, start, end, overlap)
    return parts


def _cut(text: str, stops: List[int], start: int, limit: int) -> int:
    """The last sentence end in reach, else the last space, else the limit itself."""
    furthest = start + limit
    if furthest >= len(text):
        return len(text)
    sentence = max((stop for stop in stops if start + limit // 2 <= stop <= furthest), default=0)
    if sentence:
        return sentence
    space = max(text.rfind(" ", start + limit // 2, furthest), text.rfind("\n", start + limit // 2, furthest))
    return space if space > start else furthest


def _resume(text: str, stops: List[int], start: int, end: int, overlap: int) -> int:
    earliest = max(start + 1, end - overlap)
    begin = min((stop for stop in stops if earliest <= stop < end), default=0)
    if not begin:
        space = text.find(" ", earliest, end)
        begin = space if space >= 0 else end
    while begin < end and text[begin].isspace():
        begin += 1
    return begin


def embed_parts(embed_batch, text: str, prepare: Callable[[str], str], token_limit: int = DEFAULT_TOKEN_LIMIT,
                cancelled: Callable[[], bool] = lambda: False) -> List[tuple]:
    """[(Part, vector)] for a text the model refused as too long. Parts are halved until they fit."""
    waiting, done = split_text(text, min(token_limit * CHARS_PER_TOKEN, max(SMALLEST_PART, len(text) - 1))), []
    while waiting:
        outcomes = embed_each(embed_batch, [prepare(part.text) for part in waiting], cancelled)
        smaller = []
        for part, outcome in zip(waiting, outcomes):
            if isinstance(outcome, EmbeddingTextTooLong) and len(part.text) > SMALLEST_PART:
                smaller += [Part(p.text, part.start + p.start, part.start + p.end)
                            for p in split_text(part.text, max(SMALLEST_PART, len(part.text) // 2))]
            elif isinstance(outcome, EmbeddingError):
                raise outcome
            else:
                done.append((part, outcome))
        waiting = smaller
    return sorted(done, key=lambda item: (item[0].start, item[0].end))


def one_vector_each(embed_batch, texts: Sequence[str], prepare: Callable[[str], str] = lambda text: text,
                    token_limit: int = DEFAULT_TOKEN_LIMIT) -> List[Vector]:
    """Exactly one vector per text; raises when one cannot be made."""
    vectors = []
    for text, outcome in zip(texts, embed_each(embed_batch, [prepare(text) for text in texts])):
        if isinstance(outcome, EmbeddingTextTooLong):
            outcome = _average(embed_parts(embed_batch, text, prepare, token_limit))
        if isinstance(outcome, EmbeddingError):
            raise outcome
        vectors.append(outcome)
    return vectors


def _average(parts) -> Vector:
    """Mean of the unit vectors, weighted by length and brought back to the usual length."""
    lengths = [math.sqrt(sum(float(v) * float(v) for v in vector)) or 1.0 for _part, vector in parts]
    weights = [len(part.text) for part, _vector in parts]
    mean = [sum(w * float(vector[i]) / size for (_p, vector), w, size in zip(parts, weights, lengths))
            for i in range(len(parts[0][1]))]
    norm = math.sqrt(sum(value * value for value in mean)) or 1.0
    usual = sum(lengths) / len(lengths)
    return [value / norm * usual for value in mean]
