"""pycparser 3 uses a recursive-descent parser without generated PLY tables.

The upstream freezer hook unconditionally requests both old tables. Include
them when present so a build using a legacy parser still bundles its tables.
"""

from importlib.util import find_spec

hiddenimports = [
    name for name in ("pycparser.lextab", "pycparser.yacctab") if find_spec(name) is not None
]
