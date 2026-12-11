"""Payment validation service."""

from models import Payment
from utils import normalize_card


def validate_payment(payment: Payment) -> bool:
    normalized = normalize_card(payment.card_number)
    payment.card_number = normalized
    return payment.is_valid()

