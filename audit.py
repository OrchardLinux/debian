#!/usr/bin/env python3
"""Audit Debian's root and its release manifest without extracting links on the host."""
import argparse
import json
from pathlib import Path, PurePosixPath
import struct
import tarfile
import tomllib

from snapshot import root as orchard_root, sha

HARDWARE = None  # the orchard snapshot; main() sets it, else orchard_root() finds it

# The release is only its root: orchard's parts come from the orchard build the user chooses.
ORCHARDS = {'platforms', 'install_tools', 'pongo', 'm1n1', 'cascadia', 'board_data'}
# Per root architecture: its ELF class and machine.
ARCHITECTURES = {'aarch64': {'class': 2, 'machine': 183}, 'armv7': {'class': 1, 'machine': 40}}


def check_elf_arch(data, arch):
    """An ELF file of the root is of the root's architecture."""
    if data[:4] != b'\x7fELF':
        return False
    target = ARCHITECTURES[arch]
    assert data[4] == target['class'] and struct.unpack_from('<H', data, 18)[0] == target['machine']
    return True


def audit(directory):
    manifest = tomllib.loads((directory / 'release.toml').read_text())
    assert manifest['schema'] == 2 and manifest['distro'] == 'debian'
    return audit_debian(directory, manifest)


# Orchard's apt repository (OrchardLinux/packages, one flat repository per
# architecture) and its key, as the Debian contract writes them.
DEBIAN_SOURCES = ('Types: deb\nURIs: https://github.com/OrchardLinux/packages/releases/download/debian-{arch}/\n'
                  'Suites: ./\nSigned-By: /usr/share/keyrings/orchardlinux-packages.gpg\n')
DEBIAN_ARCHITECTURES = {'aarch64': {'debian': 'arm64', 'loader': 'usr/lib/ld-linux-aarch64.so.1'},
                        'armv7': {'debian': 'armhf', 'loader': 'usr/lib/ld-linux-armhf.so.3'}}
WANTS = 'etc/systemd/system/'
# m1n1's custom logo (release.toml's logo): RGBA on black, 256x256 then 128x128.
LOGO_MAGIC, LOGO_BYTES = b'm1n1_logo_256128', 16 + (256 * 256 + 128 * 128) * 4
PROJECT = Path(__file__).resolve().parent
# What orchard's boot-entries (boot/initramfs/install/boot-entries) runs, besides shell built-ins.
BOOT_ENTRIES_COMMANDS = ('sh', 'awk', 'tr', 'cat', 'cp', 'mv', 'rm', 'mkdir', 'rmdir', 'od', 'dd', 'cmp',
                         'sha256sum', 'wc', 'head', 'sort', 'sync', 'printf', 'uname', 'mount', 'dpkg')


