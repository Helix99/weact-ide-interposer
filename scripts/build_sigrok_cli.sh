#!/usr/bin/env bash
# Build a sigrok-cli that can drive the WeAct Logic Analyzer V2 (Linux).
#
# WeAct publish a modified libsigrok (with the analyser's driver) and libsigrokdecode, plus a GUI, but no command-line
# program. This script builds their two libraries, without the GUI, then builds upstream sigrok-cli against them with the
# one small patch it needs (patches/sigrok-cli-weact-srd-api.patch). Both sources are pinned to the commits that were
# used on the bench.
#
#   scripts/build_sigrok_cli.sh [WORK_DIR]        default WORK_DIR: vendor/ in this repository
#
# The result is WORK_DIR/install/bin/sigrok-cli. The tools in tools/ find it by themselves when WORK_DIR is the default;
# otherwise set SIGROK_CLI to its path. Nothing is installed system-wide and sudo is not used.
#
# Debian/Ubuntu packages needed:
#   sudo apt install git build-essential cmake pkg-config autoconf automake libtool \
#        libglib2.0-dev libusb-1.0-0-dev libzip-dev python3-dev
set -euo pipefail

WEACT_URL=${WEACT_URL:-https://github.com/WeActStudio/WeActStudio.U3LogicAnalyzer.git}
WEACT_COMMIT=${WEACT_COMMIT:-41b25643a928383f1925b030c3dfbbfa6fa44aa4}
CLI_URL=${CLI_URL:-https://github.com/sigrokproject/sigrok-cli.git}
CLI_COMMIT=${CLI_COMMIT:-f44dd91}

here=$(cd "$(dirname "$0")/.." && pwd)
work=${1:-$here/vendor}
mkdir -p "$work"
work=$(cd "$work" && pwd)
prefix=$work/install
patch_file=$here/patches/sigrok-cli-weact-srd-api.patch
jobs=$(nproc 2>/dev/null || echo 2)

for tool in git cmake pkg-config autoreconf make cc; do
    command -v "$tool" >/dev/null || { echo "missing: $tool (see the package list at the top of $0)" >&2; exit 1; }
done
for lib in glib-2.0 libusb-1.0 libzip; do
    pkg-config --exists "$lib" || { echo "missing development package: $lib (see the package list at the top of $0)" >&2; exit 1; }
done

fetch() {   # URL COMMIT DIR
    [ -d "$3/.git" ] || git clone "$1" "$3"
    git -C "$3" cat-file -e "$2^{commit}" 2>/dev/null || git -C "$3" fetch origin
    git -C "$3" checkout --quiet --force "$2"
}

echo "== sources"
fetch "$WEACT_URL" "$WEACT_COMMIT" "$work/U3LogicAnalyzer"
fetch "$CLI_URL" "$CLI_COMMIT" "$work/sigrok-cli"
git -C "$work/sigrok-cli" apply "$patch_file"

for lib in libsigrok libsigrokdecode; do
    echo "== $lib"
    cmake -S "$work/U3LogicAnalyzer/$lib" -B "$work/build/$lib" -DCMAKE_INSTALL_PREFIX="$prefix" \
        -DCMAKE_INSTALL_LIBDIR=lib -DCMAKE_BUILD_TYPE=Release -DDISABLE_WERROR=ON
    cmake --build "$work/build/$lib" -j"$jobs"
    cmake --install "$work/build/$lib"
done

echo "== sigrok-cli"
(cd "$work/sigrok-cli" && ./autogen.sh)
mkdir -p "$work/build/sigrok-cli"
cd "$work/build/sigrok-cli"
# The run path lets this sigrok-cli find WeAct's libraries without LD_LIBRARY_PATH, and without disturbing a system sigrok.
PKG_CONFIG_PATH="$prefix/lib/pkgconfig${PKG_CONFIG_PATH:+:$PKG_CONFIG_PATH}" LDFLAGS="-Wl,-rpath,$prefix/lib" \
    "$work/sigrok-cli/configure" --prefix="$prefix"
make -j"$jobs"
make install

echo
"$prefix/bin/sigrok-cli" --version | sed -n 1,4p
# Many of WeAct's protocol decoders print "Failed to load decoder" here. That does not affect capturing (docs/SOFTWARE.md).
supported=$("$prefix/bin/sigrok-cli" --list-supported 2>/dev/null)
if [[ $supported == *wch-ch32h417-libusb* ]]; then
    echo "OK: $prefix/bin/sigrok-cli has the wch-ch32h417-libusb driver."
else
    echo "The build finished but the wch-ch32h417-libusb driver is missing: was libusb-1.0 found?" >&2
    exit 1
fi
if [ "$(uname -s)" = Linux ] && ! ls /etc/udev/rules.d/*weact* >/dev/null 2>&1; then
    echo "To use the analyser without root, install WeAct's udev rule once, then replug the analyser:"
    echo "  sudo cp $work/U3LogicAnalyzer/99-weact-ch32h417.rules /etc/udev/rules.d/ && sudo udevadm control --reload-rules"
fi
