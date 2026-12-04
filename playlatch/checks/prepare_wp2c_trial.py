"""Prepare portable WP-2C trial inputs. Existing participant work is never overwritten."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from playlatch.checks import check_room_transfer as benchmark


ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "outputs/playlatch"
TRIAL_DOCS = ROOT / "docs/trials"
REFERENCES = ROOT / "playlatch/reference"
SCENES = (("scene_a_42445991", "42445991", "DiningTable"),
          ("scene_b_41069021", "41069021", "DiningTabletop"))
RAW_FILES = ("confidence.zip", "lowres_depth.zip", "lowres_wide.zip",
             "lowres_wide_intrinsics.zip", "lowres_wide.traj")
FROZEN_FILES = ("freeze.json", "mesh.npz", "prediction.npz")


def blender_path():
    if "BLENDER" in os.environ:
        return shutil.which(os.environ["BLENDER"])
    return shutil.which("blender") or shutil.which(str(benchmark.BLENDER))


def capture_inputs(data, capture):
    route = data / "route-trial" / capture
    frozen = route / "first"
    for raw in (route / "raw", data / f"arkitscenes-{capture}"):
        if all((raw / name).is_file() for name in RAW_FILES):
            if all((frozen / name).is_file() for name in FROZEN_FILES):
                return frozen, raw
    return None


def copy_trial_runtime(destination):
    # Ship the participant commands, dependencies and templates with the room data.
    for pattern in ("playlatch/*.py", "playlatch/requirements*.txt", "playlatch/core/*.py",
                    "playlatch/adapters/*.py", "examples/arkit_room/*"):
        for source in ROOT.glob(pattern):
            if source.is_file() and not source.name.startswith("."):
                target = destination / source.relative_to(ROOT)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)


def run_cli(scene, *args, expected=0):
    # Relative paths also keep the export command in each room README portable.
    paths = [str(scene.parent / "runtime"), os.environ.get("PYTHONPATH", "")]
    result = subprocess.run([sys.executable, "-B", "-m", "playlatch", *args], cwd=scene,
                            env=dict(os.environ, PYTHONPATH=os.pathsep.join(filter(None, paths))),
                            capture_output=True, text=True, timeout=300)
    if result.returncode != expected:
        raise RuntimeError(f"{args[0]} exited {result.returncode} (expected {expected})\n"
                           f"{result.stdout}{result.stderr}")
    return json.loads(result.stdout)


def generate_revisions(blender, scene, source, part, merge):
    # The benchmark checks the two face counts after a split, and verifies that
    # the adversarial join retains the part ID. Discard its other controls.
    with TemporaryDirectory(dir=scene) as tmp:
        scratch = Path(tmp)
        result = subprocess.run(
            [blender, "--background", "--factory-startup", "--offline-mode", "--python-exit-code", "1",
             "--python", benchmark.__file__, "--", source, part, scratch], cwd=scratch,
            env=dict(os.environ, HOME=tmp, CFFIXED_USER_HOME=tmp, TMPDIR=tmp,
                     BLENDER_USER_RESOURCES=tmp, PYTHONDONTWRITEBYTECODE="1"),
            text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=180)
        if result.returncode:
            raise RuntimeError(f"Blender exited {result.returncode}\n{result.stdout}")
        print(next((line for line in result.stdout.splitlines() if line.startswith("Blender ")), "Blender"),
              f"generated revisions for {part}", flush=True)
        (scratch / "D.glb").replace(scene / "v2_split.glb")
        if merge:
            (scratch / "M.glb").replace(scene / "v2_merge.glb")


def verify_revision(scene, part, case):
    split = case == "split"
    expected = "matched_split" if split else "rejected_overscope"
    with TemporaryDirectory(dir=scene) as tmp:
        room = Path(tmp) / "room"
        shutil.copytree(scene / "room_playlatch", room)
        layout = room / "generated/layout.tscn"
        original = layout.read_bytes()
        result = run_cli(scene, "revise-room", room, f"v2_{case}.glb", "selection.json", "raw",
                         "--edits", "edits.json", expected=0 if split else 1)
        manifest = json.loads((room / result["manifest"]).read_text())
        decision = next(p["source_backed"] for p in manifest["parts"] if p["name"] == part)
        if (result["published"] != split or result["blocked"] != ([] if split else [part])
                or decision["status"] != expected or decision["translation_requires_confirmation"] != split
                or (layout.read_bytes() != original) != split):
            raise ValueError(f"Unexpected {case} outcome for {part}: {result}, {decision}")
        print(f"{scene.name} v2_{case}: {expected}, published={split}, "
              f"split confirmation={split}, active layout {'updated' if split else 'preserved'}", flush=True)


def prepare_scene(scene, capture, part, data, blender, verify):
    scene.mkdir()
    selection = scene / "selection.json"
    shutil.copyfile(REFERENCES / f"arkit_{capture}_selection.json", selection)
    edits = {part: dict(translation_world_m=[0.5, 0, 0], material_rgba=[0, 1, 1, 1])}
    (scene / "edits.json").write_text(json.dumps(edits, indent=2) + "\n")
    marks = json.loads(selection.read_text())
    repair = bool(marks.get("patches"))
    if marks["capture"] != capture or part not in {p["name"] for p in marks["parts"]}:
        raise ValueError(f"Reference selection does not describe {capture}/{part}")
    inputs = capture_inputs(data, capture)
    if inputs is None:
        status = (f"Structure only. Supply {capture} raw archives/trajectory and route-trial/{capture}/first "
                  "freeze, mesh and prediction, then prepare a fresh directory.")
    else:
        frozen, raw = inputs
        for folder, origin, names in (("raw", raw, RAW_FILES), ("first", frozen, FROZEN_FILES)):
            (scene / folder).mkdir()
            for name in names:
                shutil.copyfile(origin / name, scene / folder / name)
        if (frozen / "score.json").is_file():
            shutil.copyfile(frozen / "score.json", scene / "first/score.json")
        with TemporaryDirectory(dir=scene) as tmp:
            scratch = Path(tmp)
            shell_marks = scratch / "shell_selection.json"
            shell_marks.write_text(json.dumps({"capture": capture}) + "\n")
            shell_room = scratch / "room"
            shell = run_cli(scene, "export-room", "first", "raw", shell_room, "--selection", shell_marks)
            (shell_room / "generated" / shell["glb"]).rename(scene / "native_input.glb")
        info = run_cli(scene, "export-room", "first", "raw", "room_playlatch", "--selection", "selection.json",
                       *(["--repair"] if repair else []))
        shutil.copytree(scene / "room_playlatch", scene / "room_native")
        status = "Both v1 projects ready. Blender unavailable; create the revisions manually or set BLENDER."
        if blender:
            generate_revisions(blender, scene, scene / "room_playlatch/generated" / info["glb"],
                               part, repair)
            if verify:
                verify_revision(scene, part, "split")
                if repair:
                    verify_revision(scene, part, "merge")
            status = "Both v1 projects and Blender revisions ready."
    (scene / "README.md").write_text(
        f"# Capture {capture}\n\n{status}\n\n"
        "From the kit root, activate the trial environment and run "
        "`python -m pip install -r runtime/playlatch/requirements-repair.txt`.\n\n"
        f"Target `{part}`. Follow the [trial protocol](../WP-2C_protocol.md) for the assigned method. "
        "Use a fresh copy per run. Begin manual segmentation with `native_input.glb`. "
        "The two projects contain identical reference v1 geometry for rehearsal. "
        "Reference marks, edit values and prepared v2 meshes are facilitator controls.\n")
    print(f"{scene.name}: {status}", flush=True)


def prepare(output, *, verify=False, data=DATA):
    output = Path(output).resolve()
    if output.is_relative_to((ROOT / "outputs").resolve()):
        raise ValueError("Choose a trial directory outside repository outputs/")
    output.mkdir(parents=True, exist_ok=True)
    staging = output / ".wp2c-preparing"
    staging.mkdir()  # Reserve the destination while assembling or publishing the kit.
    with ExitStack() as cleanup:
        cleanup.callback(shutil.rmtree, staging)
        if any(item != staging for item in output.iterdir()):
            raise ValueError(f"Choose an empty trial directory to preserve existing work: {output}")
        copy_trial_runtime(staging / "runtime")
        for name in ("WP-2C_protocol.md", "WP-2C_scorecard.csv"):
            shutil.copyfile(TRIAL_DOCS / name, staging / name)
        blender = blender_path()
        for folder, capture, part in SCENES:
            prepare_scene(staging / folder, capture, part, data, blender, verify)
        with ExitStack() as rollback:
            for item in staging.iterdir():
                published = item.rename(output / item.name)
                rollback.callback(published.rename, item)
            rollback.pop_all()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, help="new or empty trial workspace")
    parser.add_argument("--data", type=Path, default=DATA, help="capture root containing route-trial/<id>/first")
    parser.add_argument("--verify", action="store_true", help="replay available Blender revisions on scratch rooms")
    args = parser.parse_args()
    try:
        prepare(args.output, verify=args.verify, data=args.data)
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
