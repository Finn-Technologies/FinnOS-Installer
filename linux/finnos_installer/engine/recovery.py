"""Builds the small system that shrinks ext4: one EFI file with the kernel and tools of the FinnOS image.

It holds this engine and everything it needs, so it starts without Linux, the FinnOS image or a boot loader.
"""

from __future__ import annotations

import gzip
import os
import re
import struct
from collections.abc import Iterable, Iterator
from pathlib import Path

from ..model import SetupError

STUB = "usr/lib/systemd/boot/efi/linuxx64.efi.stub"
LIVE = "finn/x86_64/airootfs.sfs"
KERNEL = "finn/boot/x86_64/vmlinuz-linux"
TOOLS = """blkid blockdev dmsetup dumpe2fs e2fsck efibootmgr fallocate kmod losetup lsblk mkfs.fat mount partx python3.14
resize2fs sfdisk sync umount wipefs""".split()
LINKS = {"mkfs.vfat": "mkfs.fat", "modprobe": "kmod", "udevadm": "true"}
# Storage drivers, and what the steps need. ext4 and the drivers for screens and keyboards are in the kernel.
DRIVERS = ("drivers/ata", "drivers/block", "drivers/md", "drivers/message", "drivers/mmc", "drivers/nvme", "drivers/pci",
           "drivers/scsi", "drivers/ufs", "drivers/usb/host", "drivers/usb/storage", "drivers/virtio", "drivers/hv",
           "fs/fat", "fs/isofs", "fs/nls", "lib", "crypto", "arch")  # fmt: skip
SKIPPED = re.compile(
    r"/(drivers/nvme/target|drivers/scsi/(lpfc|qla2xxx|qla4xxx|bfa|be2iscsi|bnx2fc|bnx2i|cxgbi|elx|fnic|qedf|qedi))/"
)
MODULES = """__future__ _collections_abc _colorize _compat_pickle _opcode_metadata _py_warnings _weakrefset abc annotationlib
ast base64 bisect bz2 codecs collections contextlib copy copyreg ctypes dataclasses dis encodings enum fnmatch functools
genericpath glob gzip hashlib heapq hmac importlib inspect io json keyword linecache locale logging lzma ntpath opcode
operator os pathlib pickle platform posixpath random re reprlib selectors shutil signal site stat string struct
_sitebuiltins codeop compression stringprep zipimport subprocess sysconfig
tarfile tempfile textwrap threading token tokenize traceback types typing uuid warnings weakref zipfile
zlib""".split()
COMMAND = "console=tty0 quiet loglevel=1 panic=30 vt.global_cursor_default=0"


class Archive:
    """A cpio archive in memory."""

    def __init__(self) -> None:
        self.parts: list[bytes] = []
        self.names: set[str] = set()

    def _add(self, name: str, mode: int, data: bytes) -> None:
        if name in self.names:
            return
        parent = os.path.dirname(name)
        if parent and parent not in self.names:
            self._add(parent, 0o040755, b"")
        self.names.add(name)
        fields = [len(self.names), mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(name) + 1, 0]
        head = b"070701" + b"".join(b"%08X" % field for field in fields) + name.encode() + b"\0"
        self.parts += [head, bytes(-len(head) % 4), data, bytes(-len(data) % 4)]

    def folder(self, name: str) -> None:
        self._add(name, 0o040755, b"")

    def file(self, name: str, data: bytes, mode: int = 0o644) -> None:
        self._add(name, 0o100000 | mode, data)

    def link(self, name: str, target: str) -> None:
        self._add(name, 0o120777, target.encode())

    def data(self) -> bytes:
        self._add("TRAILER!!!", 0, b"")
        return b"".join(self.parts)


def _libraries(path: Path) -> list[str]:
    """The shared libraries an ELF file names, and its loader."""
    data = path.read_bytes()
    if data[:5] != b"\x7fELF\x02":
        return []
    offset, count = struct.unpack_from("<Q", data, 32)[0], struct.unpack_from("<H", data, 56)[0]
    heads = [struct.unpack_from("<IIQQQQQQ", data, offset + 56 * index) for index in range(count)]
    dynamic = next((head for head in heads if head[0] == 2), None)
    if dynamic is None:
        return []
    needed, strings = [], 0
    for tag, value in struct.iter_unpack("<QQ", data[dynamic[2] : dynamic[2] + dynamic[5]]):
        if tag == 1:
            needed.append(value)
        elif tag == 5:
            segment = next(head for head in heads if head[0] == 1 and head[3] <= value < head[3] + head[5])
            strings = segment[2] + value - segment[3]
    return [data[strings + value : data.index(b"\0", strings + value)].decode() for value in needed]


def _binaries(root: Path, names: Iterable[str]) -> Iterator[tuple[str, Path]]:
    wanted, seen = list(names), set()
    while wanted:
        name = wanted.pop()
        if name in seen:
            continue
        seen.add(name)
        path = root / name
        if not path.is_file():
            raise SetupError("The FinnOS image does not have the tools for the shrink.")
        yield name, path
        wanted += [f"usr/lib/{library}" for library in _libraries(path)]


