from pathlib import Path
import importlib.metadata

# Prefer the installed package metadata: it is available even for editable
# installs, and avoids shelling out to git (via setuptools_scm) on every
# import, which spawns console windows from GUI processes on Windows and is
# slow. setuptools_scm is only consulted when the package is not installed.
try:
    __version__ = importlib.metadata.version(__package__)
except importlib.metadata.PackageNotFoundError:
    __version__ = None

if __version__ is None:
    root = Path(__file__).parent.parent
    if (root / '.git').is_dir():
        try:
            from setuptools_scm import get_version
            VERSION_SCHEME = {
                "version_scheme": "semver-pep440-release-branch",
                "local_scheme": "node-and-date",
            }
            __version__ = get_version(root, **VERSION_SCHEME)
        except ImportError:
            pass
