"""Application entry point for the ingestion fixture."""

from models import Payment
from payments import validate_payment


def process_payment(card_number: str, amount: float) -> bool:
    payment = Payment(card_number, amount)
    return validate_payment(payment)


if __name__ == "__main__":
    print(process_payment("4111111111111111", 25.0))