def audit_debian(directory, manifest):
    """Debian's root: Debian's packages, systemd, SSH and the USB serial console on every boot."""
    record = json.loads((directory / 'rootfs.json').read_text())
    arch = record['architecture']
    rootfile = directory / 'rootfs.tar.gz'
    assert rootfile.stat().st_size == record['bytes'] and sha(rootfile) == record['sha256']
    assert manifest['architecture'] == arch and not ORCHARDS & manifest.keys()
    assert manifest['install']['base'] == 'dpkg' and manifest['install']['ready'] == '/run/orchard-ready'
    assert manifest['install']['account'] == {'user': 'tablet', 'password': True, 'pin': False,
                                              'passwordless_sudo': False}
    # Debian's swirl, which orchard's m1n1 shows while the 64-bit system installs; a 32-bit root's
    # release has none (orchard docs/distribution-contract.md, 32-bit roots).
    rows = [manifest['root'], manifest['root']['map']]
    if arch == 'aarch64':
        rows.append(manifest['logo'])
        logo = (directory / manifest['logo']['file']).read_bytes()
        assert logo.startswith(LOGO_MAGIC) and len(logo) == LOGO_BYTES, 'the logo is m1n1_logo_256128'
    else:
        assert 'logo' not in manifest, 'a 32-bit root has no logo'
    for row in rows:
        path = directory / row['file']
        assert path.stat().st_size == row['bytes'] and sha(path) == row['sha256'], row['file']
    entries = {}
    size = elf_files = 0
    with tarfile.open(rootfile, 'r|gz') as archive:
        for m in archive:
            assert m.name not in entries
            assert not m.name.startswith('/') and '..' not in PurePosixPath(m.name).parts
            assert m.isfile() or m.isdir() or m.issym() or m.islnk(), m.name
            # Debian's own system accounts own a few files (shadow, _apt, systemd-network, utmp); the
            # one user owns only its home.
            home = m.name == 'home/tablet' or m.name.startswith('home/tablet/')
            assert (m.uid < 1000 and m.gid < 1000) or (home and (m.uid, m.gid) == (1000, 1000)), m.name
            # No kernel, modules or initramfs generator: orchard's kernel package brings its own.
            assert not m.name.startswith(('usr/lib/modules/', 'boot/vmlinuz', 'etc/initramfs-tools',
                                          'etc/ssh/ssh_host_', 'root/.ssh/', 'home/tablet/.ssh')), m.name
            data = archive.extractfile(m).read() if m.isfile() else None
            if data is not None:
                elf_files += check_elf_arch(data, arch)
            entries[m.name] = (data, m.mode, m.linkname)
            size += m.size
    assert len(entries) == record['members'] and size == record['expanded_bytes']
    debian = DEBIAN_ARCHITECTURES[arch]
    for name, target in (('lib', 'usr/lib'), ('bin', 'usr/bin'), ('sbin', 'usr/sbin')):
        assert entries[name][2] == target, name
    assert entries['usr/sbin/init'][2].endswith('lib/systemd/systemd')
    assert entries[debian['loader']][2] or entries[debian['loader']][0].startswith(b'\x7fELF')
    assert entries['etc/debian_version'][0].startswith(b'13.')
    assert b'trixie' in entries['etc/apt/sources.list.d/debian.sources'][0]
    # dpkg: the installer installs orchard's kernel .deb with it, and reads its database.
    assert 'usr/bin/dpkg' in entries and 'var/lib/dpkg/status' in entries
    status = entries['var/lib/dpkg/status'][0].decode()
    # Debian's packages of the root's architecture, every one (Architecture: all aside).
    arches = {line.split(': ', 1)[1] for line in status.splitlines() if line.startswith('Architecture: ')}
    assert arches <= {debian['debian'], 'all'}, arches
    for package in ('systemd', 'openssh-server', 'python3', 'e2fsprogs', 'dosfstools', 'sudo', 'iwd', 'openresolv', 'bluez'):
        assert f'Package: {package}\n' in status, package
    assert 'Package: wireless-regdb\n' not in status   # the kernel package carries it
    assert not any(line.startswith('Package: linux-image') for line in status.splitlines())
    # The installed system keeps getting orchard's kernel package from Orchard's apt repository.
    assert entries['etc/apt/sources.list.d/orchard.sources'][0].decode() == DEBIAN_SOURCES.format(arch=debian['debian'])
    # ... signed with the key the root trusts (OrchardLinux/packages keys/, the binary keyring).
    keyring = entries['usr/share/keyrings/orchardlinux-packages.gpg'][0]
    assert keyring == (PROJECT / 'keys/orchardlinux-packages.gpg').read_bytes()
    # What the kernel .deb needs at install: it has no Depends, and its postinst runs orchard's
    # boot-entries (POSIX sh), which calls these.
    for name in BOOT_ENTRIES_COMMANDS:
        assert 'usr/bin/' + name in entries or 'usr/sbin/' + name in entries, name
    # The buttons (Power: lock and screen off; Power or Home: screen on; volume) are orchard's
    # platform service: the kernel package brings orchard-buttons and its generator enables it
    # on every boot. The root has no copy of its own, never masks it, and has loginctl for the lock.
    assert not [name for name in entries if 'orchard-buttons' in name], 'orchard-buttons belongs to the kernel package'
    assert 'usr/bin/loginctl' in entries
    # Every boot is reachable over USB: a serial console login, SSH and the USB network.
    assert entries[WANTS + 'getty.target.wants/serial-getty@ttyGS0.service'][2].endswith(
        'lib/systemd/system/serial-getty@.service')
    assert WANTS + 'multi-user.target.wants/ssh.service' in entries
    assert entries[WANTS + 'multi-user.target.wants/systemd-networkd.service'][2].endswith(
        'lib/systemd/system/systemd-networkd.service')
    usb_network = entries['usr/lib/systemd/network/50-orchard-usb.network'][0]
    assert b'Name=usb0' in usb_network
    # Its one DHCP address is never held by a stored lease for a gadget MAC that is gone.
    assert b'\nPersistLeases=no\n' in usb_network
    assert b'ssh-keygen -A' in entries['usr/lib/systemd/system/ssh.service.d/orchard.conf'][0]
    assert b'PasswordAuthentication no' in entries['etc/ssh/sshd_config.d/orchard.conf'][0]
    # Wi-Fi, the way to the internet and to the kernel's updates: iwd on every boot, which sets up
    # the address, route and DNS itself and writes DNS through openresolv.
    assert entries[WANTS + 'multi-user.target.wants/iwd.service'][2].endswith('lib/systemd/system/iwd.service')
    assert 'usr/libexec/iwd' in entries and 'usr/bin/iwctl' in entries and 'usr/sbin/resolvconf' in entries
    iwd = entries['etc/iwd/main.conf'][0].decode().splitlines()
    assert 'EnableNetworkConfiguration=true' in iwd and 'NameResolvingService=resolvconf' in iwd
    # Bluetooth keyboards: BlueZ, started once the kernel registers a controller (bluetooth.target),
    # with bluetoothctl for orchard's orchard-pair, which the kernel package brings.
    assert entries[WANTS + 'bluetooth.target.wants/bluetooth.service'][2].endswith('lib/systemd/system/bluetooth.service')
    assert 'usr/libexec/bluetooth/bluetoothd' in entries and 'usr/bin/bluetoothctl' in entries
    # The console's touch keyboard is orchard's platform service too: no copy, no mask, no display manager.
    assert not [name for name in entries if 'orchard-keyboard' in name], 'orchard-keyboard belongs to the kernel package'
    assert WANTS + 'display-manager.service' not in entries
    for unit in ('orchard-platform.service', 'orchard-splash.service', 'orchard-ready.service'):
        assert entries[WANTS + 'multi-user.target.wants/' + unit][2] == '/usr/lib/systemd/system/' + unit
    # resize2fs, fsck.vfat, chpasswd and python3: what the install finish step runs in the root.
    for name in ('usr/sbin/resize2fs', 'usr/sbin/fsck.vfat', 'usr/sbin/chpasswd', 'usr/bin/python3', 'usr/sbin/sshd',
                 'usr/libexec/orchard-ready', 'usr/libexec/orchard-check-platform',
                 'usr/libexec/orchard-clear-splash', 'usr/libexec/orchard-console'):
        assert name in entries, name
    for name in ('usr/libexec/orchard-ready', 'usr/libexec/orchard-check-platform'):
        assert entries[name][1] & 0o111, name
    # Root is locked; the one user gets its password at install, and sudo through its group.
    shadow = entries['etc/shadow'][0].decode().splitlines()
    assert any(row.startswith(('root:*:', 'root:!')) for row in shadow)
    assert any(row.startswith(('tablet:!:', 'tablet:*:', 'tablet:!*:')) for row in shadow)
    assert entries['etc/shadow'][1] & 0o007 == 0
    assert entries['etc/machine-id'][0] == b''
    groups = {row.split(':')[0]: row.split(':')[3].split(',') for row in entries['etc/group'][0].decode().splitlines()}
    assert 'tablet' in groups['sudo']
    # The boot splash m1n1 paints when the system starts (orchard docs/boot-contract.md, Splash):
    # OSPL, width and height, then XRGB8888 pixels.
    splash = entries['usr/share/orchard/splash'][0]
    width, height = struct.unpack_from('<II', splash, 4)
    assert splash[:4] == b'OSPL' and 0 < width <= 2048 and 0 < height <= 2048
    assert len(splash) == 12 + width * height * 4, 'the boot splash'
    assert json.loads(entries['etc/orchard/release.json'][0])['release'] == record['release']
    users = [line.split(':') for line in entries['etc/passwd'][0].decode().splitlines()]
    assert [row[0] for row in users if 1000 <= int(row[2]) < 60000] == ['tablet']
    return {'system': 'debian', 'architecture': arch, 'elf_files': elf_files,
            'root_sha256': record['sha256'], 'root_bytes': record['bytes'],
            'expanded_bytes': size, 'root_members': len(entries), 'splash': [width, height],
            'debian_version': entries['etc/debian_version'][0].decode().strip(),
            'init': 'systemd', 'libc': 'glibc', 'compression': 'gzip',
            'physical_device_operations_performed': False, 'hardware_validated': False}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--orchard', type=Path, help='orchard snapshot (default: ORCHARD_CHECKOUT, then .orchard)')
    args = parser.parse_args()
    HARDWARE = orchard_root(args.orchard)
    result = audit(args.directory)
    (args.directory / 'audit.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))
