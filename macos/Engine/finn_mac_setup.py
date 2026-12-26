#!/usr/bin/env python3
"""Runs the FinnOS engine for the macOS app and keeps every other system out of it.

The engine (tools/finn-mac-install from the FinnOS repository) owns partitioning.
This file reads the disk layout, records it before the engine starts, answers the
engine's prompts, compares the disk afterwards, and carries out the engine's
uninstall steps on the partitions that setup created.

Intel Macs do not use that engine. finn_intel_setup.py prepares them instead.

  layout            print the disk layout (read-only)
  status            print the recorded setup and the disk layout (read-only)
  install REQUEST   run the engine (root)
  undo REQUEST      remove the created partitions and return the space (root)
  keep REQUEST      record that FinnOS works (root)
  finish REQUEST    remove the temporary setup partition of an Intel Mac (root)
  unpack TAR DIR    extract the boot bundle

REQUEST is base64-encoded JSON.
"""

import base64
import errno
import fcntl
import hashlib
import json
import os
import plistlib
import pty
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import termios
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = Path("/Library/Application Support/FinnOS Installer")
STUB = "FinnOS Stub"
ESP = "FINNOS_ESP"
PHRASE = "INSTALL FINNOS"

APPLE_SYSTEM = {"apple_apfs_isc", "apple_apfs_recovery", "apple_boot"}
APFS = {"apple_apfs", "7c3457ef-0000-11aa-aa11-00306543ecac"}
EFI = {"efi", "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"}
LINUX_ROOT = {"linux filesystem", "linux", "0fc63daf-8483-4772-8e79-3d69d8477de4"}
LINUX = LINUX_ROOT | {
    "linux swap", "linux_swap", "linux_lvm", "linux_raid",
    "0657fd6d-a4ab-43c4-84e5-0933c84b4f4f",  # swap
    "e6d6d379-f507-44c2-a23c-238f2a3df928",  # LVM
    "a19d880f-05fc-4d3b-a006-743f0f84911e",  # RAID
    "4f68bce3-e8cd-4db1-96e7-fbcaf984b709",  # root, x86-64
    "b921b045-1df0-41c3-af44-4c6f280d3fae",  # root, ARM64
    "933ac7e1-2eb4-4f13-b844-0e14e2aef915",  # home
    "bc13c2ff-59e6-4262-a352-b275fd6f7172",  # extended boot
    "ca7d7ccb-63ed-4c53-861c-1742536059cc",  # LUKS
}
WINDOWS = {
    "microsoft basic data", "ebd0a0a2-b9e5-4433-87c0-68b6b72699c7",
    "microsoft reserved", "e3c9e316-0b5c-4db8-817d-f92df00215ae",
    "windows recovery", "de94bba4-06d1-4d40-a16a-bfd50179d6ac",
}
MAC_DATA = {"apple_hfs", "48465300-0000-11aa-aa11-00306543ecac"}


class SetupError(Exception):
    pass


def _plist(*command):
    result = subprocess.run(command, capture_output=True)
    if result.returncode or not result.stdout:
        detail = result.stderr.decode("utf-8", "replace").strip() or "no output"
        raise SetupError(f"{' '.join(command[:3])} failed: {detail}")
    return plistlib.loads(result.stdout)


def info(device):
    return _plist("/usr/sbin/diskutil", "info", "-plist", device)


def containers():
    return _plist("/usr/sbin/diskutil", "apfs", "list", "-plist").get("Containers", [])


# --------------------------------------------------------------------------- layout


def active_container():
    root = info("/")
    return root.get("APFSContainerReference") or ""


