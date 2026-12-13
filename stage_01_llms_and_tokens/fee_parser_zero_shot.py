from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from data.synthetic_trades import TradeSnippet

DEFAULT_OLLAMA_URL = "http://localhost:11434/api/chat"
DEFAULT_OLLAMA_MODEL = "llama3.2:1b"
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"

SYSTEM_INSTRUCTION = (
    "You are a financial operations trade and fee parser. "
    "Extract fields accurately without rounding or converting currency scale. "
    "Return ONLY valid JSON with keys: "
    '{"quantity": string|null, "amount": string|null, "currency": string|null, "isin": string|null}. '
    "Keep exact digits and decimal places as numeric strings (e.g. \"15000.00\", \"93450.125\", \"1250.00\")."
)


@dataclass(frozen=True)
class ModelCallResult:
    provider: str
    model: str
    temperature: float
    latency_ms: float
    prompt_tokens: int
    completion_tokens: int
    raw_output: str
    parsed_json: dict[str, Any] | None
    parse_error: str | None


@dataclass(frozen=True)
class EvaluationScore:
    quantity_ok: bool
    amount_ok: bool
    currency_ok: bool
    isin_ok: bool
    exact_match: bool
    extracted_quantity: Decimal | None
    extracted_amount: Decimal | None
    extracted_currency: str | None
    extracted_isin: str | None
    failure_reasons: list[str]


def build_zero_shot_prompt(snippet: TradeSnippet) -> str:
    return (
        f"Message Type: {snippet.message_type}\n"
        f"Raw Feed:\n{snippet.raw_text}\n\n"
        "Extract quantity, amount, currency (ISO 3-letter code such as USD, GBP, EUR), and isin."
    )


_SCALE_MULTIPLIERS: dict[str, Decimal] = {
    "K": Decimal("1000"),
    "M": Decimal("1000000"),
    "MM": Decimal("1000000"),
    "MN": Decimal("1000000"),
    "MIO": Decimal("1000000"),
    "B": Decimal("1000000000"),
    "BN": Decimal("1000000000"),
    "MRD": Decimal("1000000000"),
}


def parse_financial_decimal(value: Any) -> Decimal | None:
    """Parse raw string/number into Decimal safely across multi-separator and scale formats."""
    if value is None:
        return None
    if isinstance(value, (int, Decimal)):
        return Decimal(str(value))
    if isinstance(value, float):
        return Decimal(str(value))
    if not isinstance(value, str):
        return None

    text = value.strip()
    if not text:
        return None

    # Detect optional trailing scale suffix attached to or right after the number (e.g. 1.25M, 250 K)
    scale = Decimal("1")
    suffix_match = re.search(
        r"(?<![A-Z0-9])(MM|MN|MIO|MRD|BN|K|M|B)\b",
        text.upper(),
    )
    if suffix_match:
        token = suffix_match.group(1)
        # Avoid treating standalone ISO currency codes like USD/GBP/EUR or ISINs as scale suffixes
        if token in _SCALE_MULTIPLIERS and not re.search(r"\b(USD|GBP|EUR|CHF|JPY|CAD|AUD)\b", text.upper()):
            scale = _SCALE_MULTIPLIERS[token]
            text = text[: suffix_match.start()] + text[suffix_match.end() :]

    # Strip currency symbols/codes and keep digits, separators, and sign
    cleaned = re.sub(r"\b(USD|GBP|EUR|CHF|JPY|CAD|AUD)\b", "", text, flags=re.IGNORECASE)
    cleaned = re.sub(r"[$£€¥]", "", cleaned)
    cleaned = re.sub(r"[^\d.,-]", "", cleaned).strip()
    if not cleaned or cleaned in {"-", ".", ","}:
        return None

    sign = Decimal("-1") if cleaned.startswith("-") else Decimal("1")
    cleaned = cleaned.lstrip("+-")

    has_dot = "." in cleaned
    has_comma = "," in cleaned

    if has_dot and has_comma:
        # Whichever separator appears last is the decimal separator; earlier ones are thousands separators
        if cleaned.rfind(",") > cleaned.rfind("."):
            normalized = cleaned.replace(".", "").replace(",", ".")
        else:
            normalized = cleaned.replace(",", "")
    elif has_comma:
        comma_count = cleaned.count(",")
        if comma_count > 1:
            # Multiple commas (e.g. 1,250,000) -> thousands separators
            normalized = cleaned.replace(",", "")
        else:
            _, frac = cleaned.split(",", 1)
            # Single comma with 1-2 fractional digits is standard decimal (e.g. 1250,00 or 318,90);
            # 3 digits is ambiguous (10,000 vs 1,250) -> treat 3-digit single comma as thousands separator
            if len(frac) in (1, 2):
                normalized = f"{cleaned.replace(',', '.', 1)}"
            else:
                normalized = cleaned.replace(",", "")
    elif has_dot:
        dot_count = cleaned.count(".")
        if dot_count > 1:
            # Multiple dots (e.g. 1.250.000) -> thousands separators
            normalized = cleaned.replace(".", "")
        else:
            int_part, frac_part = cleaned.split(".", 1)
            # Single dot with exactly 3 digits and non-zero leading integer (e.g. 4.250) -> EU thousands
            if len(frac_part) == 3 and int_part not in {"", "0"}:
                normalized = f"{int_part}{frac_part}"
            else:
                normalized = cleaned
    else:
        normalized = cleaned

    try:
        return sign * Decimal(normalized) * scale
    except InvalidOperation:
        return None
    

