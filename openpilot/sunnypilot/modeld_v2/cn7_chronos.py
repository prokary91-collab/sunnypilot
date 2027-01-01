"""Compatibility checks for the small Chronos 1.1 bundle from driving_models_v27.

The model manager verifies bytes on disk. Match the verified metadata here,
once per load, without any file access in the camera loop.
"""
import os

import numpy as np

PLATFORM = "HYUNDAI_ELANTRA_HEV_2024"
REF = "cc2fd49db586d9d01ef97d90a0fb98cbe11f92c2"
FILENAME = "driving_chronos_1_1_december_02_2026_tinygrad.pkl"
SHA256 = "c0637eb4af4647f596c65e0c7685607c716785eabb02d787cdd0641975ac4c89"


def matches(bundle) -> bool:
  if bundle is None or bundle.ref != REF or len(bundle.models) != 1:
    return False
  artifact = bundle.models[0].artifact
  return (bundle.internalName == "C1.1" and str(bundle.runner) == "tinygrad" and bundle.is20hz
          and bundle.generation == 12 and artifact.fileName == FILENAME and artifact.downloadUri.sha256 == SHA256)


def is_small_model(bundle, chestnut: bool, path: str) -> bool:
  return (not chestnut and not os.environ.get("COMBINED_MODEL_PKL")
          and os.path.basename(path) == FILENAME and matches(bundle))


def record_lane_uncertainty(model, output) -> None:
  """Populate only the two optional per-point uncertainty lists for parked analysis."""
  sigma = output.get("lane_lines_stds")
  if not isinstance(sigma, np.ndarray) or sigma.shape != (1, 4, 33, 2) or sigma.dtype.kind != "f":
    return
  inner = sigma[0, 1:3, :, 0]
  if not np.isfinite(inner).all() or (inner <= 0.).any():
    return
  for i in (1, 2):
    model.laneLines[i].yStd = inner[i-1].tolist()
