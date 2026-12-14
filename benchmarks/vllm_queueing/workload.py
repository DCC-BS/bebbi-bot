"""Arrival schedule shaped like the UAT traffic: many short chats, a few huge prompts."""

import random
from dataclasses import dataclass


@dataclass(frozen=True)
class Planned:
    kind: str  # "short" or "long"
    at_s: float
    prompt_tokens: int


def _check(name: str, rng: tuple[int, int]) -> None:
    if rng[0] < 1 or rng[0] > rng[1]:
        raise ValueError(f"bad {name} range: {rng}")


def build_schedule(
    seed: int,
    duration_s: float,
    n_long: int,
    long_tokens: tuple[int, int],
    short_rate: float,
    short_tokens: tuple[int, int],
) -> list[Planned]:
    """Shorts arrive as a Poisson process at short_rate/s; longs are spread over the first 60% of the run
    so that each overlaps with a stream of shorts. Deterministic for a given seed."""
    _check("long_tokens", long_tokens)
    _check("short_tokens", short_tokens)
    rng = random.Random(seed)  # noqa: S311 (reproducible benchmark data, not security)
    plan = [Planned("long", rng.uniform(0, duration_s * 0.6), rng.randint(*long_tokens)) for _ in range(n_long)]
    t = rng.expovariate(short_rate)
    while t < duration_s:
        plan.append(Planned("short", t, rng.randint(*short_tokens)))
        t += rng.expovariate(short_rate)
    return sorted(plan, key=lambda p: p.at_s)
