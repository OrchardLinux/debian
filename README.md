# Debian

Debian 13 with Orchard's kernel. Not an official Debian release.

This is Debian 13 "trixie" for Apple devices, built on
[Orchard](https://github.com/OrchardLinux/orchard). It is Debian's own packages from
Debian's own mirrors, built with mmdebstrap (merged `/usr`, systemd), not a fork. This
is its Base edition: a headless system, with only what Orchard needs added. It is also
an example: a whole Orchard distribution in one small repository, there to be read and
copied. Every release carries two roots of the same system: arm64 for 64-bit devices, and
armhf for Apple's 32-bit devices (Orchard's `apple-armv7` platform). The installer takes
the one of the attached board's architecture.

## What Orchard adds to plain Debian

- **The kernel, as a Debian package.** The root has no kernel, initramfs or firmware.
  The installer installs Orchard's `linux-orchard-PLATFORM` `.deb` with `dpkg -i`
  (`linux-orchard-apple-armv7` on the 32-bit boards)
  (release.toml `base = "dpkg"`). Its postinst runs orchard's `boot-entries`, which
  writes the boot entry. The package has no Depends, so the audit checks that the root
  has every command that script calls.
- **Orchard's apt repository.** `/etc/apt/sources.list.d/orchard.sources` lists it,
  signed by `keys/orchardlinux-packages.gpg` (OrchardLinux/packages `keys/`, fingerprint
  `D0B2F26BF9B185A82440FF51EA8237D68F89C064`): its `debian-arm64` release, or `debian-armhf`
  in the 32-bit root. `apt upgrade` then keeps the kernel updated like any other package.
- **USB serial and USB network on every boot.** There is a login on the USB serial
  console (`serial-getty@ttyGS0`). Debian's OpenSSH is set to keys only, and makes its
  host keys on first boot. systemd-networkd brings up `usb0` at 172.16.42.1 and hands
  out .2 by DHCP.
- **Wi-Fi with iwd.** iwd starts on every boot and sets up the address, route and DNS by
  itself (`/etc/iwd/main.conf`), handing DNS to openresolv, with no other daemon. The USB
  network stays the link to the computer only. Wi-Fi firmware comes with Orchard's kernel.
- **Debian's swirl on the screen.** The device shows the Debian Open Use Logo while the
  system installs (the release's `logo`) and every time it starts (the boot splash,
  `/usr/share/orchard/splash`, which m1n1 paints), until the console takes over
  ([boot/](boot/README.md)). Both roots carry the splash; the 32-bit root's release has no
  logo, as orchard's contract says for 32-bit roots and as Minimal Alpine's armv7 release.
- **Three small services** (`overlay/`):
  - a hardware check (`orchard-platform`);
  - clearing the boot splash and starting the tty1 console (`orchard-splash`);
  - `orchard-ready`, which writes `/run/orchard-ready` once SSH, the USB network and
    the serial console are up. The installer waits for that file.

The one user is `tablet`, in the `sudo` group, and the installer sets its password.
Root is locked. The system installs to `/debian` by default, beside other systems.
Everything else (the kernel, device trees, boot chain, install tools and board data)
comes from the Orchard build the user chooses, not from this repository.

## Connect to Wi-Fi

The USB network reaches only the computer, so the system gets online over Wi-Fi. Log in
(USB serial or SSH) and connect to your network:

```sh
iwctl station wlan0 connect "NETWORK NAME"   # asks for the passphrase
```

`wlan0` is the usual name; `iwctl station list` shows yours. iwd remembers the network and
connects again on every boot. Then `sudo apt update && sudo apt upgrade` brings Debian's
updates and Orchard's kernel.

## Keyboards

- **Touch keyboard**: on the console from boot, at the bottom of the screen; the console
  shrinks to fit above it and it turns with the screen. Its own hide key (the keyboard symbol at the end of
  its bottom row) leaves a small tab at the bottom edge; tap the tab to bring it back. The same
  on every device, no hardware button (`sudo orchard-keyboard` does the same from a shell). It is
  Orchard's ([docs/keyboards.md](https://github.com/OrchardLinux/orchard/blob/main/docs/keyboards.md)),
  postmarketOS's buffyboard, and comes with the kernel package. It stays away from a desktop:
  where a display manager is enabled it does not start.
- **Bluetooth keyboard**: `sudo orchard-pair` scans, lists the keyboards found, pairs the one
  you pick (type the code it shows on the keyboard, then Enter) and trusts it, so it connects
  again on every boot. Debian's BlueZ starts once the kernel finds a controller;
  `bluetoothctl` is there for anything else. Which boards' Bluetooth works: Orchard's device
  data, which the installer shows.
- **USB keyboard**: through Apple's Lightning to USB Camera Adapter (or a USB-C adapter), on
  boards whose USB host works. A plain USB-C-to-Lightning cable cannot power one.

## Build it

