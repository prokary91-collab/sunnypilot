import unittest
from importlib.resources import as_file

from PIL import ImageFont
from openpilot.system.ui.lib.application import FONT_DIR, NOTO_FONTS
from openpilot.system.ui.lib.multilang import TRANSLATIONS_DIR, load_translations


class TestKoreanFont(unittest.TestCase):
  def test_catalog_glyphs(self):
    translations, plurals = load_translations(TRANSLATIONS_DIR.joinpath("app_ko.po"))
    self.assertEqual(translations["Enable sunnypilot"], "써니파일럿 사용")
    self.assertEqual(translations["Cruise"], "크루즈")
    self.assertEqual(translations["REFRESH"], "새로고침")
    values = list(translations.values()) + [v for forms in plurals.values() for v in forms]
    required = set("".join(values)) | set("●|")
    with as_file(FONT_DIR.joinpath(NOTO_FONTS["ko"])) as path:
      font = ImageFont.truetype(str(path), 48)
      # FreeType renders a missing glyph as .notdef, while raylib uses '?'.
      def raster(char):
        mask = font.getmask(char)
        return mask.size, bytes(mask)

      missing = {raster("\uffff"), raster("?")}
      unsupported = {c for c in required if not c.isspace() and c != "?" and raster(c) in missing}
      self.assertFalse(unsupported, f"Missing glyphs in Korean UI: {''.join(sorted(unsupported))}")
