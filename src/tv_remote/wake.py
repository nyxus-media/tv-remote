"""Wake Strategy execution, LAN subnet resolution, and ARP MAC lookup."""

from __future__ import annotations

import ipaddress
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Protocol

from tv_remote.models import ActionResult, TVProfile, WakeKind

_HEX_RE = re.compile(r"^[0-9a-fA-F]{12}$")
_CREATE_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


@dataclass(frozen=True, slots=True)
class IPv4Interface:
    """Host IPv4 interface address and prefix length."""

    name: str
    ip: str
    prefix_length: int


@dataclass(frozen=True, slots=True)
class NetworkContext:
    """Resolved MAC address, LAN interface bind IP, and directed broadcast IP."""

    mac_address: str = ""
    bind_ip: str = ""
    broadcast_ip: str = ""


def normalize_mac(mac_address: str) -> str:
    """Validate and normalize a MAC address into lowercase colon-separated octets."""
    cleaned = re.sub(r"[:\-.]", "", mac_address.strip())
    if not _HEX_RE.match(cleaned):
        raise ValueError(f"Invalid MAC address: {mac_address!r}")
    return ":".join(cleaned[i : i + 2].lower() for i in range(0, 12, 2))


def build_magic_packet(mac_address: str) -> bytes:
    """Build a 102-byte Wake-on-LAN magic packet for the given MAC address."""
    normalized = normalize_mac(mac_address)
    mac_bytes = bytes.fromhex(normalized.replace(":", ""))
    return b"\xff" * 6 + mac_bytes * 16


def parse_mac_from_arp(target_ip: str, arp_text: str) -> str:
    """Extract a normalized MAC address for target_ip from Windows arp -a output."""
    escaped = re.escape(target_ip.strip())
    pattern = re.compile(
        rf"^\s*{escaped}\s+([0-9a-fA-F]{{2}}(?:[:-][0-9a-fA-F]{{2}}){{5}})\b",
        re.MULTILINE,
    )
    match = pattern.search(arp_text)
    if not match:
        return ""
    return normalize_mac(match.group(1))


def parse_ipconfig_interfaces(ipconfig_text: str) -> list[IPv4Interface]:
    """Parse Windows ipconfig output into IPv4Interface entries."""
    interfaces: list[IPv4Interface] = []
    current_name = ""
    pending_ip = ""

    for raw_line in ipconfig_text.splitlines():
        line = raw_line.rstrip()
        if line and not line.startswith(" ") and line.endswith(":"):
            current_name = line[:-1].strip()
            pending_ip = ""
            continue

        ip_match = re.search(
            r"(?:Autoconfiguration\s+)?IPv4 Address[^:]*:\s*(\d+\.\d+\.\d+\.\d+)",
            line,
        )
        if ip_match:
            pending_ip = ip_match.group(1)
            continue

        mask_match = re.search(r"Subnet Mask[^:]*:\s*(\d+\.\d+\.\d+\.\d+)", line)
        if mask_match and pending_ip:
            mask = mask_match.group(1)
            try:
                net = ipaddress.IPv4Network(f"{pending_ip}/{mask}", strict=False)
                interfaces.append(
                    IPv4Interface(
                        name=current_name or "Adapter",
                        ip=pending_ip,
                        prefix_length=net.prefixlen,
                    )
                )
            except ValueError:
                pass
            pending_ip = ""

    return interfaces


def resolve_network_context(
    target_ip: str,
    interfaces: list[IPv4Interface],
    arp_text: str = "",
) -> NetworkContext:
    """Match target_ip to its local LAN adapter and optional ARP MAC address."""
    mac = parse_mac_from_arp(target_ip, arp_text) if arp_text else ""
    try:
        target = ipaddress.IPv4Address(target_ip.strip())
    except ipaddress.AddressValueError:
        return NetworkContext(mac_address=mac)

    best_match: tuple[int, str, str] | None = None
    for iface in interfaces:
        if iface.prefix_length >= 32:
            continue
        try:
            net = ipaddress.IPv4Network(f"{iface.ip}/{iface.prefix_length}", strict=False)
        except ValueError:
            continue
        if target in net:
            candidate = (iface.prefix_length, iface.ip, str(net.broadcast_address))
            if best_match is None or candidate[0] > best_match[0]:
                best_match = candidate

    if best_match is None:
        return NetworkContext(mac_address=mac)
    return NetworkContext(
        mac_address=mac,
        bind_ip=best_match[1],
        broadcast_ip=best_match[2],
    )


class NetworkIO(Protocol):
    """OS/network edge interface injected into Wake Strategy helpers."""

    def send_udp(self, bind_ip: str, dest_ip: str, port: int, payload: bytes) -> None: ...
    def http_request(
        self, method: str, url: str, headers: dict[str, str], body: str
    ) -> tuple[int, str]: ...
    def list_ipv4_interfaces(self) -> list[IPv4Interface]: ...
    def read_arp_table(self) -> str: ...
    def ping_ip(self, ip: str) -> None: ...
    def sleep(self, seconds: float) -> None: ...


