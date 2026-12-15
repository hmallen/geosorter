#!/bin/bash
# Build unmodified upstream sources for Windows x64 in the companion image.
set -euo pipefail
export LC_ALL=C TZ=UTC SOURCE_DATE_EPOCH=1782864000
umask 022
jobs=${JOBS:-4}
target=x86_64-w64-mingw32
prefix=/tmp/deps
export PKG_CONFIG_LIBDIR=$prefix/lib/pkgconfig
cd /tmp
mkdir -p "$prefix" /out/bin /out/config /out/notices
for package in /sources/*.tar.gz; do
    tar --no-same-owner -xzf "$package"
done

echo "Installing the NVIDIA API headers"
make -C nv-codec-headers-* PREFIX="$prefix" install

echo "Building zlib"
(
    cd zlib-*
    CHOST=$target ./configure --static --prefix="$prefix"
    make -j"$jobs" libz.a
    make install
)
echo "Building x264"
(
    cd x264-*
    ./configure --host="$target" --cross-prefix="$target-" --prefix="$prefix" \
        --enable-static --disable-cli --disable-opencl --disable-bashcompletion
    make -j"$jobs"
    make install
    cp x264_config.h /out/config/
)

echo "Building FFmpeg"
cd FFmpeg-*
./configure --target-os=mingw32 --arch=x86_64 --cross-prefix="$target-" \
    --pkg-config=pkg-config --pkg-config-flags=--static \
    --extra-cflags="-I$prefix/include" --extra-ldflags="-L$prefix/lib -static -Wl,--no-insert-timestamp" \
    --disable-autodetect --disable-shared --enable-static --disable-debug \
    --disable-doc --disable-ffplay --disable-network --disable-pthreads --enable-w32threads \
    --enable-gpl --enable-version3 --enable-libx264 --enable-zlib \
    --enable-ffnvcodec --enable-cuda-llvm --nvcc=clang-15 --enable-nvdec --enable-nvenc \
    --extra-version=geosorter || { tail -n 60 ffbuild/config.log; exit 1; }
make -j"$jobs" ffmpeg.exe ffprobe.exe
cp ffmpeg.exe ffprobe.exe /out/bin/
cp config.h config_components.h ffbuild/config.mak /out/config/
dpkg-query -W -f='${binary:Package}\t${Version}\n' > /out/config/toolchain.tsv
for exe in /out/bin/*.exe; do
    "$target-objdump" -p "$exe" | awk '/DLL Name:/{ print $3 }' | sort > "/out/config/$(basename "$exe").dlls"
done
for pkg in mingw-w64-x86-64-dev gcc-mingw-w64-x86-64-win32-runtime gcc-12-base; do
    cp "/usr/share/doc/$pkg/copyright" "/out/notices/$pkg.txt"
done
cd /out
sha256sum bin/*.exe
