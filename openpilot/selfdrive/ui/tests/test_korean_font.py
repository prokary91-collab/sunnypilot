import ast
import unittest
from unittest.mock import patch
from importlib.resources import as_file, files

from PIL import ImageFont
from openpilot.system.ui.lib.application import FONT_DIR, KOREAN_ONROAD_FONT, NOTO_FONTS, gui_app
from openpilot.system.ui.lib.multilang import TRANSLATIONS_DIR, load_translations, multilang


class TestKoreanFont(unittest.TestCase):
  def test_catalog_glyphs(self):
    translations, plurals = load_translations(TRANSLATIONS_DIR.joinpath("app_ko.po"))
    self.assertEqual(translations["Enable sunnypilot"], "써니파일럿 사용")
    self.assertEqual(translations["Cruise"], "크루즈")
    self.assertEqual(translations["REFRESH"], "새로고침")
    values = list(translations.values()) + [v for forms in plurals.values() for v in forms]
    required = set("".join(values)) | set("●|")
    for name in (NOTO_FONTS["ko"], KOREAN_ONROAD_FONT):
      with self.subTest(name=name):
        self._check_face(name, required)

  def test_cn7_parked_glyphs(self):
    # Settings labels and formatted results also include text outside the translation catalog.
    required = set()
    for source in ("selfdrive/ui/sunnypilot/layouts/settings/software.py", "selfdrive/ui/sunnypilot/layouts/settings/cn7_history_view.py",
                   "sunnypilot/modeld_v2/cn7_status.py"):
      tree = ast.parse(files("openpilot").joinpath(source).read_text(encoding="utf-8"))
      for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
          required.update(c for c in node.value if not c.isascii() and not c.isspace())

    self.assertTrue(required)
    with patch.object(multilang, "_language", "ko"), patch.object(gui_app, "_fallback_fonts", {}), gui_app.onroad_fonts(False):
      with (patch("openpilot.system.ui.lib.application.rl.load_font_ex") as load_font,
            patch("openpilot.system.ui.lib.application.rl.set_texture_filter")):
        gui_app.fallback_font()
    loaded = set(map(chr, load_font.call_args.args[2]))
    self.assertFalse(required - loaded, f"Missing from Korean UI atlas: {''.join(sorted(required - loaded))}")
    self._check_face(NOTO_FONTS["ko"], required)

  def _check_face(self, name, required):
    with as_file(FONT_DIR.joinpath(name)) as path:
      font = ImageFont.truetype(str(path), 48)
      # FreeType renders a missing glyph as .notdef, while raylib uses '?'.
      def raster(char):
        mask = font.getmask(char)
        return mask.size, bytes(mask)

      missing = {raster("\uffff"), raster("?")}
      unsupported = {c for c in required if not c.isspace() and c != "?" and raster(c) in missing}
      self.assertFalse(unsupported, f"Missing glyphs in Korean UI: {''.join(sorted(unsupported))}")

  def test_navigation_width(self):
    translations, _ = load_translations(TRANSLATIONS_DIR.joinpath("app_ko.po"))
    with as_file(FONT_DIR.joinpath(NOTO_FONTS["ko"])) as path:
      font = ImageFont.truetype(str(path), 1000)
      # 400 px row minus left inset, icon, gap and right margin, at the larger UI scale.
      available = 400 - 90 - 70 - 20 - 12
      scale = 44 * 1.242 / sum(font.getmetrics())
      for key in ("Device", "Network", "sunnylink", "Toggles", "Software", "Models", "Steering", "Cruise", "Visuals",
                  "Display", "OSM", "Trips", "Vehicle", "Firehose", "Developer"):
        width = sum(font.getlength(c) for c in translations.get(key, key)) * scale
        self.assertLessEqual(width, available, key)

  def test_driving_font_scope(self):
    offroad, onroad = object(), object()
    cached = {NOTO_FONTS["ko"]: offroad, KOREAN_ONROAD_FONT: onroad}
    with patch.object(multilang, "_language", "ko"), patch.object(gui_app, "_fallback_fonts", cached):
      self.assertIs(gui_app.fallback_font(), offroad)
      with gui_app.onroad_fonts(True):
        self.assertFalse(gui_app.korean_ui)
        self.assertIs(gui_app.fallback_font(), onroad)
      self.assertTrue(gui_app.korean_ui)
      self.assertIs(gui_app.fallback_font(), offroad)
