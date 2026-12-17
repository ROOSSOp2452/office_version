#!/bin/sh
set -eu
GCC_VERSION="$(x86_64-w64-mingw32-gcc -dumpfullversion)"
GCC_PACKAGE="$(dpkg-query -W -f='${Version}' gcc-mingw-w64-x86-64-win32)"
GXX_PACKAGE="$(dpkg-query -W -f='${Version}' g++-mingw-w64-x86-64-win32)"

echo "MinGW compiler version: $GCC_VERSION"
echo "MinGW GCC package: $GCC_PACKAGE"
echo "MinGW G++ package: $GXX_PACKAGE"

if [ "$GCC_VERSION" != "13-win32" ] ||
   [ "$GCC_PACKAGE" != "13.2.0-6ubuntu1+26.1" ] ||
   [ "$GXX_PACKAGE" != "13.2.0-6ubuntu1+26.1" ]; then
    echo "ERROR: Unexpected MinGW toolchain version" >&2
    exit 1
fi

echo "MinGW toolchain validation passed"
mkdir -p /tmp/icu-source /tmp/icu-native /tmp/icu-windows /opt/icu-runtime
curl --fail --location --retry 3 https://github.com/unicode-org/icu/releases/download/release-74-2/icu4c-74_2-src.tgz -o /tmp/icu.tgz
echo '68db082212a96d6f53e35d60f47d38b962e9f9d207a74cfac78029ae8ff5e08c  /tmp/icu.tgz' | sha256sum -c -
tar -xzf /tmp/icu.tgz --strip-components=1 -C /tmp/icu-source
cd /tmp/icu-native
/tmp/icu-source/source/configure --disable-tests --disable-samples --disable-renaming --with-data-packaging=library --enable-shared --disable-static
make -j1
cd /tmp/icu-windows
CC=x86_64-w64-mingw32-gcc CXX=x86_64-w64-mingw32-g++ /tmp/icu-source/source/configure \
    --host=x86_64-w64-mingw32 --with-cross-build=/tmp/icu-native \
    --disable-tests --disable-samples --disable-renaming --with-data-packaging=library --enable-shared --disable-static
make -j1
# Copy from lib, never stubdata. Require a substantial full ICU data library.
for library in icuuc74.dll icudt74.dll icuin74.dll; do
    cp "lib/$library" /opt/icu-runtime/
done
test "$(stat -c %s /opt/icu-runtime/icudt74.dll)" -gt 10000000
for library in libgcc_s_seh-1.dll libstdc++-6.dll; do
    cp "$(x86_64-w64-mingw32-g++ -print-file-name="$library")" /opt/icu-runtime/
done
timeout -k 30s 180s xvfb-run -a wine 'C:\Python\python.exe' 'Z:\opt\toolchain\icu-forwarder.py'
wineserver -k
x86_64-w64-mingw32-gcc -shared -o /opt/icu-runtime/icuuc.dll /tmp/icu-forwarder.def
