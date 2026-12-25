"""Conservative text budget for a final model request.

The byte count is an upper bound for byte-fallback tokenizers. Providers with
an exact tokenizer can replace this estimate later without changing callers.
"""
from __future__ import annotations

import re

LETTERS_PER_TOKEN = 3        # English prose averages above 4 in current tokenizers


def estimate_tokens(text: str) -> int:
    """A closer, still cautious estimate for prose: runs of ASCII letters and spaces cost a third
    of a token each character; digits, punctuation and every byte of other scripts cost one."""
    letters = sum(len(run) for run in re.findall(r"[A-Za-z ]+", text or ""))
    return letters // LETTERS_PER_TOKEN + len((text or "").encode("utf-8", "replace")) - letters + 1


def fit_text_request(
    query: str, system: str, *, context_limit: int, output_limit: int,
    overhead_tokens: int = 256, prose: bool = False,
) -> tuple[str, bool]:
    """Fit user text, preserving the system prompt or refusing the request.

    ``prose`` measures the request with ``estimate_tokens`` instead of one token per byte."""
    available = int(context_limit) - int(output_limit) - int(overhead_tokens)
    if prose and estimate_tokens(system) < available:
        return _fit_prose(query, available - estimate_tokens(system))
    system_bytes = len(system.encode("utf-8", "replace"))
    if available <= 0 or system_bytes >= available:
        raise ValueError(
            "The selected model's context is too small for this system prompt "
            f"and output budget ({system_bytes} system bytes, {available} available). "
            "Choose a larger-context model or shorten the prompt."
        )
    remaining = available - system_bytes
    encoded = query.encode("utf-8", "replace")
    if len(encoded) <= remaining:
        return query, False
    clipped = _clip_middle(encoded, remaining)
    if not clipped:
        raise ValueError("No user text fits the selected model's context budget.")
    return clipped, True


def _fit_prose(query: str, tokens: int) -> tuple[str, bool]:
    if estimate_tokens(query) <= tokens:
        return query, False
    encoded = query.encode("utf-8", "replace")
    low, high = 0, len(encoded)
    while low < high:                       # the largest cut that still fits by the estimate
        middle = (low + high + 1) // 2
        low, high = (middle, high) if estimate_tokens(_clip_middle(encoded, middle)) <= tokens else (low, middle - 1)
    clipped = _clip_middle(encoded, low)
    if not clipped:
        raise ValueError("No user text fits the selected model's context budget.")
    return clipped, True


SHORTENED_MARKER = "\n\n[… shortened here to fit the model's context …]\n\n"
TAIL_SHARE = 0.5     # of the room kept: the request's end holds the question or instruction


def _clip_middle(encoded: bytes, room: int) -> str:
    """Cut from the middle, at line breaks where possible, so both ends survive: requests
    put history or instructions first and the user's question last."""
    marker = SHORTENED_MARKER.encode("utf-8")
    if room <= len(marker) * 2:
        return encoded[:room].decode("utf-8", "ignore").rstrip()
    keep = room - len(marker)
    tail_room = int(keep * TAIL_SHARE)
    head, tail = encoded[:keep - tail_room], encoded[len(encoded) - tail_room:]
    head = head[:head.rfind(b"\n")] if head.rfind(b"\n") > len(head) // 2 else head
    tail = tail[tail.find(b"\n") + 1:] if 0 <= tail.find(b"\n") < len(tail) // 2 else tail
    return (head.decode("utf-8", "ignore").rstrip() + SHORTENED_MARKER
            + tail.decode("utf-8", "ignore").lstrip())
