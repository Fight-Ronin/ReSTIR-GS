"""Exercise fit-only authoring, overlapping parts and the saved-selection export path."""
import base64
from contextlib import ExitStack, contextmanager
import copy
from functools import partial
from http.client import HTTPConnection
from io import BytesIO
import json
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from playlatch.adapters import arkitscenes
from playlatch.core import room_export, selection_picker
from playlatch.tests.test_core_scene_agnostic import make_capture, make_template


ROOT = Path(__file__).resolve().parents[2]


@contextmanager
def http_picker(create_server):
    """Use TCP normally. Sandboxes can still exercise HTTP on a connected socket pair."""
    with ExitStack() as stack:
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", 0))
                probe.listen(1)
                with socket.create_connection(probe.getsockname(), timeout=1):
                    pass
                tcp = True
            except PermissionError:
                tcp = False
        if tcp:
            server = create_server()
        else:
            # Only substitute the listener. All requests still go through process_request.
            unbound = partial(selection_picker.PickerServer, bind_and_activate=False)
            with patch.object(selection_picker, "PickerServer", unbound):
                server = create_server()
        stack.enter_context(server)
        if tcp:
            thread = Thread(target=server.serve_forever)
            thread.start()
            stack.callback(thread.join)
            stack.callback(server.shutdown)

        def request(method, path, config=None):
            client = HTTPConnection(*server.server_address, timeout=45)
            if not tcp:
                client.sock, peer = socket.socketpair()
                client.sock.settimeout(45)
                server.process_request(peer, ("127.0.0.1", 0))
            try:
                body = json.dumps(config).encode() if config is not None else None
                client.request(method, path, body, {"Content-Type": "application/json"})
                response = client.getresponse()
                data = response.read()
                if response.getheader("Content-Type") == "application/json":
                    data = json.loads(data)
                return response.status, data
            finally:
                client.close()

        yield server, request, "TCP" if tcp else "socketpair"


def fixture(path):
    source = make_capture()
    views = [source.observation(t) for t in source.registered_stamps()]
    route = dict(fit_stamps=[v.stamp for v in views], time=[v.time_s for v in views],
                 world_to_cam=[v.world_to_cam for v in views], k=[v.k for v in views], size=[v.size for v in views])
    # Two adjacent panels and a third just behind the left panel, within depth tolerance.
    vertices, faces = [], []
    for left, right, z in [(-.6, 0, -2), (0, .6, -2), (-.6, 0, -2.03)]:
        start = len(vertices)
        vertices.extend([(left, -.6, z), (right, -.6, z), (right, .6, z), (left, .6, z)])
        faces.extend([[start, start+1, start+2], [start, start+2, start+3]])
    mesh = dict(vertices=np.array(vertices), faces=np.array(faces), normals=np.tile([0., 0, 1], (6, 1)),
                colors=np.tile(np.uint8([220, 25, 10]), (6, 1)))
    marks = dict(capture="studio", parts=[
        dict(name="Left", fit_stamp=0, outline=[[24.2, 12], [48, 12], [48, 60], [24, 60]],
             normal_filter=dict(axis=[0, 0, 2], min_abs_dot=.8), editable_material=False,
             exclude=[[31, 22], [33, 22], [33, 25]]),
        dict(name="Remainder", fit_stamp=0, outline=[[24, 12], [72, 12], [72, 60], [24, 60]])],
        patches=[dict(name="Plane", fit_stamps=[0, 1], boxes_xyxy=[[30, 30, 40, 42], [40, 30, 50, 42]],
                      min_rgb=10, max_rgb=225, visual_only=False)])
    score = dict(segments=[dict(from_s=1, to_s=1, risk=.05, actual_risk=.7)])
    session = selection_picker.SelectionSession(mesh, route, source, "studio", path, score=score)
    return session, marks


class PickerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.output = self.root / "selection.json"
        self.session, self.marks = fixture(self.output)

    def test_http_round_trip(self):
        def create():
            return selection_picker.PickerServer(("127.0.0.1", 0), self.session)

        _, request, _ = self.enterContext(http_picker(create))
        status, page = request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"<canvas", page)
        status, state = request("GET", "/api/state")
        self.assertEqual((status, state["capture_id"]), (200, "studio"))
        self.assertEqual(state["selection"], dict(capture="studio", parts=[], patches=[]))
        frame = state["frames"][1]
        self.assertEqual((frame["index"], frame["stamp"], frame["time_s"], frame["size"]), (1, 1, 1, [96, 72]))
        self.assertAlmostEqual(frame["depth_valid_fraction"], 70/72)
        self.assertEqual(frame["risk"], dict(from_s=1, to_s=1, value=.7, high=True, metric="actual_risk"))
        for query, color in [("", [120, 140, 150]), ("&depth=1", [236, 76, 152])]:
            status, data = request("GET", "/api/frame?stamp=0"+query)
            image = Image.open(BytesIO(data))
            self.assertEqual((status, image.format, image.size), (200, "PNG", (96, 72)))
            self.assertEqual(list(image.getpixel((0, 0))), color)
        self.assertEqual(request("GET", "/api/frame?stamp=10")[0], 400)
        status, results = request("POST", "/api/preview", self.marks)
        self.assertEqual(status, 200, results.get("error"))
        self.assertEqual([p["faces"] for p in results["parts"]], [2, 2])
        part = results["parts"][0]
        self.assertEqual(part["bounds"], dict(min=[-.6, -.6, -2], max=[0, .6, -2], span=[.6, 1.2, 0]))
        self.assertGreater(part["coverage"], .8)
        self.assertGreater(part["containment"], .9)
        overlay = Image.open(BytesIO(base64.b64decode(part["png_base64"])))
        self.assertEqual((overlay.format, overlay.width), ("PNG", 640))
        plane, = results["patches"]
        self.assertEqual(plane["valid_depth_samples"], 240)
        self.assertGreater(plane["faces"], 0)
        self.assertGreater(plane["vertices"], 2)
        image = np.asarray(Image.open(BytesIO(base64.b64decode(plane["png_base64"]))))
        for color in [[36, 220, 92], [255, 198, 40]]:
            self.assertTrue((image == color).all(axis=2).any())
        self.assertFalse(self.output.exists())
        status, saved = request("POST", "/api/save", self.marks)
        self.assertEqual((status, saved["saved"], saved["preview"]), (200, str(self.output), results))
        clean = json.loads(self.output.read_text())
        self.assertEqual(clean["parts"][0]["outline"][0], [24, 12])
        self.assertIsInstance(clean["parts"][0]["outline"][0][0], int)
        self.assertEqual(clean["parts"][0]["normal_filter"]["axis"], [0, 0, 1])
        self.assertFalse(clean["parts"][0]["editable_material"])
        self.assertEqual(clean["patches"], self.marks["patches"])
        self.assertEqual(request("GET", "/api/state")[1]["selection"], clean)
        self.assertEqual(fixture(self.output)[0].selection, clean)

        make_template(self.root / "template")
        result = room_export.export(self.session.mesh, self.session.route, self.session.source, clean,
                                    self.root / "room", template=self.root / "template", repair=True)
        self.assertEqual(result["faces"], dict(RoomShell=2, Left=2, Remainder=2, Plane=plane["faces"]))
        self.assertTrue((self.root / "room/generated" / result["glb"]).is_file())

        for name, change, error in [
            ("collinear", dict(outline=[[1, 1], [2, 2], [3, 3]]), "nonzero pixel area"),
            ("non-fit", dict(fit_stamp=.5), "non-fit exposure"),
            ("missing depth", dict(outline=[[0, 0], [5, 0], [5, 1], [0, 1]]), "no valid depth"),
            ("hole", dict(exclude=[[0, 0], [95, 0], [95, 71], [0, 71]]), "after exclusions"),
            ("wrong stamps", dict(fit_stamps=[0, 1]), "timestamp"),
        ]:
            bad = copy.deepcopy(self.marks)
            bad["parts"][0].update(change)
            for endpoint in ("preview", "save"):
                with self.subTest(name=name, endpoint=endpoint):
                    status, body = request("POST", "/api/"+endpoint, bad)
                    self.assertEqual(status, 400)
                    self.assertIn(error, body["error"])
        self.assertEqual(json.loads(self.output.read_text()), clean)

    def test_independent_selections_and_failed_replace(self):
        config = dict(capture="studio", parts=self.marks["parts"][::-1])
        with self.assertRaisesRegex(ValueError, "Left: no unassigned faces"):
            self.session.preview_selection(config)
        config["parts"] = config["parts"][:1]
        part, = self.session.preview_selection(config)["parts"]
        self.assertEqual(part["faces"], 4)
        patch_mark = self.marks["patches"][0]
        del patch_mark["boxes_xyxy"]
        patch_mark["polygons"] = [[[30, 30], [39, 30], [39, 41], [30, 41]],
                                  [[40, 30], [49, 30], [49, 41], [40, 41]]]
        patch_only = dict(capture="studio", patches=[patch_mark])
        result = self.session.save_selection(patch_only)["preview"]
        self.assertEqual(result["parts"], [])
        self.assertEqual(result["patches"][0]["valid_depth_samples"], 240)
        previous = self.output.read_bytes()
        with patch("playlatch.core.selection_picker.os.replace", side_effect=OSError("replace failed")):
            with self.assertRaisesRegex(OSError, "replace failed"):
                self.session.save_selection(config)
        self.assertEqual(self.output.read_bytes(), previous)
        self.assertEqual(self.session.selection, json.loads(previous))
        self.assertEqual(list(self.root.iterdir()), [self.output])
        patch_mark["max_rgb"] = 0
        with self.assertRaisesRegex(ValueError, "no valid depth"):
            self.session.save_selection(patch_only)
        with self.assertRaisesRegex(ValueError, "capture must match"):
            self.session.preview_selection(dict(capture="other"))


