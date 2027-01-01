"""Offline checks of CN7 0.8. No camera, network, params writes or vehicle."""
import ast
from collections import Counter
from importlib.util import find_spec
from pathlib import Path
from types import SimpleNamespace as NS
import os
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from openpilot.sunnypilot.modeld_v2 import cn7_chronos as cn, cn7_offroad, cn7_status
from openpilot.sunnypilot.modeld_v2.cn7_diagnostic import Trial
from openpilot.sunnypilot.modeld_v2.cn7_parked06 import ParkedComparison
from openpilot.sunnypilot.modeld_v2.parse_model_outputs import Parser
from openpilot.tools.test_stock_turn import Harness, LOG, ROOT, State, cs, parse, stream
from openpilot.tools.test_cn7_parked06 import sample


def bundle():
  file = NS(fileName=cn.FILENAME, downloadUri=NS(sha256=cn.SHA256))
  return NS(models=[NS(artifact=file)], runner="tinygrad", ref=cn.REF, generation=12, is20hz=True, internalName="C1.1")


def block(body):
  return compile(ast.Module(body=body, type_ignores=[]), "modeld.py", "exec")


def section(body, start, end):
  i = next(k for k, n in enumerate(body) if ast.unparse(n).startswith(start))
  j = next(k for k, n in enumerate(body) if k > i and ast.unparse(n).startswith(end))
  return body[i:j]


class TestSelection(unittest.TestCase):
  @patch.dict(os.environ, {"COMBINED_MODEL_PKL": ""})
  def test_exact_model(self):
    path = "/models/" + cn.FILENAME
    self.assertTrue(cn.is_small_model(bundle(), False, path))
    self.assertFalse(cn.is_small_model(bundle(), True, path))
    self.assertFalse(cn.is_small_model(bundle(), False, "/other.pkl"))
    self.assertFalse(cn.is_small_model(None, False, path))
    for key, value in (("ref", "other"), ("is20hz", False), ("generation", 11), ("runner", "snpe"),
                       ("internalName", "CHRONOS"), ("models", [])):
      b = bundle()
      setattr(b, key, value)
      self.assertFalse(cn.is_small_model(b, False, path))
    b = bundle()
    b.models[0].artifact.downloadUri.sha256 = "x"
    self.assertFalse(cn.is_small_model(b, False, path))
    os.environ["COMBINED_MODEL_PKL"] = path
    self.assertFalse(cn.is_small_model(bundle(), False, path))

  def test_parked_display_is_selection_only(self):
    tree = parse(ROOT, "selfdrive/ui/sunnypilot/layouts/settings/software.py")
    state = NS(CP=NS(carFingerprint=cn.PLATFORM), params=NS(get_bool=lambda key: False),
               chestnut_present=False, active_runner_tinygrad=True)
    env = dict(ui_state=state, get_selected_bundle=lambda p, s: bundle(), cn7_chronos=cn)
    exec(block([n for n in tree.body if getattr(n, "name", "") == "_cn7_selection"]), env)
    value = env["_cn7_selection"]
    self.assertIn("꺼짐", value())
    state.params.get_bool = lambda key: True
    self.assertIn("켜짐", value())
    state.active_runner_tinygrad = False
    self.assertIn("전환", value())
    state.CP = None
    self.assertIn("차종", value())
    state.chestnut_present = True
    self.assertIn("제외", value())


