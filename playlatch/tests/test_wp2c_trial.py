"""Exercise the trial handout, picker shutdown and both publication outcomes."""
from collections import Counter
from contextlib import ExitStack, redirect_stdout
import csv
from http.client import HTTPConnection
from io import StringIO
import json
from pathlib import Path
import re
import shutil
import socket
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.parse import unquote, urlsplit
from zipfile import ZipFile

import cv2
import numpy as np

from playlatch.adapters.arkitscenes import digest
from playlatch.checks import prepare_wp2c_trial as trial
from playlatch.core.selection_picker import HTML, PickerServer
from playlatch.tests.test_core_scene_agnostic import make_revision
from playlatch.tests.test_pick_room import fixture


@unittest.skipUnless(shutil.which("node"), "Node.js needed to exercise browser click handlers")
class PickerBrowserTests(unittest.TestCase):
    def run_browser(self, checks, mode=""):
        script = HTML.split("<script>")[1].split("</script>")[0]
        # Exercise the page's own handlers. Only the DOM and network are stand-ins.
        browser = r"""
const assert = require("node:assert/strict");
const elements = new Map();
const document = {getElementById(id) {
  if (!elements.has(id)) elements.set(id, {
    classList:{toggle(){}}, getContext(){return {clearRect(){},drawImage(){},beginPath(){},moveTo(){},
      lineTo(){},closePath(){},stroke(){},fillRect(){}}}, replaceChildren(){},
    getBoundingClientRect(){return {left:0,top:0,width:20,height:20}},
    add(){}, append(){}, dataset:{}, children:[]
  });
  return elements.get(id);
}, createElement(){return {append(){}}}};
const Option = class {}, Image = class {};
const calls = [];
let releaseSave;
let wandReply = {outline:[[1,1],[9,1],[5,9]], pixels:42};
let wandBody;
async function fetch(path, options) {
  calls.push([path,options.method]);
  let data;
  if (path==="/api/state") data = {selection:{parts:[],patches:[]},frames:[
    {index:0, stamp:0, time_s:0, size:[10,10], depth_valid_fraction:1},
    {index:1, stamp:7, time_s:1, size:[10,10], depth_valid_fraction:1}],export_command:"export-room next"};
  if (path==="/api/wand") {
    wandBody=JSON.parse(options.body);
    return {ok:!wandReply.error,json:async()=>structuredClone(wandReply)};
  }
  if (path==="/api/save") {
    await new Promise(resolve=>{releaseSave=resolve});
    data={saved:"selection.json",preview:{parts:[],patches:[]}};
  }
  return {ok:true,json:async()=>data};
}
"""
        subprocess.run(["node", "-e", browser + script + checks, mode], check=True, timeout=8)

    def test_unsaved_confirmation_and_inflight_save(self):
        checks = r"""
(async()=>{
  await new Promise(setImmediate);
  const finish = el("finish").onclick;
  const shutdowns = ()=>calls.filter(([url])=>url==="/api/shutdown").length;
  await finish();
  assert.equal(shutdowns(),0);
  assert.match(el("message").textContent,/Unsaved changes/);
  changed();
  await finish();
  assert.equal(shutdowns(),0);
  if (process.argv[1] !== "discard") {
    const firstSave = el("save").onclick();
    changed();
    await finish();
    assert.equal(shutdowns(),0);
    releaseSave();
    await firstSave;
    await finish();
    assert.equal(shutdowns(),0);
    const secondSave = el("save").onclick();
    releaseSave();
    await secondSave;
  }
  await finish();
  assert.deepEqual(calls.at(-1),["/api/shutdown","POST"]);
  assert.equal(shutdowns(),1);
  assert.match(el("message").textContent,/safely close.*export-room next/s);
})().catch(err=>{console.error(err);process.exitCode=1});
"""
        for mode in ("save", "discard"):
            with self.subTest(mode=mode):
                self.run_browser(checks, mode)

    def test_wand_clicks_and_manual_editing(self):
        self.run_browser(r"""
(async()=>{
  await new Promise(setImmediate);
  el("newPart").onclick();
  const m=mark(), tool=el("clickTool");
  const click=(shiftKey=false)=>canvas.onpointerdown({isPrimary:true,button:0,clientX:10,clientY:12,shiftKey});
  tool.value="draw"; showFrame(1); photo={};
  await click(true);
  assert.deepEqual(wandBody,{stamp:7,x:5,y:6,mode:"object",name:"Part 1"});
  assert.equal(m.fit_stamp,7); assert.deepEqual(m.outline,wandReply.outline);
  el("undo").onclick(); await click();
  assert.deepEqual(m.outline,[[1,1],[9,1],[5,6]]);
  tool.value="plane"; await click();
  assert.equal(wandBody.mode,"plane"); assert.deepEqual(m.outline,wandReply.outline);
  el("ring").onchange({target:{value:"new"}}); await click(true);
  assert.deepEqual(m.exclude,[[[5,6]]]);
  el("ring").onchange({target:{value:"outline"}});
  const count=calls.length;
  showFrame(0); photo={}; await click();
  assert.equal(calls.length,count); assert.equal(m.fit_stamp,7);
  el("clearRing").onclick(); await click();
  assert.equal(calls.length,count); // An exclusion still pins the part's frame.
  el("newPart").onclick(); showFrame(1); photo={};
  wandReply={error:"Clicked pixel has no valid depth"};
  await click();
  assert.equal(mark().fit_stamp,0); assert.deepEqual(mark().outline,[]);
  assert.match(el("message").textContent,/no valid depth/); assert.equal(el("workspace").inert,false);
})().catch(err=>{console.error(err);process.exitCode=1});
""")


