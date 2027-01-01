#!/usr/bin/env bash
# Runs inside a distro container (see build-camera-payload.sh): patches TigerVNC
# 1.16.2 with ReRDP's camera fix and builds Xvnc + vncviewer with the distro's
# own GPU stack (DRI3/GLX), matching what the packaged tigervnc provides.
set -euo pipefail
DISTRO="${1:?distro}"; CACHE="${2:?cache}"; OUT="${3:?output}"
TAG=v1.16.2
PATCH=/work/src/rerdp/data/camera/tigervnc-1.16.2-rerdp.patch
BUILD=/tmp/build
SRC=$BUILD/tigervnc
XORG=$BUILD/xorg

case "$DISTRO" in
  fedora)
    dnf install -y -q gcc gcc-c++ cmake make autoconf automake libtool pkgconf-pkg-config \
      openssl-devel pam-devel zlib-devel pixman-devel libXfont2-devel libxcvt-devel \
      libxshmfence-devel libxkbfile-devel xorg-x11-xtrans-devel xorg-x11-util-macros \
      xorg-x11-server-source xorg-x11-font-utils systemd-devel libepoxy-devel \
      mesa-libGL-devel mesa-libEGL-devel mesa-libgbm-devel libdrm-devel libjpeg-turbo-devel \
      libXi-devel libXext-devel libXfixes-devel libXrender-devel \
      libXcursor-devel libXft-devel libXinerama-devel libXdamage-devel libXtst-devel \
      libxkbcommon-devel xkeyboard-config freetype-devel fontconfig-devel libpng-devel \
      patch tar gzip git findutils curl >/dev/null
    xor=share
    ;;
  debian)
    apt-get update -qq
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq build-essential cmake make autoconf \
      automake libtool pkg-config libssl-dev libpam0g-dev zlib1g-dev libpixman-1-dev \
      libxfont-dev libxcvt-dev libxshmfence-dev libxkbfile-dev xutils-dev xfonts-utils \
      libsystemd-dev libepoxy-dev libgl-dev libegl-dev libglx-dev libopengl-dev mesa-common-dev libdrm-dev libjpeg-dev xtrans-dev \
      libgbm-dev \
      libxi-dev libxext-dev libxfixes-dev libxrender-dev libxcursor-dev \
      libxft-dev libxinerama-dev libxdamage-dev libxtst-dev libxkbcommon-dev xkb-data \
      libfreetype-dev libfontconfig-dev libpng-dev \
      xorg-server-source patch tar gzip git curl ca-certificates >/dev/null
    xor=debian
    ;;
  arch)
    pacman -Syu --noconfirm --noprogressbar >/dev/null
    pacman -S --noconfirm --noprogressbar base-devel cmake git openssl pam zlib pixman \
      libxfont2 libxcvt libxshmfence libxkbfile xorg-util-macros xorgproto xorg-font-util \
      xtrans xorg-server-src systemd-libs libepoxy mesa libdrm libjpeg-turbo \
      libxi libxext libxfixes libxrender libxcursor libxft libxinerama \
      libxdamage libxtst libxkbcommon xkeyboard-config freetype2 fontconfig libpng \
      patch tar gzip curl >/dev/null
    xor=arch
    ;;
  *) echo "unsupported distro: $DISTRO" >&2; exit 2 ;;
esac

rm -rf "$BUILD"; mkdir -p "$BUILD/xorg" "$OUT"

# Xorg server source, as the distro ships it.
case "$xor" in
  share) cp -a /usr/share/xorg-x11-server-source/. "$XORG"/ ;;
  arch)  cp -a /usr/src/xorg-server/. "$XORG"/ ;;
  debian)
    tarball=$(ls /usr/src/xorg-server*.tar.* 2>/dev/null | head -1 || true)
    [ -n "$tarball" ] || { echo "no xorg-server source tarball" >&2; exit 3; }
    tar -xf "$tarball" -C "$XORG" --strip-components=1
    ;;
esac

