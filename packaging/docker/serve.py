"""Prepare place data once, then hand off to the regular GeoSorter server."""

import os

from geosorter import bootstrap, config


def main() -> None:
    cfg = config.load()
    if not cfg.inbox_path or not cfg.library_root:
        raise SystemExit("Missing media paths. Check /data/geosorter.toml.")
    if not cfg.inbox_path.is_dir() or not cfg.library_root.is_dir():
        raise SystemExit(
            "Mount the incoming and organized folders at /inbox and /library."
        )
    if cfg.inbox_path.samefile(cfg.library_root):
        raise SystemExit("The inbox and library must be separate folders.")
    if not bootstrap.ready(cfg.geonames_db_path):
        print("Downloading and indexing GeoNames. This can take a few minutes.")
        bootstrap.run(cfg, config_path=config.resolve_config_path())
    os.execlp("geosorter", "geosorter", "serve", "--host", "0.0.0.0", "--port", "8000")


if __name__ == "__main__":
    main()