def _extract_json_object(raw_text: str) -> tuple[dict[str, Any] | None, str | None]:
    text = raw_text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE | re.DOTALL).strip()

    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj, None
    except json.JSONDecodeError:
        pass

    match = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if match:
        try:
            obj = json.loads(match.group(0))
            if isinstance(obj, dict):
                return obj, None
        except json.JSONDecodeError as exc:
            return None, f"JSON decode error: {exc}"

    return None, "No valid JSON object found in model output"


def _decimals_equal(actual: Decimal | None, expected: Decimal | None) -> bool:
    if actual is None and expected is None:
        return True
    if actual is None or expected is None:
        return False
    # Compare exact numeric value (e.g. Decimal("15000.00") == Decimal("15000"))
    return actual == expected


def score_extraction(snippet: TradeSnippet, parsed: dict[str, Any] | None) -> EvaluationScore:
    if not parsed:
        return EvaluationScore(
            quantity_ok=False,
            amount_ok=False,
            currency_ok=False,
            isin_ok=False,
            exact_match=False,
            extracted_quantity=None,
            extracted_amount=None,
            extracted_currency=None,
            extracted_isin=None,
            failure_reasons=["Missing or unparseable JSON payload"],
        )

    ext_qty = parse_financial_decimal(parsed.get("quantity"))
    ext_amt = parse_financial_decimal(parsed.get("amount"))

    raw_ccy = parsed.get("currency")
    ext_ccy = raw_ccy.strip().upper() if isinstance(raw_ccy, str) and raw_ccy.strip() else None

    raw_isin = parsed.get("isin")
    ext_isin = raw_isin.strip().upper() if isinstance(raw_isin, str) and raw_isin.strip() else None
    if ext_isin in {"NONE", "NULL", "N/A", ""}:
        ext_isin = None

    qty_ok = _decimals_equal(ext_qty, snippet.expected_quantity)
    amt_ok = _decimals_equal(ext_amt, snippet.expected_amount)
    ccy_ok = ext_ccy == snippet.expected_currency.upper()
    isin_ok = ext_isin == (snippet.expected_isin.upper() if snippet.expected_isin else None)

    reasons: list[str] = []
    if not qty_ok:
        reasons.append(f"quantity expected={snippet.expected_quantity} got={ext_qty}")
    if not amt_ok:
        reasons.append(f"amount expected={snippet.expected_amount} got={ext_amt}")
    if not ccy_ok:
        reasons.append(f"currency expected={snippet.expected_currency} got={ext_ccy}")
    if not isin_ok:
        reasons.append(f"isin expected={snippet.expected_isin} got={ext_isin}")

    return EvaluationScore(
        quantity_ok=qty_ok,
        amount_ok=amt_ok,
        currency_ok=ccy_ok,
        isin_ok=isin_ok,
        exact_match=qty_ok and amt_ok and ccy_ok and isin_ok,
        extracted_quantity=ext_qty,
        extracted_amount=ext_amt,
        extracted_currency=ext_ccy,
        extracted_isin=ext_isin,
        failure_reasons=reasons,
    )