Put orchard's launcher on your PATH once (see its
[README](https://github.com/OrchardLinux/orchard#develop)), then, in this checkout:

```sh
orchard build        # the base and artwork if they changed, then a release in out/releases/dev-DATE-TIME, audited
orchard build --platform apple-armv7   # the same for the 32-bit boards: the armhf root
orchard install      # install the last build
ORCHARD_REF=main bash ci/dependencies   # once: orchard's producers and the test tools in .venv/
.venv/bin/python -m unittest discover -s tests
```

The base needs a native ARM64 Podman environment that can run a privileged container
(macOS: `podman machine` on Apple silicon). The armhf base is built there too: where the CPU
has no AArch32 (Apple silicon), its maintainer scripts run under qemu-arm, which the recipe
registers in the container's own binfmt_misc and removes again. `orchard build --explain` prints what a build
ran. A build checks the release, but that is not a test on hardware.

## How it is made

| Path | What it is |
| --- | --- |
| `orchard.toml` | makes this checkout an Orchard distribution: its name (`debian`, the distro its releases record), its build entry, and the parts of orchard it takes (none) |
| `tools/build.py` | the entry `orchard build` runs: the base when its files changed, then the release and its audit |
| `boot/` | the boot artwork: Debian's swirl as the boot splash and the install logo |
| `base/` | `Containerfile` (the digest-pinned Debian image) and `install-base` (the mmdebstrap recipe run in it, for arm64 or armhf) |
| `build_base.py` | builds the base: in a privileged Podman container locally, natively as root in CI |
| `overlay/` | the files added to Debian: systemd units, sshd's keys-only settings, the USB network, the helpers |
| `keys/` | the public key of Orchard's apt repository |
| `build.py` | assembles the release: the root, its block image, `release.toml` and the index |
| `audit.py` | checks the release it built |
| `snapshot.py` | finds the orchard snapshot and runs its producers as commands |
| `ci/dependencies` | the orchard that CI uses (its producers) |
| `tests/` | the tests, run against orchard `main` |

The build imports none of orchard's Python. It runs orchard's producers as commands
from an orchard snapshot (orchard's
[distribution contract](https://github.com/OrchardLinux/orchard/blob/main/docs/distribution-contract.md)).
`orchard build` passes its own snapshot; this is what `tools/build.py` runs with it:

```sh
python3 build_base.py --output out/base/base.tar.gz
python3 boot/build-artwork.py --output out/artwork
python3 build.py --base out/base/base.tar.gz --base-receipt out/base/base.tar.gz.json \
  --artwork out/artwork --orchard "$ORCHARD" --version VERSION --output out/releases/VERSION
python3 audit.py out/releases/VERSION --orchard "$ORCHARD"
```

1. **Base.** `build_base.py` runs `base/install-base` in the pinned Debian image. That
   script installs mmdebstrap and builds trixie for arm64, or armhf (`--arch armv7`), from
   Debian's signed mirrors into `/debroot`. The image is arm64 for both. An armhf root's
   maintainer scripts run on the CPU's AArch32 where it has one; otherwise the recipe
   registers qemu-arm in binfmt_misc with the F flag (as OrchardLinux/packages'
   `ci/container` does) under its own name, and removes that entry when it is done. The result has no kernel, no SSH host keys and an empty machine ID,
   and it has the user `tablet`. mmdebstrap mounts only a fresh `/proc` in that root,
   never a bind of the outside one. Package versions are recorded in
   `/etc/debian-packages.lock`. The base is kept in `out/components/` and rebuilt only
   when its files change.
2. **Artwork.** `boot/build-artwork.py` renders the swirl (`boot/artwork/`) into the boot
   splash and m1n1's logo. It needs `rsvg-convert`, and is kept in `out/components/` like
   the base.
3. **Release.** `build.py` puts the base, `overlay/`, the splash and Orchard's apt source
   and key into one root archive. It makes that archive the block image the installer writes
   (`orchard.image.root_image`), then writes `release.toml` and the `index.toml` that
   pins it. `release.toml` holds the root, `base = "dpkg"`, `default_root = "/debian"`,
   the account and, for arm64, the logo (`logo.bin`, beside it).
4. **Audit.** `audit.py` reads the root without extracting it on the host. It checks
   what every boot and the install need: systemd, the USB serial console, SSH, the USB
   network, Orchard's apt source and key, the one user in `sudo`, the splash and the logo,
   no kernel and no private state; and that every ELF file and package is of the root's
   architecture. It audits both roots alike.

## Start your own distribution

Click **Use this template** on GitHub, or copy this repository. Give `orchard.toml` a
new `name`, then change `base/install-base` and `overlay/`. Keep what every Orchard
system needs, which the audit checks:
- the kernel package's way in (here `dpkg` and the commands of `boot-entries`);
- Orchard's package repository and its key;
- a login on the USB serial console, SSH, and the USB network;
- the ready file the installer waits for.

Orchard's [distribution contract](https://github.com/OrchardLinux/orchard/blob/main/docs/distribution-contract.md)
says what a release must contain. The other standard distributions are
[Minimal Alpine](https://github.com/OrchardLinux/alpine) and
[Omarchy A](https://github.com/OrchardLinux/omarchy-a).

## Releases

`.github/workflows/tests.yml` runs the tests on pull requests and `main`.
`.github/workflows/release.yml` builds a release for every tag `vX.Y.Z` and for manual
dispatches:
- both bases, arm64 and armhf, are built natively on Linux ARM64 (`skopeo`/`umoci` and a
  chroot, the same recipe as locally; armhf under qemu-arm where the runner has no AArch32);
- then both roots' releases are built, audited and published together with
  `orchard.image.publish`: one tag, an index that pins `[release]` (arm64) and
  `[releases.armv7]` (`release-armv7.toml`, `root-armv7.blocks.zst`);
- every asset is attested, and the attestation bundle `debian-build.sigstore.jsonl`
  is kept beside the assets;
- a tag makes a **draft** release titled "Debian X.Y.Z".

Publishing needs an orchard whose `orchard.image.publish` takes `--repository` and
`--distro debian`.

## License

See [LICENSE](LICENSE) and [NOTICE](NOTICE). Debian is a registered trademark of
Software in the Public Interest, Inc.; this is not an official Debian release, and no
endorsement is implied. The boot artwork is the Debian Open Use Logo (LGPL-3.0-or-later or
CC-BY-SA-3.0), see `boot/artwork/source.json`.
