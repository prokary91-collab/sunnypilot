import unittest

from openpilot.tools.driver_monitoring.pitch_study import compare, fit_and_check


def sample(pitch, label, learned=-15.0):
  return dict(pose_deg=pitch, learned_deg=learned, label=label)


class TestPitchStudy(unittest.TestCase):
  def test_equivalent_reference(self):
    counts, _ = compare([sample(-30, "down", 0)])
    self.assertEqual(counts["down"]["stock_definite"], 1)
    self.assertEqual(counts["down"]["reference_only_definite"], 1)
    self.assertEqual(counts["down"]["at_risk"], 0)

  def test_counterexample(self):
    counts, reasons = compare([sample(-30, "down"), sample(-14, "forward")])
    self.assertEqual(counts["down"]["at_risk"], 1)
    self.assertEqual(counts["down"]["reference_only_possible"], 0)
    self.assertTrue(reasons)

  def test_ambiguous_threshold(self):
    counts, reasons = compare([sample(-23.3, "unknown")])
    self.assertEqual(counts["unknown"]["stock_definite"], 0)
    self.assertEqual(counts["unknown"]["stock_possible"], 1)
    self.assertTrue(reasons)

  def test_invalid_data(self):
    for row in [sample(-110, "unknown"), sample(0, "DM"), sample(0, "down", float("nan"))]:
      with self.assertRaises(ValueError):
        compare([row])

  def test_no_independent_truth(self):
    self.assertEqual(fit_and_check([sample(-30, "unknown")], [])["status"], "unlabelled data")
    self.assertEqual(fit_and_check([sample(-30, "forward")], [])["status"], "missing controls in fit")

  def test_shift_requires_separation(self):
    train = [sample(-29, "forward"), sample(-40, "down")]
    test = [sample(-28, "forward"), sample(-39, "down")]
    self.assertEqual(fit_and_check(train, test)["status"], "offline fit only")
    self.assertEqual(fit_and_check(train, test + [sample(-28, "down")])["status"], "rejected in check")
    self.assertEqual(fit_and_check(train + [sample(-29, "down")], test)["status"], "rejected in fit")
    self.assertEqual(fit_and_check(train, test + [sample(-31, "forward")])["status"], "rejected in check")


if __name__ == "__main__":
  unittest.main()
