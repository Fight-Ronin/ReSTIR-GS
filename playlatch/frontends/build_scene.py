"""One-command resumable PlayLatch room compiler (build-room).

Ties together the full pipeline:
  [ingest-video] -> freeze --complete-planes -> audit-room -> plan-room
  -> auto-select (SAM2/depth) -> export-room (xatlas) -> [assetize-room --publish] -> render-qa
"""
from __future__ import annotations

import json
from pathlib import Path
from time import perf_counter

from playlatch.frontends.assetize import assetize_scene
from playlatch.frontends.candidate_providers import build_cloud_provider
from playlatch.frontends.render_qa import render_qa
from playlatch.frontends.scene_audit import audit_scene
from playlatch.frontends.scene_plan import plan_scene
from playlatch.frontends.segment import auto_select_part

# Legacy attribute bindings so mocks targeting build_room.{audit_room,plan_room,assetize_room} stay valid.
_DEFAULT_AUDIT = audit_room = audit_scene
_DEFAULT_PLAN = plan_room = plan_scene
_DEFAULT_ASSETIZE = assetize_room = assetize_scene


VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".m4v"}


def build_room(
    input_path: str | Path,
    output_dir: str | Path,
    *,
    adapter,
    open_source_fn,
    planner: str = "heuristic",
    budget_cloud_calls: int = 3,
    max_parts: int = 3,
    cloud_provider: str | None = None,
    cloud_model: str | None = None,
    target_polycount: int = 6000,
    max_part_texture: int = 1024,
    match_scene_lighting: bool = True,
    uv_packer: str = "xatlas",
    texture_size: int = 2048,
    seg_backend: str = "auto",
    vlm_model: str = "gpt-4o-mini",
    vlm_api_base: str | None = None,
    skip_assetize: bool = False,
    level_from_depth: bool = True,
) -> dict:
    """Run the complete PlayLatch capture-to-Godot-room pipeline with resumable checkpoints."""
    t0 = perf_counter()
    src_path = Path(input_path)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    stages: dict[str, dict] = {}

    # 1. Optional video ingest when input_path is a raw handheld video file.
    is_video = src_path.is_file() and src_path.suffix.lower() in VIDEO_EXTS
    if is_video:
        cap_dir = out / "capture"
        if not (cap_dir / "transforms.json").is_file():
            from playlatch.adapters.video_ingest import ingest_video
            stages["ingest_video"] = ingest_video(
                src_path, cap_dir, max_frames=72, max_edge=640, matcher="exhaustive",
                level_from_depth=level_from_depth,
            )
        else:
            stages["ingest_video"] = {"resumed": True, "output_dir": str(cap_dir)}
        raw_dir = cap_dir
    else:
        raw_dir = src_path

    # 2. Freeze (bounded envelope-only plane completion for monocular videos; full planes for LiDAR).
    frozen_dir = out / "frozen"
    use_complete_planes = "envelope" if is_video else True
    if not (frozen_dir / "mesh.npz").is_file():
        adapter.freeze(raw_dir, frozen_dir, complete_holes=False, complete_planes=use_complete_planes, smooth_iters=2)
        stages["freeze"] = {"frozen_dir": str(frozen_dir), "complete_planes": use_complete_planes}
    else:
        stages["freeze"] = {"resumed": True, "frozen_dir": str(frozen_dir)}

    # 3. Layer-1 Audit + Layer-2 Plan (resumable).
    audit_dir = out / "audit"
    plan_path = audit_dir / "detailization_plan.json"
    stack, source = open_source_fn(adapter, raw_dir)
    with stack:
        audit_fn = audit_room if audit_room is not _DEFAULT_AUDIT else audit_scene
        audit_res = audit_fn(frozen_dir, source, output_dir=audit_dir, capture_id=out.name)
        stages["audit"] = dict(
            proposals=len(audit_res.report["proposals"]),
            overview_png=str(audit_res.overview_png_path),
            elapsed_s=audit_res.report["elapsed_s"],
        )
        plan_fn = plan_room if plan_room is not _DEFAULT_PLAN else plan_scene
        plan = plan_fn(
            audit_res.report,
            planner=planner,
            budget_cloud_calls=budget_cloud_calls,
            overview_png=audit_res.overview_png_path,
            output_path=plan_path,
            vlm_model=vlm_model,
            api_base=vlm_api_base,
        )
        stages["plan"] = dict(planner=plan["planner"], counts=plan["counts"], plan_json=str(plan_path))

        # 4. Auto-select top actionable parts via SAM2 / DepthRegion.
        actionable = [it for it in plan["items"] if it["tier"] in ("cloud_img23d", "parametric_rebake")][:max_parts]
        selection_path = out / "selection.json"
        seg_root = out / "segments"
        existing_sel = None
        selected_names: list[str] = []
        cloud_names: list[str] = []
        param_names: list[str] = []
        for item in actionable:
            try:
                res = auto_select_part(
                    frozen_dir, source, item["name"], item["fit_stamp"],
                    point_xy=tuple(item["seed_xy"]), backend=seg_backend,
                    output_dir=seg_root / item["name"], capture_id=out.name,
                    existing_selection=existing_sel,
                )
                existing_sel = res.selection
                selected_names.append(item["name"])
                if item["tier"] == "cloud_img23d":
                    cloud_names.append(item["name"])
                else:
                    param_names.append(item["name"])
            except ValueError:
                continue
        if existing_sel is None:
            existing_sel = dict(capture=out.name, parts=[], patches=[])
        selection_path.write_text(json.dumps(existing_sel, indent=2) + "\n")
        stages["auto_select"] = dict(selected_parts=selected_names, selection_json=str(selection_path))

    # 5. Export textured v1 Godot room with xatlas UV packing.
    room_dir = out / "room"
    exp_res = adapter.export(
        frozen_dir, raw_dir, room_dir, selection=selection_path,
        textured=True, texture_size=texture_size,
        exposure_align=True, inpaint_unbaked=True, uv_packer=uv_packer,
        overlay=out / "export_overlay.png",
    )
    v1_glb = room_dir / "generated" / exp_res["glb"]
    stages["export_room"] = dict(glb=str(v1_glb), faces=exp_res["faces"])

    # 6. Assetize + Publish (optional cloud provider strictly for cloud_img23d tier + zero-cost parametric pass).
    final_v2_glb = v1_glb
    if not skip_assetize and selected_names:
        upgraded_all: list[str] = []
        published_flag = False
        passes: list[tuple[str, list[str], list]] = []
        if cloud_provider and cloud_names:
            prov = build_cloud_provider(
                cloud_provider, model=cloud_model, target_polycount=target_polycount,
            )
            passes.append(("cloud", cloud_names, [prov]))
            if param_names:
                passes.append(("parametric", param_names, []))
        else:
            passes.append(("parametric", selected_names, []))

        for tag, pass_parts, pass_providers in passes:
            stack2, source2 = open_source_fn(adapter, raw_dir, filter_confidence=False)
            with stack2:
                assetize_fn = assetize_room if assetize_room is not _DEFAULT_ASSETIZE else assetize_scene
                asset_res = assetize_fn(
                    room_dir, existing_sel, source2,
                    part_names=pass_parts,
                    providers=pass_providers,
                    max_rounds=1 if pass_providers else 2,
                    heal_floor=True,
                    heal_shadows=True,
                    max_part_texture=max_part_texture,
                    match_scene_lighting=match_scene_lighting,
                    rebake_uv="auto",
                    rebake_size=512,
                    cutout_dir=seg_root,
                    work_dir=out / f"assetize_{tag}",
                    publish=True,
                    template=adapter.TEMPLATE,
                    room_prefix=adapter.ROOM_PREFIX,
                )
            final_v2_glb = Path(asset_res["final_v2_glb"])
            upgraded_all.extend(asset_res["upgraded_parts"])
            published_flag = published_flag or bool(asset_res["published"])

        stages["assetize_room"] = dict(
            upgraded_parts=upgraded_all,
            cloud_parts=cloud_names if cloud_provider else [],
            parametric_parts=param_names if cloud_provider else selected_names,
            published=published_flag,
            final_v2_glb=str(final_v2_glb),
        )

    # 7. Render pixel-aligned before/after visual QA contact sheet.
    stack3, source3 = open_source_fn(adapter, raw_dir)
    with stack3:
        qa_res = render_qa(
            v1_glb, final_v2_glb, source3, out / "before_after_render.png",
            selection=existing_sel, room_tscn=room_dir / "room.tscn", max_views=3,
        )
    stages["render_qa"] = qa_res

    summary = dict(
        schema_version=1,
        output_dir=str(out),
        room_dir=str(room_dir),
        v1_glb=str(v1_glb),
        v2_glb=str(final_v2_glb),
        stages=stages,
        elapsed_s=round(perf_counter() - t0, 3),
    )
    (out / "build_summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n")
    return summary


build_scene = build_room
