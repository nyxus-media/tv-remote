---
status: accepted
---

# Deep-Sleep Preservation with Decoupled Wake Strategy and Hybrid Transport

Each TV Profile decouples its `Wake Strategy` (Ethernet WoL, Wi-Fi WoL, or a future HTTP webhook for an HDMI-CEC bridge or IR blaster) from its awake `Transport Adapter` (Sony BRAVIA HTTP/IRCC with ADB fallback, or generic ADB), while keeping Sony's `Remote Start` and `Simple IP Control` settings turned off. On the Sony `XBR-60X830F`, enabling `Remote Start` or `Simple IP Control` prevents 0.5 W deep sleep and holds standby power draw around 15–25 W, whereas Sony's HTTP IP Control (Pre-Shared Key on port 80) adds no standby overhead when the TV is awake. Because the host PC runs ProtonVPN, Tailscale, and WSL virtual adapters alongside Ethernet, Wake-on-LAN magic packets must bind explicitly to the matching LAN interface and directed subnet broadcast rather than `255.255.255.255`.

## Considered Options

- **Enable Sony Remote Start and Simple IP Control**: Rejected because continuous ~15–25 W standby draw is unacceptable solely to wake the TV over Ethernet.
- **Pure ADB transport**: Rejected as the sole Sony transport because HDMI input switching is fragile over ADB and spawning `adb.exe` per click adds latency compared with local HTTP calls; ADB remains available as a secondary channel (text entry, sideloaded apps) and as automatic fallback when no Pre-Shared Key is configured.

## Consequences

- On the `XBR-60X830F`, `Power On` over Ethernet WoL only succeeds during brief shallow standby unless `Remote Start` is later enabled or the profile's `Wake Strategy` is switched to an external HDMI-CEC bridge or Wi-Fi IR blaster webhook.
- Background power polling must use passive non-blocking TCP probes while a TV is offline so it never inhibits deep sleep.
