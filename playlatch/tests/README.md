# Room pipeline tests

From the repository root, create a CPython 3.13 environment and run the suite. On the project Mac, Blender 5.3 supplies a compatible interpreter.

```sh
base_python=python3.13
if ! command -v "$base_python" >/dev/null; then
    base_python=/Applications/Blender.app/Contents/Resources/5.3/python/bin/python3.13
fi
venv_dir="${TMPDIR:-$HOME/.cache}/playlatch-repair-venv"
"$base_python" -m venv "$venv_dir"
"$venv_dir/bin/python" -m pip install -r playlatch/requirements-repair.txt
PYTHON="$venv_dir/bin/python" bash playlatch/checks/smoke_baseline.sh
```

For the CLI `freeze` command, also install its mesh extraction and simplification dependencies.

```sh
"$venv_dir/bin/python" -m pip install scikit-image==0.26.0 fast-simplification==0.2.0
```

The smoke runner discovers every test under `playlatch/tests`. It uses `PYTHON`, the active virtual environment, or the setup path above. The Godot integration test reads the local 41069021 capture and its frozen route, exports into a temporary directory, and checks headless import, collision, walking, relocation and re-export. It uses `GODOT` if set, then the bundled executable in `outputs/tools/`, then `godot` on the path. If Godot or the capture is unavailable, unittest reports the skip reason. An invalid explicit `GODOT` path fails the test.

To exercise the transfer matcher alone, or to run the separate 15-case benchmark with the local Blender, Godot and two capture fixtures, use

```sh
"$venv_dir/bin/python" -m unittest playlatch.tests.test_room_transfer
"$venv_dir/bin/python" -m playlatch.checks.check_room_transfer
```

The benchmark creates stable, decimated, renamed, split and merged revisions in a temporary project. It checks the applied materials and translations against Blender face membership for each of the three selected parts.
