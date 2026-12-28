"""Debian: its base recipe, root, release manifest and audit, from a fake base. No builds."""
import importlib.util
import inspect
import io
import json
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from orchard.image.publish import publish
from orchard.manifests import validate

PROJECT = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, PROJECT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


debian = load('debian_build', 'build.py')
audit = load('debian_audit', 'audit.py')
base = load('debian_base', 'build_base.py')
ROOT_MAP = {'format': 1, 'block_size': 4096, 'blocks': 219_727, 'restored_bytes': 300_000_000, 'ranges': []}
STATUS = ''.join(f'Package: {name}\nStatus: install ok installed\n\n'
                 for name in ('systemd', 'openssh-server', 'python3', 'e2fsprogs', 'dosfstools', 'sudo', 'iwd',
                              'openresolv', 'bluez'))
WANTS = 'etc/systemd/system/'


# Per root architecture: an ELF header of it, Debian's name and its loader.
ELF = {'aarch64': b'\x7fELF\x02\x01\x01' + bytes(11) + b'\xb7\x00', 'armv7': b'\x7fELF\x01\x01\x01' + bytes(11) + b'\x28\x00'}
DEBIAN = {'aarch64': 'arm64', 'armv7': 'armhf'}
LOADER = {'aarch64': ('usr/lib/ld-linux-aarch64.so.1', 'aarch64-linux-gnu/ld-linux-aarch64.so.1'),
          'armv7': ('usr/lib/ld-linux-armhf.so.3', 'arm-linux-gnueabihf/ld-linux-armhf.so.3')}


def fake_base(path, arch='aarch64', status=None):
    """A Debian base as build_base.py leaves it, with what the audit looks at."""
    if status is None:
        status = STATUS.replace('Status:', f'Architecture: {DEBIAN[arch]}\nStatus:')
    files = {
        'etc/debian_version': b'13.8\n', 'etc/apt/sources.list.d/debian.sources': b'Suites: trixie trixie-updates\n',
        'usr/bin/dpkg': ELF[arch], 'var/lib/dpkg/status': status.encode(),
        'etc/shadow': b'root:*:20000:0:99999:7:::\ntablet:!:20000:0:99999:7:::\n',
        'etc/passwd': b'root:x:0:0:root:/root:/bin/bash\nnobody:x:65534:65534::/nonexistent:/usr/sbin/nologin\n'
                      b'tablet:x:1000:1000::/home/tablet:/bin/bash\n',
        'etc/group': b'root:x:0:\nsudo:x:27:tablet\ntablet:x:1000:\n', 'etc/machine-id': b'',
        'etc/hostname': b'builder\n',
        **{name: b'#!/bin/sh\n' for name in ('usr/sbin/resize2fs', 'usr/sbin/fsck.vfat', 'usr/sbin/chpasswd',
                                             'usr/bin/python3', 'usr/sbin/sshd', 'usr/libexec/iwd', 'usr/bin/iwctl',
                                             'usr/sbin/resolvconf', 'usr/bin/loginctl',
                                             'usr/libexec/bluetooth/bluetoothd', 'usr/bin/bluetoothctl')},
        **{'usr/bin/' + name: b'#!/bin/sh\n' for name in audit.BOOT_ENTRIES_COMMANDS if name != 'dpkg'},
    }
    links = {'lib': 'usr/lib', 'bin': 'usr/bin', 'sbin': 'usr/sbin', 'usr/sbin/init': '../lib/systemd/systemd',
             LOADER[arch][0]: LOADER[arch][1],
             WANTS + 'getty.target.wants/serial-getty@ttyGS0.service': '/usr/lib/systemd/system/serial-getty@.service',
             WANTS + 'multi-user.target.wants/ssh.service': '/usr/lib/systemd/system/ssh.service',
             WANTS + 'multi-user.target.wants/systemd-networkd.service':
                 '/usr/lib/systemd/system/systemd-networkd.service',
             WANTS + 'multi-user.target.wants/iwd.service': '/usr/lib/systemd/system/iwd.service',
             WANTS + 'bluetooth.target.wants/bluetooth.service': '/usr/lib/systemd/system/bluetooth.service'}
    with tarfile.open(path, 'w:gz') as archive:
        def add(name, kind=tarfile.DIRTYPE, data=b'', link='', mode=0o755):
            member = tarfile.TarInfo(name)
            member.type, member.mode, member.size, member.linkname = kind, mode, len(data), link
            if name.startswith('home/tablet'):
                member.uid = member.gid = 1000
            archive.addfile(member, io.BytesIO(data) if kind == tarfile.REGTYPE else None)
        for directory in ('.', 'etc', 'etc/apt', 'etc/apt/sources.list.d', 'usr', 'usr/bin', 'usr/sbin', 'usr/lib',
                          'usr/lib/systemd', 'var', 'var/lib', 'var/lib/dpkg', 'etc/systemd', 'etc/systemd/system',
                          WANTS + 'getty.target.wants', WANTS + 'multi-user.target.wants', 'dev', 'proc', 'run',
                          'home', 'home/tablet', 'root'):
            add(directory)
        add('dev/null', tarfile.CHRTYPE)  # dropped: /dev arrives at boot
        for name, data in files.items():
            add(name, tarfile.REGTYPE, data, mode=0o640 if name == 'etc/shadow' else 0o644)
        for name, target in links.items():
            add(name, tarfile.SYMTYPE, link=target)
    receipt = path.with_name(path.name + '.json')
    receipt.write_text(json.dumps({'bytes': path.stat().st_size, 'sha256': debian.sha(path), 'architecture': arch,
                                   'system': 'debian'}))
    return receipt


