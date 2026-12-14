# Debian's boot artwork

The device shows Debian's swirl, the Debian Open Use Logo, twice: while the system
installs and every time it starts. Orchard supplies the kernel, the boot chain and m1n1;
this directory supplies only the picture, as data for orchard's m1n1.

## Artwork

`artwork/upstream-openlogo-nd.svg` is the Open Use Logo without the "Debian" label,
exactly as https://www.debian.org/logos/ serves it; `artwork/source.json` records its URL,
sha256, license and what was changed. `artwork/debian-mark.svg` is that swirl, its paths
and Debian red `#A80030` unchanged, centred in a square canvas for display on black.

The Debian Open Use Logo is Copyright (c) 1999 Software in the Public Interest, Inc., and
released under the GNU LGPL version 3 or later or, at your option, CC-BY-SA 3.0 Unported.
Debian is a registered trademark of Software in the Public Interest, Inc.; this is not an
official Debian release, and no endorsement is implied. The restricted-use Debian logo is
not used.

## What is made from it

`build-artwork.py --output DIR` makes two files, the mark centred on black:

- `DIR/splash`: orchard's boot splash (orchard `docs/boot-contract.md`, Splash), at the
  size in `artwork/presentation.json` (400 pixels). The root carries it as
  `/usr/share/orchard/splash`; orchard's `boot-entries` copies it beside each boot entry,
  and m1n1 paints it when the entry starts, before the kernel.
- `DIR/logo.bin`: m1n1's custom logo (`m1n1_logo_256128`: RGBA on black, 256×256 then
  128×128). `build.py` puts it in the 64-bit release as its `logo`; the installer hands it
  to orchard's m1n1, which shows it while the system installs. The 32-bit (armhf) release has
  no logo (orchard `docs/distribution-contract.md`, 32-bit roots); its root carries the
  splash all the same.

`generate-logo.py` renders the mark with `rsvg-convert` (the only tool it needs) and
flattens it on black; `splash.py` writes the splash format. `tools/build.py` (the
`orchard build` entry) builds the artwork as a component kept in `out/components/artwork/`,
rebuilt only when these files change.

## Clearing the splash

The splash stays until the system draws over it. `orchard-splash.service` runs
`orchard-clear-splash` (black, within the framebuffer it finds) and then
`orchard-console` on tty1, once the system is up.
