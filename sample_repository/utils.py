"""Shared payment utilities."""


def normalize_card(card_number: str) -> str:
    return card_number.replace("-", "").replace(" ", "")

