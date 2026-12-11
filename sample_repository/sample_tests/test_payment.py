"""Tests for the payment processing sample repository."""
import sys
import os
sys.path.insert(0, os.path.dirname(__file__))

from models import Payment
from payments import validate_payment


def test_payment_validation_passes_for_valid_card():
    payment = Payment("4111111111111111", 25.0)
    assert validate_payment(payment) is True


def test_payment_validation_fails_for_short_card():
    payment = Payment("411111111111", 25.0)
    assert validate_payment(payment) is False


def test_payment_validation_fails_for_zero_amount():
    payment = Payment("4111111111111111", 0.0)
    assert validate_payment(payment) is False


def test_payment_validation():
    """Deliberately failing test — expects invalid card to pass validation."""
    payment = Payment("1234", 10.0)
    assert validate_payment(payment) is True, "Expected short card to pass — this should fail"
