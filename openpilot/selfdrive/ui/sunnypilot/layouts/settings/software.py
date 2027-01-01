"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import subprocess
import time

from openpilot.selfdrive.ui.layouts.settings.software import SoftwareLayout
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.common.hardware import HARDWARE
from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.lib.multilang import tr, tr_noop
from openpilot.system.ui.widgets import DialogResult
from openpilot.system.ui.widgets.confirm_dialog import ConfirmDialog

from openpilot.sunnypilot.modeld_v2 import cn7_chronos, cn7_status
from openpilot.sunnypilot.models.helpers import get_selected_bundle
from openpilot.selfdrive.ui.sunnypilot.layouts.settings import cn7_history_view
from openpilot.sunnypilot.modeld_v2.cn7_history import read_history
from openpilot.system.ui.widgets.list_view import button_item, text_item
from openpilot.system.ui.widgets.option_dialog import MultiOptionDialog
from openpilot.system.ui.sunnypilot.widgets.list_view import toggle_item_sp
from openpilot.system.ui.sunnypilot.widgets.tree_dialog import TreeOptionDialog, TreeNode, TreeFolder


DESCRIPTIONS = {
  'disable_updates_offroad': tr_noop(
    "When enabled, automatic software updates will be off.<br><b>This requires a reboot to take effect.</b>"
  ),
  'disable_updates_onroad': tr_noop(
    "Please enable \"Always Offroad\" mode or turn off the vehicle to adjust these toggles."
  )
}


def _cn7_selection():
  if ui_state.chestnut_present:
    return "외장 GPU 제외"
  bundle = get_selected_bundle(ui_state.params, "qcom")
  if bundle is None:
    return "기본 모델"
  if not cn7_chronos.matches(bundle):
    return "다른 모델"
  if ui_state.CP is None or ui_state.CP.carFingerprint != cn7_chronos.PLATFORM:
    return "C1.1 · 차종 확인"
  if not ui_state.active_runner_tinygrad:
    return "C1.1 · 전환 확인"
  return "C1.1 · Blendful 켜짐" if ui_state.params.get_bool("Blendful") else "C1.1 · Blendful 꺼짐"


