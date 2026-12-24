from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files, copy_metadata

root = Path(SPECPATH).parents[1]
datas = [(str(root / "src/geosorter/webui"), "geosorter/webui")]
binaries, hidden = [], []
for package in ("timezonefinder", "h3", "tzdata", "uvicorn"):
    data, libs, modules = collect_all(package)
    datas.extend(data)
    binaries.extend(libs)
    hidden.extend(modules)
datas.extend(collect_data_files("certifi"))
for package in ("fastapi", "pydantic", "starlette", "uvicorn"):
    datas.extend(copy_metadata(package))

app = Analysis(
    [str(root / "packaging/linux/entry.py")],
    pathex=[str(root / "src")],
    binaries=binaries,
    datas=datas,
    hookspath=[str(root / "packaging")],
    hiddenimports=hidden,
    excludes=["geosorter.desktop_launcher", "tkinter", "pytest", "IPython", "matplotlib", "scipy"],
)
# Use the host's libstdc++, libgcc and zlib. Shipping the build machine's
# versions would also impose its newer glibc requirements on older systems.
app.exclude_system_libraries()
pyz = PYZ(app.pure)
exe = EXE(pyz, app.scripts, [], exclude_binaries=True, name="geosorter", console=True, upx=False)
bundle = COLLECT(exe, app.binaries, app.datas, name="geosorter", upx=False)