def call_ollama_zero_shot(
    snippet: TradeSnippet,
    model: str = DEFAULT_OLLAMA_MODEL,
    temperature: float = 0.0,
    num_ctx: int = 4096,
    keep_alive: int | str = 0,
    url: str = DEFAULT_OLLAMA_URL,
    timeout_sec: int = 120,
) -> ModelCallResult:
    """Call local Ollama chat API with keep_alive=0 to unload weights promptly on 8GB RAM."""
    payload = {
        "model": model,
        "stream": False,
        "format": "json",
        "keep_alive": keep_alive,
        "options": {
            "temperature": temperature,
            "num_ctx": num_ctx,
        },
        "messages": [
            {"role": "system", "content": SYSTEM_INSTRUCTION},
            {"role": "user", "content": build_zero_shot_prompt(snippet)},
        ],
    }

    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    start = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
        return ModelCallResult(
            provider="ollama",
            model=model,
            temperature=temperature,
            latency_ms=elapsed_ms,
            prompt_tokens=0,
            completion_tokens=0,
            raw_output="",
            parsed_json=None,
            parse_error=f"Ollama request failed: {exc}",
        )

    elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
    raw_text = (body.get("message") or {}).get("content", "")
    parsed, parse_err = _extract_json_object(raw_text)

    return ModelCallResult(
        provider="ollama",
        model=model,
        temperature=temperature,
        latency_ms=elapsed_ms,
        prompt_tokens=int(body.get("prompt_eval_count") or 0),
        completion_tokens=int(body.get("eval_count") or 0),
        raw_output=raw_text,
        parsed_json=parsed,
        parse_error=parse_err,
    )


def call_gemini_zero_shot(
    snippet: TradeSnippet,
    model: str | None = None,
    temperature: float = 0.0,
) -> ModelCallResult:
    """Call Gemini via google-genai SDK and return latency, tokens, and parsed JSON."""
    chosen_model = model or os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL)
    api_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    if not api_key:
        return ModelCallResult(
            provider="gemini",
            model=chosen_model,
            temperature=temperature,
            latency_ms=0.0,
            prompt_tokens=0,
            completion_tokens=0,
            raw_output="",
            parsed_json=None,
            parse_error="Missing GEMINI_API_KEY or GOOGLE_API_KEY environment variable",
        )

    try:
        from google import genai  # type: ignore[import-not-found]
        from google.genai import types  # type: ignore[import-not-found]
    except ImportError as exc:
        return ModelCallResult(
            provider="gemini",
            model=chosen_model,
            temperature=temperature,
            latency_ms=0.0,
            prompt_tokens=0,
            completion_tokens=0,
            raw_output="",
            parsed_json=None,
            parse_error=f"google-genai package not installed: {exc}",
        )

    client = genai.Client(api_key=api_key)
    config = types.GenerateContentConfig(
        system_instruction=SYSTEM_INSTRUCTION,
        temperature=temperature,
        response_mime_type="application/json",
    )

    start = time.perf_counter()
    try:
        response = client.models.generate_content(
            model=chosen_model,
            contents=build_zero_shot_prompt(snippet),
            config=config,
        )
    except Exception as exc:
        elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
        return ModelCallResult(
            provider="gemini",
            model=chosen_model,
            temperature=temperature,
            latency_ms=elapsed_ms,
            prompt_tokens=0,
            completion_tokens=0,
            raw_output="",
            parsed_json=None,
            parse_error=f"Gemini API error: {exc}",
        )

    elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
    raw_text = response.text or ""
    parsed, parse_err = _extract_json_object(raw_text)

    usage = getattr(response, "usage_metadata", None)
    prompt_tokens = int(getattr(usage, "prompt_token_count", 0) or 0)
    completion_tokens = int(getattr(usage, "candidates_token_count", 0) or 0)

    return ModelCallResult(
        provider="gemini",
        model=chosen_model,
        temperature=temperature,
        latency_ms=elapsed_ms,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        raw_output=raw_text,
        parsed_json=parsed,
        parse_error=parse_err,
    )