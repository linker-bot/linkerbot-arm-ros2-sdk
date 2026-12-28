# Feedback Validity and Timestamps

The node reads the SDK's immutable `get_snapshot()` cache without issuing CAN requests. A complete snapshot requires fresh position, velocity, and torque across all seven joints. For H75 and H75 Pro, measured current replaces torque when checking freshness and `effort` is empty.

## Pausing and Recovering

Any of the following pauses state publication for the current cycle:

- The SDK is closed or reports a CAN fault.
- Any field is missing, NaN/Inf, has a future reception time, or exceeds `feedback_timeout` in reception age.

The node logs pause reasons and recovery when the state changes. It does not fill missing data with zeros, NaN messages, or current timestamps. Subscribers should treat an interrupted topic as unavailable data rather than indefinitely treating the last message as current state.

Feedback timeout uses the host monotonic clock, unaffected by system clock changes or paused ROS simulation time. The default 0.5-second limit should exceed the slowest field's polling/heartbeat period plus scheduling margin.

Missing, invalid or expired feedback logs ERROR with CAN, joint, field and reception age, latches movement, cancels trajectories and queued motion, and requests a software stop without deliberately disabling. Reads continue. Complete fresh feedback restores publication; movement requires `~/resume`.

Missing feedback does not prove that target writes failed. Motors may still execute old targets. Fresh measured positions can supply a hold; stale positions report an unconfirmed stop. Device faults or watchdogs may disable motors. Rebuild the connection or restart after SDK closure or a bus fault.

## What `header.stamp` Means

The timestamp represents the oldest host reception in the complete seven-axis SDK snapshot. On H75 and H75 Pro, measured current contributes to the timestamp even though the published effort array is empty.

- Default `feedback_stamp_clock: monotonic`: publish the original SDK timestamp. Compare intervals only on the same host; do not subtract it from Unix or ROS time.
- For real hardware with Hand ROS 2, set `feedback_stamp_clock: system` in `arm_config.yaml` and leave Hand `use_sim_time` off. The arm applies the current system-minus-monotonic offset to the original capture instant, preserving sample age. Synchronize clocks across hosts. A system clock step during acquisition can skew the estimate.
- Select the clock at startup. Neither option follows simulated `/clock`. Feedback timeouts and scheduling always use monotonic time. Arm positions are radians; Hand joint feedback is raw and requires a calibrated mapping for conversion.

The SDK preserves the original host reception time passed from the transport reception/dispatch entry point instead of relabelling queued feedback with its later decode time. This is still not an embedded sampling timestamp and cannot measure firmware or driver buffering before that recording point.

[Back to overview](environment_setup.md)

## Shared publication and polling rate

The SDK polls at `joint_state_hz`. A new, complete and fresh seven-joint snapshot wakes the publisher; no new sample means no message. H75 and H75 Pro keep measured current in the SDK and leave ROS `effort` empty.

Standalone nodes may explicitly set `LINKERBOT_ARM_FREEZE_GC=1`: collect once after initialization, freeze existing objects, then unfreeze at shutdown. SDK imports and embedded ArmNode instances never change application GC settings. Frozen reference cycles remain until unfreeze; assess long-term memory use. New objects still undergo collection. This reduces measured GC pauses but is not a hard real-time guarantee.

An independent steady-clock timer checks communication health even while ROS simulation time is paused.


When investigating isolated long intervals, correlate query submission, kernel receive timestamps, SDK cache consumption, and GC pauses. A gap in kernel RX does not rule out the application pausing before it sends a query. An acceptable average rate does not establish an on-time update for every cycle. Measurement tools that retain many objects can also affect when GC runs.

To enable the existing option while retaining the configured model, CAN interface, and rates:

```bash
LINKERBOT_ARM_FREEZE_GC=1 python "$(command -v ros2)" launch linker_arm_ros2 single_arm.launch.py
```

This setting does not switch query protocols, change default rates, or change enable/homing configuration. Applications embedding the SDK continue to own their process-wide GC policy.
