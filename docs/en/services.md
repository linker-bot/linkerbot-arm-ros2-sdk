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

Lifecycle work runs in a worker while the service coroutine waits for its result. State publication can continue. Only one ordinary task is admitted at a time; other ordinary services fail while busy rather than queueing. Speed configuration uses the same worker.

`disable` and `emergency_stop` can cancel the active task. The cancelled request fails. A stop response also waits for SDK calls and the original worker to exit; software stop is not an instantaneous hardware emergency stop.

With a latched feedback fault, an enabled arm must recover feedback and call `resume`. If it was explicitly disabled, recover feedback and call `enable` first; motion remains locked until `resume`.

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

If the hold could not be dispatched, wait for fresh position feedback and retry `~/emergency_stop`.

While enabled, `~/resume` validates complete fresh feedback and SDK device state, then releases the stop latch. It sends no drive commands. Targets sent during the stop are discarded; `reset_error`, `enable`, and `home` do not release the latch.

After `disable`, call `enable`, since `home` requires the arm to be enabled. The A7 Lite SDK also latches its stop state rather than recovering automatically after two seconds.

<a id="zero-calibration"></a>

## Zero Calibration

Only after confirming that the arm is disabled and physically at zero, call:

```bash
ros2 service call /left_arm_node/calibrate_zero std_srvs/srv/Trigger '{}'
```

The node rejects calibration while enabled or possibly partially enabled. For interactive confirmation, reconnection, and homing verification, use the [standalone calibration tool](tools.md#zero-calibration), which supports only A7 and A7 Lite.

[Back to overview](environment_setup.md)
