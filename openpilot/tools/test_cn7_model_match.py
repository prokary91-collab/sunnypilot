"""Offline test of model selection with the actual lookup and a temporary model inventory."""
import ast
import os
from difflib import SequenceMatcher
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest

LOOKUP = Path(__file__).resolve().parents[1] / "sunnypilot/selfdrive/controls/lib/nnlc/helpers.py"
CAR = "HYUNDAI_ELANTRA_HEV_2024"


def select(directory, car=CAR, steer="torque", eps=b""):
  tree = ast.parse(LOOKUP.read_text(encoding="utf-8"))
  tree.body = [node for node in tree.body if isinstance(node, ast.FunctionDef)]
  structs = NS(CarParams=NS(SteerControlType=NS(torque="torque")))
  env = dict(structs=structs, os=os, SequenceMatcher=SequenceMatcher, TORQUE_NN_MODEL_PATH=str(directory),
             MOCK_MODEL_PATH=str(directory / "MOCK.json"))
  exec(compile(tree, str(LOOKUP), "exec"), env)
  return env["get_nn_model_path"](NS(carFingerprint=car, steerControlType=steer, carFw=[NS(ecu="eps", fwVersion=eps)]))


class TestModelMatch(unittest.TestCase):
  def test_no_other_year_or_partial_fingerprint(self):
    with TemporaryDirectory() as temp:
      base = Path(temp)
      for name in ("HYUNDAI_ELANTRA_HEV_2021", CAR + "_EXTRA", CAR + " b'ABC0'", "MOCK"):
        (base / (name + ".json")).touch()
      for fw in (b"", b"ABC1"):
        self.assertEqual(select(base, eps=fw), (str(base / "MOCK.json"), "MOCK", False))

  def test_exact_year_and_eps(self):
    with TemporaryDirectory() as temp:
      base = Path(temp)
      (base / (CAR + ".json")).touch()
      self.assertEqual(select(base, eps=b"ABCD")[1:], (CAR, True))
      eps_name = CAR + " b'ABCD'"
      (base / (eps_name + ".json")).touch()
      self.assertEqual(select(base, eps=b"ABCD")[1:], (eps_name, True))
      self.assertEqual(select(base, steer="angle")[1:], ("MOCK", False))

  def test_empty_directory(self):
    with TemporaryDirectory() as temp:
      self.assertEqual(select(Path(temp))[1:], ("MOCK", False))

  def test_other_year_preserved(self):
    with TemporaryDirectory() as temp:
      car = "HYUNDAI_ELANTRA_HEV_2021"
      (Path(temp) / (car + ".json")).touch()
      self.assertEqual(select(Path(temp), car)[1:], (car, True))


if __name__ == "__main__":
  unittest.main()
