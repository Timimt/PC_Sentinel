from __future__ import annotations

from types import SimpleNamespace

from windows_hello import (
    HelloAvailability,
    HelloResult,
    map_availability,
    map_result,
)


def test_availability_names_map_to_internal_status():
    assert (
        map_availability(SimpleNamespace(name="AVAILABLE"))
        is HelloAvailability.AVAILABLE
    )
    assert (
        map_availability(SimpleNamespace(name="DEVICE_BUSY"))
        is HelloAvailability.DEVICE_BUSY
    )
    assert (
        map_availability(SimpleNamespace(name="NOT_CONFIGURED_FOR_USER"))
        is HelloAvailability.NOT_CONFIGURED_FOR_USER
    )
    assert map_availability("something-else") is HelloAvailability.UNKNOWN


def test_verification_result_names_map_to_internal_status():
    assert map_result(SimpleNamespace(name="VERIFIED")) is HelloResult.VERIFIED
    assert map_result(SimpleNamespace(name="CANCELED")) is HelloResult.CANCELED
    assert (
        map_result(SimpleNamespace(name="RETRIES_EXHAUSTED"))
        is HelloResult.RETRIES_EXHAUSTED
    )
    assert map_result("something-else") is HelloResult.ERROR
