# Harden X/Y motion against step underruns (draft)

Status: draft. Findings and candidate fixes only. No spec deltas or tasks yet.

## Why

On the Max 4, a Klipper main-loop stall longer than the steps already sent to the mainboard leaves the X/Y closed-loop motors slipped. The stall alone doesn't slip them. The steps generated after it are already late, and QIDI's mainboard runs late steps as soon as they arrive instead of shutting down as mainline Klipper's MCU code does. The motors get a burst of overdue steps and the closed-loop drivers can't follow it.

Valve Oil's Klipper (v0.14, the default since 26.11.28.1) generates steps closer to the MCU's current time than QIDI's Klipper did, so a shorter stall is enough. Any long enough stall while X or Y is moving can cause it, including during a print.

## What we know

### The mainboard runs late steps at once

- **Static-recovered** (`openspec/observations/qidi-platform.md`, Late commands on the mainboard): the Max 4 mainboard `02.01.01.12` `sched_add_timer` moves a timer whose wake time has already passed to the current time plus 2 ticks and runs it, logging `Timer too close, orig=… waketime=…` at most once a second. Its timer dispatcher reports a timer more than about 1 ms late with `armcm_timer: timer_dispatch_many(), diff=…` and `Rescheduled timer in the past`, then carries on. Mainline shuts down on both.
- Valve Oil's mainboard build (`02.01.01.12-valve-oil.1`) changes only how closed-loop driver replies are forwarded (`firmware/MAINBOARD_FIRMWARE.md`). Its timers behave as QIDI's.
- **Inference:** a stepper whose queued steps are overdue therefore steps as fast as the board can dispatch them until it catches up, with no acceleration limit. That fits the measurements below. It has not been confirmed by disassembly of the stepper path or by a logic capture of the step pins.

### Valve Oil's Klipper keeps only about half a second of steps queued