class PickerExitTests(unittest.TestCase):
    def test_close_returns_json_and_stops_serving(self):
        with ExitStack() as stack:
            session, _ = fixture(Path(stack.enter_context(TemporaryDirectory())) / "selection.json")
            address = ("127.0.0.1", 0)
            server = None
            try:
                server = PickerServer(address, session)
                with socket.create_connection(server.server_address, timeout=1):
                    pass
            except PermissionError:
                if server is not None:
                    server.server_close()
                # A readable byte stands in for a pending accept. Still use the
                # real serve_forever loop, handler thread and shutdown method.
                server = PickerServer(address, session, bind_and_activate=False)
                server.socket.close()
                server.socket, wake = socket.socketpair()
                stack.enter_context(wake)

                def pair_client():
                    client = HTTPConnection(*address, timeout=4)
                    client.sock, peer = socket.socketpair()
                    client.sock.settimeout(4)

                    def accept():
                        server.socket.recv(1)
                        return peer, address

                    server.get_request = accept
                    wake.sendall(b"1")
                    return client

                connect = pair_client
                transport = "socketpair"
            else:
                def connect():
                    return HTTPConnection(*server.server_address, timeout=4)

                transport = "TCP"
            stack.enter_context(server)
            serving = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
            serving.start()
            try:
                client = connect()
                try:
                    client.request("GET", "/")
                    page = client.getresponse().read().decode()
                    footer = re.search(r'<footer id="actions".*?</footer>', page, re.S).group()
                    self.assertIn('<button id="finish">Done &amp; close</button>', footer)
                    self.assertIn("Unsaved changes in editor. Save first or click Done & close again to exit.", page)
                finally:
                    client.close()
                client = connect()
                try:
                    client.request("POST", "/api/shutdown", b"{}", {"Content-Type": "application/json"})
                    response = client.getresponse()
                    self.assertEqual((response.status, json.load(response)), (200, {"closed": True}))
                finally:
                    client.close()
                serving.join(4)
                self.assertFalse(serving.is_alive(), "shutdown did not stop serve_forever")
                print(f"Picker shutdown ({transport}): 200 JSON, serve_forever returned")
            finally:
                if serving.is_alive():
                    server.shutdown()
                    serving.join(4)


