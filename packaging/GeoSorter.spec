from pathlib import Path
import tomllib
from PyInstaller.utils.hooks import collect_all, collect_data_files, copy_metadata
from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo,
)

root = Path(SPECPATH).parent
version = tomllib.loads((root / 'pyproject.toml').read_text(encoding='utf-8'))['project']['version']
numbers = (*map(int, version.split('.')), 0)
metadata = VSVersionInfo(
    ffi=FixedFileInfo(filevers=numbers, prodvers=numbers, OS=0x40004, fileType=1),
    kids=[
        StringFileInfo([StringTable('040904B0', [
            StringStruct('FileDescription', 'GeoSorter'),
            StringStruct('FileVersion', version),
            StringStruct('OriginalFilename', 'GeoSorter.exe'),
            StringStruct('ProductName', 'GeoSorter'),
            StringStruct('ProductVersion', version),
        ])]),
        VarFileInfo([VarStruct('Translation', [1033, 1200])]),
    ],
)
datas = [(str(root / 'src/geosorter/webui'), 'geosorter/webui'),
         (str(root / 'output/release-build/tools'), 'tools'),
         (str(root / 'packaging/THIRD_PARTY_NOTICES.md'), '.'),
         (str(root / 'LICENSE'), '.')]
binaries, hidden = [], []
for package in ('timezonefinder', 'h3', 'tzdata', 'pystray', 'uvicorn'):
    d, b, h = collect_all(package)
    datas += d; binaries += b; hidden += h
datas += collect_data_files('certifi')
for package in ('geosorter', 'fastapi', 'pydantic', 'starlette', 'uvicorn'):
    datas += copy_metadata(package)
a = Analysis([str(root / 'packaging/entry.py')], pathex=[str(root / 'src')],
             binaries=binaries, datas=datas, hookspath=[str(root / 'packaging')], hiddenimports=hidden + ['tkinter', 'tkinter.filedialog', 'tkinter.messagebox'],
             excludes=['pytest', 'IPython', 'matplotlib', 'scipy'], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='GeoSorter',
          icon=str(root / 'src/geosorter/webui/brand/geosorter.ico'),
          version=metadata, console=False, debug=False, strip=False, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='GeoSorter')
