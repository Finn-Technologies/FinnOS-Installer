"""Facts about the running system that need no permission."""

import platform


def os_release() -> dict[str, str]:
    try:
        return platform.freedesktop_os_release()
    except OSError:
        return {}


def system_name() -> str:
    """The short name people use, such as Fedora, Arch Linux or Debian."""
    name = os_release().get("NAME", "Linux")
    return name.removesuffix(" GNU/Linux").removesuffix(" Linux") or "Linux"


def logo_name() -> str:
    return os_release().get("LOGO", "")