def read_layout(container=None, internal=True):
    """Describe the disk that holds the running macOS. Read-only."""
    active = container or active_container()
    apfs = {}
    chosen = None
    for item in containers():
        stores = [s.get("DeviceIdentifier", "") for s in item.get("PhysicalStores", [])]
        for store in stores:
            apfs[store] = item
        if item.get("ContainerReference") == active:
            chosen = (item, stores)
    layout = {"disk": None, "partitions": [], "problems": [], "other_macos": []}
    problems = layout["problems"]
    if not chosen:
        problems.append("The running macOS is not in an APFS container.")
        return layout
    item, stores = chosen
    if len(stores) != 1:
        problems.append("macOS uses more than one drive. Fusion drives are not supported.")
        return layout
    store = info(stores[0])
    disk = store.get("ParentWholeDisk", "")
    if not re.fullmatch(r"disk[0-9]+", disk):
        problems.append("The drive that holds macOS could not be identified.")
        return layout
    whole = info(disk)
    listing = _plist("/usr/sbin/diskutil", "list", "-plist", disk)
    entry = next((d for d in listing.get("AllDisksAndPartitions", [])
                  if d.get("DeviceIdentifier") == disk), {})
    layout.update(
        disk=disk, name=whole.get("MediaName") or "Internal drive", size=whole.get("TotalSize") or 0,
        container=active, store=stores[0], free=int(item.get("CapacityFree", 0)),
        converting=any(v.get("CryptoMigrationOn") for v in item.get("Volumes", [])))
    if entry.get("Content") != "GUID_partition_scheme":
        problems.append("The drive does not use a GUID partition map.")
        return layout
    if internal and whole.get("Internal") is not True:
        problems.append("macOS runs from an external drive. FinnOS can only be installed on the internal drive.")

    main_group = None
    if container is None:
        main_group = info("/").get("APFSVolumeGroupID")
    parts = []
    for part in entry.get("Partitions", []):
        ident = part.get("DeviceIdentifier", "")
        parts.append(_describe(info(ident), apfs.get(ident), ident == stores[0]))
    parts.sort(key=lambda p: p["offset"] if p["offset"] is not None else -1)
    for part in parts:
        if part["uuid"] is None or part["offset"] is None or not part["size"]:
            problems.append(f"{part['id']} does not report its position or identity.")
        elif part["kind"] == "unknown":
            problems.append(f"{part['id']} ({part['type'] or 'no type'}) is not a partition type this app knows.")
    if not problems:
        for left, right in zip(parts, parts[1:]):
            if left["offset"] + left["size"] > right["offset"]:
                problems.append(f"{left['id']} and {right['id']} overlap.")
    layout["partitions"] = parts
    try:
        limits = _plist("/usr/sbin/diskutil", "apfs", "resizeContainer", active, "limits", "-plist")
        layout["shrinkable"] = max(0, limits["CurrentSize"] - limits["MinimumSizePreferred"])
    except (SetupError, KeyError):
        layout["shrinkable"] = None
    layout["other_macos"] = [
        v.get("Name", "macOS") for v in item.get("Volumes", [])
        if v.get("Roles") == ["System"] and main_group and _group(v) != main_group]
    return layout


def _group(volume):
    try:
        return info(volume["DeviceIdentifier"]).get("APFSVolumeGroupID")
    except (KeyError, SetupError):
        return None


def _describe(details, container, is_store):
    content = str(details.get("Content") or "")
    kind, name = "unknown", details.get("VolumeName") or ""
    lowered = content.lower()
    if lowered in APPLE_SYSTEM:
        kind, name = "apple", "Apple system"
    elif lowered in APFS:
        volumes = (container or {}).get("Volumes", [])
        system = [v.get("Name", "") for v in volumes if v.get("Roles") == ["System"]]
        plain = [v.get("Name", "") for v in volumes if not v.get("Roles")]
        names = system or plain or [v.get("Name", "") for v in volumes]
        name = names[0] if names else "APFS"
        if any(v.get("Name") in (STUB, STUB + " - Data") for v in volumes):
            kind, name = "finnos", "FinnOS startup"
        else:
            kind = "macos" if system or is_store else "data"
    elif lowered in EFI:
        kind, name = ("finnos", "FinnOS boot files") if name == ESP else ("efi", name or "EFI")
    elif lowered in LINUX:
        kind, name = "linux", name or "Linux"
    elif lowered in WINDOWS:
        ntfs = str(details.get("FilesystemType") or "").lower() == "ntfs"
        reserved = lowered not in ("microsoft basic data", "ebd0a0a2-b9e5-4433-87c0-68b6b72699c7")
        kind = "windows" if ntfs or reserved else "data"
        name = name or ("Windows" if kind == "windows" else "Data")
    elif lowered in MAC_DATA:
        kind, name = "data", name or "Mac OS Extended"
    offset = details.get("PartitionMapPartitionOffset")
    try:
        identifier = str(uuid.UUID(str(details.get("DiskUUID") or details.get("PartitionUUID")))).upper()
    except ValueError:
        identifier = None
    return {
        "id": details.get("DeviceIdentifier", ""), "uuid": identifier, "type": content,
        "offset": offset if type(offset) is int and offset >= 0 else None,
        "size": details.get("Size") or 0,
        "kind": kind, "name": name, "active": is_store}


