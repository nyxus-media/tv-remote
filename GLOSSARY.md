# TV Remote

A Windows desktop remote control and automated power-off companion for managing one or more televisions from a PC.

## Language

**TV Profile**:
A saved configuration representing a single controllable television, including its identity, shortcuts, and timer defaults.
_Avoid_: Device, preset, config

**Active Profile**:
The single TV Profile currently targeted by the remote window and keyboard controls.
_Avoid_: Current device, selected TV

**Power On**:
An idempotent wake action intended to bring a television out of standby without risking turning an awake television off.
_Avoid_: Power toggle, turn on, boot

**Power Off**:
An idempotent sleep action intended to put an awake television into standby without risking waking a sleeping television.
_Avoid_: Shutdown, power toggle, turn off

**Power-Off Timer**:
The single PC-managed countdown timer for a TV Profile that starts automatically when the television wakes and can be overridden with presets, adjusted, paused, or disabled for the current session.
_Avoid_: Sleep timer, auto-sleep watcher, countdown script

**Transport Adapter**:
The protocol implementation bound to a TV Profile that translates remote actions and live status checks into television-specific network commands.
_Avoid_: Backend, driver, protocol handler

**Wake Strategy**:
The mechanism a TV Profile uses to perform Power On from standby, decoupled from the Transport Adapter used while the television is awake.
_Avoid_: WoL handler, boot command