def fake_artwork(directory):
    """What boot/build-artwork.py makes: a 2x2 splash and a logo of m1n1's size."""
    directory.mkdir()
    (directory / 'splash').write_bytes(b'OSPL' + (2).to_bytes(4, 'little') * 2 + bytes(16))
    (directory / 'logo.bin').write_bytes(audit.LOGO_MAGIC + bytes(audit.LOGO_BYTES - 16))
    return directory


def release(output, version='0.1.0', arch='aarch64', **base):
    """The release build.py writes, with a fake block image in place of orchard's."""
    receipt = fake_base(output / 'base.tar.gz', arch, **base)
    artwork = fake_artwork(output / 'artwork')
    release = output / 'release'
    release.mkdir()
    record = debian.root_archive(output / 'base.tar.gz', receipt, artwork, release, version, arch)
    if arch == 'aarch64':
        shutil.copyfile(artwork / 'logo.bin', release / 'logo.bin')
    (release / 'root.blocks.zst').write_bytes(b'blocks')
    (release / 'root.map.json').write_text(json.dumps(ROOT_MAP))
    root = {**debian.receipt(release / 'root.blocks.zst'), 'compression': 'zstd', 'format': 'blocks',
            'expanded_bytes': 100, 'members': 3, 'map': debian.receipt(release / 'root.map.json')}
    return release, record, debian.manifests(release, version, root, arch)


def validate_dpkg(case, document):
    """orchard's schema, once it knows base = "dpkg" (orchard's Debian install support)."""
    schema = json.loads((Path(validate.__code__.co_filename).parents[2] / 'schemas/v2/install.schema.json').read_text())
    if 'dpkg' not in schema['properties']['install']['properties']['base']['enum']:
        case.skipTest('this orchard\'s schema has no install.base "dpkg" yet')
    validate(document)