def fingerprint(layout):
    """What must not change between the review and the first disk write."""
    return [[p["uuid"], p["type"], p["offset"], p["size"]] for p in layout["partitions"]]


def changed_partitions(before, after, store_uuid):
    """Names of recorded partitions that are missing or differ. The macOS store may shrink in place."""
    now = {p["uuid"]: p for p in after}
    changed = []
    for old in before:
        new = now.get(old["uuid"])
        same = new and new["offset"] == old["offset"] and new["type"] == old["type"]
        if same and old["uuid"] == store_uuid:
            same = new["size"] <= old["size"]
        elif same:
            same = new["size"] == old["size"]
        if not same:
            changed.append(f"{old['name']} ({old['id']})")
    return changed


def created_partitions(state, layout):
    """The partitions that belong to this setup. Refuses anything it cannot account for."""
    before, after = state["before"], layout["partitions"]
    changed = changed_partitions(before, after, state["store_uuid"])
    if changed:
        raise SetupError("These partitions changed since setup started: " + ", ".join(changed) +
                         ". Nothing was removed.")
    known = {p["uuid"] for p in before}
    store = next(p for p in after if p["uuid"] == state["store_uuid"])
    following = [p["offset"] for p in before if p["offset"] > store["offset"]]
    limit = min(following) if following else layout["size"]
    created = [p for p in after if p["uuid"] not in known]
    recorded = set(state.get("created") or [])
    kinds = []
    for part in created:
        lowered = part["type"].lower()
        kind = ("stub" if lowered in APFS else "esp" if lowered in EFI else "root" if lowered in LINUX_ROOT
                else "spacer" if lowered == "apple_boot" else None)
        inside = store["offset"] + store["size"] <= part["offset"] and part["offset"] + part["size"] <= limit
        # An unfinished container has no name yet, so only a full record can vouch for it.
        foreign = kind == "stub" and part["kind"] != "finnos" and not _is_empty_container(part)
        if kind is None or not inside or foreign or kind in kinds or (recorded and part["uuid"] not in recorded):
            raise SetupError(f"{part['name'] or part['id']} ({part['id']}) was not created by this setup. "
                             "Nothing was removed.")
        kinds.append(kind)
    return created


def _is_empty_container(part):
    for item in containers():
        if part["id"] in [s.get("DeviceIdentifier") for s in item.get("PhysicalStores", [])]:
            return not item.get("Volumes")
    return False


# --------------------------------------------------------------------------- state