def initramfs(root: Path, package: Path, script: Path, plan: str) -> bytes:
    """`root` is the live system of the FinnOS image, and `package` the folder of this Python package."""
    archive = Archive()
    for name in ("dev", "proc", "sys", "run", "tmp", "etc", "root"):
        archive.folder(name)
    for name, target in {"bin": "usr/bin", "sbin": "usr/bin", "lib": "usr/lib", "lib64": "usr/lib"}.items():
        archive.link(name, target)
    archive.link("usr/sbin", "bin")
    archive.link("usr/lib64", "lib")
    archive.link("etc/mtab", "/proc/self/mounts")
    python = "usr/lib/python3.14"
    extensions = [str(path.relative_to(root)) for path in (root / python / "lib-dynload").glob("*.so")]
    skipped = re.compile(
        r"/(_test|_xx|xx|_codecs_|_tkinter|_sqlite3|_ssl|_hashlib|_curses|readline|_dbm|_gdbm|_decimal|pyexpat|_elementtree)"
    )
    binaries = [f"usr/bin/{tool}" for tool in (*TOOLS, "true")]
    binaries += ["usr/lib/ld-linux-x86-64.so.2", *[name for name in extensions if not skipped.search(name)]]
    for name, path in _binaries(root, binaries):
        archive.file(name, path.read_bytes(), 0o755)
    for name, target in LINKS.items():
        archive.link(f"usr/bin/{name}", target)
    for module in MODULES:
        source = root / python / module
        files = sorted(source.rglob("*.py")) if source.is_dir() else [source.with_suffix(".py")]
        for file in files:
            if file.is_file() and "/test" not in str(file.relative_to(root)):
                archive.file(str(file.relative_to(root)), file.read_bytes())

    folder = next((root / "usr/lib/modules").iterdir())
    base = folder.relative_to(root)
    needs = {}
    for line in (folder / "modules.dep").read_text().splitlines():
        name, _, others = line.partition(":")
        needs[name] = others.split()
    chosen = [n for n in needs if n.startswith(tuple(f"kernel/{d}/" for d in DRIVERS)) and not SKIPPED.search(f"/{n[7:]}")]
    for name in {name for wanted in chosen for name in (wanted, *needs[wanted])}:
        archive.file(f"{base}/{name}", (folder / name).read_bytes())
    for file in folder.glob("modules.*"):
        if file.suffix not in (".symbols",) and "symbols" not in file.name:
            archive.file(f"{base}/{file.name}", file.read_bytes())

    for file in sorted(package.glob("*.py")) + sorted((package / "engine").glob("*.py")):
        archive.file(f"app/finnos_installer/{file.relative_to(package)}", file.read_bytes())
    archive.file("app/finnos-setup.sh", script.read_bytes())
    archive.file("app/shrink.json", plan.encode())
    start = (
        "#!/usr/bin/python3.14 -Es\nimport sys\nsys.path.insert(0, '/app')\n"
        "from finnos_installer.engine import start\nstart.main()\n"
    )
    archive.file("init", start.encode(), 0o755)
    return gzip.compress(archive.data(), 6)


def efi_file(stub: bytes, kernel: bytes, initrd: bytes, command: str) -> bytes:
    """Adds the parts to systemd's stub, as `ukify` does."""
    data = bytearray(stub)
    head = struct.unpack_from("<I", data, 60)[0]
    count, optional = struct.unpack_from("<H", data, head + 6)[0], struct.unpack_from("<H", data, head + 20)[0]
    align, file_align = struct.unpack_from("<II", data, head + 24 + 32)
    headers = struct.unpack_from("<I", data, head + 24 + 60)[0]
    table = head + 24 + optional
    last = max(struct.unpack_from("<II", data, table + 40 * index + 8) for index in range(count))
    parts = {b".osrel": b"ID=finnos\nPRETTY_NAME=FinnOS Setup\n", b".cmdline": command.encode() + b"\0",
             b".initrd": initrd, b".linux": kernel}  # fmt: skip
    if data[head : head + 4] != b"PE\0\0" or table + 40 * (count + len(parts)) > headers:
        raise SetupError("The FinnOS image does not have the tools for the shrink.")
    size, address = struct.unpack_from("<II", data, table + 40 * (count - 1) + 8)
    address = max(address, last[1])
    address = -(-(address + size) // align) * align
    for name, part in parts.items():
        data += bytes(-len(data) % file_align)
        stored = -(-len(part) // file_align) * file_align
        entry = struct.pack("<8sIIIIIIHHI", name, len(part), address, stored, len(data), 0, 0, 0, 0, 0x40000040)
        data[table + 40 * count : table + 40 * (count + 1)] = entry
        data += part + bytes(stored - len(part))
        address = -(-(address + len(part)) // align) * align
        count += 1
    struct.pack_into("<H", data, head + 6, count)
    struct.pack_into("<I", data, head + 24 + 56, address)
    struct.pack_into("<I", data, head + 24 + 64, 0)
    return bytes(data)


def build(media: Path, root: Path, package: Path, script: Path, plan: str, command: str = COMMAND) -> bytes:
    return efi_file((root / STUB).read_bytes(), (media / KERNEL).read_bytes(), initramfs(root, package, script, plan), command)