class SystemNetworkIO:
    """Production NetworkIO using Windows sockets, ipconfig, arp, and urllib."""

    def send_udp(self, bind_ip: str, dest_ip: str, port: int, payload: bytes) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            if bind_ip:
                sock.bind((bind_ip, 0))
            sock.sendto(payload, (dest_ip, port))

    def http_request(
        self, method: str, url: str, headers: dict[str, str], body: str
    ) -> tuple[int, str]:
        data = body.encode("utf-8") if body else None
        req = urllib.request.Request(
            url, data=data, headers=dict(headers), method=method.upper()
        )
        try:
            with urllib.request.urlopen(req, timeout=4.0) as resp:
                return int(resp.status), resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as err:
            return int(err.code), err.read().decode("utf-8", errors="replace")

    def list_ipv4_interfaces(self) -> list[IPv4Interface]:
        res = subprocess.run(
            ["ipconfig"],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=_CREATE_NO_WINDOW,
        )
        return parse_ipconfig_interfaces(res.stdout)

    def read_arp_table(self) -> str:
        res = subprocess.run(
            ["arp", "-a"],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=_CREATE_NO_WINDOW,
        )
        return res.stdout

    def ping_ip(self, ip: str) -> None:
        if not ip.strip():
            return
        subprocess.run(
            ["ping", "-n", "1", "-w", "300", ip.strip()],
            capture_output=True,
            text=True,
            timeout=3,
            creationflags=_CREATE_NO_WINDOW,
        )

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


def auto_detect_network_context(
    target_ip: str, io: NetworkIO | None = None
) -> NetworkContext:
    """Resolve MAC, LAN bind IP, and broadcast IP for target_ip, pinging if needed."""
    net_io = io if io is not None else SystemNetworkIO()
    interfaces = net_io.list_ipv4_interfaces()
    arp_text = net_io.read_arp_table()
    ctx = resolve_network_context(target_ip, interfaces, arp_text)
    if not ctx.mac_address and target_ip.strip():
        net_io.ping_ip(target_ip.strip())
        arp_text = net_io.read_arp_table()
        ctx = resolve_network_context(target_ip, interfaces, arp_text)
    return ctx


def execute_wake(profile: TVProfile, io: NetworkIO | None = None) -> ActionResult:
    """Execute the TV Profile's configured Wake Strategy."""
    net_io = io if io is not None else SystemNetworkIO()
    wake = profile.wake

    if wake.kind in (WakeKind.ETHERNET_WOL, WakeKind.WIFI_WOL):
        ctx = resolve_network_context(
            profile.ip,
            net_io.list_ipv4_interfaces(),
            net_io.read_arp_table() if not wake.mac_address.strip() else "",
        )
        mac = wake.mac_address.strip() or ctx.mac_address
        if not mac:
            return ActionResult(
                ok=False,
                message=f"Could not determine MAC address for {profile.ip} from ARP table.",
                via=wake.kind.value,
            )
        try:
            packet = build_magic_packet(mac)
        except ValueError as exc:
            return ActionResult(ok=False, message=str(exc), via=wake.kind.value)

        bind_ip = wake.bind_ip.strip() or ctx.bind_ip
        dest_ip = wake.broadcast_ip.strip() or ctx.broadcast_ip or "255.255.255.255"

        try:
            if wake.kind is WakeKind.ETHERNET_WOL:
                net_io.send_udp(bind_ip, dest_ip, wake.wol_port, packet)
                return ActionResult(
                    ok=True,
                    message=f"Sent Ethernet Wake-on-LAN packet to {mac} via {dest_ip}:{wake.wol_port}.",
                    via=wake.kind.value,
                )

            for idx in range(3):
                net_io.send_udp(bind_ip, dest_ip, wake.wol_port, packet)
                if profile.ip.strip():
                    net_io.send_udp(bind_ip, profile.ip.strip(), wake.wol_port, packet)
                if idx < 2:
                    net_io.sleep(0.1)
            return ActionResult(
                ok=True,
                message=f"Sent Wi-Fi Wake-on-LAN burst (3x) to {mac}.",
                via=wake.kind.value,
            )
        except OSError as exc:
            return ActionResult(
                ok=False,
                message=f"Wake-on-LAN send failed: {exc}",
                via=wake.kind.value,
            )

    if wake.kind is WakeKind.HTTP_WEBHOOK:
        url = wake.webhook_url.strip()
        if not url:
            return ActionResult(
                ok=False,
                message="Webhook URL is not configured.",
                via=wake.kind.value,
            )
        try:
            status, body = net_io.http_request(
                wake.webhook_method or "POST",
                url,
                wake.webhook_headers,
                wake.webhook_body,
            )
        except Exception as exc:
            return ActionResult(
                ok=False,
                message=f"Wake webhook failed: {exc}",
                via=wake.kind.value,
            )
        if 200 <= status < 300:
            return ActionResult(
                ok=True,
                message=f"Wake webhook succeeded (HTTP {status}).",
                via=wake.kind.value,
            )
        detail = body.strip() or f"HTTP {status}"
        return ActionResult(
            ok=False,
            message=f"Wake webhook returned HTTP {status}: {detail}",
            via=wake.kind.value,
        )

    return ActionResult(ok=False, message=f"Unsupported Wake Strategy: {wake.kind.value}")
