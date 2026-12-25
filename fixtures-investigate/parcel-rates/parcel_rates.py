def price(grams):
    """The price in cents."""
    if grams <= 0:
        raise ValueError(f"weight must be positive, got {grams}")
    return 450 + 80 * ((grams - 1) // 500)
