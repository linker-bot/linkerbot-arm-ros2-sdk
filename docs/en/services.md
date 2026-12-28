# Lifecycle Services

All services use `std_srvs/srv/Trigger`. Launch names the left node `left_arm_node` and the right node `right_arm_node`. Services are private node names. Direct node execution defaults to `/arm_node/<service>`; namespaces or node renaming change the full path.

## Service List

| Suffix | Behavior |
| --- | --- |
| `enable` | Enable; apply A7 Lite KP only on a new activation. Call `home` separately |
| `disable` | Cancel the active task, disable, and pause target admission |
| `home` | Perform cancellable slow-speed homing while enabled |
| `emergency_stop` | Cancel the active task, invoke SDK software stop, and pause target admission |
| `resume` | Validate feedback/state and reopen targets while enabled, without homing |
| `reset_error` | Reset errors without resuming control. A7 Lite must be disabled first |
| `calibrate_zero` | Store the current mechanical reference in disabled drives without moving home |

**H75 Pro:** SDK enable holds the measured pose before releasing brakes. Disable requests brake lock and drive disable. `home` starts a seven-axis MoveJ to zero, waits for SDK completion, and can be interrupted by stop or disable. `reset_error` checks all seven alarms after reset. A remaining alarm fails the service. Reset does not release a software stop.

`home` moves to the calibrated zero pose; `calibrate_zero` stores the current pose as zero. They are not interchangeable.

## Calling Services

```bash
ros2 service call /left_arm_node/enable std_srvs/srv/Trigger '{}'
ros2 service call /left_arm_node/home std_srvs/srv/Trigger '{}'
ros2 service call /left_arm_node/reset_error std_srvs/srv/Trigger '{}'
```

Replace `left_arm_node` with `right_arm_node` for the right arm. `success: true` means the operation returned, not merely that it was queued. On `success: false`, read the reason in `message`.

Enable/configuration operations check physical send receipts, which do not confirm motor execution. Homing return semantics depend on the SDK implementation; verify arrival through feedback and the physical device.

## Busy States and Failures

Lifecycle work runs in a worker while the service coroutine waits for its result. State publication can continue. Only one ordinary task is admitted at a time; other ordinary services fail while busy rather than queueing. Speed configuration and H75 Pro target admission share this task slot.

`disable` and `emergency_stop` can cancel the active task. Stop can reach the SDK during enable, calibration or speed setup for homing. Cancelling speed setup prevents a subsequent home move. Calibration writes already sent cannot be undone. The cancelled request fails. A stop response also waits for SDK calls and the original worker to exit; software stop is not an instantaneous hardware emergency stop.

With a latched feedback fault, an enabled arm must recover feedback and call `resume`. If it was explicitly disabled, recover feedback and call `enable` first; motion remains locked until `resume`.

The node calls SDK `get_enable_state()` to check all seven drives after `enable` (including repeat calls) and before accepting targets on `resume`. A partial, unknown or motion-blocked result rejects the service and closes target input. A software stop may remain latched through enable; only `resume` reopens motion.

On SDKs with selective rollback, rejecting A7 or P7 enable does not cause a ROS arm-wide disable. The SDK rolls back only drives it attempted that were initially disabled. If rollback is uncertain, explicitly call `disable` first.

H75 and A7 Lite read actual drive state for `enable`. If all drives are already enabled, the service makes no parameter writes. Partial enable or failed readback is reported without an implicit disable or connection close. If activation has started, the SDK rolls back only the joints it attempted. If rollback cannot be confirmed, motion stays locked: explicitly `disable`, then `enable` and `resume`. A failed A7 Lite KP write after a new activation still triggers disable and connection cleanup.

On A7 Lite, `reset_error` requires all drives to be stopped. Successful reset also clears the node's enabled flag and its queued targets. The next `enable` checks the drives again.

<a id="stop-and-resume"></a>

## Stopping and Resuming

```bash
ros2 service call /left_arm_node/emergency_stop std_srvs/srv/Trigger '{}'
ros2 service call /left_arm_node/resume std_srvs/srv/Trigger '{}'
ros2 service call /left_arm_node/disable std_srvs/srv/Trigger '{}'
```

Stopping gates new targets and cancels unstarted SDK/CAN motion batches while retaining reads and required hold heartbeats. Claimed batches cannot be retracted and drain before hold frames. Successful return does not confirm physical stillness. Late speed receipts cannot replay targets.

On H75 Pro, if the SDK cannot verify a safe hold with active drives, it requests brake lock and reports the error. Brake transmission alone does not confirm engagement.

If the hold could not be dispatched, wait for fresh position feedback and retry `~/emergency_stop`.

While enabled, `~/resume` validates complete fresh feedback and SDK device state, then releases the stop latch. Successful resume sends no motion targets. If drive verification, feedback readback or subscription creation fails after SDK resume, the node drops the subscription and requests another stop. Targets sent during the stop are discarded; `reset_error`, `enable`, and `home` do not release the latch.

After `disable`, call `enable`, since `home` requires the arm to be enabled. The A7 Lite SDK also latches its stop state rather than recovering automatically after two seconds.

<a id="zero-calibration"></a>

## Zero Calibration

Only after confirming that the arm is disabled and physically at zero, call:

```bash
ros2 service call /left_arm_node/calibrate_zero std_srvs/srv/Trigger '{}'
```

The node rejects calibration while enabled or possibly partially enabled. For interactive confirmation, reconnection, and homing verification, use the [standalone calibration tool](tools.md#zero-calibration), which supports only A7 and A7 Lite.

On H75 Pro, call `disable` in this session first to request brake lock and disable all seven drives. The SDK follows the field tool’s one-byte `87` then `0D` sequence, distinct from the five-byte Home write documented in V1.02. After confirming a stable pose it writes once per axis and checks fresh raw positions within ±0.02 motor turns. Success confirms immediate readback, not persistence after power cycling. Partial writes are possible after a failure or interruption. Inspect the drives before any further attempt.

[Back to overview](environment_setup.md)