class TrialDocumentTests(unittest.TestCase):
    def test_local_links(self):
        for doc in ("execution_plan.md", "README.md", "trials/WP-2C_protocol.md"):
            page = trial.ROOT / "docs" / doc
            for destination in re.findall(r"\]\(([^)]+)\)", page.read_text()):
                link = urlsplit(destination)
                if not link.scheme and not link.netloc and link.path:
                    with self.subTest(page=doc, link=destination):
                        self.assertTrue((page.parent / unquote(link.path)).exists())

    def test_scorecard(self):
        fields = ("participant_id order scene_id method machine_wait_s pick_or_prepare_s authoring_edit_s "
                  "reimport_rebind_s human_active_total_s silent_misbindings blocked_safely "
                  "gameplay_attachment_survived exported_v2_voluntarily notes").split()
        with (trial.TRIAL_DOCS / "WP-2C_scorecard.csv").open(newline="") as stream:
            reader = csv.DictReader(stream, strict=True)
            self.assertEqual(reader.fieldnames, fields)
            rows = list(reader)
        self.assertEqual(len(rows), 12)
        for row in rows:
            self.assertEqual(set(row), set(fields))
            self.assertTrue(all(row[key] == "" for key in fields[4:]))
        for person in ("P1", "P2", "P3"):
            runs = [row for row in rows if row["participant_id"] == person]
            self.assertEqual([row["order"] for row in runs], list("1234"))
            self.assertEqual(Counter((r["scene_id"], r["method"]) for r in runs),
                             {(s, m): 1 for _, s, _ in trial.SCENES for m in ("native", "playlatch")})


def make_trial_capture(data, references):
    """Write a small ARKit capture, its frozen mesh, and known selection."""
    route = data / "route-trial/studio"
    raw = route / "raw"
    raw.mkdir(parents=True)
    frozen = route / "first"
    frozen.mkdir()
    session, _ = fixture(data / "unused.json")
    # A large background wall makes the ID-preserving merge visibly unsafe.
    mesh = session.mesh
    mesh["vertices"][-4:] = [[-2, -2, -3], [2, -2, -3], [2, 2, -3], [-2, 2, -3]]
    np.savez(frozen / "mesh.npz", **mesh)
    np.savez(frozen / "prediction.npz", **session.route)
    trajectory = []
    with ExitStack() as stack:
        archives = {s: stack.enter_context(ZipFile(raw / f"{s}.zip", "w")) for s in
                    ("lowres_wide", "lowres_depth", "confidence", "lowres_wide_intrinsics")}
        for stamp in session.source.registered_stamps():
            view = session.source.observation(stamp)
            trajectory.append([stamp, np.pi, 0, 0, *view.world_to_cam[:3, 3]])
            depth = (np.maximum(view.depth_m, 0) * 1000).astype("uint16")
            for sensor, image in (("lowres_wide", view.rgb), ("lowres_depth", depth),
                                  ("confidence", np.full(depth.shape, 2, "u1"))):
                archives[sensor].writestr(f"studio_{stamp}.png", cv2.imencode(".png", image)[1].tobytes())
            archives["lowres_wide_intrinsics"].writestr(f"studio_{stamp}.pincam", "96 72 80 80 48 36")
    np.savetxt(raw / "lowres_wide.traj", trajectory)
    lock = {key: {p.name: digest(p) for p in folder.iterdir()}
            for key, folder in (("artifacts", frozen), ("raw", raw))}
    (frozen / "freeze.json").write_text(json.dumps(lock))
    marks = {"capture": "studio", "parts": [
        {"name": "Panel", "fit_stamp": 0, "outline": [[24, 12], [72, 12], [72, 60], [24, 60]]}]}
    (references / "arkit_studio_selection.json").write_text(json.dumps(marks))


class TrialWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(TemporaryDirectory()))
        self.output = self.temp / "trial"

    def test_missing_assets_and_existing_work(self):
        with redirect_stdout(StringIO()) as log:
            trial.prepare(self.output, data=self.temp / "absent", verify=True)
        self.assertEqual(log.getvalue().count("Structure only"), 2)
        runtime = self.output / "runtime/playlatch"
        for name in ("requirements.txt", "requirements-repair.txt"):
            self.assertEqual((runtime / name).read_bytes(), (trial.ROOT / "playlatch" / name).read_bytes())
        protocol = (self.output / "WP-2C_protocol.md").read_text()
        self.assertEqual([line for line in protocol.splitlines() if line.startswith("python -m pip install")],
                         ["python -m pip install -r playlatch/requirements-repair.txt",
                          "python -m pip install -r runtime/playlatch/requirements-repair.txt"])
        for folder, capture, part in trial.SCENES:
            scene = self.output / folder
            self.assertIn("Structure only", (scene / "README.md").read_text())
            self.assertEqual(json.loads((scene / "selection.json").read_text())["capture"], capture)
            self.assertIn(part, json.loads((scene / "edits.json").read_text()))
            self.assertFalse((scene / "room_playlatch").exists())
        with self.assertRaisesRegex(ValueError, "empty trial directory"):
            trial.prepare(self.output)
        with self.assertRaisesRegex(ValueError, "outside repository outputs"):
            trial.prepare(trial.DATA / "wp2c-test")

    def test_synthetic_package_and_revision_oracle(self):
        data = self.temp / "data"
        make_trial_capture(data, self.temp)
        with (patch.object(trial, "SCENES", (("scene", "studio", "Panel"),)),
              patch.object(trial, "REFERENCES", self.temp), patch.object(trial, "blender_path", return_value=None)):
            trial.prepare(self.output, data=data, verify=True)
        scene = self.output / "scene"
        self.assertIn("Blender unavailable", (scene / "README.md").read_text())
        self.assertTrue((scene / "room_native/project.godot").is_file())
        generated = scene / "room_playlatch/generated"
        source, = generated.glob("*.glb")
        original = (generated / "layout.tscn").read_bytes()
        for case, mutation in (("split", "D"), ("merge", "M")):
            make_revision(mutation, source, scene / f"v2_{case}.glb")
            trial.verify_revision(scene, "Panel", case)
        self.assertEqual((generated / "layout.tscn").read_bytes(), original)
        self.assertEqual(list(generated.glob("transfer-*.json")), [])
        # An unexpected publication outcome must fail the preflight.
        (scene / "v2_merge.glb").write_bytes(source.read_bytes())
        with self.assertRaisesRegex(RuntimeError, "expected 1"):
            trial.verify_revision(scene, "Panel", "merge")

    def test_local_room_packages(self):
        available = [(folder, capture, part) for folder, capture, part in trial.SCENES
                     if trial.capture_inputs(trial.DATA, capture)]
        if not available:
            self.skipTest("Local ARKit room fixtures absent")
        trial.prepare(self.output, verify=True)
        for folder, _, _ in available:
            scene = self.output / folder
            self.assertTrue((scene / "native_input.glb").is_file())
            for name in ("room_native", "room_playlatch"):
                room = scene / name
                self.assertTrue((room / "project.godot").is_file())
                self.assertEqual(len(list(room.glob("generated/*.glb"))), 1)
                self.assertFalse(list(room.glob("generated/transfer-*.json")))
            native, = (scene / "room_native/generated").glob("*.glb")
            self.assertEqual(native.read_bytes(), (scene / "room_playlatch/generated" / native.name).read_bytes())
            if trial.blender_path():
                self.assertTrue((scene / "v2_split.glb").is_file())
                self.assertEqual((scene / "v2_merge.glb").exists(), folder == "scene_b_41069021")
