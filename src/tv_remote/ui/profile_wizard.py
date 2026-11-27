"""Guided 4-step wizard for adding a new TV Profile."""

from __future__ import annotations

from PySide6.QtWidgets import QVBoxLayout, QWizard, QWizardPage, QWidget

from tv_remote.models import TVProfile
from tv_remote.ui._profile_widgets import (
    IdentityNetworkSection,
    TimerAndShortcutsSection,
    TransportSection,
    WakeSection,
    slugify_profile_id,
)


class _IdentityPage(QWizardPage):
    def __init__(self, section: IdentityNetworkSection) -> None:
        super().__init__()
        self.setTitle("Step 1: Identity & Network")
        self.setSubTitle("Name this TV Profile and enter its IP address (MAC is optional).")
        self.section = section
        layout = QVBoxLayout(self)
        layout.addWidget(section)
        self.section.name_edit.textChanged.connect(self.completeChanged)
        self.section.ip_edit.textChanged.connect(self.completeChanged)

    def isComplete(self) -> bool:  # noqa: N802
        return bool(self.section.name_edit.text().strip() and self.section.ip_edit.text().strip())


class _TransportPage(QWizardPage):
    def __init__(self, section: TransportSection, identity: IdentityNetworkSection) -> None:
        super().__init__()
        self.setTitle("Step 2: Transport & Connection Test")
        self.setSubTitle("Choose how TV Remote controls this TV while awake.")
        self.section = section
        self.section.set_ip_provider(lambda: identity.ip_edit.text())
        layout = QVBoxLayout(self)
        layout.addWidget(section)


class _WakePage(QWizardPage):
    def __init__(self, section: WakeSection) -> None:
        super().__init__()
        self.setTitle("Step 3: Wake Strategy")
        self.setSubTitle("Choose how Power On attempts to wake this TV from standby.")
        self.section = section
        layout = QVBoxLayout(self)
        layout.addWidget(section)


class _TimerShortcutsPage(QWizardPage):
    def __init__(
        self,
        section: TimerAndShortcutsSection,
        identity: IdentityNetworkSection,
        transport: TransportSection,
    ) -> None:
        super().__init__()
        self.setTitle("Step 4: Power-Off Timer & Shortcuts")
        self.setSubTitle("Configure the automatic Power-Off Timer and quick-launch buttons.")
        self.section = section
        self._transport = transport
        self.section.set_adb_probe_provider(
            lambda: (identity.ip_edit.text(), transport.adb_port_spin.value())
        )
        layout = QVBoxLayout(self)
        layout.addWidget(section)

    def initializePage(self) -> None:  # noqa: N802
        self.section.load_defaults_for_transport(self._transport.selected_transport())


class ProfileWizard(QWizard):
    """4-step guided wizard creating a validated TVProfile."""

    def __init__(
        self, existing_ids: set[str], parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self._existing_ids = set(existing_ids)
        self.setWindowTitle("Add TV Profile")
        self.setWizardStyle(QWizard.WizardStyle.ModernStyle)
        self.setMinimumSize(520, 480)

        self.identity_section = IdentityNetworkSection(self)
        self.transport_section = TransportSection(self)
        self.wake_section = WakeSection(self)
        self.timer_shortcuts_section = TimerAndShortcutsSection(self)

        self.addPage(_IdentityPage(self.identity_section))
        self.addPage(_TransportPage(self.transport_section, self.identity_section))
        self.addPage(_WakePage(self.wake_section))
        self.addPage(
            _TimerShortcutsPage(
                self.timer_shortcuts_section,
                self.identity_section,
                self.transport_section,
            )
        )

    def build_profile(self) -> TVProfile:
        """Assemble the new TVProfile from wizard inputs."""
        name = self.identity_section.name_edit.text().strip()
        return TVProfile(
            id=slugify_profile_id(name, self._existing_ids),
            name=name,
            ip=self.identity_section.ip_edit.text().strip(),
            transport=self.transport_section.selected_transport(),
            sony_psk=self.transport_section.psk_edit.text().strip(),
            adb_port=self.transport_section.adb_port_spin.value(),
            wake=self.wake_section.build_wake_config(
                mac_address=self.identity_section.mac_edit.text(),
                bind_ip=self.identity_section.bind_ip_edit.text(),
                broadcast_ip=self.identity_section.broadcast_ip_edit.text(),
            ),
            timer=self.timer_shortcuts_section.build_timer_config(),
            inputs=self.timer_shortcuts_section.read_inputs(),
            apps=self.timer_shortcuts_section.read_apps(),
        )
