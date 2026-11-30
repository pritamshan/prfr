"""USD price list per model, and the cost calculation for one LLM call."""

ENGINE_RATES_PER_MILLION_USD: dict[str, dict[str, float]] = {
    # Lives in code for now so costs are deterministic and easy to change.
    # Gemini Developer API, Standard tier, introductory rates valid until
    # 2026-12-31 (ai.google.dev/gemini-api/docs/pricing). From 2027-01-01 they
    # become input 1.50, output 7.50, cache_read 0.15. Output includes thinking
    # tokens. Gemini has no cache-write charge (cache storage is billed per hour
    # instead, which is not tracked here).
    "gemini-3.8-flash": {
        "input": 0.75,
        "output": 3.75,
        "cache_write": 0.00,
        "cache_read": 0.075,
    },
    # Fallback model (app/agent/model_manager.py); same introductory rates
    # until 2026-12-31, then input 1.50, output 7.50.
    "gemini-3.6-flash": {
        "input": 0.75,
        "output": 3.75,
        "cache_write": 0.00,
        "cache_read": 0.075,
    },
}


def price_call_usd(
    model_name: str,
    input_tokens: int,
    output_tokens: int,
    cache_creation_input_tokens: int = 0,
    cache_read_input_tokens: int = 0,
) -> float:
    """Work out what one LLM call cost in USD.

    Args:
        model_name: Model ID; looked up in `ENGINE_RATES_PER_MILLION_USD`.
        input_tokens: Uncached input tokens.
        output_tokens: Generated tokens.
        cache_creation_input_tokens: Input tokens written to the prompt cache.
        cache_read_input_tokens: Input tokens served from the prompt cache.

    Returns:
        Cost rounded to 6 decimals, or 0.0 for a model with no price entry.
    """
    rates = ENGINE_RATES_PER_MILLION_USD.get(model_name)
    if rates is None:
        return 0.0

    tally = 0.0
    tally += (input_tokens / 1_000_000) * rates["input"]
    tally += (output_tokens / 1_000_000) * rates["output"]
    tally += (cache_creation_input_tokens / 1_000_000) * rates["cache_write"]
    tally += (cache_read_input_tokens / 1_000_000) * rates["cache_read"]
    return round(tally, 6)
