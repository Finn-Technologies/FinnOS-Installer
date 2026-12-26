"""Writes the made-up Mac used for tests and screenshots: python3 make.py FOLDER [phase] [intel|t2|t2-image|chip-unknown]"""

import json
import sys
import uuid
from pathlib import Path

GB = 10 ** 9
GIB = 1 << 30


def partition(number, kind, name, content, offset, size, active=False):
    return {"id": f"disk0s{number}", "uuid": str(uuid.UUID(int=number)).upper(), "type": content, "offset": offset,
            "size": size, "kind": kind, "name": name, "active": active}


def layout(intel=False):
    rows = [("apple", "Apple system", "Apple_APFS_ISC", 524_288_000), ("macos", "Macintosh HD", "Apple_APFS", 640 * GB),
            ("macos", "macOS Beta", "Apple_APFS", 120 * GB), ("windows", "BOOTCAMP", "Microsoft Basic Data", 130 * GB),
            ("linux", "Linux", "Linux Filesystem", 98 * GB), ("apple", "Apple system", "Apple_APFS_Recovery", 5_368_664_064)]
    if intel:
        rows = [("efi", "EFI", "EFI", 209_715_200), ("macos", "Macintosh HD", "Apple_APFS", 370 * GB),
                ("windows", "BOOTCAMP", "Microsoft Basic Data", 130 * GB)]
    offset, parts = 24_576, []
    for number, (kind, name, content, size) in enumerate(rows, 1):
        size -= size % 4096
        parts.append(partition(number, kind, name, content, offset, size, name == "Macintosh HD"))
        offset += size
    return {"disk": "disk0", "name": "APPLE SSD AP0512J" if intel else "APPLE SSD AP1024Z", "size": offset + 40_960, "container": "disk3", "store": "disk0s2",
            "free": (190 if intel else 310) * GB, "shrinkable": (150 if intel else 280) * GB, "partitions": parts, "problems": [], "other_macos": []}


def release(tag, *names, prerelease=False):
    return {"tag_name": tag, "draft": False, "prerelease": prerelease,
            "assets": [{"name": n, "size": 1_960_000_000 if "rootfs" in n else 144_000_000 if "bundle" in n else 2_200_000_000 if n.endswith(".iso") else 200}
                       for n in names]}


def main(folder, phase=None, mac="arm"):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    intel = mac != "arm"
    current = layout(intel)
    (folder / "intel.json").unlink(missing_ok=True)
    if intel:
        (folder / "intel.json").write_text(json.dumps(
            {"chip": {"intel": "none", "chip-unknown": "unknown"}.get(mac, "t2"), "security": "full" if mac == "t2-image" else "off"}))
    store = next(p for p in current["partitions"] if p["active"])
    (folder / "host.json").write_text(json.dumps({
        "arch": "arm64", "model": "Mac16,12", "targettype": "J713AP", "cpu_brand": "Apple M4", "mem_gb": 16,
        "macos_version": "26.2", "filevault": True, "total_gb": store["size"] / GIB, "free_gb": current["free"] / GIB}))
    state = None if not phase else {"phase": phase, "staged": 4_000_000_000 if phase == "staged" else None,
                       "message": "Root filesystem readback failed. Startup disk remains unchanged. "
                                  "Check the current disk layout before retrying."}
    if phase == "unconfirmed":
        state.update(phase="staged", staged=-70_000_000_000)
    result = None
    if intel and phase in ("success", "failed"):
        state = {"phase": "staged", "staged": 1}
        result = {"status": phase, "warning": "", "message": "The FinnOS installer stopped before it finished."}
    if intel and phase == "installed":
        state["finished"] = True
    (folder / "report.json").write_text(json.dumps(
        {"state": state, "result": result, "running": False, "layout": current, "log": "/dev/null"}))
    (folder / "releases.json").write_text(json.dumps([
        release("v0.1.0", "SHA256SUMS", "finnos-apple-silicon-generic-rootfs.img.zst", "m1n1-bundle-generic.tar.zst"),
        *([release("v0.0.4", "finnos-v0.0.4-x86_64-t2.iso", "finnos-v0.0.4-x86_64-t2.iso.sha256")]
          if mac == "t2-image" else [])]))


if __name__ == "__main__":
    main(*sys.argv[1:])