class TestInput(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    # Exercise the actual runner statements with simulated cereal and GPU interfaces.
    cls.stock = Harness()
    mod = parse(ROOT, "sunnypilot/modeld_v2/modeld.py")
    main = next(n for n in mod.body if getattr(n, "name", "") == "main")
    loop = next(n for n in main.body if isinstance(n, ast.While) and "sm.update(0)" in ast.unparse(n))
    cls.gate = block([n for n in main.body if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "cn7_gate"])
    cls.inputs = block(section(loop.body, "desire = DH.desire", "is_rhd =") +
                       section(loop.body, "vec_desire =", "vipc_dropped_frames ="))
    active = next(n for n in ast.walk(loop) if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "blendful_active")
    cls.active = block([active])
    model = next(n for n in mod.body if getattr(n, "name", "") == "ModelState")
    run = next(n for n in model.body if getattr(n, "name", "") == "run")
    cls.edge = block(section(run.body, "desire_key =", "for key in "))

  def simulate(self, frames, interval=98, native=True, invalid=(), other=False, chestnut=False, demo=False, match=True):
    helper = self.stock.helper()
    helper.turn_repulse = interval
    state = State()
    model = NS(chronos_11=match, constants=NS(DESIRE_LEN=8), adapter=NS(is_native=native), desire_key="desire",
               prev_desire=np.zeros(8, np.float32), numpy_inputs={"desire": np.zeros((1, 8) if native else 8, np.float32)})
    env = dict(np=np, log=LOG, sm=state, model=model, self=model, DH=helper, cn7_chronos=cn,
               CP=NS(carFingerprint="OTHER" if other else cn.PLATFORM), demo=demo, CHESTNUT=chestnut)
    exec(self.stock.init_gate, env)
    exec(self.gate, env)
    pulses = []
    for i, (car, lateral) in enumerate(frames):
      state["carState"] = car
      car.canValid = i not in invalid
      exec(self.inputs, env)
      env["inputs"] = {"desire": env["vec_desire"]}
      exec(self.edge, env)
      exec(self.active, env)
      self.assertEqual(env["blendful_active"], helper.desire == LOG.Desire.none and helper.lane_change_state == 0)
      pulses.extend((i, int(k)) for k in np.flatnonzero(model.numpy_inputs["desire"]))
      helper.update(car, lateral, 0.)
    return pulses

  def test_long_turn_both_layouts(self):
    for direction in (1, 2):
      for native in (False, True):
        for interval in (23, 56, 98):
          frames = stream((cs(direction), 325), (cs(), 40))
          self.assertEqual(self.simulate(frames, interval, native), [(1, direction)])

  def test_other_runners_unmodified(self):
    frames = stream((cs(1), 245), (cs(), 10))
    for opts in (dict(other=True), dict(chestnut=True), dict(demo=True), dict(match=False)):
      self.assertEqual(self.simulate(frames, **opts), [(1, 1), (99, 1), (197, 1)])

  def test_cancel_and_new_turn(self):
    for direction in (1, 2):
      self.assertEqual(self.simulate(stream((cs(direction), 240)), invalid=(1,)), [])
      for stop in (cs(), cs(1, rightBlinker=True), cs(direction, 11.), cs(direction, leftBlindspot=True, rightBlindspot=True)):
        self.assertEqual(self.simulate(stream((cs(direction), 1), (stop, 1), (cs(direction), 210))), [])
      frames = stream((cs(direction), 15), (cs(), 2), (cs(direction), 20), (cs(3-direction), 125))
      self.assertEqual(self.simulate(frames), [(1, direction), (18, direction), (38, 3-direction)])

  def test_lane_change_and_straight(self):
    for side in (1, 2):
      frames = stream((cs(), 10), (cs(side, 22.), 55), (cs(), 30))
      self.assertEqual(self.simulate(frames), self.stock.simulate(frames, default=True)[0])
    self.assertEqual(self.simulate(stream((cs(), 160))), [])

  def test_mixed_events_match_stock_filter(self):
    rng = np.random.default_rng(18)
    states = [cs(), cs(1), cs(2), cs(1, 0.), cs(2, 22.), cs(1, 9.), cs(2, 0.), cs(1, rightBlinker=True),
              cs(1, leftBlindspot=True), cs(2, rightBlindspot=True)]
    frames = stream(*[(states[rng.integers(len(states))], int(rng.choice([1, 2, 5, 13, 99]))) for _ in range(300)])
    invalid = range(35, len(frames), 29)
    self.assertEqual(self.simulate(frames, invalid=invalid), self.stock.simulate(frames, invalid=invalid)[0])
    self.assertEqual(self.simulate(frames, match=False), self.stock.simulate(frames, default=True)[0])


class TestRecording(unittest.TestCase):
  def test_recording_exception_disables_only_logging(self):
    tree = parse(ROOT, "sunnypilot/modeld_v2/modeld.py")
    guard = next(n for n in ast.walk(tree) if isinstance(n, ast.If) and ast.unparse(n.test) == "cn7_recording")
    record = block([guard])
    errors = []
    gate = object()
    env = dict(cn7_gate=gate, cn7_recording=True, modelv2_send=NS(modelV2=NS()), cn7_chronos=cn,
               model_output={"lane_lines_stds": np.ones((1, 4, 33, 2))}, cloudlog=NS(exception=errors.append))
    exec(record, env)
    exec(record, env)
    self.assertEqual(len(errors), 1)
    self.assertIs(env["cn7_gate"], gate)
    self.assertFalse(env["cn7_recording"])

  @unittest.skipUnless(find_spec("capnp"), "requires pycapnp and the full cereal schemas")
  def test_message_roundtrip(self):
    from openpilot.cereal import log
    msg = log.Event.new_message()
    model = msg.init("modelV2")
    model.init("laneLines", 4)
    model.action.desiredCurvature = .002
    cn.record_lane_uncertainty(model, {"lane_lines_stds": np.full((1, 4, 33, 2), .2, dtype=np.float32)})
    with log.Event.from_bytes(msg.to_bytes()) as decoded:
      self.assertEqual([len(l.yStd) for l in decoded.modelV2.laneLines], [0, 33, 33, 0])
      self.assertAlmostEqual(decoded.modelV2.action.desiredCurvature, .002)

  def test_parser_to_parked_input(self):
    _, m = sample(0)
    raw = np.zeros((1, 4*33*2*2), dtype=np.float32)
    raw[0, 264:] = np.linspace(-3., -1., 264)
    out = {"lane_lines": raw}
    Parser().parse_mdn("lane_lines", out, (4, 33, 2))
    for line in m.laneLines:
      line.yStd = []
    original = list(m.laneLines[1].y)
    self.assertIsNone(cn7_offroad._inputs(m))
    cn.record_lane_uncertainty(m, out)
    saved = cn7_offroad._inputs(m)
    np.testing.assert_array_equal(saved["lane_lines_stds"][0, 1:3, :, 0], out["lane_lines_stds"][0, 1:3, :, 0])
    self.assertEqual(m.laneLines[1].y, original)
    self.assertFalse(m.laneLines[0].yStd or m.laneLines[3].yStd)
    self.assertEqual(m.action.desiredCurvature, 0.)

  def test_incomplete_or_bad_data(self):
    for value in (None, np.zeros((4, 33)), np.ones((1, 4, 33, 2), dtype=int), float("nan"), float("inf"), -1., 0.):
      _, m = sample(0)
      m.laneLines[1].yStd = m.laneLines[2].yStd = []
      if isinstance(value, float):
        a = np.ones((1, 4, 33, 2))
        a[0, 2, 32, 0] = value
        value = a
      cn.record_lane_uncertainty(m, {"lane_lines_stds": value})
      self.assertIsNone(cn7_offroad._inputs(m))

  def test_preserve_comparison_without_double_blend(self):
    for delta, trust in ((0., 0.), (.0002, .6), (0., .2), (-.0001, 0.)):
      samples = {k: [] for k in ("modelV2", "modelDataV2SP", "carState", "carControl", "controlsState")}
      for i in range(61):
        f, m = sample(i)
        m.action.desiredCurvature = delta
        sp = NS(laneTurnDirection="none", blendfulCurvature=delta, blendfulTrust=trust)
        for name, data in (("modelV2", m), ("modelDataV2SP", sp), ("controlsState", NS(curvature=-.002)),
                           ("carState", NS(canValid=True, vEgo=f.speed, steeringPressed=False, leftBlinker=False, rightBlinker=False)),
                           ("carControl", NS(latActive=True))):
          t = f.timestamp_ns + (20_000_000 if name.startswith("model") else 0)
          samples[name].append((t, NS(logMonoTime=t, valid=True, **{name: data})))
      counts = cn7_offroad._review(samples, Trial(), lambda: True)
      self.assertEqual(counts["c07_left"], 1)
      self.assertEqual(counts["b06_assist"], 1)
      self.assertEqual(counts["blendful_detected"], 61 if delta or trust else 0)
      self.assertEqual(counts["computed"], 0 if delta or trust else 41)

  def test_straights_mirrors_and_exit(self):
    for direction, group in ((-1, "left"), (1, "right")):
      review, counts = ParkedComparison(), Counter()
      for i in range(244):
        bend = 61 <= i < 122
        f, m = sample(i, offset=-direction * .55)
        review.observe(f, m, .002 * direction if bend else 0., counts)
        if i < 61:
          self.assertEqual(review.curves.shift, 0.)
      self.assertEqual(counts["c07_" + group + "_better"], 1)
      self.assertEqual(counts["c07_exit"], 2)
      self.assertLess(abs(review.curves.shift), .01)

  def test_07_restarts_with_mode_and_signal_changes(self):
    for override in ({"lat": True, "manual": False}, {"blinker": True}, {"valid": False}):
      review, counts = ParkedComparison(), Counter()
      for i in range(90):
        review.observe(*sample(i, **(override if i == 48 else {})), -.002, counts)
      self.assertEqual(counts["c07_left"], 0)

  def test_summary_formats(self):
    with tempfile.TemporaryDirectory() as folder, patch.object(cn7_status, "STATUS", Path(folder) / "result"):
      def read():
        return cn7_status.read_status("a", comparison="c07_left")

      cn7_status.write_status("a", "complete", {"computed": 1})
      self.assertEqual(read(), "0.7 자료 없음")
      for n in (-1, True, "2", 3):
        cn7_status.write_status("a", "complete", dict(computed=0, c07_left=2, c07_left_better=n))
        self.assertEqual(read(), "결과 확인 불가")
      cn7_status.write_status("a", "partial", dict(computed=0, c07_left=3, c07_left_better=1, blendful_detected=13))
      self.assertEqual(read(), "일부 총 3  개선 1  악화 0")
      self.assertIn("제외 13", cn7_status.read_status("a"))

  def test_one_snapshot_per_refresh(self):
    with tempfile.TemporaryDirectory() as folder, patch.object(cn7_status, "STATUS", Path(folder) / "result"):
      self.assertEqual(cn7_status.read_status("a"), "대기 중")
      cn7_status.write_status("a", "complete", dict(computed=30, c07_exit=1))
      snapshot = cn7_status.read_snapshot()
      cn7_status.write_status("b", "running", {})
      self.assertEqual(cn7_status.read_status("a", snapshot=snapshot), "완료 · 30")
      self.assertEqual(cn7_status.read_status("a", comparison="c07_exit", snapshot=snapshot), "총 1  개선 0  악화 0")
      self.assertEqual(cn7_status.read_status("a"), "대기 중")
      cn7_status.STATUS.write_bytes(b" " * 8200)
      self.assertEqual(cn7_status.read_status("a"), "결과 확인 불가")


if __name__ == "__main__":
  unittest.main()
