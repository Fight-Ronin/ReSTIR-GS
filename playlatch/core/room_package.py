"""Publish a generated layout atomically while retaining the authored Godot resources."""
import json
import os


def publish_room(staged, output, kind):
    # A new package becomes visible all at once. A concurrent first export may
    # already have installed it by the time rename runs.
    if not output.exists() or (output.is_dir() and not any(output.iterdir())):
        try:
            if os.name == "nt" and output.exists():
                output.rmdir()  # Windows cannot rename over an empty directory.
            staged.rename(output)
            return
        except OSError:
            if not output.is_dir():
                raise
    layout = output / "generated/layout.tscn"
    marker = f"metadata/playlatch_room = {json.dumps(kind, ensure_ascii=False)}"
    if not layout.is_file() or marker not in layout.read_text().splitlines():
        raise ValueError(f"Choose an empty room directory or an existing PlayLatch {kind} package: {output}")
    # Immutable assets first, then a single atomic switch for the generated layout.
    for asset in (staged / "generated").iterdir():
        target = layout.parent / asset.name
        if asset.name != layout.name and not target.exists():
            asset.replace(target)
    updated = staged / "generated/layout.tscn"
    if updated.read_bytes() != layout.read_bytes():
        updated.replace(layout)
