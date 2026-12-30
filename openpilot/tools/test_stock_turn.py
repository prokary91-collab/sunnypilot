"""Offline regression checks for stock turn pulses. No camera, device or network.

Run from this checkout with Python 3.12 and NumPy.
The event and encoder inputs are simulated. This does not run a driving model.
"""
import ast
from pathlib import Path
from types import SimpleNamespace as NS
import unittest

import numpy as np

# Allow this standalone check to live under the repository's tools directory.
ROOT = next(p for p in Path(__file__).resolve().parents if (p / "openpilot/selfdrive/modeld/modeld.py").is_file())
DESIRE = NS(none=0, turnLeft=1, turnRight=2, laneChangeLeft=3, laneChangeRight=4, keepLeft=5, keepRight=6)
LOG = NS(Desire=DESIRE, LaneChangeState=NS(off=0, preLaneChange=1, laneChangeStarting=2, laneChangeFinishing=3),
         LaneChangeDirection=NS(none=0, left=1, right=2))
CUSTOM = NS(ModelDataV2SP=NS(TurnDirection=NS(none=0, turnLeft=1, turnRight=2)))


def cs(side=0, speed=5., **changes):
  values = dict(leftBlinker=side == 1, rightBlinker=side == 2, leftBlindspot=False, rightBlindspot=False,
                vEgo=speed, steeringPressed=False, steeringTorque=0., brakePressed=False, standstill=speed == 0.)
  return NS(**(values | changes))


def parse(root, rel):
  file = root / "openpilot" / rel
  return ast.parse(file.read_text(encoding="utf-8"), filename=str(file))


def load_helpers(root):
  # Test the complete original controller functions with substitute parameter and enum interfaces.
  env = dict(log=LOG, custom=CUSTOM, DT_MDL=.05, CV=NS(MPH_TO_MS=.44704))
  for rel in ("sunnypilot/selfdrive/controls/lib/auto_lane_change.py",
              "sunnypilot/selfdrive/controls/lib/lane_turn_desire.py",
              "selfdrive/controls/lib/desire_helper.py"):
    tree = parse(root, rel)
    tree.body = [n for n in tree.body if not isinstance(n, (ast.Import, ast.ImportFrom))]
    exec(compile(tree, rel, "exec"), env)
  return env


def stock_logic(root):
  mod = parse(root, "selfdrive/modeld/modeld.py")
  model = next(n for n in mod.body if isinstance(n, ast.ClassDef) and n.name == "ModelState")
  run = next(n for n in model.body if isinstance(n, ast.FunctionDef) and n.name == "run")
  # Extract the actual three rising-edge statements from ModelState.run.
  start = next(i for i, n in enumerate(run.body) if ast.unparse(n).startswith("inputs['desire_pulse'][0] = 0"))
  ops = run.body[start:start+3]
  assert "self.npy['desire']" in ast.unparse(ops[1]) and "self.prev_desire" in ast.unparse(ops[2])
  pulse = compile(ast.Module(body=ops, type_ignores=[]), "modeld.py", "exec")
  main = next(n for n in mod.body if isinstance(n, ast.FunctionDef) and n.name == "main")
  init = next(n for n in main.body if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "DH")
  gate = next(n for n in mod.body if isinstance(n, ast.ClassDef) and n.name == "TurnDesireGate")
  new_gate = next(n for n in main.body if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "turn_gate")
  apply_gate = next(n for n in ast.walk(main) if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "desire")
  return (pulse, compile(ast.Expression(init.value), "modeld.py", "eval"),
          compile(ast.Module(body=[gate, new_gate], type_ignores=[]), "modeld.py", "exec"),
          compile(ast.Expression(apply_gate.value), "modeld.py", "eval"))


class State(dict):
  def __init__(self):
    super().__init__()
    self.updated = {"carState": True}
    self.valid = {"carState": True}


