"""Generate and repair room assets against calibrated observations, then assemble the revision."""
import json
from pathlib import Path
import re
import shutil
from tempfile import mkdtemp, NamedTemporaryFile
from time import perf_counter

from playlatch.core import glb, scene_export, scene_upgrade
from playlatch.core.texture_bake import rebake_glb_contact_ao, rebake_glb_parts
from playlatch.frontends.candidate_providers import collect_candidates

_REAL_UPGRADE_SCENE = scene_upgrade.upgrade_scene


def _reference_glb(room):
    generated = (room / "generated").resolve()
    layout = (generated / "layout.tscn").read_text()
    name = scene_export._layout_string(layout, "metadata/playlatch_reference")
    if not name:
        for line in layout.splitlines():
            if line.lstrip().startswith("[ext_resource "):
                attrs = dict(re.findall(r'(\w+)="([^"]*)"', line))
                if attrs.get("id") == "mesh":
                    name = attrs.get("path")
                    break
    if not name:
        raise ValueError(f"Missing reference mesh in {generated / 'layout.tscn'}")
    path = (generated / name.removeprefix("res://generated/")).resolve()
    if not path.is_relative_to(generated) or not path.is_file():
        raise ValueError(f"Expected a reference mesh inside {generated}: {name}")
    return path


def _part_has_texture(glb_path, part_name):
    doc, _ = glb.load_glb(glb_path)
    for node in doc["nodes"]:
        if node.get("name") == part_name and "mesh" in node:
            for prim in doc["meshes"][node["mesh"]]["primitives"]:
                if "material" in prim:
                    material = doc["materials"][prim["material"]]
                    if "baseColorTexture" in material.get("pbrMetallicRoughness", {}):
                        return True
    return False


def _feedback(path, r, name, brief, candidate, target):
    keys = ("accepted", "status", "reason", "recipe", "score", "depth_agree_ratio",
            "silhouette_iou", "tot_fs_violation_ratio", "ext_fs_violation_ratio")
    data = {k: candidate.get(k) for k in keys}
    if not candidate:
        data.update(accepted=False, status="no_candidate", reason="No candidate was available to verify.")
    diagnostics = candidate.get("diagnostics", {})
    centroid = diagnostics.get("fs_violation_centroid_local")
    if centroid is not None:
        hint = (f"Trim geometry around local offset {centroid} m "
                f"(ext_fs_violation_ratio={data['ext_fs_violation_ratio']}) while preserving measured surface contact.")
    elif not candidate.get("recipe", "").startswith("external:"):
        hint = "Supply a GLB matching the measured footprint and silhouettes in the part brief."
    elif data["accepted"]:
        hint = f"Reduce the total free-space violation ratio from {data['tot_fs_violation_ratio']} to at most {target}."
    else:
        hint = f"Refit the candidate to the observed silhouettes and depths. Verifier result: {data['reason']}"
    data.update(schema_version=1, round=r, part_name=name, brief_json=str(brief),
                target_fs_max=target, diagnostics=diagnostics, actionable_hint=hint)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")


