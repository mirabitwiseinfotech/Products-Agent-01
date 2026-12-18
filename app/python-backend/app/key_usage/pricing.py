"""Estimated Gemini prices in USD per 1M tokens: (input, output).

These are estimates. Check Google's pricing page and edit this table when prices
or models change. More specific names must come first.
"""

PRICES = [
    ("3.5-flash-lite", 0.30, 2.50),
    ("3.1-flash-lite", 0.25, 1.50),
    ("3.6-flash", 1.50, 7.50),
    ("3.5-flash", 1.50, 9.00),
    ("gemini-4-hydrogen", 1.50, 7.50),
    ("4-hydrogen", 1.50, 7.50),
    ("2.0-flash-lite", 0.075, 0.30),
    ("2.0-flash", 0.10, 0.40),
    ("2.5-flash-lite", 0.10, 0.40),
    ("2.5-flash", 0.30, 2.50),
    ("2.5-pro", 1.25, 10.00),
    ("flash-lite", 0.10, 0.40),
    ("flash", 0.30, 2.50),
    ("pro", 1.25, 10.00),
]
DEFAULT_PRICE = (0.30, 2.50)


def price_for(model: str | None) -> tuple[float, float]:
    name = (model or "").lower()
    for needle, price_in, price_out in PRICES:
        if needle in name:
            return price_in, price_out
    return DEFAULT_PRICE


def estimate_cost(model: str | None, prompt_tokens: int, completion_tokens: int) -> float:
    price_in, price_out = price_for(model)
    return (prompt_tokens * price_in + completion_tokens * price_out) / 1_000_000.0