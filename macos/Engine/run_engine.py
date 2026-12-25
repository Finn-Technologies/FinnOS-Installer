#!/usr/bin/env python3
"""Starts the pinned FinnOS engine with two corrections it needs on current macOS.

Both make an install stop halfway without them. Drop this file when the engine has them.

1. diskutil reports TotalSize as the size of the file system once a partition is
   mounted. The engine compares it with the partition size, so the new EFI partition
   looks too small. "Size" is always the partition size.
2. diskutil takes a 128 MiB Apple_Boot partition out of the space of a new Linux
   partition. The engine expects the full size.
"""

import importlib.machinery
import importlib.util
import sys
from pathlib import Path

ENGINE = Path(__file__).resolve().parent / "FinnOS/tools/finn-mac-install"
SPACER = 128 << 20


def load(path=ENGINE):
    loader = importlib.machinery.SourceFileLoader("finn_mac_install", str(path))
    engine = importlib.util.module_from_spec(importlib.util.spec_from_loader("finn_mac_install", loader))
    sys.modules["finn_mac_install"] = engine
    loader.exec_module(engine)
    info, checked, verify = engine._diskutil_info_plist, engine._checked_slice, engine.verify_rootfs

    def partition_info(device):
        result = info(device)
        if result.get("PartitionMapPartition") is True and result.get("Size"):
            result["TotalSize"] = result["Size"]
        return result

    def checked_slice(disk, part, kind, minimum, expected_uuid=None):
        return checked(disk, part, kind, minimum - SPACER if kind == "linux" else minimum, expected_uuid)

    def verify_rootfs(bundle, image, capacity=None):
        return verify(bundle, image, None if capacity is None else capacity - SPACER)

    engine._diskutil_info_plist = partition_info
    engine._checked_slice = checked_slice
    engine.verify_rootfs = verify_rootfs
    return engine


if __name__ == "__main__":
    sys.exit(load().main())
