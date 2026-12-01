# Documentation Index

Use this directory as the maintained handoff reference for the deliverable
project. Historical phase notes and closeout experiment logs have been removed
from the shipped documentation surface.

## Start Here

- `active_workflow.md`: active commands for downloading assets and inspecting
  aligned results.
- `active_baseline_handoff.md`: current baseline definition, viewer outputs,
  known limits, and future-work guidance.
- `current_architecture.md`: active modules, package boundaries, and removed
  legacy surfaces.
- `current_milestone_snapshot.md`: compact status snapshot for the current
  handoff point.

## Proposed work

[PlayLatch radio prototype plan](product_direction_plan.md) uses the same
authored edits to guide mesh simplification and test the regenerated radio in Godot.

[Research on agent-assisted scene authoring](agentic_scene_authoring_research.md)
compares existing systems, reports a Blender round-trip test and proposes a way
to preserve artist edits when a new mesh changes the original part boundaries.

## Documentation Rules

- Keep active commands in `README.md`, `active_workflow.md`, and
  `scripts/README.md` aligned.
- Put new architectural decisions in `current_architecture.md` only when they
  reflect maintained behavior.
- Keep one-off measurements out of the deliverable docs unless they become
  maintained validation criteria.
