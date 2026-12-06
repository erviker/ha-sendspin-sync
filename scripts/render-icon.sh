#!/usr/bin/env bash
# Render assets/brand/icon.svg to the integration's brand/ folder
# (256 and 512 px, transparent, lossless optimised). Needs nix.
set -euo pipefail
cd "$(dirname "$0")/.."
src=assets/brand/icon.svg
out=custom_components/sendspin_sync/brand
exec nix shell nixpkgs#librsvg nixpkgs#oxipng -c sh -euc "
  rsvg-convert -w 256 -h 256 $src -o $out/icon.png
  rsvg-convert -w 512 -h 512 $src -o $out/icon@2x.png
  oxipng -o max --strip all --interlace 1 $out/icon.png $out/icon@2x.png
"