class DebianRelease(unittest.TestCase):
    def test_the_root_is_debian_with_ssh_serial_and_the_orchard_repository(self):
        with tempfile.TemporaryDirectory() as directory:
            output, record, _ = release(Path(directory))
            with tarfile.open(output / 'rootfs.tar.gz') as archive:
                names = archive.getnames()
                read = lambda name: archive.extractfile(name).read()
                self.assertEqual(read('etc/apt/sources.list.d/orchard.sources').decode(),
                                 'Types: deb\nURIs: https://github.com/OrchardLinux/packages/releases/download/debian-arm64/\n'
                                 'Suites: ./\nSigned-By: /usr/share/keyrings/orchardlinux-packages.gpg\n')
                self.assertEqual(read('etc/hostname'), b'orchard-debian\n')
                self.assertEqual(archive.getmember(WANTS + 'multi-user.target.wants/orchard-ready.service').linkname,
                                 '/usr/lib/systemd/system/orchard-ready.service')
                self.assertEqual(read('usr/libexec/orchard-console'),
                                 (PROJECT / 'overlay/usr/libexec/orchard-console').read_bytes())
                self.assertTrue(archive.getmember('usr/libexec/orchard-ready').mode & 0o111)
                # m1n1 paints it when the system starts.
                self.assertTrue(read('usr/share/orchard/splash').startswith(b'OSPL'))
                self.assertIn(b'EnableNetworkConfiguration=true', read('etc/iwd/main.conf'))
            self.assertNotIn('dev/null', names)
            self.assertIn('usr/share/keyrings/orchardlinux-packages.gpg', names)
            self.assertEqual(audit.audit(output)['system'], 'debian')

    def test_the_audit_refuses_a_root_without_the_serial_console(self):
        with tempfile.TemporaryDirectory() as directory:
            output, _, _ = release(Path(directory))
            text = (output / 'rootfs.tar.gz')
            with tarfile.open(text) as archive:
                members = [(m, archive.extractfile(m).read() if m.isfile() else None) for m in archive
                           if 'serial-getty' not in m.name]
            with tarfile.open(text, 'w:gz') as archive:
                for member, data in members:
                    archive.addfile(member, io.BytesIO(data) if data is not None else None)
            record = json.loads((output / 'rootfs.json').read_text())
            record.update(bytes=text.stat().st_size, sha256=debian.sha(text), members=len(members))
            (output / 'rootfs.json').write_text(json.dumps(record))
            with self.assertRaises(KeyError):
                audit.audit(output)

    def test_the_audit_refuses_a_root_without_loginctl_for_the_buttons_lock(self):
        with tempfile.TemporaryDirectory() as directory:
            output, _, _ = release(Path(directory))
            text = (output / 'rootfs.tar.gz')
            with tarfile.open(text) as archive:
                members = [(m, archive.extractfile(m).read() if m.isfile() else None) for m in archive
                           if m.name != 'usr/bin/loginctl']
            with tarfile.open(text, 'w:gz') as archive:
                for member, data in members:
                    archive.addfile(member, io.BytesIO(data) if data is not None else None)
            record = json.loads((output / 'rootfs.json').read_text())
            record.update(bytes=text.stat().st_size, sha256=debian.sha(text), members=len(members))
            (output / 'rootfs.json').write_text(json.dumps(record))
            with self.assertRaises(AssertionError):
                audit.audit(output)

    def test_the_audit_refuses_a_usb_network_that_stores_its_dhcp_lease(self):
        with tempfile.TemporaryDirectory() as directory:
            output, _, _ = release(Path(directory))
            text = (output / 'rootfs.tar.gz')
            with tarfile.open(text) as archive:
                members = [(m, archive.extractfile(m).read() if m.isfile() else None) for m in archive]
            with tarfile.open(text, 'w:gz') as archive:
                for member, data in members:
                    if member.name == 'usr/lib/systemd/network/50-orchard-usb.network':
                        data = data.replace(b'PersistLeases=no\n', b'')
                        member.size = len(data)
                    archive.addfile(member, io.BytesIO(data) if data is not None else None)
            record = json.loads((output / 'rootfs.json').read_text())
            record.update(bytes=text.stat().st_size, sha256=debian.sha(text), members=len(members))
            (output / 'rootfs.json').write_text(json.dumps(record))
            with self.assertRaises(AssertionError):
                audit.audit(output)

    def test_the_manifest_installs_with_dpkg_and_the_account(self):
        with tempfile.TemporaryDirectory() as directory:
            output, _, path = release(Path(directory))
            manifest = tomllib.loads(path.read_text())
            self.assertEqual((manifest['distro'], manifest['name'], manifest['architecture']),
                             ('debian', 'Debian', 'aarch64'))
            self.assertEqual(manifest['install'], {
                'default_root': '/debian', 'base': 'dpkg', 'ready': '/run/orchard-ready',
                'minimum_bytes': 1_500_000_000, 'recommended_bytes': 4_000_000_000,
                'account': {'user': 'tablet', 'password': True, 'pin': False, 'passwordless_sudo': False}})
            # The swirl m1n1 shows while it installs.
            self.assertEqual(manifest['logo'], debian.receipt(output / 'logo.bin'))
            self.assertFalse(audit.ORCHARDS & manifest.keys())
            validate_dpkg(self, manifest)
            if 'repository' not in inspect.signature(publish).parameters:
                self.skipTest("this orchard's publish has no --repository yet")
            hosted = tomllib.loads(publish(output, 'v0.1.0', Path(directory) / 'hosted', distro='debian',
                                           repository='OrchardLinux/debian').read_text())
            self.assertEqual(hosted['distro'], 'debian')
            self.assertEqual(hosted['release']['url'],
                             'https://github.com/OrchardLinux/debian/releases/download/v0.1.0/release.toml')


    def test_the_audit_refuses_a_release_without_the_logo(self):
        with tempfile.TemporaryDirectory() as directory:
            output, _, path = release(Path(directory))
            (output / 'logo.bin').write_bytes(b'not a logo')
            with self.assertRaises(AssertionError):
                audit.audit(output)