class SoftwareLayoutSP(SoftwareLayout):
  def __init__(self):
    super().__init__()
    self.disable_updates_toggle = toggle_item_sp(
      lambda: tr("Disable Updates"),
      description="",
      initial_state=ui_state.params.get_bool("DisableUpdates"),
      callback=self._on_disable_updates_toggled,
    )
    self._scroller.add_widget(self.disable_updates_toggle)
    self.cn7_selection = text_item(lambda: "CN7 0.8 · 모델 설정", "확인 중",
                                   description="현재 선택한 모델과 저장된 설정입니다. C1.1은 지정된 Chronos 1.1 소형 모델입니다. 실제 실행과 조향 작동 여부는 별도 확인이 필요합니다.")
    self.cn7_selection.set_visible(False)
    self._scroller.add_widget(self.cn7_selection)
    self.cn7_history = button_item("누적 진단", "기록 보기",
                                   description="주행 종료 후 최근 100회까지 이 기기에 저장합니다. 경계 접근과 도로 폭 감소는 지하차도 진입부를 다시 찾기 위한 후보입니다. "
                                               "저속 회전은 교차로 밖에서도 잡힙니다. 실제 분리봉 간격과 조향 부족 여부는 영상과 대조해야 합니다.",
                                   callback=self._show_cn7_history)
    self.cn7_history.set_visible(False)
    self._scroller.add_widget(self.cn7_history)
    self.cn7_item = text_item(lambda: "Blendful 진단", "대기 중",
                              description="숫자는 주차 후 모의 계산한 프레임 수입니다. 보정량이나 신뢰도가 이미 기록된 프레임은 제외합니다. 실제 조향 횟수와 다릅니다.")
    self.cn7_item.set_visible(False)
    self.cn7_next_check = 0.0
    self._scroller.add_widget(self.cn7_item)
    self.cn7_curve_item = text_item(lambda: "CN7 0.4 · 커브 분석", "대기 중",
                                    description="주행 후 예상 경로가 차선에 가까워진 구간을 좌우로 집계합니다. 보조 중은 조향 보조가 켜져 있던 구간 수입니다. 실제 이탈 횟수는 알 수 없습니다.")
    self.cn7_curve_item.set_visible(False)
    self._scroller.add_widget(self.cn7_curve_item)

    self.cn7_comparisons = {}
    for mode, title, desc in (
      ("manual", "0.6 모의 · 수동", "조향 보조가 꺼진 기록으로 계산합니다. 운전자의 실제 움직임에 가상 보정을 더한 추정치입니다."),
      ("assist", "0.6 모의 · 보조", "조향 보조가 켜진 기록으로 계산합니다. 운전자가 핸들을 조작한 부분은 제외합니다."),
      ("roads", "0.6 악화 구간", "수동과 보조 기록을 합쳐 직선, 좌커브, 우커브, 혼합 순으로 악화 구간을 표시합니다."),
      ("c07_left", "0.7 모의 · 좌커브", "차로 안쪽으로 치우친 경우만 가상 보정을 시작합니다."),
      ("c07_right", "0.7 모의 · 우커브", "차로 안쪽으로 치우친 경우만 가상 보정을 시작합니다."),
      ("c07_exit", "0.7 모의 · 커브 후 직진", "같은 연속 기록에서 커브가 나온 뒤 이어지는 순수 직선 구간입니다."),
    ):
      note = (" 수동과 보조를 따로 계산한 뒤 합산합니다. 변경 전 경로를 정확히 안다고 가정합니다." if mode.startswith("c07_")
              else " ※는 모의 경로 차이가 1m를 넘은 구간이 있다는 뜻입니다.")
      item = text_item(lambda name=title: name, "대기 중",
                       description=desc + note + " 주행 후에만 계산합니다. 약 3초간 평균 편차가 5cm 이상 줄면 개선, 늘면 악화입니다.")
      item.set_visible(False)
      self._scroller.add_widget(item)
      self.cn7_comparisons[mode] = item

  def _show_cn7_history(self):
    if not ui_state.is_offroad():
      return
    rows = read_history()
    if not rows:
      gui_app.push_widget(ConfirmDialog("표시할 누적 기록이 없습니다. 주행 종료 후 분석과 저장 상태를 확인하세요.", "닫기", ""))
      return
    items = cn7_history_view.options(rows)

    def selected(result):
      if not ui_state.is_offroad() or result != DialogResult.CONFIRM or dialog.selection not in items:
        return
      group, single = items[dialog.selection]
      body = cn7_history_view.details(group, single=single)
      gui_app.push_widget(ConfirmDialog(body, "목록", "닫기", rich=True,
                                        callback=lambda res: self._show_cn7_history() if res == DialogResult.CONFIRM else None))

    dialog = MultiOptionDialog("누적 진단 · 최신순", list(items), callback=selected)
    gui_app.push_widget(dialog)

  def _handle_reboot(self, result):
    if result == DialogResult.CONFIRM:
      ui_state.params.put_bool("DisableUpdates", self.disable_updates_toggle.action_item.get_state())
      ui_state.params.put_bool("DoReboot", True)
    else:
      self.disable_updates_toggle.action_item.set_state(ui_state.params.get_bool("DisableUpdates"))

  def _on_disable_updates_toggled(self, enabled):
    dialog = ConfirmDialog(tr("System reboot required for changes to take effect. Reboot now?"), tr("Reboot"), callback=self._handle_reboot)
    gui_app.push_widget(dialog)

  def _on_select_branch(self):
    current_git_branch = ui_state.params.get("GitBranch") or ""
    branches_str = ui_state.params.get("UpdaterAvailableBranches") or ""
    branches = [b for b in branches_str.split(",") if b]
    current_target = ui_state.params.get("UpdaterTargetBranch") or ""
    top_level_branches = [current_git_branch, "release-mici", "release-tizi", "staging", "dev", "master"]

    if HARDWARE.get_device_type() == "tici":
      top_level_branches = ["release-tici", "staging-tici"]
      branches = [b for b in branches if b.endswith("-tici")]

    top_level_nodes = [TreeNode(b, {'display_name': b}) for b in top_level_branches if b in branches]
    remaining_branches = [b for b in branches if b not in top_level_branches]
    prebuilt_nodes = [TreeNode(b, {'display_name': b}) for b in remaining_branches if b.endswith("-prebuilt")]
    non_prebuilt_nodes = [TreeNode(b, {'display_name': b}) for b in remaining_branches if not b.endswith("-prebuilt")]

    folders = [
      TreeFolder("", top_level_nodes),
      TreeFolder(tr("Prebuilt Branches"), prebuilt_nodes),
      TreeFolder(tr("Non-Prebuilt Branches"), non_prebuilt_nodes),
    ]

    def _on_branch_selected(result):
      if result == DialogResult.CONFIRM and isinstance(self._branch_dialog, TreeOptionDialog):
        selection = self._branch_dialog.selection_ref
        if selection:
          ui_state.params.put("UpdaterTargetBranch", selection)
          self._branch_btn.action_item.set_value(selection)
          subprocess.run(["pkill", "-SIGUSR1", "-f", "openpilot.system.updated.updated"], check=False)
      self._branch_dialog = None

    self._branch_dialog = TreeOptionDialog(tr("Select a branch"), folders, current_target, "",
                                           on_exit=_on_branch_selected)

    gui_app.push_widget(self._branch_dialog)

  def _update_state(self):
    super()._update_state()
    show_advanced = ui_state.params.get_bool("ShowAdvancedControls")
    self.disable_updates_toggle.action_item.set_enabled(ui_state.is_offroad())
    self.disable_updates_toggle.set_visible(show_advanced)

    disable_updates_desc = tr(DESCRIPTIONS["disable_updates_offroad"] if ui_state.is_offroad() else DESCRIPTIONS["disable_updates_onroad"])
    self.disable_updates_toggle.set_description(disable_updates_desc)

    parked = ui_state.is_offroad()
    self.cn7_selection.set_visible(parked)
    self.cn7_history.set_visible(parked)
    self.cn7_item.set_visible(parked)
    self.cn7_curve_item.set_visible(parked)
    for item in self.cn7_comparisons.values():
      item.set_visible(parked)
    if parked and time.monotonic() >= self.cn7_next_check:
      self.cn7_next_check = time.monotonic() + 2.0
      route = ui_state.params.get("CurrentRoute")
      self.cn7_selection.action_item.set_text(_cn7_selection())
      snapshot = cn7_status.read_snapshot()
      counts = snapshot.get("counts")
      message = ""
      if isinstance(counts, dict):
        saved = counts.get("review_saved")
        if counts.get("review_failed"):
          message = "저장 오류"
        elif type(saved) is int and 0 < saved <= 100:
          message = f"{saved}회 저장"
      self.cn7_history.action_item.set_value(message)
      self.cn7_item.action_item.set_text(cn7_status.read_status(route, snapshot=snapshot))
      self.cn7_curve_item.action_item.set_text(cn7_status.read_status(route, conflicts=True, snapshot=snapshot))
      for mode, item in self.cn7_comparisons.items():
        item.action_item.set_text(cn7_status.read_status(route, comparison=mode, snapshot=snapshot))