- **Config-confirmed** (`klipper/klippy/extras/motion_queuing.py`): v0.14 generates steps in the background from 0.45 s (`BGFLUSH_SG_LOW_TIME`) to 0.70 s (`BGFLUSH_SG_HIGH_TIME`) ahead of the MCU's estimated time. The toolhead's lookahead runs up to 1.0 s ahead (`BUFFER_TIME_HIGH`), so moves already planned extend past the last generated step.
- When the main loop stalls, the MCU runs the steps it has, then stops, possibly in the middle of a move at speed. Steps for the rest of the planned moves are generated once the loop resumes, with times already in the past.
- **Source-confirmed** (QIDI's Max 4 `01.01.06.03`, `01.01.06.04` and `01.01.07.01` `klippy/toolhead.py`): QIDI's Klipper raises upstream's buffer times to `BUFFER_TIME_LOW = 2.0` and `BUFFER_TIME_HIGH = 3.0` and generates all of a lookahead batch's steps when it flushes the batch (`_advance_move_time`), so it keeps roughly 2–3 s of steps queued.

### Measurements on one Max 4

`01.01.07.02`, Valve Oil 26.11.29.1 on Valve Oil's Klipper, mainboard `02.01.01.12-valve-oil.1`, THR `02.02.01.08-valve-oil.1`, X/Y drivers `03.01.10.15`, stock resonance tester settings (`accel_per_hz: 150`, LIS2DW), step-loss monitor on.

- In a normal `SHAPER_CALIBRATE`, two main-loop stalls of 1.46 s and 1.25 s (`Reactor … busy for …` from `garbage_collection.py`) came during the X sweep at about 100 Hz and 118 Hz, at 15,000–17,700 mm/s² commanded. Each was followed by a slip of both motors of 13–14 electrical cycles (about 10 mm of X). The shaper result was unaffected because both resonances are below 60 Hz.
- Four more X sweeps with longest stalls of 0.57–0.92 s, none in the high-acceleration part of the sweep, didn't slip.
- A forced 1.5 s main-loop stall (a reactor timer calling `time.sleep(1.5)`) at about 100 Hz and at 118 Hz slipped the motors both times, by 18 and 45 cycles (about 14 mm and 35 mm of X). The raw accelerometer data showed this sequence.
  - The toolhead stopped 0.45–0.6 s into the stall, which is when the generated steps ran out.
  - At the moment the stall ended there was a jolt of 21,000–36,300 mm/s² RMS over 50 ms in X, and 8,300–13,900 mm/s² in Y, which otherwise sat near 1,500 mm/s² during the X-only test. The commanded acceleration was 15,000–17,700 mm/s².
  - The slip happened at the jolt, not when the toolhead stopped.
- A natural 0.80 s stall later in the same sweep was also followed by a slip. A 0.99 s stall at about 5 Hz, where the toolhead moves gently, was not.
- Klipper did not shut down in any of these.
- The step-loss monitor reported every slip 1.2–1.6 s after it happened, because its reads also wait for the stalled main loop.
- Position-error (`0x39`) reads through `cl_interface`, one in flight, alternating motors, with the monitor off: median reply 9–13 ms, p95 12.5–50 ms, occasional 50–90 ms, no timeouts. About 31–40 reads per second per motor flat out, and 19 reads per second per motor sustained while moving at 200 mm/s and 5,000 mm/s², using about 42% of the bus.

### What stalls the main loop during resonance tests

- **Unresolved.** A `Reactor … busy` report lists every callback that ran during the busy period, so it doesn't name a culprit. The two reports named the motion flush handler, `cl_interface` receive handling, the homing guard's receive handling, the accelerometer's `BatchBulkHelper._proc_batch`, and the TMC error check. `garbage_collection._analyze_callback` is the reporter itself.
- **Hypothesis:** a full garbage collection. v0.14 disables Python's automatic collection and runs it when the reactor is idle. A resonance test keeps every accelerometer message as Python objects for the whole test (`klipper/klippy/extras/adxl345.py` `AccelQueryHelper`), so a full collection has more to scan as the test goes on. Both measured stalls came late in the sweep.

## What it can cause

- **X/Y layer shifts in prints.** Any stall of more than about 0.45 s while X or Y is moving can end in a burst of overdue steps. During a print that is a layer shift, or a hard hit against a part or the frame. The faster the motion when the steps run out, the bigger the burst.
- **Shifts that look mechanical.** Klipper doesn't shut down, and the only trace is the mainboard's rate-limited `Timer too close` or `Rescheduled timer in the past` output in `klippy.log`, which names nothing. Slips reported on Max 4s so far have been read as mechanical (belts, drag, catches), and some may have been this.
- **Bad resonance data.** A slip mid-sweep leaves the toolhead off position for the rest of the test, and the data after the burst includes the impact.
- **More exposure since 26.11.28.1.** Valve Oil's Klipper became the default then, and its step lead is about half of what QIDI's Klipper likely had.
- **Not limited to the Max 4.** The Plus 5 runs the same mainboard image, so it gets the same burst. Its open-loop motors would skip steps rather than slip whole cycles, and nothing would report it. The Smart 5's mainboard has not been checked.

## Possible fixes

Ordered by how directly each removes the slip.

1. **Find and remove the stalls.** Profile the main loop during `SHAPER_CALIBRATE` and a long print on Valve Oil's Klipper. Test the garbage-collection hypothesis first by timing each collection and logging any over 50 ms. If it holds, the accelerometer samples could be kept in a form the collector doesn't scan, for example in arrays or packed bytes instead of lists of tuples, or as frozen objects. Collection could also be kept from running while the toolhead is moving fast. This fixes the cause wherever the stall comes from.
2. **Keep more steps queued.** Done: Valve Oil's Klipper generates steps 1.95–2.2 s ahead (`BGFLUSH_SG_LOW_TIME`, `BGFLUSH_SG_HIGH_TIME`) and plans moves up to 2.5 s ahead (`BUFFER_TIME_HIGH`), keeping upstream's spacing between them, since steps can only be generated for planned moves. That is close to what QIDI's Klipper kept on the same mainboards. The costs are a later reaction to pause, cancel, and speed or flow changes, as with QIDI's Klipper. The mainboard's move queue isn't overrun: `steppersync` holds commands on the host until the board has room, and sends them from the serial queue's own thread, which a main-loop block doesn't hold up. `installer/tests/klipper/test_step_lead.py` pins the constants.
3. **Notice underruns on the host.** Klipper knows when it generates steps whose time has already passed. Detect that, warn in the console and `klippy.log` with the stall's length and the axes moving, and have the step-loss monitor treat an underrun during X/Y motion as a likely slip. During a print it could pause, or run the existing recovery, without waiting for the drivers to report.
4. **Report the stall with the slip.** When the step-loss monitor reports a slip, also log the longest main-loop stall and any late-step output from the mainboard in the seconds before it. This separates host-caused slips from mechanical ones in support bundles.
5. **Confirm slips sooner.** The monitor polls every 0.25 s, alternating motors, and confirms on the next scheduled read, so a slip takes 0.5–1.0 s to report even when the loop isn't stalled. The bus has room to re-read a motor at once when a read crosses the threshold, which would bring confirmation to a few tens of milliseconds. This doesn't help when the loop itself is stalled.
6. **Rehome instead of cancelling during print start.** A slip during print start currently cancels the print. Nothing has printed yet, and `G28 X Y` keeps the mesh, so rehoming and carrying on is possible. This is a product decision, not a fix.
7. **Flag resonance data after a slip.** If the monitor reports a slip during `SHAPER_CALIBRATE` or `TEST_RESONANCES`, say which axis and frequency it happened at, and that the position is off and data above that frequency may be affected.
8. **Not recommended: make the mainboard shut down on late steps.** Patching `sched_add_timer` and the dispatcher back to mainline's shutdowns would replace a slip with a dead print, including in cases a correction would have saved. It would also make every unexplained `Timer too close` on a working printer fatal.

## Open questions

- Does QIDI's mainboard really dispatch overdue steps back to back? Check by disassembly of the stepper event and `queue_step` handling, or by capturing the X step pin through a forced stall.
- How far ahead does QIDI's Klipper generate steps? Read its `toolhead.py` buffer constants from the firmware package.
- How often does Valve Oil's Klipper stall for more than 0.45 s during real prints? `klippy.log` already holds `Reactor … busy` lines for anything over 50 ms, so existing support bundles can answer this.
- How large is the mainboard's move queue, and how much of it does a 1.5 s lead at high step rates use?
- Do the Plus 5 and Smart 5 mainboards handle late timers the same way?

## Impact

- `klipper/` (Valve Oil's Klipper): step-generation lead, garbage collection during motion, and underrun detection.
- `installer/klipper/extras/step_loss_monitor.py` and `klipper_health.py`: faster confirmation and stall context in slip reports.
- `openspec/specs/printer-behavior/spec.md`: the X/Y step-loss monitor requirement, if detection, reporting, or the print-start behavior changes.
- `openspec/observations/qidi-platform.md`: the late-step behavior once confirmed, and the move queue size.
- `docs/fixes.md` and `CHANGELOG.md` for whatever ships.