# FLTK 1.3 is what TigerVNC 1.16 is written for; distros now ship 1.4.
FLTK_VERSION=1.3.11
if [ ! -f "$CACHE/fltk-$FLTK_VERSION/CMakeLists.txt" ]; then
  curl -fsSL -o "$CACHE/fltk-$FLTK_VERSION.tgz" \
    "https://github.com/fltk/fltk/releases/download/release-$FLTK_VERSION/fltk-$FLTK_VERSION-source.tar.gz"
  tar -xzf "$CACHE/fltk-$FLTK_VERSION.tgz" -C "$CACHE"
fi
cmake -S "$CACHE/fltk-$FLTK_VERSION" -B "$BUILD/fltk" -W no-dev \
  -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/opt/fltk \
  -DCMAKE_POSITION_INDEPENDENT_CODE=ON -DFLTK_BUILD_TEST=OFF \
  -DFLTK_BUILD_EXAMPLES=OFF -DFLTK_BUILD_GL=OFF >/dev/null
cmake --build "$BUILD/fltk" -j"$(nproc)" >/dev/null
cmake --install "$BUILD/fltk" >/dev/null

if [ -d "$CACHE/tigervnc-$TAG/.git" ]; then
  git -C "$CACHE/tigervnc-$TAG" fetch -q --depth 1 origin "refs/tags/$TAG" || true
else
  git clone -q --depth 1 --branch "$TAG" https://github.com/TigerVNC/tigervnc.git "$CACHE/tigervnc-$TAG"
fi
cp -a "$CACHE/tigervnc-$TAG" "$SRC"
cd "$SRC"
patch -p1 --batch -i "$PATCH"

# The same sequence the distro packaging uses to glue Xvnc onto the server source.
cd "$SRC/unix/xserver"
cp -a "$XORG"/. .
patch -Np1 --batch -i ../xserver21.patch
autoreconf -fiv >/dev/null

cd "$SRC"
cmake -S . -B build -W no-dev \
  -DCMAKE_BUILD_TYPE=Release -DCMAKE_PREFIX_PATH=/opt/fltk \
  -DCMAKE_CXX_STANDARD_LIBRARIES="-lpng -ljpeg -lz" \
  -DCMAKE_C_STANDARD_LIBRARIES="-lpng -ljpeg -lz" \
  -DBUILD_VIEWER=ON -DBUILD_JAVA=OFF \
  -DENABLE_GNUTLS=OFF -DENABLE_NETTLE=OFF -DENABLE_H264=OFF -DENABLE_NLS=OFF \
  -DENABLE_PWQUALITY=OFF -DENABLE_WAYLAND=OFF >/dev/null
cmake --build build --target vncviewer unixcommon rfb -j"$(nproc)" >/dev/null

cd "$SRC/unix/xserver"
./configure --disable-config-hal --disable-config-udev --disable-devel-docs --disable-dri \
  --disable-kdrive --disable-selective-werror --disable-static --disable-unit-tests \
  --disable-xephyr --disable-xnest --disable-xorg --disable-xvfb --disable-xwin \
  --enable-dri2 --enable-dri3 --enable-glx --prefix=/usr --with-pic --without-dtrace \
  >/dev/null
make -j"$(nproc)" TIGERVNC_SRCDIR="$SRC" TIGERVNC_BUILDDIR="$SRC/build" >/dev/null

cp "$SRC/build/vncviewer/vncviewer" "$OUT/vncviewer"
cp hw/vnc/Xvnc "$OUT/Xvnc"
strip "$OUT/vncviewer" "$OUT/Xvnc"
xvnc_help=$("$OUT/Xvnc" -help 2>&1 || true)
case "$xvnc_help" in *RelativePointer*) ;; *) echo "Xvnc is missing the camera option" >&2; exit 4 ;; esac
viewer_help=$("$OUT/vncviewer" -help 2>&1 || true)
case "$viewer_help" in *TigerVNC*) ;; *) echo "vncviewer does not start" >&2; exit 5 ;; esac
echo "built $DISTRO payload"
