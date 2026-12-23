"""Reject ambiguous labels and stale-write inputs before sending SQL."""

import pytest
from pydantic import ValidationError

from slotguard.schemas.seats import SeatBatch, SeatEdit


@pytest.mark.parametrize(
    "labels",
    [
        [],
        ["A-01", "A-01"],
        ["a"],
        [" A"],
        ["A--2"],
        ["A" * 33],
        [str(i) for i in range(501)],
    ],
)
def test_invalid_batches(labels: list[str]) -> None:
    with pytest.raises(ValidationError):
        SeatBatch(labels=labels)


def test_batch_limit() -> None:
    assert len(SeatBatch(labels=[str(i) for i in range(500)]).labels) == 500


@pytest.mark.parametrize("version", [True, 0, -1, "1", None])
def test_version_is_required_and_strict(version: object) -> None:
    with pytest.raises(ValidationError):
        SeatEdit.model_validate({"is_enabled": False, "expected_version": version})
