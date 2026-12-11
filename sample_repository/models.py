"""Payment domain model."""


class Payment:
    def __init__(self, card_number: str, amount: float) -> None:
        self.card_number = card_number
        self.amount = amount

    def is_valid(self) -> bool:
        def has_positive_amount() -> bool:
            return self.amount > 0

        return len(self.card_number) == 16 and has_positive_amount()

