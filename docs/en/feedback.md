# Feedback Validity and Timestamps

The node reads the SDK's immutable `get_snapshot()` cache without issuing CAN requests. A complete snapshot requires fresh position, velocity, and torque across all seven joints. For H75, measured current replaces torque when checking freshness and `effort` is empty.

## Pausing and Recovering

Any of the following pauses state publication for the current cycle:

- The SDK is closed or reports a CAN fault.
- Any field is missing, NaN/Inf, has a future reception time, or exceeds `feedback_timeout` in reception age.
- Feedback has not yet been mapped into the current ROS clock epoch.

The node logs pause reasons and recovery when the state changes. It does not fill missing data with zeros, NaN messages, or current timestamps. Subscribers should treat an interrupted topic as unavailable data rather than indefinitely treating the last message as current state.

Feedback timeout uses the host monotonic clock, unaffected by system clock changes or paused ROS simulation time. The default 0.5-second limit should exceed the slowest field's polling/heartbeat period plus scheduling margin.

Missing, invalid or expired feedback logs ERROR with CAN, joint, field and reception age, latches movement, cancels trajectories and queued motion, and requests a software stop without deliberately disabling. Reads continue. Complete fresh feedback restores publication; movement requires `~/resume`. Waiting for a ROS clock mapping only logs WARN.

Missing feedback does not prove that target writes failed. Motors may still execute old targets. Fresh measured positions can supply a hold; stale positions report an unconfirmed stop. Device faults or watchdogs may disable motors. Rebuild the connection or restart after SDK closure or a bus fault.

## What `header.stamp` Means

A message may combine fields received at different times. The node uses the **oldest host reception time across every joint and published field**, then chooses the latest observed ROS timestamp no later than that reception.

- The same snapshot is never republished. Two different snapshots can still share a stamp when mapped to the same ROS clock observation.
- Normally, rounding backward adds at most one publication callback interval; scheduling delays can increase this error.
- At startup, all fields must update after the first clock observation. Initialization caches are not labelled as current data.

The SDK preserves the original host reception time passed from the transport reception/dispatch entry point instead of relabelling queued feedback with its later decode time. This is still not an embedded sampling timestamp and cannot measure firmware or driver buffering before that recording point.

## Simulation Time and Clock Changes

With `use_sim_time`, timestamps use observed `/clock` values rather than subtracting host age from simulation time. Paused simulation time can retain identical stamps while host age still expires. When the ROS timer pauses, it also stops publishing.

A publication callback clears the mapping when it observes ROS time moving backward, a clock-mode change, or a difference exceeding 100 ms between system-time and monotonic-time increments. All fields must then update again. Forward simulation-time jumps retain the old mapping; older samples keep their pre-jump stamps. Changes not observed between callbacks cannot be fully tracked.

These timestamps conservatively express data age; they do not guarantee synchronized sampling across devices.

[Back to overview](environment_setup.md)

## Shared publication and polling rate

The SDK polls at `joint_state_hz`. A new, complete and fresh seven-joint snapshot wakes the publisher; no new sample means no message. H75 keeps measured current in the SDK and leaves ROS `effort` empty.

Standalone nodes may explicitly set `LINKERBOT_ARM_FREEZE_GC=1`: collect once after initialization, freeze existing objects, then unfreeze at shutdown. SDK imports and embedded ArmNode instances never change application GC settings. Frozen reference cycles remain until unfreeze; assess long-term memory use. New objects still undergo collection. This reduces measured GC pauses but is not a hard real-time guarantee.

An independent steady-clock timer checks communication health even while ROS simulation time is paused.


When investigating isolated long intervals, correlate query submission, kernel receive timestamps, SDK cache consumption, and GC pauses. A gap in kernel RX does not rule out the application pausing before it sends a query. An acceptable average rate does not establish an on-time update for every cycle. Measurement tools that retain many objects can also affect when GC runs.

To enable the existing option while retaining the configured model, CAN interface, and rates:

```bash
LINKERBOT_ARM_FREEZE_GC=1 ros2 launch linker_arm_ros2 single_arm.launch.py
```

This setting does not switch query protocols, change default rates, or change enable/homing configuration. Applications embedding the SDK continue to own their process-wide GC policy.
