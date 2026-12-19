# Feedback Validity and Timestamps

The node reads the SDK's immutable `get_snapshot()` cache without issuing CAN requests. A complete snapshot requires fresh position, velocity, and torque across all seven joints. For H75, measured current replaces torque when checking freshness and `effort` is empty.

## Pausing and Recovering

Any of the following pauses state publication for the current cycle:

- The SDK is closed or reports a CAN fault.
- Any field is missing, NaN/Inf, has a future reception time, or exceeds `feedback_timeout` in reception age.

The node logs pause reasons and recovery when the state changes. It does not fill missing data with zeros, NaN messages, or current timestamps. Subscribers should treat an interrupted topic as unavailable data rather than indefinitely treating the last message as current state.

Feedback timeout uses the host monotonic clock, unaffected by system clock changes or paused ROS simulation time. The default 0.5-second limit should exceed the slowest field's polling/heartbeat period plus scheduling margin.

Missing, invalid or expired feedback logs ERROR with CAN, joint, field and reception age, latches movement, cancels trajectories and queued motion, and requests a software stop without deliberately disabling. Reads continue. Complete fresh feedback restores publication; movement requires `~/resume`.

Missing feedback does not prove that target writes failed. Motors may still execute old targets. Fresh measured positions can supply a hold; stale positions report an unconfirmed stop. Device faults or watchdogs may disable motors. Rebuild the connection or restart after SDK closure or a bus fault.

## What `header.stamp` Means

In both hardware and simulation, the node uses the SDK snapshot's `captured_at`: the **oldest host reception time in that seven-joint snapshot**. The node serializes the monotonic time into `sec` and `nanosec` without converting it to wall time or ROS `/clock`. H75 uses measured current to complete the SDK snapshot, so its reception time contributes to the stamp even though ROS `effort` is empty.

- Each snapshot is published once. The message preserves the interval between different snapshots to nanosecond precision.
- `use_sim_time` does not change feedback stamps. A missing, paused, or jumping `/clock` does not stop publication while the SDK provides complete, fresh snapshots.
- Consumers can use these stamps to measure feedback intervals on the same host. Do not compare them directly with Unix time, `node.get_clock().now()`, another host's stamps, or TF and sensor messages in other clock domains.

The SDK preserves the original host reception time passed from the transport reception/dispatch entry point instead of relabelling queued feedback with its later decode time. This is still not an embedded sampling timestamp and cannot measure firmware or driver buffering before that recording point.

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