class Store:
    """Root-owned record that every user can read."""

    def __init__(self, root=DATA):
        self.root = Path(root)

    @property
    def state_file(self):
        return self.root / "state.json"

    def open(self):
        try:
            self.root.mkdir(mode=0o755)
        except FileExistsError:
            pass
        details = os.lstat(self.root)
        if not stat.S_ISDIR(details.st_mode) or details.st_uid != os.geteuid() or details.st_mode & 0o022:
            raise SetupError(f"{self.root} is not safe to use.")
        self.lock = open(self.root / "lock", "a")
        os.chmod(self.root / "lock", 0o644)
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise SetupError("Another FinnOS setup is running.") from error

    def running(self):
        try:
            with open(self.root / "lock") as lock:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except FileNotFoundError:
            return False
        except OSError as error:
            return error.errno in (errno.EWOULDBLOCK, errno.EAGAIN)
        return False

    def load(self):
        try:
            state = json.loads(self.state_file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as error:
            raise SetupError("The record of the earlier setup is damaged. Nothing was changed.") from error
        if state.get("version") != 1:
            raise SetupError("The record of the earlier setup is from another version of this app.")
        return state

    def save(self, state):
        temporary = self.root / "state.json.new"
        with open(temporary, "w", encoding="utf-8") as output:
            json.dump(state, output, indent=2)
            output.flush()
            fcntl.fcntl(output, fcntl.F_FULLFSYNC)
        os.chmod(temporary, 0o644)
        os.replace(temporary, self.state_file)

    def clear(self):
        self.state_file.unlink(missing_ok=True)


class Events:
    """Progress for the app, one JSON object per line, and a plain log for people."""

    def __init__(self, root, keep_log=False):
        self.events = open(_fresh(root / "events.jsonl"), "w", encoding="utf-8", buffering=1)
        path = root / "install.log"
        self.log = open(path if keep_log else _fresh(path), "a", encoding="utf-8", buffering=1)
        for name in ("events.jsonl", "install.log"):
            os.chmod(root / name, 0o644)

    def send(self, **event):
        self.events.write(json.dumps(event) + "\n")

    def write(self, text):
        self.log.write(text)

    def close(self):
        self.events.close()
        self.log.close()


def _fresh(path):
    path.unlink(missing_ok=True)
    return path


# --------------------------------------------------------------------------- prompts


class Session:
    """A command on its own terminal, because the engine and bless both prompt."""

    def __init__(self, events, answers=None, before_confirm=None):
        self.events, self.answers, self.before_confirm = events, answers, before_confirm
        self.problem = None

    def run(self, command, env):
        self.events.write("$ " + " ".join(command) + "\n")
        pid, terminal = pty.fork()
        if pid == 0:
            try:
                os.execve(command[0], command, env)
            finally:
                os._exit(127)
        settings = termios.tcgetattr(terminal)
        settings[3] &= ~termios.ECHO
        termios.tcsetattr(terminal, termios.TCSANOW, settings)
        line, confirmed = "", False
        try:
            while True:
                try:
                    data = os.read(terminal, 65536)
                except OSError as error:
                    if error.errno != errno.EIO:
                        raise
                    data = b""
                if not data:
                    break
                text = data.decode("utf-8", "replace").replace("\r", "")
                self.events.write(text)
                line += text
                *lines, line = line.split("\n")
                for finished in lines:
                    self._report(finished)
                if line.strip() == ">" and not confirmed:
                    if self.before_confirm and not self.before_confirm():
                        os.write(terminal, b"cancel\n")
                    else:
                        confirmed = True
                        os.write(terminal, (PHRASE + "\n").encode())
                    line = ""
                elif re.search(r"(password|passphrase)[^\n]*:\s*$", line, re.IGNORECASE):
                    line = ""
                    self.events.send(event="password")
                    os.write(terminal, (self._password() + "\n").encode())
        finally:
            os.close(terminal)
        _, status = os.waitpid(pid, 0)
        return os.waitstatus_to_exitcode(status)

    def _report(self, line):
        match = re.match(r"\[Step ([1-5])/5\]", line.strip())
        if match:
            self.events.send(event="step", step=int(match.group(1)))
        text = line.strip()
        if text.startswith(("ERROR:", "Install stopped:")):
            self.problem = text.split(":", 1)[1].strip()

    def _password(self):
        if not self.answers:
            return ""
        # The app owns this pipe. Opening for reading blocks until it answers.
        descriptor = os.open(self.answers, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(descriptor, encoding="utf-8") as pipe:
            if not stat.S_ISFIFO(os.fstat(pipe.fileno()).st_mode):
                raise SetupError("The password could not be read safely.")
            return pipe.readline().rstrip("\n")


# --------------------------------------------------------------------------- setup


class Setup:
    def __init__(self, store=None, layout=read_layout, engine=None, work=None):
        self.store = store or Store()
        self.layout = layout
        self.engine = engine or [sys.executable, "-I", "-B", "-u", str(HERE / "run_engine.py")]
        self.work = work
        self.events = None

    def status(self):
        report = {"state": self.store.load(), "running": self.store.running(), "layout": self.layout()}
        report["log"] = str(self.store.root / "install.log")
        return report

    def _environment(self, user):
        return {"PATH": f"{HERE / 'bin'}:/usr/bin:/bin:/usr/sbin:/sbin", "HOME": "/var/root", "LANG": "en_US.UTF-8",
                "TERM": "dumb", "SUDO_USER": user}

    def install(self, request):
        self.store.open()
        if self.store.load():
            raise SetupError("An earlier setup has to be finished or undone first.")
        self.events = Events(self.store.root)
        layout = self.layout()
        if layout["problems"]:
            raise SetupError(layout["problems"][0] + " Nothing was changed.")
        if any(p["kind"] == "finnos" for p in layout["partitions"]):
            raise SetupError("This drive already has FinnOS partitions. Nothing was changed.")
        if fingerprint(layout) != request["layout"]:
            raise SetupError("The disk changed since you reviewed it. Nothing was changed.")
        work = Path(tempfile.mkdtemp(prefix="finnos-setup.", dir=self.work or "/private/var/root"))
        try:
            return self._install(request, layout, work)
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def _install(self, request, layout, work):
        self.events.send(event="checking")
        bundle = self._private_bundle(Path(request["bundle"]), request["bundle_sha256"], work)
        for name in ("stub", "firmware"):
            shutil.copytree(request[name], work / name, symlinks=True)
        store = next(p for p in layout["partitions"] if p["active"])
        state = {
            "version": 1, "phase": "installing", "disk": layout["disk"], "user": request["user"],
            "store_uuid": store["uuid"], "before": layout["partitions"], "created": [], "started": time.time()}
        cancelled = Path(request["cancel"])

        def confirm():
            if cancelled.exists() or fingerprint(self.layout()) != request["layout"]:
                return False
            self.store.save(state)
            self.events.send(event="committed")
            return True

        session = Session(self.events, request.get("answers"), confirm)
        code = session.run(self.engine + [
            "--install", "--i-understand-dual-boot-risks", "--size-gb", repr(float(request["size_gib"])),
            "--rootfs-image", request["rootfs"], "--m1n1-bundle", str(bundle),
            "--ipsw-stub", str(work / "stub"), "--vendor-firmware", str(work / "firmware")],
            self._environment(request["user"]))
        after = self.layout()
        if fingerprint(after) == request["layout"]:
            self.store.clear()
            if cancelled.exists():
                return {"event": "result", "ok": False, "cancelled": True, "changed": False}
            return {"event": "result", "ok": False, "changed": False,
                    "message": session.problem or "The FinnOS engine stopped without a reason."}
        changed = changed_partitions(state["before"], after["partitions"], state["store_uuid"])
        known = {p["uuid"] for p in state["before"]}
        state["created"] = [p["uuid"] for p in after["partitions"] if p["uuid"] not in known]
        if changed:
            state.update(phase="failed", message="These partitions changed during setup: " + ", ".join(changed))
        elif code:
            state.update(phase="failed", message=session.problem or "The FinnOS engine stopped without a reason.")
        else:
            state.update(phase="staged", staged=time.time())
        self.store.save(state)
        return {"event": "result", "ok": state["phase"] == "staged", "changed": True}

    def _private_bundle(self, archive, expected, work):
        copy = work / "bundle.tar.zst"
        shutil.copyfile(archive, copy)
        with copy.open("rb") as source:
            digest = hashlib.sha256()
            for block in iter(lambda: source.read(1 << 20), b""):
                digest.update(block)
        if digest.hexdigest() != expected:
            raise SetupError("The startup files changed after they were verified. Nothing was changed.")
        return unpack_bundle(copy, work / "bundle")

    def undo(self, request):
        self.store.open()
        self.events = Events(self.store.root, keep_log=True)
        state = self.store.load()
        if not state:
            raise SetupError("There is no setup to undo.")
        if state["phase"] in ("staged", "installed") and not request.get("confirmed"):
            raise SetupError("FinnOS may be installed. Confirm the removal first.")
        layout = self.layout()
        created = created_partitions(state, layout)
        self._select_macos(created, request)
        for part in reversed(created):
            self._remove(state, part)
        store = self._store_partition(state)
        original = next(p for p in state["before"] if p["uuid"] == state["store_uuid"])["size"]
        if store["size"] < original:
            container = next(c["ContainerReference"] for c in containers()
                             if store["id"] in [s["DeviceIdentifier"] for s in c.get("PhysicalStores", [])])
            self._run("/usr/sbin/diskutil", "apfs", "resizeContainer", container, f"{original}B")
        final = self.layout()
        wanted = [[p["uuid"], p["type"], p["offset"], p["size"]] for p in state["before"]]
        if fingerprint(final) != wanted:
            raise SetupError("FinnOS was removed, but the disk layout differs from before setup. "
                             "Check it in Disk Utility.")
        self.store.clear()
        return {"event": "result", "ok": True, "changed": True}

    def keep(self, request):
        self.store.open()
        self.events = Events(self.store.root, keep_log=True)
        state = self.store.load()
        if not state or state["phase"] not in ("staged", "installed"):
            raise SetupError("There is no finished setup to keep.")
        state["phase"] = "installed"
        self.store.save(state)
        return {"event": "result", "ok": True, "changed": False}

    def _store_partition(self, state):
        return next(p for p in self.layout()["partitions"] if p["uuid"] == state["store_uuid"])

    def _select_macos(self, created, request):
        """Removing the selected startup disk would leave the Mac without one."""
        selected = subprocess.run(["/usr/sbin/bless", "--getBoot"], capture_output=True, text=True).stdout.strip()
        ids = {p["id"] for p in created}
        ours = [c["ContainerReference"] for c in containers()
                if ids & {s.get("DeviceIdentifier") for s in c.get("PhysicalStores", [])}]
        if not any(re.fullmatch(rf"/dev/{re.escape(c)}s[0-9]+(s[0-9]+)?", selected) for c in ours):
            return
        code = Session(self.events, request.get("answers")).run(
            ["/usr/sbin/bless", "--mount", "/", "--setBoot", "--user", request["user"], "--passpromt"],
            self._environment(request["user"]))
        if code:
            raise SetupError("macOS could not be selected as the startup disk. Nothing was removed.")

    def _remove(self, state, part):
        current = next((p for p in self.layout()["partitions"] if p["uuid"] == part["uuid"]), None)
        if not current or current["offset"] != part["offset"] or current["size"] != part["size"]:
            raise SetupError(f"{part['id']} changed while FinnOS was being removed.")
        # Identifiers can move when a partition goes away, so use the current one.
        if current["type"].lower() in APFS:
            reference = next(c["ContainerReference"] for c in containers()
                             if current["id"] in [s["DeviceIdentifier"] for s in c.get("PhysicalStores", [])])
            self._run("/usr/sbin/diskutil", "apfs", "deleteContainer", reference)
        else:
            self._run("/usr/sbin/diskutil", "eraseVolume", "free", "NONE", current["id"])
        if any(p["uuid"] == part["uuid"] for p in self.layout()["partitions"]):
            raise SetupError(f"{part['id']} could not be removed.")

    def _run(self, *command):
        self.events.write("$ " + " ".join(command) + "\n")
        result = subprocess.run(command, capture_output=True, text=True)
        self.events.write(result.stdout + result.stderr)
        if result.returncode:
            detail = (result.stderr.strip() or result.stdout.strip()).splitlines()
            raise SetupError(detail[-1] if detail else f"{command[1]} failed.")


def unpack_bundle(archive, destination):
    """Extract the boot bundle. Returns the one folder inside it."""
    destination.mkdir(mode=0o700)
    zstd = shutil.which("zstd", path=f"{HERE / 'bin'}:{os.environ.get('PATH', '')}")
    if not zstd:
        raise SetupError("The zstd tool is missing from this app.")
    unpack = subprocess.Popen([zstd, "-qdc", "--", str(archive)], stdout=subprocess.PIPE)
    result = subprocess.run(["/usr/bin/tar", "-xf", "-", "-C", str(destination), "--no-same-owner"],
                            stdin=unpack.stdout, capture_output=True, text=True)
    unpack.stdout.close()
    if unpack.wait() or result.returncode:
        raise SetupError("The startup files could not be unpacked.")
    folders = [p for p in destination.iterdir() if p.is_dir() and not p.is_symlink()]
    if len(folders) != 1:
        raise SetupError("The startup files have an unexpected structure.")
    return folders[0]


def for_this_mac():
    # The machine name says x86_64 on Apple silicon too when the app runs under Rosetta.
    silicon = subprocess.run(["/usr/sbin/sysctl", "-n", "hw.optional.arm64"], capture_output=True, text=True)
    if silicon.stdout.strip() == "1":
        return Setup()
    # Isolated mode leaves this folder out of the search path.
    sys.modules.setdefault("finn_mac_setup", sys.modules[__name__])
    sys.path.insert(0, str(HERE))
    from finn_intel_setup import IntelSetup
    return IntelSetup()


def main(arguments):
    if len(arguments) == 1 and arguments[0] in ("layout", "status"):
        try:
            print(json.dumps(read_layout() if arguments[0] == "layout" else for_this_mac().status()))
        except (SetupError, OSError, plistlib.InvalidFileException) as error:
            print(json.dumps({"error": str(error)}))
            return 1
        return 0
    if len(arguments) == 3 and arguments[0] == "unpack":
        try:
            print(json.dumps({"folder": str(unpack_bundle(Path(arguments[1]), Path(arguments[2])))}))
        except (SetupError, OSError) as error:
            print(json.dumps({"error": str(error)}))
            return 1
        return 0
    if len(arguments) != 2 or arguments[0] not in ("install", "undo", "keep", "finish"):
        print(__doc__, file=sys.stderr)
        return 2
    if os.geteuid() != 0:
        print("This command needs an administrator.", file=sys.stderr)
        return 1
    setup = for_this_mac()
    try:
        result = getattr(setup, arguments[0])(json.loads(base64.b64decode(arguments[1])))
    except Exception as error:  # The app has to learn about every failure.
        result = {"event": "result", "ok": False, "message": str(error) or type(error).__name__}
    if setup.events:
        setup.events.send(**result)
        setup.events.write(json.dumps(result) + "\n")
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
