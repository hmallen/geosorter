# Windows FFmpeg redistribution review

**December 15, 2026 · Engineering review · Distribution on hold**

| Build | Finding | Release decision |
| --- | --- | --- |
| Withdrawn [GeoSorter 0.2.2](https://github.com/hmallen/geosorter/tree/v0.2.2) | The installer and ZIP contain the same Gyan essentials build. Complete matching sources and build scripts were not found with the release. | The project removed the downloads on December 15. The source question remains open for existing copies. |
| GeoSorter 0.2.3 rehearsal | The replacement media tools, their notices and the complete source package reproduced byte for byte. Both application packages contain the reviewed files. | The technical source check passed for these hashes. This unsigned rehearsal came from a modified checkout. Repeat the checks on the clean candidate before [Windows acceptance](windows-preview-release.md#release-acceptance-record). |

This review covers the bundled FFmpeg programs. It does not certify legal
compliance, patent rights or unrelated dependencies. The optional untrunc
download is separate from these packages.

## Distribution approach

GeoSorter invokes [FFmpeg and FFprobe](../src/geosorter/derived.py) as
separate, replaceable command-line programs communicating through ordinary
files and process output. Neither package contained linked libav DLLs.
The engineering assessment treats the MIT application and the GPL tools as
independent works in an aggregate. Revisit that assessment if their integration
changes. The [GPLv3 text, sections 1, 5 and 6(d)](https://opensource.org/license/gpl-3.0)
covers the source definition, aggregation and network distribution.

For this project, distribute the matching machine-readable source ZIP on the
same release page as both application downloads, with equivalent access and
no extra charge. Include the source location in release notes and in the
installed notices. Retain the files, instructions and checksums for as long
as necessary. Verify access anonymously after publication and on any mirror.
A generic upstream tag omits the inputs and build scripts needed to reproduce
a particular linked build. See [FFmpeg's license guidance and patent discussion](https://ffmpeg.org/legal.html)
and [the 9.0.1 licensing file](https://github.com/FFmpeg/FFmpeg/blob/n9.0.1/LICENSE.md).
Obtain qualified advice on past distribution and any codec licensing issues
for the intended territories and use.

## Withdrawn 0.2.2

The project archived all five prerelease assets and verified their hashes
before removing the GitHub release. GitHub returned HTTP 404 for all five
download URLs afterward. The annotated tag still points to
[`a081c93`](https://github.com/hmallen/geosorter/commit/a081c930a16f0898f5b357d5c86658baefe3077b).

The prerelease included the ExifTool source. Its
manifest records a pending FFmpeg review. All 45 files in
`_internal/tools/ffmpeg/` match the [Gyan 9.0.1 Windows essentials archive](https://github.com/GyanD/codexffmpeg/releases/tag/9.0.1).
That includes FFplay, although the app never invokes it. The provider's
README identifies FFmpeg revision `bf1b838f2a`, lists 42 external library
entries and 13 hardware entries. Only 31 configure flags start with
`--enable-lib`. Those flags alone miss dependencies. The version list
does not establish the precise inputs for bzlib, lzma, zlib or the full
transitive closure. There is no verified set of provider build scripts,
patches and dependency sources in the published assets reviewed here.

| 0.2.2 evidence | SHA-256 |
| --- | --- |
| Installer | `cb9b67756b8f6029849db8ae1ee8555e5aeb37be07f3978feb0a501fedd6b053` |
| Application ZIP | `cf815b09d66807fb2fa5da56adbca34f57e36136bed9164134b6c86e6f3571d6` |
| Release manifest | `516ed279851af8f1f6c5c184953b945a82a285230a5358c0ec5aea1ccdf847d9` |
| Gyan essentials ZIP | `fec81ae03971d9dd4be3ebe02e263bd2ec1d789483f931bdba5f5715e65da2e9` |

The [provider's instructions](https://github.com/GyanD/codexffmpeg/issues/257#issuecomment-6688139649)
request an official sender and links to the project and organization.
Any request should identify the original Gyan archive and the hashes of
FFmpeg, FFprobe and FFplay. If materials arrive, match them against all three
binaries, check their licenses, retain the original package and publish
verified source with clear directions for existing recipients. Document
remediation and availability. The new source ZIP cannot cover the older
binaries, even though both use the same FFmpeg revision.

## What the 0.2.3 tools include

The [input manifest](../packaging/ffmpeg/sources.json) pins the four upstream
archives by SHA-256. The [recipe](../packaging/ffmpeg/build.sh) applies no
patches. Both programs report `9.0.1-geosorter` and GPL version 3 or later.
The generated configuration confirms GPLv3 is enabled and nonfree components
are disabled. Automatic library detection, networking and FFplay are disabled.

| Input | Role and licensing evidence |
| --- | --- |
| [FFmpeg 9.0.1](https://github.com/FFmpeg/FFmpeg/tree/bf1b838f2ab88b4f8fd83443325c782ea0e0f7fa) | Native H.264, HEVC and AAC decoding, AAC encoding, JPEG posters and CUDA filters. The archive includes the original license files and credits. |
| [VideoLAN x264 core 165](https://code.videolan.org/videolan/x264/-/tree/b35605ace3ddf7c1a5d67a2eb553f034aef41d55) | Static CPU H.264 encoder. The original x264.h permits GPL version 2 or later. The tools use GPL version 3 or later. Includes COPYING, authors and header terms. |
| [zlib 1.4](https://github.com/madler/zlib/releases/tag/v1.4) | Static compression library under the zlib license. Includes the upstream license. |
| [nv-codec-headers 13.0.19.0](https://github.com/FFmpeg/nv-codec-headers/releases/tag/n13.0.19.0) | Five MIT-licensed interface headers. All five notices are included. Clang builds FFmpeg's CUDA kernels. NVIDIA drivers are loaded on capable systems. No proprietary driver or separate CUDA toolkit ships with the tools. |

The [Dockerfile](../packaging/ffmpeg/Dockerfile) fixes the Debian image
digest and signed package snapshot. The source ZIP records exact compiler
and package versions, MinGW-w64 and GCC runtime notices and the runtime
exception. The linker flags in `config/config.mak` include MinGW system
import libraries, math support and GCC libatomic. The GCC runtime notice
explicitly includes libatomic. The review treats standard toolchain utilities
and Windows system components separately under GPLv3 section 1.
Both PE import lists contained
only AVICAP32, GDI32, KERNEL32, OLEAUT32, SHELL32, SHLWAPI, USER32, bcrypt,
msvcrt and ole32. Import tables alone cannot identify static dependencies
or runtime-loaded drivers. The build recipe and generated configurations
were checked as well.

The [standalone source ZIP instructions](../packaging/ffmpeg/README.md)
cover rebuilding and replacing both programs. The ZIP contains 32 files
plus `inventory.json`. These include original archives, editable scripts,
the installer recipe, license texts, configuration, compiler package
versions and DLL lists. Its inventory binds all 19 runtime files to their
hashes. The [third-party notices](../packaging/THIRD_PARTY_NOTICES.md)
and [release notes](../packaging/RELEASE_NOTES.md) name the source asset.

## Verification and limits

- Built for Windows x64 on Linux under WSL. Independent compilations using
  different job counts matched. Extracting just the source ZIP and rebuilding
  offline with the cached Docker toolchain reproduced **both** ZIPs exactly.
  The first toolchain build requires access to the pinned image and Debian
  snapshot. The internal runtime ZIP is a packaging input.
- Read both Inno Setup installers as archives with the
  [inno 0.7.6 reader](https://crates.io/crates/inno/0.7.6) and compared the
  decompressed payloads against the corresponding ZIPs by relative path,
  length and SHA-256. All 2,839 files in 0.2.2 and 2,813 in 0.2.3 matched.
  Neither installer ran. The upgrade code targets only the known 0.2.2
  FFplay hash. Actual replacement, uninstall behavior and handling of
  running processes require a Windows test.
- On Windows 11 x64 build 22631, the [packaged check](../packaging/check_windows_bundle.py)
  launched the extracted ZIP twice with only System32 on the app's PATH.
  It exercised a real schema 7 fixture, migration backup, annotation retention,
  explicit import, GPS tracks, H.264 and HEVC playback, byte ranges,
  canceled transfers, quit, reopen and undo. All 197 recorded build inputs
  matched the reviewed workspace after excluding one ignored local Markdown
  file. All 22 web assets matched.
- Both CPU and RTX 3060 NVENC paths converted synthetic 8-bit and 10-bit
  HEVC with AAC. All four H.264 outputs played in Chrome with 60 decoded
  frames at 1280 × 720 and 2.5 seconds of audio. The CPU Main 10 test
  produced H.264 High 10. NVENC produced 8-bit H.264. The originals were
  unchanged. Other GPUs, drivers and browsers remain untested here.
- Windows Python 3.13.11 and 3.14.2 each passed 817 tests with 5 skips using
  these tools and ExifTool 13.59. Linux Python 3.13.12 passed 815 with 7
  skips. Skips covered platform-specific cases, private media, panorama
  tiles or Hugin. All 364 frontend tests, lint, production build, actionlint
  and the 22 [release tests](../tests/test_release_evidence.py) passed.
- The [Windows 11 kit](../packaging/windows-test-kit/README.md) verified
  the staged files, rejected a changed sample, a reused run and a development
  host, and checked five disposable files through import and undo with
  Unicode paths. The [release verifier](../packaging/release_evidence.py)
  accepted the draft integrity check and refused distribution for the
  modified checkout. All eight acceptance rows remain pending.

### Exact rehearsal hashes

| 0.2.3 rehearsal | SHA-256 |
| --- | --- |
| FFmpeg source ZIP | `f6f53152f07dd922892dcf8a090d4140b6c3cbd3201b1a9995c98a70f19fa0ef` |
| Internal FFmpeg runtime ZIP | `27dd5f33c3081bb65bba5aa5dc730dfec88e156d07bcf6e128777530358cad1a` |
| ffmpeg.exe | `a8ff00379fc346ab956099480f87e1e27c81dd9278c78484ae0d2809e57d1b96` |
| ffprobe.exe | `96981836f768e4bc2b0015f5d96123168edc19cb2b65fa34ff8db58bd46cefa6` |
| Build inputs | `34e2855722f677938d0dff752a78aa5c497b5c6cf99f507c95901e7e99e508d4` |
| Installer | `22afa956e8db1aea43e475b5b937be5bbb3d0b48a50cb0ef69685adba1f02be6` |
| Application ZIP | `6b1d20ed7b6ab21261b8f0dd4abdbe86f7d791d6c404234e33235038082b9081` |
| Release manifest | `a6fdf34cadef53ada3dc7b8aac84dd1f187287a26ecebe6231940e44bcfa675b` |
| FFmpeg build information | `d4c6e9930669c49f0d5fc6e1048b15c752f06fc2661c013622b241b3efe7823f` |
| SHA256SUMS.txt | `d50b59a296746fe87dc36ba7b66b34111ca1ddd417780942805797c64700f20f` |
| Windows 11 rehearsal kit | `d57c5b069d9739fc47d48ac003e2bfb0b52ac8a446ed2f3c28bfd8d032ee41c1` |
| Installer inventories and verification scripts | `d97cee30fefee070377fec3919428c9c6992a93cc06f53345c1c9544cc410e3e` |

The local `output/desktop-qa/` directory holds the source ZIP, the rehearsal
kit with its checksum and `GeoSorter-Windows-payload-evidence-2026-12-15.zip`.
The last archive contains both file inventories and an optional read-only
installer comparison tool with its source and dependency lockfile. All of
these generated files are excluded from Git.

These hashes identify local evidence only. The [workflow](../.github/workflows/windows-preview.yml)
builds a separate test kit and creates drafts on tags. It does not publish a
release or grant acceptance. Rebuild from the reviewed clean commit, repeat
the checks against its exact files and retain the signed-off record separately.