class Harness:
  def __init__(self, root=ROOT):
    self.env = load_helpers(root)
    self.edge, self.create, self.init_gate, self.apply_gate = stock_logic(root)

  def helper(self, default=False, enabled=True, lane_mode=2):
    params = {"LaneTurnValue": 20., "LaneTurnDesire": enabled, "AutoLaneChangeTimer": lane_mode,
              "AutoLaneChangeBsmDelay": True}
    self.env["Params"] = lambda: NS(get_bool=lambda key: bool(params[key]), get=lambda key, **kw: params[key])
    return self.env["DesireHelper"]() if default else eval(self.create, self.env)

  def simulate(self, frames, default=False, enabled=True, lane_mode=2, interval=None, stale=(), invalid=(), reset=(), fingerprint="HYUNDAI_ELANTRA_HEV_2024"):
    d = self.helper(default, enabled, lane_mode)
    if interval is not None:
      d.turn_repulse = interval
    mock = NS(npy={"desire": np.zeros(8, dtype=np.float32)}, prev_desire=np.zeros(8, dtype=np.float32))
    vec = np.zeros(8, dtype=np.float32)
    sm = State()
    env = {"np": np, "inputs": {"desire_pulse": vec}, "self": mock, "DH": d, "log": LOG, "sm": sm, "CP": NS(carFingerprint=fingerprint)}
    exec(self.init_gate, env)
    pulses, states = [], []
    for i, (s, active) in enumerate(frames):
      # The runner consumes the previous completed update, then processes this state.
      vec.fill(0)
      sm["carState"] = s
      sm.updated["carState"] = i not in stale
      sm.valid["carState"] = i not in invalid
      if i in reset:
        mock.prev_desire.fill(0)
      vec[d.desire if default else eval(self.apply_gate, env)] = 1
      exec(self.edge, env)
      pulses.extend((i, int(k)) for k in np.flatnonzero(mock.npy["desire"]))
      d.update(s, active, 0.)
      states.append((d.lane_turn_direction, d.lane_change_state, d.lane_change_direction))
    return pulses, states


def stream(*runs):
  return [(state, True) for state, n in runs for _ in range(n)]


