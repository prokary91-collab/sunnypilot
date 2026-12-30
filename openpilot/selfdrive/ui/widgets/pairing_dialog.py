import raylib_nb as rl
import time

from openpilot.common.qrcode import make_texture
from openpilot.common.swaglog import cloudlog
from openpilot.system.ui.widgets import Widget
from openpilot.system.ui.lib.application import FONT_SCALE, FontWeight, gui_app
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.lib.wrap_text import wrap_text
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.widgets.button import IconButton
from openpilot.selfdrive.ui.ui_state import ui_state


class PairingDialog(Widget):
  """Dialog for device pairing with QR code."""

  QR_REFRESH_INTERVAL = 300  # 5 minutes in seconds

  def __init__(self):
    super().__init__()
    self.qr_texture: rl.Texture | None = None
    self.last_qr_generation = float('-inf')
    self._close_btn = IconButton(gui_app.texture("icons/close.png", 80, 80))
    self._close_btn.set_click_callback(gui_app.pop_widget)

  def _generate_qr_code(self) -> None:
    try:
      if self.qr_texture and self.qr_texture.id != 0:
        rl.unload_texture(self.qr_texture)
      self.qr_texture = make_texture(ui_state.prime_state.get_pairing_url())
    except Exception:
      cloudlog.exception("QR code generation failed")
      self.qr_texture = None

  def _check_qr_refresh(self) -> None:
    current_time = time.monotonic()
    if current_time - self.last_qr_generation >= self.QR_REFRESH_INTERVAL:
      self._generate_qr_code()
      self.last_qr_generation = current_time

  def _update_state(self):
    if ui_state.prime_state.is_paired():
      gui_app.pop_widget()

  def _pairing_title(self) -> str:
    return tr("Pair your device to your comma account")

  @staticmethod
  def _draw_lines(font: rl.Font, lines: list[str], x: float, y: float, size: int, advance: float) -> None:
    if gui_app.korean_ui:
      for idx, line in enumerate(lines):
        rl.draw_text_ex(font, line, rl.Vector2(x, y + idx * advance), size, 0.0, rl.BLACK)
    else:
      rl.draw_text_ex(font, "\n".join(lines), rl.Vector2(x, y), size, 0.0, rl.BLACK)

  def _render(self, rect: rl.Rectangle) -> int:
    rl.clear_background(rl.Color(224, 224, 224, 255))

    self._check_qr_refresh()

    margin = 70
    content_rect = rl.Rectangle(rect.x + margin, rect.y + margin, rect.width - 2 * margin, rect.height - 2 * margin)
    y = content_rect.y

    # Close button
    close_size = 80
    pad = 20
    close_rect = rl.Rectangle(content_rect.x - pad, y - pad, close_size + pad * 2, close_size + pad * 2)
    self._close_btn.render(close_rect)

    y += close_size + 40

    # Title
    title = self._pairing_title()
    title_font = gui_app.font(FontWeight.NORMAL)
    left_width = int(content_rect.width * 0.5 - 15)

    title_size = 54 if gui_app.korean_ui else 75
    title_advance = title_size * FONT_SCALE * 1.12 if gui_app.korean_ui else title_size
    title_wrapped = wrap_text(title_font, title, title_size, left_width)
    self._draw_lines(title_font, title_wrapped, content_rect.x, y, title_size, title_advance)
    y += len(title_wrapped) * title_advance + (36 if gui_app.korean_ui else 60)

    # Two columns: instructions and QR code
    remaining_height = content_rect.height - (y - content_rect.y)
    right_width = content_rect.width // 2 - 20

    # Instructions
    self._render_instructions(rl.Rectangle(content_rect.x, y, left_width, remaining_height))

    # QR code
    qr_size = min(right_width, content_rect.height) - 40
    qr_x = content_rect.x + left_width + 40 + (right_width - qr_size) // 2
    qr_y = content_rect.y
    self._render_qr_code(rl.Rectangle(qr_x, qr_y, qr_size, qr_size))

    return -1

  def _pairing_steps(self) -> list[str]:
    return [
      tr("Go to https://connect.comma.ai on your phone"),
      tr("Click \"add new device\" and scan the QR code on the right"),
      tr("Bookmark connect.comma.ai to your home screen to use it like an app"),
    ]

  def _render_instructions(self, rect: rl.Rectangle) -> None:
    instructions = self._pairing_steps()
    size = 36 if gui_app.korean_ui else 47
    advance = size * FONT_SCALE * 1.14 if gui_app.korean_ui else size
    font = gui_app.font(FontWeight.BOLD)
    y = rect.y

    for i, text in enumerate(instructions):
      circle_radius = 25
      circle_x = rect.x + circle_radius + 15
      text_x = rect.x + circle_radius * 2 + 40
      text_width = rect.width - (circle_radius * 2 + 40)

      wrapped = wrap_text(font, text, size, int(text_width))
      text_height = len(wrapped) * advance
      circle_y = y + text_height // 2

      # Circle and number
      rl.draw_circle(int(circle_x), int(circle_y), circle_radius, rl.Color(70, 70, 70, 255))
      number = str(i + 1)
      number_size = measure_text_cached(font, number, 30)
      rl.draw_text_ex(font, number, rl.Vector2(int(circle_x - number_size.x // 2), int(circle_y - number_size.y // 2)), 30, 0, rl.WHITE)

      # Text
      self._draw_lines(font, wrapped, text_x, y, size, advance)
      y += text_height + (24 if gui_app.korean_ui else 50)

  def _render_qr_code(self, rect: rl.Rectangle) -> None:
    if not self.qr_texture:
      rl.draw_rectangle_rounded(rect, 0.1, 20, rl.Color(240, 240, 240, 255))
      error_font = gui_app.font(FontWeight.BOLD)
      rl.draw_text_ex(
        error_font, tr("QR Code Error"), rl.Vector2(rect.x + 20, rect.y + rect.height // 2 - 15), 30, 0.0, rl.RED
      )
      return

    source = rl.Rectangle(0, 0, self.qr_texture.width, self.qr_texture.height)
    rl.draw_texture_pro(self.qr_texture, source, rect, rl.Vector2(0, 0), 0, rl.WHITE)

  def __del__(self):
    if self.qr_texture and self.qr_texture.id != 0:
      rl.unload_texture(self.qr_texture)


if __name__ == "__main__":
  gui_app.init_window("pairing device")
  pairing = PairingDialog()
  gui_app.push_widget(pairing)
  try:
    for _ in gui_app.render():
      pass
  finally:
    del pairing
