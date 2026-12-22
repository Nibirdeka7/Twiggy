"""AWS Bedrock model token cost estimation (USD per 1M tokens)."""

from __future__ import annotations

# Approximate on-demand USD per 1M tokens (input, output) matched by model ID substring.
_BEDROCK_PRICING_PER_1M: tuple[tuple[str, tuple[float, float]], ...] = (
    ("nova-micro", (0.035, 0.14)),
    ("nova-lite", (0.06, 0.24)),
    ("nova-pro", (0.80, 3.20)),
    ("claude-haiku-4-5", (1.00, 5.00)),
    ("claude-haiku-5", (1.00, 5.00)),
    ("claude-haiku", (0.80, 4.00)),
    ("claude-sonnet-4", (3.00, 15.00)),
    ("claude-sonnet-5", (3.00, 15.00)),
    ("claude-sonnet", (3.00, 15.00)),
    ("claude-opus", (15.00, 75.00)),
)

_DEFAULT_PRICING_PER_1M: tuple[float, float] = (0.50, 2.00)


def estimate_bedrock_cost_usd(
    model_id: str,
    input_tokens: int,
    output_tokens: int,
) -> float:
    """Estimate USD cost for a Bedrock Converse invocation."""
    lower = (model_id or "").lower()
    in_rate, out_rate = _DEFAULT_PRICING_PER_1M
    for needle, rates in _BEDROCK_PRICING_PER_1M:
        if needle in lower:
            in_rate, out_rate = rates
            break
    cost = (max(0, input_tokens) * in_rate + max(0, output_tokens) * out_rate) / 1_000_000.0
    return round(cost, 6)