class TestStockTurn(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    cls.h = Harness()

  def test_incident_duration(self):
    frames = stream((cs(1), 146), (cs(), 80))
    before, old_states = self.h.simulate(frames, default=True)
    after, new_states = self.h.simulate(frames)
    self.assertEqual(before, [(1, 1), (99, 1)])
    self.assertEqual(after, [(1, 1)])
    self.assertEqual(old_states, new_states)

  def test_right_and_long_signal(self):
    self.assertEqual(self.h.simulate(stream((cs(2), 325)))[0], [(1, 2)])

  def test_short_turns_and_boundary(self):
    for n in (2, 3, 76, 97, 98, 99, 100, 196, 197):
      self.assertEqual(self.h.simulate(stream((cs(1), n), (cs(), 10)))[0], [(1, 1)])

  def test_two_distinct_signals(self):
    self.assertEqual(self.h.simulate(stream((cs(1), 148), (cs(), 20), (cs(1), 117)))[0], [(1, 1), (169, 1)])

  def test_stationary_and_restart(self):
    for runs in [((cs(1, 0), 212), (cs(1), 120)), ((cs(1), 97), (cs(1, 0), 1), (cs(1), 120)),
                 ((cs(1), 20), (cs(1, 0), 300), (cs(1), 145))]:
      self.assertEqual(self.h.simulate(stream(*runs))[0], [(1, 1)])

  def test_direction_switch_at_boundary(self):
    frames = stream((cs(1), 97), (cs(2), 10))
    self.assertEqual(self.h.simulate(frames), self.h.simulate(frames, default=True))

  def test_disabled(self):
    self.assertEqual(self.h.simulate(stream((cs(1), 250)), enabled=False)[0], [])

  def test_blindspot_or_hazard(self):
    for s in (cs(1, leftBlindspot=True), cs(2, rightBlindspot=True), cs(1, rightBlinker=True)):
      self.assertEqual(self.h.simulate(stream((s, 200)))[0], [])

  def test_lane_change_is_unmodified(self):
    frames = stream((cs(), 10), (cs(1, 22.), 55), (cs(), 30))
    actual = self.h.simulate(frames)
    self.assertEqual(actual, self.h.simulate(frames, default=True))
    self.assertTrue(any(k == DESIRE.laneChangeLeft for _, k in actual[0]))

  def test_default_runner_custom_interval(self):
    frames = stream((cs(1), 121))
    self.assertEqual(self.h.simulate(frames, default=True, interval=56)[0], [(1, 1), (57, 1), (113, 1)])

  def test_blindspot_speed_and_hazard_do_not_rearm(self):
    for side in (1, 2):
      for interrupted in [cs(side, leftBlindspot=True, rightBlindspot=True), cs(side, speed=9.), cs(1, rightBlinker=True)]:
        for n in (1, 4, 130):
          frames = stream((cs(side), 40), (interrupted, n), (cs(side), 122))
          self.assertEqual(self.h.simulate(frames)[0], [(1, side)])

  def test_cancel_first_pending_pulse(self):
    for side in (1, 2):
      for cancelled in (cs(), cs(side, 20 * .44704), cs(1, rightBlinker=True),
                        cs(side, leftBlindspot=True, rightBlindspot=True), cs(side, float("nan"))):
        self.assertEqual(self.h.simulate(stream((cs(side), 1), (cancelled, 3)))[0], [])
      self.assertEqual(self.h.simulate(stream((cs(side), 1), (cs(3 - side), 22)))[0], [(2, 3 - side)])

  def test_initial_block_clears(self):
    self.assertEqual(self.h.simulate(stream((cs(1, leftBlindspot=True), 20), (cs(1), 122)))[0], [(21, 1)])

  def test_independent_turns_with_and_without_opposite_direction(self):
    for side in (1, 2):
      first, second = cs(side), cs(3-side)
      self.assertEqual(self.h.simulate(stream((first, 10), (second, 10), (first, 10)))[0],
                       [(1, side), (11, 3-side), (21, side)])
      self.assertEqual(self.h.simulate(stream((first, 10), (cs(), 2), (first, 10)))[0], [(1, side), (13, side)])
      self.assertEqual(self.h.simulate(stream((first, 10), (cs(), 1), (first, 10)))[0], [(1, side)])

  def test_no_rearm_from_repeated_stale_or_invalid_sample(self):
    frames = stream((cs(1), 10), (cs(), 2), (cs(1), 10))
    for key in ("stale", "invalid"):
      self.assertEqual(self.h.simulate(frames, **{key: [11]})[0], [(1, 1)])
      self.assertEqual(self.h.simulate(stream((cs(1), 230)), **{key: [1]})[0], [])

  def test_cancelled_turn_not_replayed_after_missed_first_pulse(self):
    for blocked in (cs(1, leftBlindspot=True), cs(1, 9.), cs(), cs(1, rightBlinker=True)):
      self.assertEqual(self.h.simulate(stream((cs(1), 1), (blocked, 1), (cs(1), 149)))[0], [])
    frames = stream((cs(1), 8), (cs(2), 1), (cs(1), 116), (cs(), 2), (cs(1), 5))
    self.assertEqual(self.h.simulate(frames)[0], [(1, 1), (128, 1)])

  def test_mixed_input_only_removes_existing_turn_pulses(self):
    rng = np.random.default_rng(13)
    states = [cs(), cs(1), cs(2), cs(1, 0), cs(2, 0), cs(1, 9.), cs(2, 9.),
              cs(1, leftBlindspot=True), cs(2, rightBlindspot=True), cs(1, rightBlinker=True)]
    frames = stream(*[(states[int(rng.integers(len(states)))], int(rng.choice([1, 2, 3, 14, 99]))) for _ in range(450)])
    before, prev = self.h.simulate(frames, default=True)
    after, curr = self.h.simulate(frames, stale=range(35, len(frames), 29), invalid=range(78, len(frames), 121))
    self.assertEqual(prev, curr)
    self.assertTrue(set(after).issubset(before))
    self.assertEqual([p for p in before if p[1] not in (1, 2)], [p for p in after if p[1] not in (1, 2)])

  def test_other_platforms_pass_through(self):
    frames = stream((cs(1), 220))
    self.assertEqual(self.h.simulate(frames, fingerprint="OTHER"), self.h.simulate(frames, default=True))

  def test_model_switch_does_not_reissue(self):
    frames = stream((cs(1), 122))
    self.assertEqual(self.h.simulate(frames, reset=[5, 20, 98])[0], [(1, 1)])

  def test_non_turn_inputs_pass_through(self):
    env = {"log": LOG}
    exec(self.h.init_gate, env)
    for candidate in (0, 3, 4, 5, 6):
      for fresh in (True, False):
        self.assertEqual(env["turn_gate"].update(candidate, cs(1), 5., fresh), candidate)


if __name__ == "__main__":
  unittest.main()
