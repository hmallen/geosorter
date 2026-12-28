"""Linux bundle entry point for the CLI and local map server."""

import os
from multiprocessing import freeze_support


if __name__ == "__main__":
    freeze_support()

    # PyInstaller prepends its libraries for the bootloader. System programs
    # such as ffmpeg and ExifTool need the caller's original library path.
    if "LD_LIBRARY_PATH_ORIG" in os.environ:
        os.environ["LD_LIBRARY_PATH"] = os.environ.pop("LD_LIBRARY_PATH_ORIG")
    else:
        os.environ.pop("LD_LIBRARY_PATH", None)

    from geosorter.cli import cli

    # The tray launcher and automatic untrunc installer are Windows-only.
    cli.commands.pop("desktop")
    cli.commands.pop("install-untrunc")
    cli()
