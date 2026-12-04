"""Identify capture formats without importing their reconstruction dependencies."""
from pathlib import Path
import tarfile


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


def detect_format(raw_path):
    """Return the CLI format name for an identifiable raw capture."""
    if raw_path is not None:
        path = Path(raw_path)
        if (path / "lowres_wide.zip").is_file():
            return "arkit"
        if (path / "rgb.txt").is_file() or _tum_archive(_archives(path)):
            return "tum"
    raise ValueError(f"Cannot detect capture format at {raw_path}. Supply an ARKit directory with "
                     "lowres_wide.zip, a TUM RGB-D directory or archive, or select --format arkit|tum.")


def get_adapter(fmt, raw_path=None):
    if fmt == "auto":
        fmt = detect_format(raw_path)
    if fmt == "arkit":
        from . import arkitscenes
        return arkitscenes
    if fmt == "tum":
        from . import tum_rgbd
        return tum_rgbd
    raise ValueError(f"Unknown capture format {fmt!r}. Choose auto, arkit or tum.")
