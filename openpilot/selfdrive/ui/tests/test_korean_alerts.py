import unittest
from types import SimpleNamespace
from unittest.mock import patch

from openpilot.selfdrive.ui.onroad import alert_text
from openpilot.system.ui.lib.multilang import TRANSLATIONS_DIR, load_translations


class TestKoreanAlerts(unittest.TestCase):
  def setUp(self):
    self.translations, _ = load_translations(TRANSLATIONS_DIR.joinpath("app_ko.po"))
    self.language = SimpleNamespace(language="ko")
    self.enterContext(patch.object(alert_text, "multilang", self.language))
    self.enterContext(patch.object(alert_text, "tr", lambda key: self.translations.get(key, key)))

  def test_driver_prompts(self):
    for source, expected in [
      ("Touch Steering Wheel: No Face Detected", "얼굴 미감지! 운전대를 잡으세요"),
      ("Touch Steering Wheel", "운전대를 잡으세요"),
      ("Driver Unresponsive", "운전자 반응 없음"),
      ("TAKE CONTROL IMMEDIATELY", "즉시 직접 운전하세요"),
      ("BRAKE!", "즉시 브레이크를 밟으세요!"),
      ("1 minute Left", "1분 남음"),
      ("2 minutes Left", "2분 남음"),
    ]:
      with self.subTest(source=source):
        self.assertEqual(alert_text.translate_alert(source), expected)

  def test_preserve_units_and_values(self):
    for source, values in [
      ("Drive above 45 km/h to engage", ["45 km/h"]),
      ("Steer Assist Unavailable Below 25 mph", ["25 mph"]),
      ("Calibrating: 63%", ["63%"]),
      ("Remount Device (Pitch: -2.1°, Yaw: 3.2°)", ["-2.1°", "3.2°"]),
      ("Gas: 30%, Steer: -55%", ["30%", "-55%"]),
    ]:
      with self.subTest(source=source):
        result = alert_text.translate_alert(source)
        self.assertNotEqual(result, source)
        for value in values:
          self.assertIn(value, result)

  def test_fallback(self):
    for source in ("", "Unknown {name}", "2 minutes Left (new)", "운전대를 잡으세요"):
      self.assertEqual(alert_text.translate_alert(source), source)
    self.translations.pop("{} minutes Left")
    self.assertEqual(alert_text.translate_alert("1 minute Left"), "1 minute Left")
    self.language.language = "en"
    self.assertEqual(alert_text.translate_alert("BRAKE!"), "BRAKE!")
