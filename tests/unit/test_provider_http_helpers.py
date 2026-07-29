"""Unit tests for shared provider HTTP helpers."""

from datetime import UTC, datetime

import pytest

from stip.domain.providers.models import PermanentProviderError
from stip.infrastructure.providers.http import (
    header_get,
    parse_iso_datetime,
    parse_json_bytes,
)


def test_header_get_is_case_tolerant() -> None:
    assert header_get({"X-Nexus-Signature": "abc"}, "x-nexus-signature") == "abc"
    assert header_get({}, "missing") is None


def test_parse_json_bytes_rejects_arrays() -> None:
    with pytest.raises(PermanentProviderError):
        parse_json_bytes(b"[1,2]")


def test_parse_iso_datetime_accepts_zulu() -> None:
    parsed = parse_iso_datetime("2026-07-28T12:00:00Z")
    assert parsed == datetime(2026, 7, 28, 12, 0, tzinfo=UTC)
    assert parse_iso_datetime(None).tzinfo is not None
