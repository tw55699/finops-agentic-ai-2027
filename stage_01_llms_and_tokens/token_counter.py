from __future__ import annotations

import re
from dataclasses import dataclass

DEFAULT_CONTEXT_BUDGET = 4000

try:
    import tiktoken  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    tiktoken = None


@dataclass(frozen=True)
class TokenReport:
    label: str
    char_count: int
    token_count: int
    method: str
    budget: int
    within_budget: bool
    budget_utilization_pct: float
    numeric_tokens: list[str]


def _get_encoding(model_hint: str = "cl100k_base"):
    if tiktoken is None:
        return None
    try:
        return tiktoken.encoding_for_model(model_hint)
    except KeyError:
        return tiktoken.get_encoding("cl100k_base")


def count_tokens(text: str, model_hint: str = "cl100k_base") -> tuple[int, str]:
    """Return (token_count, method_used) using tiktoken when available or a heuristic."""
    enc = _get_encoding(model_hint)
    if enc is not None:
        return len(enc.encode(text)), f"tiktoken:{enc.name}"
    if not text:
        return 0, "heuristic_chars_div_4"
    # Rough subword approximation for financial text with symbols and punctuation
    estimated = max(1, round(len(text) / 3.5))
    return estimated, "heuristic_chars_div_3.5"


def extract_numeric_fragments(text: str) -> list[str]:
    """Pull raw numeric/decimal/separator sequences to inspect potential boundary splits."""
    return re.findall(r"[0-9][0-9.,]*", text)


def analyze_text(
    text: str,
    label: str = "snippet",
    budget: int = DEFAULT_CONTEXT_BUDGET,
    model_hint: str = "cl100k_base",
) -> TokenReport:
    """Analyze token footprint and context budget usage for a prompt or trade snippet."""
    token_count, method = count_tokens(text, model_hint=model_hint)
    utilization = round((token_count / budget) * 100, 2) if budget > 0 else 0.0
    return TokenReport(
        label=label,
        char_count=len(text),
        token_count=token_count,
        method=method,
        budget=budget,
        within_budget=token_count <= budget,
        budget_utilization_pct=utilization,
        numeric_tokens=extract_numeric_fragments(text),
    )


if __name__ == "__main__":
    from data.synthetic_trades import get_fixtures

    for item in get_fixtures():
        report = analyze_text(item.raw_text, label=item.trade_id)
        print(
            f"{report.label}: chars={report.char_count} tokens={report.token_count} "
            f"({report.budget_utilization_pct}% of {report.budget}, {report.method}) "
            f"nums={report.numeric_tokens}"
        )