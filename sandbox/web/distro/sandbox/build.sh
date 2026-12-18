#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
# The sandbox distro image: vendor/build/distro/sandbox.erofs. It is unkernel's
# Debian image (guest/distro/debian/build.sh, built first, unchanged) plus:
#
#   Debian packages   pins.sh (python3, pip, git, ripgrep, jq, ...), from the
#                     Debian image's pinned snapshot, installed by the image's
#                     own apt in a boot on the base bundle, as the Debian
#                     build does it
#   /usr/local        the official Node.js build for linux-arm64, with npm
#   rootfs/           pip and npm on plain http:// registry URLs
#                     (/etc/pip.conf, /usr/local/etc/npmrc, ~/.npmrc), which
#                     the site's package proxy answers (the page installs
#                     its CA for HTTPS at boot)
#
# Run it as `guest/build.sh distro sandbox` from an unkernel checkout that has
# this directory at guest/distro/sandbox. It needs the base bundle
# ($base_bundle, e.g. KW_BASE_OUT=<dir with a release's unkernel.wasm>) and node.
set -euo pipefail

. "$(dirname "$0")/../../lib/env.sh"   # root, build, guest, dl, base_bundle, fetch_verified
. "$guest/lib/stage.sh"                # install_user's user_owner
. "$guest/lib/image.sh"                # distro_images, distro_out
. "$guest/distro/debian/pins.sh"       # DEBIAN_*
. "$guest/distro/sandbox/pins.sh"      # SANDBOX_*
umask 022
here="$guest/distro/sandbox"
kernel="$base_bundle"
[ -f "$kernel" ] && command -v node >/dev/null ||
	{ echo "sandbox: needs $kernel (KW_BASE_OUT) and node" >&2; exit 1; }

# --- Debian, as unkernel builds it ---------------------------------------------
KW_DISTRO=debian KW_DISTRO_DIR="$guest/distro/debian" "$guest/distro/debian/build.sh"
DEBIAN_TARBALL="${DEBIAN_TARBALL:-$dl/$DEBIAN_TARBALL_NAME}"
[ -f "$DEBIAN_TARBALL" ] && [ -x "$distro_out/debian-root/usr/bin/sudo" ] ||
	{ echo "sandbox: the Debian build left no $DEBIAN_TARBALL or no complete debian-root (sudo missing)" >&2; exit 1; }
stage="$distro_out/sandbox-root"
rm -rf "$stage"
cp -a "$distro_out/debian-root" "$stage"
echo sandbox > "$stage/usr/lib/kw-distro"
mktree_opts=(--keep-mtime var/lib/apt/lists)

# --- Debian packages ---------------------------------------------------------------
# Two boots, as in the Debian build: apt names the .deb files (--print-uris),
# the host fetches them from snapshot.debian.org checked against the baked
# lists' SHA-256, and a second boot installs them with --no-download. What that
# changed comes out as a tar.
gen=sandbox-aptgen
genimage() { (KW_DISTRO_FORMATS=erofs KW_EROFS_COMPRESS=none KW_DISTRO_HINT=0 distro_images "$gen" "$stage" "$DEBIAN_TARBALL" "sandbox-$SANDBOX_VERSION" "${mktree_opts[@]}") >/dev/null; }
genimage
node "$guest/tools/vm-run.ts" "$kernel" "$distro_out/$gen.erofs" --timeout 300 --get /tmp/kw-uris="$distro_out/$gen.uris" \
	"set -e; apt-get install -qq --print-uris --no-install-recommends $SANDBOX_DEBIAN_PACKAGES > /tmp/kw-uris" ||
	{ echo "sandbox: apt-get --print-uris in the image failed" >&2; exit 1; }
sums="$distro_out/$gen.sums"
while read -r archive suite path sum mtime; do
	case $path in *Packages.xz) ;; *) continue ;; esac
	xz -dc "$dl/debian-lists/$DEBIAN_LISTS_SNAPSHOT/$archive/$suite/$path" |
		awk -v a="$archive" '/^Filename: / { f = $2 } /^SHA256: / { s = $2 } /^$/ { if (f != "") print a, f, s; f = "" }'