class FrozenPickerTests(unittest.TestCase):
    def check_room(self, capture, expected):
        base = ROOT / "outputs/playlatch"
        route = base / "route-trial" / capture
        frozen = route / "first"
        if not frozen.is_dir():
            self.skipTest(f"Frozen room fixture absent: {frozen}")
        raw = route / "raw"
        if not raw.is_dir():
            raw = base / f"arkitscenes-{capture}"
        self.assertTrue(raw.is_dir(), f"Missing raw capture for existing freeze: {raw}")
        reference = ROOT / f"playlatch/reference/arkit_{capture}_selection.json"
        with TemporaryDirectory() as tmp:
            selection = Path(tmp) / "selection.json"
            config = json.loads(reference.read_text())
            # Also exercise the adapter's legacy preload path on the original room.
            initial = ROOT / "examples/arkit_room/selection.json" if capture == "41069021" else reference
            selection.write_bytes(initial.read_bytes())

            def create():
                return arkitscenes.pick(frozen, raw, selection, capture_id=capture, open_browser=False, serve=False)

            with http_picker(create) as (_, request, transport):
                status, state = request("GET", "/api/state")
                self.assertEqual(status, 200)
                self.assertEqual(state["capture_id"], capture)
                self.assertTrue(any(f["risk"] and f["risk"]["high"] for f in state["frames"]))
                self.assertEqual([p["name"] for p in state["selection"]["parts"]], list(expected))
                status, preview = request("POST", "/api/preview", config)
                self.assertEqual(status, 200, preview.get("error"))
                self.assertEqual({p["name"]: p["faces"] for p in preview["parts"]}, expected)
                status, saved = request("POST", "/api/save", config)
                self.assertEqual(status, 200, saved.get("error"))
                self.assertEqual(saved["preview"], preview)
            run = subprocess.run([sys.executable, "-B", "-m", "playlatch", "export-room", str(frozen), str(raw),
                                  str(Path(tmp) / "room"), "--selection", str(selection), "--repair"],
                                 cwd=ROOT, capture_output=True, text=True, check=True)
            exported = json.loads(run.stdout)
            for item in preview["parts"] + preview["patches"]:
                self.assertEqual(exported["faces"][item["name"]], item["faces"])
            if capture == "41069021":
                plane, = preview["patches"]
                self.assertEqual(plane["name"], "ObservedScreen")
                self.assertGreater(plane["faces"], 0)
                self.assertGreater(plane["valid_depth_samples"], 0)
            self.assertTrue((Path(tmp) / "room/generated" / exported["glb"]).is_file())
            print(f"{capture} HTTP ({transport}), {len(state['frames'])} fit frames, "
                  f"export {exported['faces']} -> {exported['glb']}", flush=True)

    def test_41069021(self):
        self.check_room("41069021", dict(DiningTabletop=51))

    def test_42445991(self):
        self.check_room("42445991", dict(DiningTable=155, WickerBasket=130))
