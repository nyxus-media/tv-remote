"""Tests for WakeStrategy and LAN/ARP resolver seam."""

from __future__ import annotations

import pytest

from tv_remote.models import TVProfile, WakeConfig, WakeKind
from tv_remote.wake import (
    IPv4Interface,
    build_magic_packet,
    execute_wake,
    resolve_network_context,
)


class FakeNetworkIO:
    def __init__(
        self,
        interfaces: list[IPv4Interface] | None = None,
        arp_text: str = "",
        http_response: tuple[int, str] = (200, "OK"),
        http_error: Exception | None = None,
    ) -> None:
        self.interfaces = interfaces or [
            IPv4Interface(name="Ethernet", ip="192.168.1.92", prefix_length=24)
        ]
        self.arp_text = arp_text
        self.http_response = http_response
        self.http_error = http_error
        self.udp_sent: list[tuple[str, str, int, bytes]] = []
        self.http_calls: list[tuple[str, str, dict[str, str], str]] = []
        self.pinged: list[str] = []
        self.sleeps: list[float] = []

    def send_udp(self, bind_ip: str, dest_ip: str, port: int, payload: bytes) -> None:
        self.udp_sent.append((bind_ip, dest_ip, port, payload))

    def http_request(
        self, method: str, url: str, headers: dict[str, str], body: str
    ) -> tuple[int, str]:
        self.http_calls.append((method, url, dict(headers), body))
        if self.http_error is not None:
            raise self.http_error
        return self.http_response

    def list_ipv4_interfaces(self) -> list[IPv4Interface]:
        return list(self.interfaces)

    def read_arp_table(self) -> str:
        return self.arp_text

    def ping_ip(self, ip: str) -> None:
        self.pinged.append(ip)

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)


def test_build_magic_packet_handles_colons_dashes_and_rejects_invalid_mac() -> None:
    expected = b"\xff" * 6 + bytes.fromhex("001122334455") * 16
    assert len(expected) == 102

    assert build_magic_packet("00:11:22:33:44:55") == expected
    assert build_magic_packet("00-11-22-33-44-55") == expected
    assert build_magic_packet("0011.2233.4455") == expected

    with pytest.raises(ValueError):
        build_magic_packet("00:11:22")
    with pytest.raises(ValueError):
        build_magic_packet("zz:11:22:33:44:55")


def test_resolve_network_context_matches_lan_subnet_and_parses_arp() -> None:
    interfaces = [
        IPv4Interface(name="ProtonVPN", ip="10.2.0.2", prefix_length=32),
        IPv4Interface(name="Tailscale", ip="100.64.0.1", prefix_length=32),
        IPv4Interface(name="vEthernet (WSL)", ip="172.28.112.1", prefix_length=20),
        IPv4Interface(name="Wi-Fi", ip="10.106.159.143", prefix_length=24),
        IPv4Interface(name="Ethernet", ip="192.168.1.92", prefix_length=24),
    ]
    arp_text = """
Interface: 192.168.1.92 --- 0x9
  Internet Address      Physical Address      Type
  192.168.1.1           60-38-e0-6e-dc-3b     dynamic
  192.168.1.3           00-11-22-33-44-55     dynamic
  192.168.1.255         ff-ff-ff-ff-ff-ff     static

Interface: 10.2.0.2 --- 0x2b
  Internet Address      Physical Address      Type
  192.168.1.3                                 dynamic
"""
    ctx = resolve_network_context("192.168.1.3", interfaces, arp_text)

    assert ctx.bind_ip == "192.168.1.92"
    assert ctx.broadcast_ip == "192.168.1.255"
    assert ctx.mac_address == "00:11:22:33:44:55"


def test_execute_wake_ethernet_wol_binds_lan_and_auto_resolves_blank_mac() -> None:
    io = FakeNetworkIO(
        arp_text="  192.168.1.3           00-11-22-33-44-55     dynamic\n"
    )
    profile = TVProfile(
        id="sony",
        name="Sony",
        ip="192.168.1.3",
        wake=WakeConfig(kind=WakeKind.ETHERNET_WOL, mac_address="", wol_port=9),
    )

    res = execute_wake(profile, io)

    assert res.ok is True
    assert len(io.udp_sent) == 1
    bind_ip, dest_ip, port, payload = io.udp_sent[0]
    assert bind_ip == "192.168.1.92"
    assert dest_ip == "192.168.1.255"
    assert port == 9
    assert payload == build_magic_packet("00:11:22:33:44:55")

    # Missing MAC and empty ARP fails cleanly with an informative message
    empty_io = FakeNetworkIO(arp_text="")
    fail = execute_wake(profile, empty_io)
    assert fail.ok is False
    assert "MAC" in fail.message
    assert empty_io.udp_sent == []


def test_execute_wake_wifi_wol_sends_burst_to_broadcast_and_unicast() -> None:
    io = FakeNetworkIO()
    profile = TVProfile(
        id="wifi-tv",
        name="Bedroom Wi-Fi TV",
        ip="192.168.1.44",
        wake=WakeConfig(
            kind=WakeKind.WIFI_WOL,
            mac_address="aa:bb:cc:dd:ee:ff",
            wol_port=9,
        ),
    )

    res = execute_wake(profile, io)

    assert res.ok is True
    expected_pkt = build_magic_packet("aa:bb:cc:dd:ee:ff")
    assert io.udp_sent == [
        ("192.168.1.92", "192.168.1.255", 9, expected_pkt),
        ("192.168.1.92", "192.168.1.44", 9, expected_pkt),
        ("192.168.1.92", "192.168.1.255", 9, expected_pkt),
        ("192.168.1.92", "192.168.1.44", 9, expected_pkt),
        ("192.168.1.92", "192.168.1.255", 9, expected_pkt),
        ("192.168.1.92", "192.168.1.44", 9, expected_pkt),
    ]
    assert len(io.sleeps) == 2


def test_execute_wake_http_webhook_handles_success_and_errors() -> None:
    profile = TVProfile(
        id="cec-tv",
        name="Den CEC TV",
        ip="192.168.1.50",
        wake=WakeConfig(
            kind=WakeKind.HTTP_WEBHOOK,
            webhook_url="http://192.168.1.88:5000/wake",
            webhook_method="POST",
            webhook_headers={"Authorization": "Bearer secret"},
            webhook_body='{"action": "power_on"}',
        ),
    )

    ok_io = FakeNetworkIO(http_response=(200, "Waking"))
    ok_res = execute_wake(profile, ok_io)
    assert ok_res.ok is True
    assert ok_io.http_calls == [
        (
            "POST",
            "http://192.168.1.88:5000/wake",
            {"Authorization": "Bearer secret"},
            '{"action": "power_on"}',
        )
    ]

    err_io = FakeNetworkIO(http_response=(502, "Bad Gateway"))
    err_res = execute_wake(profile, err_io)
    assert err_res.ok is False
    assert "502" in err_res.message

    conn_io = FakeNetworkIO(http_error=OSError("Connection refused"))
    conn_res = execute_wake(profile, conn_io)
    assert conn_res.ok is False
    assert "Connection refused" in conn_res.message