done <<< "$DEBIAN_LISTS" > "$sums"
archives="$stage/kw-debs"
mkdir "$archives"
while read -r url name _; do
	url=${url//\'/}
	rest=${url#http://deb.debian.org/}
	archive=${rest%%/*}
	path=${rest#*/}
	path=${path//%/\\x}; printf -v path '%b' "$path"
	sum=$(awk -v a="$archive" -v p="$path" '$1 == a && $2 == p { print $3; exit }' "$sums")
	[ -n "$sum" ] || { echo "sandbox: $url is in none of the baked package lists" >&2; exit 1; }
	file="$dl/debian-pool/$archive/$path"
	fetch_verified "https://snapshot.debian.org/archive/$archive/$DEBIAN_LISTS_SNAPSHOT/$path" "$file" "$sum"
	cp "$file" "$archives/$name"
done < "$distro_out/$gen.uris"
echo "sandbox: installing $SANDBOX_DEBIAN_PACKAGES ($(wc -l < "$distro_out/$gen.uris") packages) in the image" >&2
genimage
u=/run/kw-lower/kw/tmp/upper
node "$guest/tools/vm-run.ts" "$kernel" "$distro_out/$gen.erofs" --timeout 1800 \
	--get /tmp/kw-pkgs.tar="$distro_out/$gen.pkgs.tar" --get /tmp/kw-gone="$distro_out/$gen.gone" "
	set -e
	[ -d $u ]
	touch /tmp/kw-stamp
	apt-get install -y -q --no-download --no-install-recommends -o Dir::Cache::Archives=/kw-debs/ \
		$SANDBOX_DEBIAN_PACKAGES > /tmp/kw-log 2>&1 ||
		{ cat /tmp/kw-log; exit 1; }
	[ \"\$(dpkg-query -W -f '\${db:Status-Abbrev}\n' $SANDBOX_DEBIAN_PACKAGES | sort -u)\" = 'ii ' ]
	cd $u
	find . -mindepth 1 -cnewer /tmp/kw-stamp -type c | sort > /tmp/kw-gone
	find . -mindepth 1 -cnewer /tmp/kw-stamp ! -type c ! -path './var/log/*' \\
		! -path ./var/cache/ldconfig/aux-cache ! -path ./var/lib/dbus/machine-id ! -path './var/cache/apt/*' ! -path './kw-debs*' | sort > /tmp/kw-list
	tar -cf /tmp/kw-pkgs.tar --no-recursion --numeric-owner -T /tmp/kw-list" ||
	{ echo "sandbox: installing $SANDBOX_DEBIAN_PACKAGES in the image failed" >&2; exit 1; }
rm -rf "$archives"
while read -r p; do rm -rf "${stage:?}/${p#./}"; done < "$distro_out/$gen.gone"
tar -xpf "$distro_out/$gen.pkgs.tar" -C "$stage" --no-same-owner
rm -f "$distro_out/$gen".{erofs,tar,id,uris,sums,pkgs.tar,gone}
for b in $SANDBOX_CHECK_BINS; do
	[ -x "$stage/usr/bin/$b" ] || { echo "sandbox: /usr/bin/$b missing after the install" >&2; exit 1; }
done

# --- Node.js and npm -----------------------------------------------------------------
fetch_verified "$NODE_URL" "$dl/$NODE_TARBALL_NAME" "$NODE_SHA256"
tar -xJf "$dl/$NODE_TARBALL_NAME" -C "$stage/usr/local" --strip-components=1 --no-same-owner \
	--exclude='node-v*/include' --exclude='node-v*/CHANGELOG.md' --exclude='node-v*/README.md' \
	--exclude='node-v*/share/doc' --exclude='node-v*/share/man'
[ -x "$stage/usr/local/bin/node" ] && [ -e "$stage/usr/local/bin/npm" ] ||
	{ echo "sandbox: node or npm missing in /usr/local/bin" >&2; exit 1; }

# --- the user's files ----------------------------------------------------------------
# ~/work is where the tool runs commands (owned by the user via user_owner).
cp -a "$here/rootfs/." "$stage/"
mkdir -p "$stage/home/user/work"

# --- the image -------------------------------------------------------------------------
# Laid out for its boot with the Debian image's recorded boot and warm sets,
# unless this directory has its own (KW_DISTRO_TRACE=1 records them here).
if [ "${KW_DISTRO_TRACE:-0}" != 1 ] && [ ! -f "$here/boot-files" ]; then
	KW_DISTRO_DIR="$guest/distro/debian"
fi
KW_WARM_SCRIPT='apt-cache show bash >/dev/null; apt-cache policy >/dev/null; dpkg -l >/dev/null'
KW_WARM_EXCLUDE='var/lib/apt/lists/* var/cache/apt/*.bin'
KW_WARM_FILES='usr/lib/apt/methods/http usr/bin/dpkg-deb usr/bin/dpkg-split'
distro_images sandbox "$stage" "$DEBIAN_TARBALL" "sandbox-$SANDBOX_VERSION" "${mktree_opts[@]}" "${user_owner[@]}"

# A last boot: the tools start for the user, as the Open WebUI tool runs them.
for fmt in $KW_DISTRO_FORMATS; do
	node "$guest/tools/vm-run.ts" "$kernel" "$distro_out/sandbox.$fmt" --timeout 900 '
		set -e
		[ -d /home/user/work ] && [ "$(stat -c %U /home/user/work)" = user ]
		[ "$(stat -c %U /home/user/.npmrc)" = user ]
		su user -c "bash -lc \"cd ~/work && python3 -c \\\"import numpy, sqlite3; print(numpy.__version__)\\\" && git --version && rg --version | head -1 && jq --version && node --version && npm --version && pip3 --version && npm config get registry && pip3 config list\""' ||
		{ echo "sandbox: the tools do not start in sandbox.$fmt" >&2; exit 1; }
done
