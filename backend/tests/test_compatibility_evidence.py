"""Opaque failures never become confirmed engine differences."""

import pytest

from app.services.compatibility_evidence import category


@pytest.mark.parametrize(
    "message,expected",
    [
        ("HTTP 403", "http"),
        ("Cloudflare challenge HTTP 403", "verification_limit"),
        ("ConnectTimeout", "network"),
        ("JSONDecodeError", "unconfirmed_difference"),
        ("SyntaxError", "unconfirmed_difference"),
        ("java.getVerificationCode 人工验证", "verification_limit"),
    ],
)
def test_categories_require_specific_evidence(message, expected):
    assert category(message) == expected


def test_confirmed_contract_and_payload_evidence_are_explicit():
    assert category("", legal_empty=True) == "legal_empty"
    assert category("bad JSON", invalid_payload=True) == "upstream_data"
    assert category("wrong output", confirmed_contract=True) == "engine_difference"
