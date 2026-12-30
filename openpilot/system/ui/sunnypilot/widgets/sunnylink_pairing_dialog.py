"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import base64

import raylib_nb as rl
from openpilot.common.params import Params
from openpilot.common.qrcode import make_texture
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.widgets.pairing_dialog import PairingDialog
from openpilot.sunnypilot.sunnylink.api import SunnylinkApi, UNREGISTERED_SUNNYLINK_DONGLE_ID, API_HOST
from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.lib.multilang import tr


class SunnylinkPairingDialog(PairingDialog):
  """Dialog for device pairing with QR code."""

  QR_REFRESH_INTERVAL = 300  # 5 minutes in seconds

  def __init__(self, sponsor_pairing: bool = False):
    PairingDialog.__init__(self)
    self._params = Params()
    self._sponsor_pairing = sponsor_pairing
    self._is_paired_prev = ui_state.sunnylink_state.is_paired()

  def _get_pairing_url(self) -> str:
    qr_string = "https://github.com/sponsors/sunnyhaibin"

    if self._sponsor_pairing:
      try:
        sl_dongle_id = self._params.get("SunnylinkDongleId") or UNREGISTERED_SUNNYLINK_DONGLE_ID
        token = SunnylinkApi(sl_dongle_id).get_token()
        inner_string = f"1|{sl_dongle_id}|{token}"
        payload_bytes = base64.b64encode(inner_string.encode('utf-8')).decode('utf-8')
        qr_string = f"{API_HOST}/sso?state={payload_bytes}"
      except Exception:
        cloudlog.exception("Failed to get pairing token")

    return qr_string

  def _generate_qr_code(self) -> None:
    try:
      if self.qr_texture and self.qr_texture.id != 0:
        rl.unload_texture(self.qr_texture)
      self.qr_texture = make_texture(self._get_pairing_url())
    except Exception:
      cloudlog.exception("QR code generation failed")
      self.qr_texture = None

  def _update_state(self):
    is_paired = ui_state.sunnylink_state.is_paired()
    if not self._is_paired_prev and is_paired:
      gui_app.pop_widget()

  def _pairing_title(self) -> str:
    return tr("Pair your GitHub account") if self._sponsor_pairing else tr("Early Access: Become a sunnypilot Sponsor")

  def _pairing_steps(self) -> list[str]:
    if self._sponsor_pairing:
      return [
        tr("Scan the QR code to login to your GitHub account"),
        tr("Follow the prompts to complete the pairing process"),
        tr("Re-enter the \"sunnylink\" panel to verify sponsorship status"),
        tr("If sponsorship status was not updated, please contact a moderator on the community forum at https://community.sunnypilot.ai")
      ]
    else:
      return [
        tr("Scan the QR code to visit sunnyhaibin's GitHub Sponsors page"),
        tr("Choose your sponsorship tier and confirm your support"),
        tr("Join our Community Forum at https://community.sunnypilot.ai and reach out to a moderator if you have issues")
      ]


if __name__ == "__main__":
  gui_app.init_window("pairing device")
  pairing = SunnylinkPairingDialog(sponsor_pairing=True)
  try:
    for _ in gui_app.render():
      result = pairing.render(rl.Rectangle(0, 0, gui_app.width, gui_app.height))
      if result != -1:
        break
  finally:
    del pairing
