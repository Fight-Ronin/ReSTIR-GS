"""Layer-2 detailization worth-triage planner (deterministic heuristic + OpenAI Vision VLM).

Consumes ``room_audit.json`` + ``audit_overview.png`` from ``audit-room`` and produces a
structured ``detailization_plan.json`` assigning each proposal a clean Godot node name,
worth priority, and execution tier:
  - ``cloud_img23d``: hero organic/complex furniture -> SAM2 multi-view + cloud Image-to-3D
  - ``parametric_rebake``: rigid geometric furniture -> fast local mesh + HD photo rebake
  - ``shell_polish``: background architectural surface -> planar repair / rebake
  - ``skip``: low-worth clutter or distant decor -> leave in RoomShell
"""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import re

from playlatch.frontends.candidate_providers import _json_request, _validate_http_url


VALID_TIERS = ("cloud_img23d", "parametric_rebake", "shell_polish", "skip")


def _pascal_name(raw: str, fallback: str) -> str:
    tokens = re.findall(r"[A-Za-z0-9]+", str(raw or ""))
    if not tokens:
        return fallback
    name = "".join(tok[:1].upper() + tok[1:] for tok in tokens)
    if name[0].isdigit():
        name = "Prop" + name
    return name[:40]


def _dedupe_names(items: list[dict]) -> list[dict]:
    used: set[str] = set()
    for item in items:
        base = _pascal_name(item.get("name", ""), f"Prop{item['proposal_id']}")
        cand = base
        k = 2
        while cand in used:
            cand = f"{base}{k}"
            k += 1
        used.add(cand)
        item["name"] = cand
    return items


def _plan_heuristic(audit: dict, *, budget_cloud_calls: int = 3) -> list[dict]:
    """Deterministic zero-cost worth-ranking and tier routing baseline."""
    proposals = list(audit.get("proposals", []))
    items: list[dict] = []
    cloud_used = 0
    for rank, prop in enumerate(proposals, start=1):
        pid = int(prop["id"])
        sx, sy, sz = prop["size_m"]
        max_horiz = max(sx, sy)
        rough = float(prop.get("roughness_score", 0.0))
        one_sided = float(prop.get("one_sided_ratio", 0.0))
        floor = bool(prop.get("floor_contact", False))
        worth = float(prop.get("heuristic_worth_score", 0.0))

        if not floor and prop.get("best_mask_px", 0) < 1200:
            tier = "skip"
            rationale = "Small non-floor clutter; not worth assetization budget."
        elif floor and cloud_used < budget_cloud_calls and 0.45 <= max_horiz <= 2.2 and (sz >= 0.75 or rough >= 0.11):
            tier = "cloud_img23d"
            cloud_used += 1
            rationale = f"Hero floor-standing complex prop ({sx:.2f}x{sy:.2f}x{sz:.2f}m, roughness={rough:.2f}); routed to cloud Image-to-3D."
        elif floor and max_horiz >= 0.45 and sz >= 0.28:
            tier = "parametric_rebake"
            rationale = f"Floor-standing rigid prop ({sx:.2f}x{sy:.2f}x{sz:.2f}m); fast parametric + HD photo rebake."
        elif worth >= 0.45 and one_sided >= 0.50:
            tier = "shell_polish"
            rationale = "Incomplete surface region; polish in shell rather than replacing with a hero prop."
        else:
            tier = "skip"
            rationale = "Low worth-to-cost ratio; leave in RoomShell."

        items.append(dict(
            proposal_id=pid,
            name=f"Prop{pid}",
            tier=tier,
            priority=rank,
            rationale=rationale,
            fit_stamp=float(prop["fit_stamp"]),
            seed_xy=[int(prop["seed_xy"][0]), int(prop["seed_xy"][1])],
            size_m=list(prop["size_m"]),
        ))
    return _dedupe_names(items)


