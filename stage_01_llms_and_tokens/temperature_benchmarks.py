from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

TEMPERATURES: tuple[float, ...] = (0.0, 0.3, 0.7)


class CompletionFn(Protocol):
    def __call__(self, prompt: str, temperature: float) -> tuple[str, int, int]:
        """Execute a prompt at a temperature and return (output_text, prompt_tokens, completion_tokens)."""
        ...


@dataclass(frozen=True)
class BenchmarkSample:
    model: str
    fixture_id: str
    temperature: float
    run_index: int
    latency_ms: float
    prompt_tokens: int
    completion_tokens: int
    output_text: str


@dataclass(frozen=True)
class ZeroDriftResult:
    model: str
    fixture_id: str
    runs: int
    is_zero_drift: bool
    unique_outputs: list[str]
    latencies_ms: list[float]


def run_zero_drift_check(
    model: str,
    fixture_id: str,
    prompt: str,
    complete_fn: Callable[[str, float], tuple[str, int, int]],
    runs: int = 10,
) -> ZeroDriftResult:
    """Run identical prompts at temperature=0.0 and verify zero output drift."""
    outputs: list[str] = []
    latencies: list[float] = []

    for _ in range(runs):
        start = time.perf_counter()
        text, _, _ = complete_fn(prompt, 0.0)
        elapsed_ms = (time.perf_counter() - start) * 1000
        outputs.append(text)
        latencies.append(round(elapsed_ms, 2))

    unique = list(dict.fromkeys(outputs))
    return ZeroDriftResult(
        model=model,
        fixture_id=fixture_id,
        runs=runs,
        is_zero_drift=len(unique) == 1,
        unique_outputs=unique,
        latencies_ms=latencies,
    )


def sweep_temperatures(
    model: str,
    fixture_id: str,
    prompt: str,
    complete_fn: Callable[[str, float], tuple[str, int, int]],
    temperatures: tuple[float, ...] = TEMPERATURES,
    runs_per_temp: int = 1,
) -> list[BenchmarkSample]:
    """Collect latency, token counts, and outputs across configured temperatures."""
    samples: list[BenchmarkSample] = []

    for temp in temperatures:
        for run_idx in range(1, runs_per_temp + 1):
            start = time.perf_counter()
            text, prompt_tokens, completion_tokens = complete_fn(prompt, temp)
            elapsed_ms = (time.perf_counter() - start) * 1000
            samples.append(
                BenchmarkSample(
                    model=model,
                    fixture_id=fixture_id,
                    temperature=temp,
                    run_index=run_idx,
                    latency_ms=round(elapsed_ms, 2),
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    output_text=text,
                )
            )

    return samples