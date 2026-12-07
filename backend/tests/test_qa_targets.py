"""QA scanner target restrictions: loopback is allowed, metadata is not."""

import asyncio

import pytest

from app import qa


@pytest.mark.parametrize(
    "address",
    ["127.0.0.1", "::1", "192.168.1.10", "10.0.0.5"],
)
def test_loopback_and_private_addresses_are_allowed(address):
    assert qa._blocked_ip(address) is False


@pytest.mark.parametrize(
    "address",
    ["169.254.169.254", "0.0.0.0", "224.0.0.1"],
)
def test_metadata_link_local_and_multicast_are_blocked(address):
    assert qa._blocked_ip(address) is True


def test_localhost_is_accepted_as_a_scan_target():
    asyncio.run(qa.check_host_allowed("localhost"))


def test_metadata_address_is_rejected_as_a_scan_target():
    with pytest.raises(qa.ScanError):
        asyncio.run(qa.check_host_allowed("169.254.169.254"))