def _plan_openai_vlm(
    audit: dict,
    overview_png: Path | None,
    *,
    budget_cloud_calls: int = 3,
    api_key: str | None = None,
    model: str = "gpt-4o-mini",
    api_base: str | None = None,
    timeout_s: float = 90.0,
) -> list[dict]:
    """Call an OpenAI-compatible Vision endpoint to semantically name, rank, and route proposals."""
    key = api_key if api_key is not None else os.environ.get("OPENAI_API_KEY")
    if not key:
        raise RuntimeError(
            "plan-room --planner vlm requires OPENAI_API_KEY (set in .env or environment), "
            "or pass --planner heuristic for zero-cost deterministic triage."
        )
    base = (api_base or os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
    url = _validate_http_url(f"{base}/chat/completions")

    proposals = list(audit.get("proposals", []))
    by_id = {int(p["id"]): p for p in proposals}
    compact = [
        dict(
            id=int(p["id"]),
            size_m=p["size_m"],
            floor_contact=p["floor_contact"],
            roughness_score=p["roughness_score"],
            one_sided_ratio=p["one_sided_ratio"],
            best_mask_px=p["best_mask_px"],
        )
        for p in proposals
    ]
    prompt = (
        "You are a 3D game-level technical director triaging numbered furniture/object proposals (#1..#N) "
        "from a reconstructed indoor room. Inspect the attached numbered overview image and the 3D metric table.\n"
        f"Budget: at most {budget_cloud_calls} items may use tier 'cloud_img23d'.\n"
        "Assign each proposal ID:\n"
        "- name: concise unique PascalCase English name (e.g. WingbackChairRight, CoffeeTable, OttomanLeft, Credenza)\n"
        "- tier: one of 'cloud_img23d' (hero organic/sculpted/upholstered furniture worth 3D generation), "
        "'parametric_rebake' (boxy/cylindrical furniture like tables/credenzas/ottomans), "
        "'shell_polish' (wall/floor defect), or 'skip' (clutter/curtains/blinds/background).\n"
        "- priority: integer 1 (highest worth) .. N\n"
        "- rationale: 1 short sentence.\n"
        "Return strict JSON: {\"items\": [{\"proposal_id\": 1, \"name\": \"...\", \"tier\": \"...\", \"priority\": 1, \"rationale\": \"...\"}]}.\n"
        f"Proposals JSON:\n{json.dumps(compact)}"
    )

    content: list[dict] = [{"type": "text", "text": prompt}]
    if overview_png is not None and Path(overview_png).is_file():
        b64 = base64.b64encode(Path(overview_png).read_bytes()).decode("ascii")
        content.append({
            "type": "image_url",
            "image_url": {"url": f"data:image/png;base64,{b64}", "detail": "high"},
        })

    payload = dict(
        model=model,
        temperature=0.1,
        response_format={"type": "json_object"},
        messages=[{"role": "user", "content": content}],
    )
    headers = {"Authorization": f"Bearer {key}"}
    resp = _json_request(url, headers=headers, payload=payload, timeout_s=timeout_s)
    choices = resp.get("choices") or []
    if not choices:
        raise RuntimeError(f"OpenAI VLM response missing choices: {resp}")
    raw_text = choices[0].get("message", {}).get("content", "")
    parsed = json.loads(raw_text)
    raw_items = parsed.get("items") or []

    normalized: list[dict] = []
    seen_ids: set[int] = set()
    cloud_used = 0
    for entry in sorted(raw_items, key=lambda x: int(x.get("priority", 999))):
        pid = int(entry.get("proposal_id", -1))
        if pid not in by_id or pid in seen_ids:
            continue
        seen_ids.add(pid)
        prop = by_id[pid]
        tier = str(entry.get("tier", "skip")).strip().lower()
        if tier not in VALID_TIERS:
            tier = "skip"
        if tier == "cloud_img23d":
            if cloud_used >= budget_cloud_calls:
                tier = "parametric_rebake"
            else:
                cloud_used += 1
        normalized.append(dict(
            proposal_id=pid,
            name=str(entry.get("name") or f"Prop{pid}"),
            tier=tier,
            priority=int(entry.get("priority", len(normalized) + 1)),
            rationale=str(entry.get("rationale") or ""),
            fit_stamp=float(prop["fit_stamp"]),
            seed_xy=[int(prop["seed_xy"][0]), int(prop["seed_xy"][1])],
            size_m=list(prop["size_m"]),
        ))

    # Any proposal omitted by the VLM is appended safely as 'skip'.
    for pid, prop in by_id.items():
        if pid not in seen_ids:
            normalized.append(dict(
                proposal_id=pid,
                name=f"Prop{pid}",
                tier="skip",
                priority=len(normalized) + 1,
                rationale="Omitted by VLM planner; skipped.",
                fit_stamp=float(prop["fit_stamp"]),
                seed_xy=[int(prop["seed_xy"][0]), int(prop["seed_xy"][1])],
                size_m=list(prop["size_m"]),
            ))
    normalized.sort(key=lambda x: x["priority"])
    return _dedupe_names(normalized)


def plan_room(
    audit_input: dict | str | Path,
    *,
    planner: str = "heuristic",
    budget_cloud_calls: int = 3,
    overview_png: str | Path | None = None,
    output_path: str | Path | None = None,
    api_key: str | None = None,
    vlm_model: str = "gpt-4o-mini",
    api_base: str | None = None,
) -> dict:
    """Produce a structured detailization_plan.json from a room_audit.json report."""
    if isinstance(audit_input, (str, Path)):
        audit_path = Path(audit_input)
        audit = json.loads(audit_path.read_text())
        if overview_png is None and audit.get("overview_png"):
            cand = Path(audit["overview_png"])
            overview_png = cand if cand.is_file() else (audit_path.parent / cand.name)
    else:
        audit = dict(audit_input)
        if overview_png is None and audit.get("overview_png"):
            overview_png = Path(audit["overview_png"])

    key = planner.strip().lower()
    if key == "heuristic":
        items = _plan_heuristic(audit, budget_cloud_calls=budget_cloud_calls)
        planner_name = "heuristic"
    elif key == "vlm":
        items = _plan_openai_vlm(
            audit,
            None if overview_png is None else Path(overview_png),
            budget_cloud_calls=budget_cloud_calls,
            api_key=api_key,
            model=vlm_model,
            api_base=api_base,
        )
        planner_name = f"openai_vlm:{vlm_model}"
    else:
        raise ValueError(f"Unknown planner {planner!r}; expected 'heuristic' or 'vlm'")

    plan = dict(
        schema_version=1,
        capture=audit.get("capture"),
        frozen_dir=audit.get("frozen_dir"),
        planner=planner_name,
        budget_cloud_calls=int(budget_cloud_calls),
        counts={t: sum(1 for it in items if it["tier"] == t) for t in VALID_TIERS},
        items=items,
    )
    if output_path is not None:
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(plan, indent=2, allow_nan=False) + "\n")
    return plan


plan_scene = plan_room
