from pathlib import Path
try:
    import importlib.metadata as importlib_metadata
except ImportError:
    import importlib_metadata

# Prefer the installed package metadata: it is available even for editable
# installs, and avoids shelling out to git (via setuptools_scm) on every
# import, which spawns console windows from GUI processes on Windows.
try:
    __version__ = importlib_metadata.version(__package__)
except importlib_metadata.PackageNotFoundError:
    __version__ = None

if __version__ is None:
    root = Path(__file__).parent.parent
    if (root / '.git').is_dir():
        try:
            from setuptools_scm import get_version
            VERSION_SCHEME = {
                "version_scheme": "release-branch-semver",
                "local_scheme": "node-and-date",
            }
            __version__ = get_version(root, **VERSION_SCHEME)
        except ImportError:
            pass
