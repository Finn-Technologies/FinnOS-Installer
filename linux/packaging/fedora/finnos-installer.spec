Name:           finnos-installer
Version:        0.1.0
Release:        1%{?dist}
Summary:        Install FinnOS next to this system
License:        MIT
URL:            https://github.com/Finn-Technologies/FinnOS-Installer
Source0:        %{name}-%{version}.tar.gz
# FinnOS runs on PCs only. Nothing here is compiled.
ExclusiveArch:  x86_64
%global debug_package %{nil}

BuildRequires:  desktop-file-utils
BuildRequires:  libappstream-glib
BuildRequires:  make
BuildRequires:  python3 >= 3.12

Requires:       btrfs-progs
Requires:       dosfstools
Requires:       e2fsprogs
Requires:       efibootmgr
Requires:       hicolor-icon-theme
Requires:       polkit
Requires:       python3 >= 3.12
Requires:       systemd
Requires:       systemd-udev
Requires:       util-linux
Requires:       gtk4
Requires:       libadwaita >= 1.6
Requires:       python3-gobject
# Desktops built with Qt get the app that fits them.
Requires:       (python3-pyside6 if (plasma-workspace or lxqt-session))
Requires:       (kf6-kirigami if (plasma-workspace or lxqt-session))
Requires:       (kf6-kirigami-addons if (plasma-workspace or lxqt-session))
Requires:       (kf6-qqc2-desktop-style if (plasma-workspace or lxqt-session))

%description
Installs FinnOS next to the running system without a USB stick. The system, its
apps and its files stay where they are.

%prep
%autosetup

%build

%install
%make_install -C linux

%check
make -C linux check
desktop-file-validate %{buildroot}%{_datadir}/applications/*.desktop
appstream-util validate-relax --nonet %{buildroot}%{_metainfodir}/*.metainfo.xml

%files
%license LICENSE
%doc linux/README.md
%{_bindir}/finnos-installer
/usr/lib/finnos-installer/
%{_datadir}/applications/com.finntechnologies.finnos-installer.desktop
%{_datadir}/icons/hicolor/256x256/apps/com.finntechnologies.finnos-installer.png
%{_datadir}/polkit-1/actions/com.finntechnologies.finnos-installer.policy
%{_metainfodir}/com.finntechnologies.finnos-installer.metainfo.xml

%changelog
* Sat Dec 26 2026 Finn Technologies <noreply@github.com> - 0.1.0-1
- First version of the Linux app
