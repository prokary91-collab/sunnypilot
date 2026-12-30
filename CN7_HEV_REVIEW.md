# CN7 HEV engineering review

**Offline review only. Do not install for public-road use.** The changes below can alter steering. No complete device build, closed-loop evaluation, hardware-in-the-loop or proving-ground qualification has been performed. A driver must always be able to take over. Never reproduce a departure hands-off on a public road.

Based on `b7d5855`. The platform key for the facelift hybrid is `HYUNDAI_ELANTRA_HEV_2024`. No vehicle recordings or device identifiers are required by these tests.

## Changes

* For this platform, require an exact EPS-specific or exact platform filename for neural lateral control. The previous similarity search could choose a different model year. If neither file exists, use the existing MOCK sentinel. The NN extension then leaves the underlying controller output intact. The saved user preference is unchanged. A different controller can track the same unsafe planned path, so this needs closed-loop comparison.
* The standard model runner accepts one turn pulse per signal. It checks the current indicator, speed and blind spot before forwarding a cached candidate. Two fresh neutral samples or an accepted opposite turn rearm the direction. A rejected candidate is consumed. After a long wait at a signal, a turn may be missed. This change does not erase a model's trajectory or affect the alternate runner.
* A supplemental prompt requests manual steering on sustained proximity to either inner line or weak lane evidence with continuing same-direction curvature after a signalled turn. It uses a separate event for steering-only operation. The thresholds are experimental. It cannot identify yellow paint, oncoming traffic or a physical median. It does not steer away or disengage. Missing lines, signals, frame gaps, narrow roads and deliberate manoeuvres can cause missed or incorrect alerts. Existing LDW stays intact.
* The parked cabin view compares a short pitch sample with the saved calibration. Early pose-only alerts are more specific when vision and alert messages agree. Monitoring thresholds, lockout, terminal alerts and control authority are unchanged. Head pose does not establish gaze. The display cannot repair errors in the vision model.
* The offline pitch study checks for missed downward looks under a proposed reference shift. Use separate independently labelled training and validation sets. It has no live policy connection.

## Offline checks

From the repository root with Python 3.12 and NumPy, run

```sh
python -m unittest openpilot.tools.test_stock_turn openpilot.tools.test_cn7_model_match \
  openpilot.sunnypilot.selfdrive.selfdrived.tests.test_lane_watch \
  openpilot.selfdrive.ui.tests.test_parked_pose openpilot.selfdrive.ui.tests.test_pose_hint \
  openpilot.tools.driver_monitoring.test_pitch_study
```

The standalone tests use simulated inputs. Some extract the checkout's Python functions and supply test doubles for platform services. They do not run neural inference. Rebuild the schema and verify Korean rendering and alert priorities on a bench before considering further testing.

## Validation still required

1. Use synchronized full-rate modelV2, carState, carControl, carOutput, controlsState, driver monitoring and road video in a private local replay. The 2 Hz summary stream is too sparse to check a 0.20 s freshness limit. Check both turns, extended stops, blinker interruptions, transitions from manual steering and lane changes.
2. Compare the original, each isolated change and the combination using the same inputs. Inspect planned curvature separately from tracking error, steering saturation, overrides and wheel-to-line clearance. Validate both directions on straights, curves, merges and obstacle-avoidance cases. A camera-relative midpoint estimate is insufficient for a tire-clearance claim.
3. Verify warning lead time, nuisance warnings, message loss and higher-priority alerts. Replay under controlled lighting with independently labelled forward, down, closed-eye, phone-use and no-face samples. Do not relax the policy based on a few clips.
4. Complete a full build and safety regression suite, closed-loop simulation and controlled hardware tests. The cause of a lane departure or an incorrect attention decision cannot be established from the unit tests.
