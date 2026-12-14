"""Deterministic repetition-loop detector for model output.

A loop is a unit repeated back to back: one character many times («äääää»), a short non-space cycle
(«abcabcabc»), or a run of words, a sentence or a block of lines repeated several times. Ordinary
structure (numbered lists, table rows, rules, dot leaders) repeats a *shape* but never the same words
back to back, so it does not trigger.

Benchmark-only, not a production filter: no regex, cost O(len x max unit) (about 3 s per MB of text), so
it is linear in the input but not fast enough for an inline check on untrusted text.
"""

from dataclasses import dataclass

WORD_MIN_REPEATS = 4
WORD_MIN_SPAN = 40  # words covered by the repetition
WORD_MAX_UNIT = 200
CHAR_MIN_REPEATS = 5
CHAR_MIN_SPAN = 200
CHAR_RUN_MIN_SPAN = 50
CHAR_MAX_UNIT = 60


@dataclass(frozen=True)
class Loop:
    kind: str  # "char" or "words"
    unit: str
    repeats: int


@dataclass(frozen=True)
class Verdict:
    loop: Loop | None
    truncated: bool  # finish_reason == "length"

    @property
    def degenerate(self) -> bool:
        return self.loop is not None


def _streaks(seq, n):
    """Yield (start, streak) for each maximal run where seq[j] == seq[j + n]."""
    streak = 0
    for j in range(len(seq) - n):
        if seq[j] == seq[j + n]:
            streak += 1
        else:
            if streak:
                yield j - streak, streak
            streak = 0
    if streak:
        yield len(seq) - n - streak, streak


def _scan(seq, max_unit, min_repeats, min_span, join, skip=lambda unit: False):
    """Longest back-to-back repetition; min_span is a number or a function of the unit length."""
    need = min_span if callable(min_span) else (lambda n: min_span)
    best = None
    for n in range(1, min(max_unit, len(seq) // min_repeats) + 1):
        for start, streak in _streaks(seq, n):
            span = streak + n
            if span < need(n) or span // n < min_repeats:
                continue
            unit = join(seq[start : start + n])
            if skip(unit):
                continue
            if best is None or span > best[0]:
                best = (span, unit, span // n)
    return best


def _no_text(unit: str) -> bool:
    """Rules, table borders and number lists repeat legitimately; only units with letters can be a text loop."""
    return not any(c.isalpha() for c in unit)


def find_loop(text: str) -> Loop | None:
    words = text.split()
    hit = _scan(words, WORD_MAX_UNIT, WORD_MIN_REPEATS, WORD_MIN_SPAN, " ".join, skip=_no_text)
    if hit:
        return Loop("words", hit[1], hit[2])
    chars = [c for c in text]  # noqa: C416  (explicit: scan indexes characters)
    span = lambda n: CHAR_RUN_MIN_SPAN if n == 1 else CHAR_MIN_SPAN
    hit = _scan(chars, CHAR_MAX_UNIT, CHAR_MIN_REPEATS, span, "".join, skip=_no_text)
    return Loop("char", hit[1], hit[2]) if hit else None


def analyze(text: str, finish_reason: str | None) -> Verdict:
    return Verdict(find_loop(text), finish_reason == "length")
