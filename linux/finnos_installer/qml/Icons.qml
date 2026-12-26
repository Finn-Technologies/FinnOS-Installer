pragma Singleton
import QtQuick

QtObject {
    readonly property var names: ({
        processor: "cpu",
        memory: "memory",
        startup: "system-shutdown",
        security: "security-high",
        encryption: "object-locked",
        power: "battery-full-charging",
        disk: "drive-harddisk",
        boot: "folder",
        space: "drive-partition",
        unallocated: "drive-harddisk",
        download: "download",
        copy: "edit-copy",
        restart: "system-reboot",
        other: "computer",
        log: "text-x-log"
    })
    readonly property var states: ({
        success: "data-success",
        warning: "data-warning",
        error: "data-error",
        restart: "system-reboot",
        waiting: "content-loading-symbolic"
    })

    function name(key) {
        return key === "system" ? (installer.logo || names.other) : names[key] ?? names.other
    }
}
