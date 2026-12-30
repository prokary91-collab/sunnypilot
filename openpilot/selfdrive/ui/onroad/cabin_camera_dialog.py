import math
import time

import numpy as np
import raylib_nb as rl
from openpilot.cereal import log, messaging
from openpilot.selfdrive.monitoring.policy import DRIVER_MONITOR_SETTINGS, face_orientation_from_model
from openpilot.cereal.visionipc import VisionStreamType
from openpilot.selfdrive.ui.onroad.cameraview import CameraView
from openpilot.selfdrive.ui.onroad.driver_state import DriverStateRenderer
from openpilot.selfdrive.ui.onroad.parked_pose import ParkedPose, valid_face
from openpilot.selfdrive.ui.ui_state import ui_state, device
from openpilot.system.ui.lib.application import gui_app, FontWeight, TextAlignment
from openpilot.system.ui.lib.multilang import multilang, tr
from openpilot.system.ui.widgets.label import gui_label


def saved_rpy():
  # Preview mode has no live road calibration. Do not trust zero-filled demo angles.
  try:
    raw = ui_state.params.get("CalibrationParams")
    if raw:
      event = messaging.log_from_bytes(raw, log.Event)
      cal = event.extrinsicsCalibration
      rpy = tuple(cal.rpyCalib)
      if cal.calStatus == log.ExtrinsicsCalibration.Status.calibrated and len(rpy) == 3 and all(map(math.isfinite, rpy)):
        return rpy
  except Exception:
    # Invalid settings must not prevent the camera preview from opening.
    return None
  return None


class CabinCameraDialog(CameraView):
  def __init__(self):
    super().__init__("camerad", VisionStreamType.VISION_STREAM_CABIN)
    self.driver_state_renderer = DriverStateRenderer()
    self.pose_check = ParkedPose()
    self.rpy = saved_rpy()
    self.dm_limits = DRIVER_MONITOR_SETTINGS()
    # Lowest possible downward boundary after pose learning in this revision.
    self.pitch_floor = math.degrees(self.dm_limits._PITCH_MIN_OFFSET - self.dm_limits._POSE_PITCH_THRESHOLD_SLACK)
    # TODO: this can grow unbounded, should be given some thought
    device.add_interactive_timeout_callback(gui_app.pop_widget)
    ui_state.params.put_bool("IsDriverViewEnabled", True, block=True)

  def hide_event(self):
    self.pose_check.reset()
    super().hide_event()
    ui_state.params.put_bool("IsDriverViewEnabled", False, block=True)
    self.close()

  def _handle_mouse_release(self, _):
    super()._handle_mouse_release(_)
    gui_app.pop_widget()

  def __del__(self):
    self.close()

  def _render(self, rect):
    super()._render(rect)

    if ui_state.started or ui_state.ignition:
      self.pose_check.reset()
      return -1

    if not self.frame:
      self.pose_check.reset()
      gui_label(
        rect,
        tr("camera starting"),
        font_size=100,
        font_weight=FontWeight.BOLD,
        alignment=TextAlignment.CENTER,
      )
      return -1

    sm = ui_state.sm
    state = sm["driverStateV2"]
    # Use the same seat as DriverStateRenderer. In demo mode the DM packet
    # may be invalid because on-road services are not running.
    right = sm["driverMonitoringState"].isRHD
    driver = state.rightDriverData if right else state.leftDriverData
    now = time.monotonic()
    pitch = None
    current = sm.alive["driverStateV2"] and sm.valid["driverStateV2"] and sm.alive["driverMonitoringState"]
    if current and valid_face(driver):
      self._draw_face_detection(rect, driver)
      self.driver_state_renderer.render(rect)
      if (self.rpy is not None and driver.faceProb > self.dm_limits._FACE_THRESHOLD and
          max(driver.faceOrientationStd[0], driver.faceOrientationStd[1]) < self.dm_limits._HI_STD_THRESHOLD):
        pitch = math.degrees(face_orientation_from_model(driver.faceOrientation, driver.facePosition, self.rpy)[0])
    self.pose_check.add(now, state.frameId, right, pitch)
    korean = multilang.language.startswith("ko")
    if self.rpy is None:
      caption = "보정 정보 없음" if korean else "No saved calibration. Pitch unavailable"
    else:
      caption = self.pose_check.caption(now, korean, self.pitch_floor)
    banner = rl.Rectangle(rect.x, rect.y, rect.width, 86)
    rl.draw_rectangle_rec(banner, rl.Color(0, 0, 0, 175))
    gui_label(banner, caption, font_size=42, alignment=TextAlignment.CENTER)
    return -1

  def _draw_face_detection(self, rect: rl.Rectangle, driver_data) -> None:
    if driver_data.faceProb <= self.dm_limits._FACE_THRESHOLD:
      return

    # Get face position and orientation
    face_x, face_y = driver_data.facePosition
    face_std = max(driver_data.faceOrientationStd[0], driver_data.faceOrientationStd[1])
    alpha = 0.7
    if face_std > 0.15:
      alpha = max(0.7 - (face_std - 0.15) * 3.5, 0.0)

    # use approx instead of distort_points
    # TODO: replace with distort_points
    fbox_x = int(1080.0 - 1714.0 * face_x)
    fbox_y = int(-135.0 + (504.0 + abs(face_x) * 112.0) + (1205.0 - abs(face_x) * 724.0) * face_y)
    box_size = 220

    line_color = rl.Color(255, 255, 255, int(alpha * 255))
    rl.draw_rectangle_rounded_lines_ex(
      rl.Rectangle(fbox_x - box_size / 2, fbox_y - box_size / 2, box_size, box_size),
      35.0 / box_size / 2,
      10,
      10,
      line_color,
    )

  def _calc_frame_matrix(self, rect: rl.Rectangle) -> np.ndarray:
    driver_view_ratio = 2.0

    # Get stream dimensions
    if self.frame:
      stream_width = self.frame.width
      stream_height = self.frame.height
    else:
      # Default values if frame not available
      stream_width = 1928
      stream_height = 1208

    yscale = stream_height * driver_view_ratio / stream_width
    xscale = yscale * rect.height / rect.width * stream_width / stream_height

    return np.array([
      [xscale, 0.0, 0.0],
      [0.0, yscale, 0.0],
      [0.0, 0.0, 1.0]
    ])


if __name__ == "__main__":
  gui_app.init_window("Cabin Camera View")

  cabin_camera_view = CabinCameraDialog()
  gui_app.push_widget(cabin_camera_view)
  try:
    for _ in gui_app.render():
      ui_state.update()
  finally:
    cabin_camera_view.close()
