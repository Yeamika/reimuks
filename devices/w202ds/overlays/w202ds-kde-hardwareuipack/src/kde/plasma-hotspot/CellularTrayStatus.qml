import QtQuick
import org.kde.plasma.plasma5support as Plasma5Support

Item {
    id: root

    visible: false
    property bool active: false
    property int signalQuality: -1
    property string technology: ""
    readonly property string statusCommand: "/usr/bin/env LC_ALL=C /usr/bin/mmcli --modem=any --output-keyvalue"

    readonly property string iconName: {
        const level = signalQuality > 0 ? Math.min(100, (Math.floor(signalQuality / 20) + 1) * 20) : 0;
        const icon = `network-mobile-${level}`;
        if (technology === "5G") {
            return icon + "-5g";
        }
        return icon + (technology === "LTE" ? "-lte-symbolic" : "-symbolic");
    }

    readonly property string summary: {
        if (signalQuality < 0) {
            return i18n("Mobile signal unavailable");
        }
        const quality = i18n("Signal strength %1%", signalQuality);
        return technology ? `${technology} · ${quality}` : quality;
    }

    function updateStatus(output) {
        let state = "";
        let quality = -1;
        const technologies = [];

        for (const line of output.split("\n")) {
            const separator = line.indexOf(":");
            if (separator < 0) {
                continue;
            }
            const key = line.slice(0, separator).trim();
            const value = line.slice(separator + 1).trim();
            if (key === "modem.generic.state") {
                state = value;
            } else if (key === "modem.generic.signal-quality.value" && /^\d{1,3}$/.test(value)) {
                quality = Math.min(100, Number(value));
            } else if (key.startsWith("modem.generic.access-technologies.value[")) {
                technologies.push(value);
            }
        }

        const registered = ["registered", "connecting", "connected", "disconnecting"].includes(state);
        signalQuality = registered ? quality : -1;
        if (!registered) {
            technology = "";
        } else if (technologies.includes("5gnr")) {
            technology = "5G";
        } else if (technologies.includes("lte")) {
            technology = "LTE";
        } else if (technologies.some(value => /^(umts|hsdpa|hsupa|hspa|hspa\+)$/.test(value))) {
            technology = "3G";
        } else {
            technology = technologies.some(value => /^(gsm|gsm-compact|gprs|edge)$/.test(value)) ? "2G" : "";
        }
    }

    Plasma5Support.DataSource {
        id: modemStatus
        engine: "executable"
        connectedSources: []

        onNewData: (source, data) => {
            if (data["exit code"] === undefined) {
                return;
            }
            disconnectSource(source);
            if (root.active) {
                root.updateStatus(Number(data["exit code"]) === 0 ? String(data["stdout"] ?? "") : "");
            }
        }
    }

    Timer {
        interval: 10000
        repeat: true
        running: root.active
        triggeredOnStart: true
        onTriggered: {
            if (!modemStatus.connectedSources.includes(root.statusCommand)) {
                modemStatus.connectSource(root.statusCommand);
            }
        }
    }
}
