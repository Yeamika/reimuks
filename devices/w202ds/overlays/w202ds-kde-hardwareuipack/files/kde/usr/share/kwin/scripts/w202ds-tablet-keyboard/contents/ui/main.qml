// SPDX-License-Identifier: GPL-2.0-or-later
import QtQuick
import org.kde.kirigami as Kirigami
import org.kde.plasma.workspace.dbus as DBus

Item {
    id: root

    function syncKeyboard() {
        const reply = DBus.SessionBus.asyncCall({
            service: "org.freedesktop.systemd1",
            path: "/org/freedesktop/systemd1",
            iface: "org.freedesktop.systemd1.Manager",
            member: "RestartUnit",
            arguments: ["w202-input-mode.service", "replace"]
        });
        reply.finished.connect(function () {
            if (reply.isError) {
                console.warn("W202DS input method:", reply.error.message);
            }
        });
    }

    Timer {
        id: syncTimer
        interval: 150
        onTriggered: root.syncKeyboard()
    }

    Component.onCompleted: syncTimer.start()
    Connections {
        target: Kirigami.Settings
        function onTabletModeChanged() { syncTimer.restart(); }
    }
}