def assetize_room(
    room_dir, selection, source, *, v1_glb=None, output_glb=None, part_names=None, providers=(),
    max_rounds=3, target_fs_max=0.10, heal_floor=True, heal_shadows=False, max_part_texture=None,
    match_scene_lighting=False, rebake_uv="auto", rebake_size=1024, rebake_max_views=64,
    cutout_dir=None, work_dir=None, publish=False, allow_blocked=False, template=None,
    room_prefix=None, source_revise=None, rebake_ao=False,
) -> dict:
    """Return the final GLB, verifier scores and per-round paths for each selected part."""
    started = perf_counter()
    if max_rounds < 1 or rebake_size < 64 or rebake_max_views < 1:
        raise ValueError("Require max_rounds >= 1, rebake_size >= 64 and rebake_max_views >= 1")
    if rebake_uv not in ("auto", "always", "never") or not 0 <= target_fs_max <= 1:
        raise ValueError("Expected rebake_uv auto|always|never and target_fs_max in [0, 1]")
    room = Path(room_dir).resolve()
    v1 = Path(v1_glb).resolve() if v1_glb is not None else _reference_glb(room)
    work = Path(work_dir).resolve() if work_dir is not None else Path(mkdtemp(prefix="playlatch-assetize-"))
    # Claim a fresh artifact directory even when two runs request the same work directory.
    try:
        (work / "briefs").mkdir(parents=True)
    except FileExistsError:
        work = Path(mkdtemp(dir=work, prefix="run-"))
    output = Path(output_glb).resolve() if output_glb is not None else work / "v2.glb"
    installed_model = output.parent == room / "generated" and re.fullmatch(r"room-[0-9a-f]{20}\.glb", output.name)
    if output == v1 or (installed_model and output.exists()):
        raise ValueError(f"Output would replace a source or installed room asset: {output}")
    providers = tuple(providers)
    summary = scene_upgrade.build_part_brief(v1, selection, source, work / "briefs", part_names=part_names)
    briefs = {p["name"]: Path(p["brief_path"]) for p in summary["parts"]}
    cutouts = {}
    for name in briefs:
        if Path(name).name != name or name in ("", ".", ".."):
            raise ValueError(f"Invalid part name for provider output: {name!r}")
        if cutout_dir is not None:
            cdir = Path(cutout_dir)
            paths = (
                cdir / f"{name}_cutout.png",
                cdir / f"{name}.png",
                cdir / name / f"{name}_cutout.png",
                cdir / name / f"{name}.png",
            )
            cutouts[name] = next((p.resolve() for p in paths if p.is_file()), None)

    active = list(briefs)
    converged = set()
    best = {}
    feedback = {}
    rounds = []
    for r in range(1, max_rounds + 1):
        if not active:
            break
        step = work / f"round_{r:02d}"
        candidates = {}
        for name in active:
            candidates.update(collect_candidates(
                providers, name, briefs[name], cutout_png=cutouts.get(name),
                output_dir=step / "candidates" / name, feedback_json=feedback.get(name), round_idx=r,
            ))
        upgrade_kwargs = dict(part_names=active, heal_floor=heal_floor,
                              extra_candidates=candidates or None, diagnose_dir=step / "diagnose")
        if heal_shadows:
            upgrade_kwargs["heal_shadows"] = True
        if max_part_texture is not None:
            upgrade_kwargs["max_part_texture"] = max_part_texture
        if match_scene_lighting:
            upgrade_kwargs["match_scene_lighting"] = True
        result = scene_upgrade.upgrade_room(v1, selection, source, step / "v2.glb", **upgrade_kwargs)
        next_feedback = {}
        for part in result["parts"]:
            name = part["name"]
            external = [c for c in part["candidates"] if c["recipe"].startswith("external:")]
            accepted = [c for c in external if c["accepted"]]
            qualified = [c for c in accepted if c["tot_fs_violation_ratio"] <= target_fs_max]
            if qualified or (not providers and part["upgraded"]):
                converged.add(name)
            if accepted:
                winner = max(qualified or accepted, key=lambda c: c["score"])
                # Prefer meeting the target over an earlier, higher score above the target.
                if qualified or name not in best or winner["score"] > best[name][0]:
                    asset = Path(winner["metadata"]["source_glb"])
                    # Custom providers may overwrite their own paths on the next invocation.
                    saved = step / "winners" / name / asset.name
                    saved.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(asset, saved)
                    best[name] = (winner["score"], saved)
            if name not in converged and r < max_rounds:
                top = max(external or part["candidates"], key=lambda c: c["score"], default={})
                path = step / "feedback" / f"{name}.json"
                _feedback(path, r, name, briefs[name], top, target_fs_max)
                next_feedback[name] = str(path)
        rounds.append(dict(result, round=r, active_parts=active, converged_parts=sorted(converged),
                           feedback=next_feedback, generated={k: list(map(str, v)) for k, v in candidates.items()}))
        active = [name for name in active if name not in converged]
        feedback = {k: Path(v) for k, v in next_feedback.items()}

    assembled = work / "assembled.glb"
    if len(rounds) == 1 and not providers:
        final = rounds[0]
        assembled = Path(final["v2_glb"])
    else:
        winners = {name: [path] for name, (_, path) in best.items()}
        final_kwargs = dict(
            part_names=list(briefs), heal_floor=heal_floor,
            extra_candidates=winners or None,
        )
        if winners and scene_upgrade.upgrade_room is _REAL_UPGRADE_SCENE:
            final_kwargs["prefer_external_parts"] = set(winners)
        if heal_shadows:
            final_kwargs["heal_shadows"] = True
        if max_part_texture is not None:
            final_kwargs["max_part_texture"] = max_part_texture
        if match_scene_lighting:
            final_kwargs["match_scene_lighting"] = True
        final = scene_upgrade.upgrade_room(v1, selection, source, assembled, **final_kwargs)
    upgraded = final["upgraded_parts"]
    rebaked = []
    if rebake_uv != "never":
        targets = [name for name in upgraded if rebake_uv == "always" or not _part_has_texture(assembled, name)]
        if targets:
            baked = work / "rebaked.glb"
            bake = rebake_glb_parts(assembled, baked, source, targets, fit_stamps=list(source.registered_stamps()),
                                    texture_size=rebake_size, max_views=rebake_max_views)
            assembled, rebaked = baked, bake["rebaked_parts"]

    if assembled != output:
        output.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=output.parent, delete=False) as tmp:
            staged = Path(tmp.name)
        try:
            shutil.copyfile(assembled, staged)
            staged.replace(output)
        finally:
            staged.unlink(missing_ok=True)
    ao_report = rebake_glb_contact_ao(output, output, target_parts=("RoomShell",)) if rebake_ao and upgraded else None
    report = dict(schema_version=1, work_dir=str(work), v1_glb=str(v1), final_v2_glb=str(output), v2_sha256=glb.digest(output),
                  rounds_run=len(rounds), upgraded_parts=upgraded, converged_parts=sorted(converged),
                  rebaked_parts=rebaked, healed_floor_faces=final["healed_floor_faces"], published=False,
                  rounds=rounds, final_parts=final["parts"])
    if ao_report is not None:
        report["contact_ao"] = ao_report
    if publish:
        revision = scene_export.revise_scene(room, output, selection, source_revise or source, allow_blocked=allow_blocked,
                                             template=template, room_prefix=room_prefix)
        report.update(published=revision["published"], revision=revision)
    report["elapsed_s"] = round(perf_counter() - started, 3)
    return report


assetize_scene = assetize_room