class DebianBase(unittest.TestCase):
    def test_the_recipe_builds_trixie_with_mmdebstrap_and_no_kernel(self):
        recipe = (PROJECT / 'base/install-base').read_text()
        self.assertIn('mmdebstrap --variant=minbase --mode=root', recipe)
        self.assertIn('trixie /debroot', recipe)
        # /proc is mounted fresh, never bind-mounted from the host (the shared Podman machine).
        self.assertIn('--skip=chroot/mount/proc,chroot/mount/sys', recipe)
        self.assertNotIn('rbind', recipe)
        included = next(line for line in recipe.splitlines() if '--include=' in line)
        for package in ('linux-image', 'initramfs-tools', 'wireless-regdb', 'firmware'):
            self.assertNotIn(package, included)
        self.assertIn('rm -f /debroot/etc/ssh/ssh_host_*', recipe)
        # Wi-Fi: iwd, started on every boot (Debian's package leaves it disabled), and openresolv for DNS.
        self.assertIn(',iwd,openresolv,', included)
        self.assertIn('iwd.service', next(line for line in recipe.splitlines() if 'systemctl enable' in line))
        # Bluetooth keyboards: Debian's BlueZ, enabled (orchard-pair runs its bluetoothctl).
        self.assertIn(',bluez,', included)
        self.assertIn('bluetooth.service', next(line for line in recipe.splitlines() if 'systemctl enable' in line))

    def test_native_debian_base_runs_the_recipe_and_returns_its_root(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            commands = []
            def run(command, **kwargs):
                commands.append(command)
                if command[0] == 'umoci':
                    (work / 'bundle/rootfs/etc').mkdir(parents=True)
            with patch.object(base.os, 'geteuid', return_value=0), \
                 patch.object(base.platform, 'system', return_value='Linux'), \
                 patch.object(base.platform, 'machine', return_value='aarch64'), \
                 patch.object(base.shutil, 'which', return_value='/tool'), \
                 patch.object(base.os, 'mknod', side_effect=lambda path, *_: Path(path).touch(), create=True), \
                 patch.object(base.subprocess, 'run', side_effect=run):
                root, image = base.native_root(work)
            self.assertEqual(root, work / 'bundle/rootfs/debroot')
            self.assertTrue(image.startswith('docker.io/library/debian@sha256:'))
            self.assertIn('mmdebstrap', commands[5][-1])

    def test_each_root_architecture_has_its_debian_base(self):
        self.assertEqual({arch: row[0] for arch, row in base.ARCHITECTURES.items()},
                         {'aarch64': 'arm64', 'armv7': 'armhf'})
        # The recipe builds the architecture it is given, arm64 when none.
        script = base.install_script('armv7')
        self.assertTrue(script.startswith('DEBIAN_ARCH=armhf\n'))
        recipe = (PROJECT / 'base/install-base').read_text()
        self.assertIn('arch=${DEBIAN_ARCH:-arm64}', recipe)
        self.assertIn('--architectures="$arch"', recipe)

    def test_an_armhf_root_without_aarch32_runs_under_its_own_qemu_arm_entry(self):
        recipe = (PROJECT / 'base/install-base').read_text()
        self.assertIn('if [ "$arch" = armhf ] && ! arch-test armhf; then', recipe)
        # F: the kernel opens qemu-arm when the entry is made, so it serves the chroot too.
        self.assertIn(':orchard-debian-base-arm:M::', recipe)
        self.assertIn(':/usr/bin/qemu-arm:F', recipe)
        # The build removes its own entry, never another's, and never touches the Podman machine.
        self.assertIn('echo -1 > "$entry"', recipe)
        self.assertIn('trap cleanup EXIT', recipe)
        self.assertNotIn('qemu-user-static', recipe)

    def test_the_native_base_hands_the_recipe_its_architecture(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            commands = []
            def run(command, **kwargs):
                commands.append(command)
                if command[0] == 'umoci':
                    (work / 'bundle/rootfs/etc').mkdir(parents=True)
            with patch.object(base.os, 'geteuid', return_value=0), \
                 patch.object(base.platform, 'system', return_value='Linux'), \
                 patch.object(base.platform, 'machine', return_value='aarch64'), \
                 patch.object(base.shutil, 'which', return_value='/tool'), \
                 patch.object(base.os, 'mknod', side_effect=lambda path, *_: Path(path).touch(), create=True), \
                 patch.object(base.subprocess, 'run', side_effect=run):
                base.native_root(work, 'armv7')
            # The image is arm64 whichever root it builds.
            self.assertIn('--override-arch', commands[0])
            self.assertEqual(commands[0][commands[0].index('--override-arch') + 1], 'arm64')
            self.assertTrue(commands[5][-1].startswith('DEBIAN_ARCH=armhf\n'))


class DebianArmv7(unittest.TestCase):
    """The 32-bit root (apple-armv7): Debian's armhf, the same system, its own release beside the 64-bit one."""

    def test_the_armhf_root_lists_the_armhf_repository_and_has_no_logo(self):
        with tempfile.TemporaryDirectory() as directory:
            output, record, path = release(Path(directory), arch='armv7')
            with tarfile.open(output / 'rootfs.tar.gz') as archive:
                self.assertEqual(archive.extractfile('etc/apt/sources.list.d/orchard.sources').read().decode(),
                                 'Types: deb\nURIs: https://github.com/OrchardLinux/packages/releases/download/debian-armhf/\n'
                                 'Suites: ./\nSigned-By: /usr/share/keyrings/orchardlinux-packages.gpg\n')
                # The splash and the console helpers are the same files: any DRM framebuffer, either ABI.
                self.assertTrue(archive.extractfile('usr/share/orchard/splash').read().startswith(b'OSPL'))
                self.assertIn('usr/libexec/orchard-console', archive.getnames())
            self.assertEqual(record['architecture'], 'armv7')
            manifest = tomllib.loads(path.read_text())
            self.assertEqual((manifest['architecture'], manifest['install']['base']), ('armv7', 'dpkg'))
            # A 32-bit root's release has no logo (orchard docs/distribution-contract.md, 32-bit roots).
            self.assertNotIn('logo', manifest)
            self.assertFalse((output / 'logo.bin').exists())
            result = audit.audit(output)
            self.assertEqual((result['architecture'], result['elf_files']), ('armv7', 1))
            validate_dpkg(self, manifest)

    def test_the_audit_refuses_an_arm64_file_or_package_in_the_armhf_root(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / 'elf').mkdir()
            output, _, _ = release(Path(directory) / 'elf', arch='armv7')
            text = output / 'rootfs.tar.gz'
            with tarfile.open(text) as archive:
                members = [(m, archive.extractfile(m).read() if m.isfile() else None) for m in archive]
            with tarfile.open(text, 'w:gz') as archive:
                for member, data in members:
                    if member.name == 'usr/bin/dpkg':
                        data = ELF['aarch64']
                    archive.addfile(member, io.BytesIO(data) if data is not None else None)
            record = json.loads((output / 'rootfs.json').read_text())
            record.update(bytes=text.stat().st_size, sha256=debian.sha(text))
            (output / 'rootfs.json').write_text(json.dumps(record))
            with self.assertRaises(AssertionError):
                audit.audit(output)
            mixed = STATUS.replace('Status:', 'Architecture: armhf\nStatus:') + \
                'Package: zlib1g\nArchitecture: arm64\nStatus: install ok installed\n\n'
            (Path(directory) / 'package').mkdir()
            output, _, _ = release(Path(directory) / 'package', arch='armv7', status=mixed)
            with self.assertRaisesRegex(AssertionError, 'arm64'):
                audit.audit(output)

    def test_one_tag_publishes_both_roots(self):
        if 'repository' not in inspect.signature(publish).parameters:
            self.skipTest("this orchard's publish has no --repository yet")
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            (directory / 'arm64').mkdir()
            (directory / 'armv7').mkdir()
            arm64, _, _ = release(directory / 'arm64')
            armv7, _, _ = release(directory / 'armv7', arch='armv7')
            try:
                index = publish([arm64, armv7], 'v0.2.0', directory / 'hosted', distro='debian',
                                repository='OrchardLinux/debian')
            except TypeError:
                self.skipTest("this orchard's publish takes one release directory")
            hosted = tomllib.loads(index.read_text())
            url = 'https://github.com/OrchardLinux/debian/releases/download/v0.2.0/'
            self.assertEqual(hosted['release']['url'], url + 'release.toml')
            self.assertEqual(hosted['releases']['armv7']['url'], url + 'release-armv7.toml')
            names = {path.name for path in (directory / 'hosted').iterdir()}
            self.assertLessEqual({'release.toml', 'release-armv7.toml', 'logo.bin'}, names)


if __name__ == '__main__':
    unittest.main()
