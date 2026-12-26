#!/bin/sh
# Builds mpv 0.42 with Lua into <dir> (CI; also a sandbox): ./tools/build-mpv.sh <dir>, then <dir>/bin goes on PATH.
# Ubuntu's mpv is older and conda-forge's has no Lua, so it is built here against conda-forge's libraries (0.42 needs a
# newer libplacebo than Ubuntu has). Needs meson, ninja, gcc, pkg-config, curl.
set -eu
version=0.42.0
sha256=bcfebbfa2b65a6d88dc97ea18117831072373e38b5785a2afb874ed4df5070dd
dir=$(mkdir -p "$1" && cd "$1" && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd "$work"
curl -sSfL https://conda.anaconda.org/conda-forge/linux-64/micromamba-2.10.0-0.tar.bz2 | tar xj bin/micromamba
MAMBA_ROOT_PREFIX="$work/root" bin/micromamba create -y -q -p "$dir/env" -c conda-forge --override-channels mpv=0.42 luajit
curl -sSfL "https://codeload.github.com/mpv-player/mpv/tar.gz/refs/tags/v$version" -o mpv.tar.gz
echo "$sha256  mpv.tar.gz" | sha256sum -c -
tar xzf mpv.tar.gz
cd "mpv-$version"
PKG_CONFIG_PATH="$dir/env/lib/pkgconfig" LDFLAGS="-Wl,-rpath,$dir/env/lib -L$dir/env/lib -Wl,--no-as-needed -liconv" \
    meson setup build -Dlua=luajit -Dvulkan=disabled -Dvapoursynth=disabled -Dlibmpv=false
ninja -C build
mkdir -p "$dir/bin"
cp build/mpv "$dir/bin/mpv"
"$dir/bin/mpv" -v --no-config --idle=once /dev/null | grep -q 'enabled features.* iconv .* luajit '
