# SPDX-License-Identifier: GPL-2.0-or-later
# Pinned inputs of the sandbox image (build.sh), sourced. Debian itself is the
# unkernel checkout's (guest/distro/debian/pins.sh); this is what the sandbox
# adds on top. SANDBOX_VERSION is the image's version for `guest/build.sh list`.
SANDBOX_VERSION=0.1.0

# Debian packages from the same snapshot as the Debian image: what the model
# has without installing anything. At run time the guest can add more with
# apt, pip and npm through the read-only package proxy (pkgproxy/), but every
# install costs time in the emulated CPU, so common tools belong here. Each
# package must have a command checked in SANDBOX_CHECK_BINS (build.sh) or be
# a library of one that does.
SANDBOX_DEBIAN_PACKAGES="python3 python3-numpy python3-pip python3-venv git ripgrep fd-find jq file bc sqlite3 tree patch make"

# Commands that must be in /usr/bin after the install.
SANDBOX_CHECK_BINS="python3 pip3 git rg fdfind jq file bc sqlite3 tree patch make"

# The official Node.js build for linux-arm64, with npm (Debian trixie ships
# Node 20, and its npm package pulls hundreds of node-* packages).
NODE_VERSION=24.23.0
NODE_TARBALL_NAME="node-v$NODE_VERSION-linux-arm64.tar.xz"
NODE_URL="https://nodejs.org/dist/v$NODE_VERSION/$NODE_TARBALL_NAME"
NODE_SHA256=2887a787e600588c0bac69748f8544b5627aff1e6957634225e6f59940297d7b
