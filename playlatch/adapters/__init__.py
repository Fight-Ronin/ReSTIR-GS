"""Identify capture formats without importing their reconstruction dependencies."""
from pathlib import Path, PurePosixPath
import tarfile
import zipfile


TUM_INDICES = {"rgb.txt", "depth.txt", "groundtruth.txt"}


def _archive_root(members):
    indices = {}
    for member in members:
        path = Path(member.name)
        if (member.isfile() and not path.is_absolute() and ".." not in path.parts
                and len(path.parts) <= 2 and path.name in TUM_INDICES):
            indices.setdefault(path.parent, set()).add(path.name)
    roots = [root for root, names in indices.items() if names == TUM_INDICES]
    if len(roots) == 1:
        return roots[0]
    return None


def _archives(path):
    if path.is_dir():
        return sorted(p for p in path.iterdir() if p.is_file() and p.name.endswith((".tgz", ".tar.gz")))
    return [path] if path.is_file() and path.name.endswith((".tgz", ".tar.gz")) else []


def _tum_archive(candidates):
    matches = []
    for path in candidates:
        try:
            with tarfile.open(path, "r:gz") as archive:
                if _archive_root(archive) is not None:
                    matches.append(path)
        except (tarfile.TarError, EOFError, OSError):
            continue
    if len(matches) > 1:
        raise ValueError("Multiple TUM archives found. Pass the desired archive path directly.")
    return next(iter(matches), None)


def _polycam_zip_root(archive):
    """Find one capture, either flat or inside one enclosing directory."""
    roots = set()
    for name in archive.namelist():
        path = PurePosixPath(name)
        if path.is_absolute() or ".." in path.parts:
            continue
        if path.name == "transforms.json" and len(path.parts) <= 2:
            roots.add(path.parent)
        elif (path.suffix.lower() == ".json" and len(path.parts) in (3, 4)
              and path.parts[-3:-1] == ("keyframes", "cameras")):
            roots.add(path.parents[2])
    if len(roots) > 1:
        raise ValueError("Multiple Polycam captures in ZIP. Pass one capture at a time.")
    return next(iter(roots), None)


def detect_format(raw_path):
    """Return the CLI format name for an identifiable raw capture."""
    if raw_path is not None:
        path = Path(raw_path)
        if (path / "lowres_wide.zip").is_file():
            return "arkit"
        if (path / "keyframes/cameras").is_dir() or (path / "transforms.json").is_file():
            return "polycam"
        if path.is_file() and path.suffix.lower() == ".zip" and zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as archive:
                if _polycam_zip_root(archive) is not None:
                    return "polycam"
        if (path / "rgb.txt").is_file() or _tum_archive(_archives(path)):
            return "tum"
    raise ValueError(f"Cannot detect capture format at {raw_path}. Supply an ARKit directory with "
                     "lowres_wide.zip, a TUM RGB-D or Polycam capture, or select --format arkit|tum|polycam.")


def get_adapter(fmt, raw_path=None):
    if fmt == "auto":
        fmt = detect_format(raw_path)
    if fmt == "arkit":
        from . import arkitscenes
        return arkitscenes
    if fmt == "tum":
        from . import tum_rgbd
        return tum_rgbd
    if fmt == "polycam":
        from . import polycam
        return polycam
    raise ValueError(f"Unknown capture format {fmt!r}. Choose auto, arkit, tum or polycam.")
