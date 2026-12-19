FROM debian:bookworm-slim@sha256:e67eeead736ff7bbe258ef088bff683635c561b1fcfefad0806c1df4ab49ce0e

# Freeze Debian's signed package list at the base image date. The snapshot's
# freshness window has expired. Keep signature and package hash checks enabled.
RUN printf '%s\n' 'deb [check-valid-until=no signed-by=/usr/share/keyrings/debian-archive-keyring.gpg] http://snapshot.debian.org/archive/debian/20261123T000000Z/ bookworm main' \
        'deb [check-valid-until=no signed-by=/usr/share/keyrings/debian-archive-keyring.gpg] http://snapshot.debian.org/archive/debian-security/20261123T000000Z/ bookworm-security main' > /etc/apt/sources.list.d/ffmpeg.list \
    && printf '%s\n' 'Dir::Etc::sourcelist "sources.list.d/ffmpeg.list";' 'Dir::Etc::sourceparts "-";' 'Acquire::Retries "3";' > /etc/apt/apt.conf.d/99snapshot \
    && apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        clang-15 file gcc gcc-mingw-w64-x86-64-win32 libc6-dev make nasm perl pkg-config
