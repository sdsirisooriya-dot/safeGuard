# Changelog

## v4.9
- **Fixed: the "I'm OK" hand-raise had quietly regressed back to needing a near-overhead
  reach.** v4.6 moved this to "clears that arm's own shoulder by a modest margin", but the
  shipped code in `pose.py` had drifted back to the old, much stricter bar (wrist near the
  very top of the whole body) without anyone noticing - the project's own regression test
  for this (`test_partial_raise_not_fully_overhead_still_confirms`) was failing the whole
  time, it just was never run. Restored the own-shoulder comparison described in v4.6; all
  182 tests (including that one) now pass.
- **Fixed: Telegram never actually worked, from the very first run.** The bot token and
  caregiver chat id had only ever been filled into `config.example.json` (the template
  file, meant to be copied into `config.json`) - the real `config.json` never got them, so
  every single startup silently fell back to "Telegram is NOT configured", for every
  version going back to v4.2. Added the real token/chat id to `config.json`. Also: the
  startup warning now says exactly which check failed (no token, no chat ids, disabled, or
  a leftover placeholder) instead of one generic line, so this can't go unnoticed again.
- **The "you're okay now" message is warmer, and actually reaches Telegram now that it's
  configured.** The spoken line already said "Thank you. Glad you are okay." - the Telegram
  update caregivers get now says the same thing ("✅ Good news — &lt;name&gt; is okay!...")
  instead of a flat "alarm was switched off" notice.
- **Faster, especially the moment someone raises a hand.** Behaviour tracking
  (`behavior_db.record()`) was opening a brand new SQLite connection and running a query
  EVERY camera frame for every person on screen, just to check whether anything had
  changed since last time - on a low-end PC that per-frame disk I/O was a real drag on the
  whole camera loop, which (on top of the shoulder-height regression above) is also most of
  why a raised hand could feel slow to register: fewer frames processed per second means
  fewer chances for the pose model to see the hand up within the confirmation window.
  `record()` now keeps a small in-memory note of what it last wrote per person and only
  touches the database when something has actually changed - the database is untouched,
  not just "cheap", on every frame where nothing changed.
- **New: the Arduino link now runs over Bluetooth (HC-06) instead of USB** (section 3b).
  On the PC side, no protocol change was needed - `arduino.py`'s serial link never cared
  whether the bytes came over a USB cable or a paired module's Bluetooth
  serial-port-profile COM port; `KEYWORDS` (used by `"arduino": {"port": "auto"}`) now
  also matches *bluetooth*/*rfcomm* in a port's description, so a paired module can be
  auto-detected like any USB adapter, and an explicit `"port": "COMn"` still works too.
  On the Arduino side, the HC-06 is wired to **A1/A2** (not the hardware-serial D0/D1
  pins) via the `SoftwareSerial` library, specifically so the module can stay wired up
  permanently without ever conflicting with a USB sketch upload. Every PC-facing line
  the sketch sends or reads (`SAFEGUARD READY v4`, `ACK`, `IR_TRIGGERED`, and the rest)
  now goes over this `btSerial` link instead of hardware `Serial`. The Arduino-sim test
  harness (`tests/arduino_sim`) gained a fake `SoftwareSerial.h` so all 20 existing
  scenarios keep testing this exactly as they did before - and, while working on this,
  a stray character that had crept into the very first line of the `.ino` (which would
  have failed to compile) was cleaned up too.

## v4.8
- **New: an OLED status screen on the Arduino panel** (section 3, 13), driven entirely by
  the board itself so it keeps working even with the PC or USB dead - the same fail-safe
  philosophy as the buzzer/LED/door. An SSD1306 128×64 I²C display (A4/A5, no extra digital
  pin needed) shows one short headline plus a detail line, redrawn only when the status
  actually changes: a boot splash ("SafeGuard / READY"), then **MONITORING** the rest of
  the time until something needs attention - **ARE YOU OK** during the fall countdown,
  **EMERGENCY!** once the alarm is sounding, **FIRE!** / **GAS LEAK!** / **FIRE+GAS!** for a
  hazard, **REMOTE ALM** for a caregiver's `/opendoor`, **TEST MODE** for `/test`, and
  **PC OFFLINE** if the board stops hearing from the PC - the same priority order the
  buzzer/LED already use (a fire or gas hazard always wins). Entirely optional: with no
  OLED wired up at all, every other sensor, button, LED, buzzer and the door servo work
  exactly as before. The Arduino simulator (`tests/arduino_sim`) gained fake `Wire.h` /
  `Adafruit_GFX.h` / `Adafruit_SSD1306.h` stubs and new assertions covering every one of
  those screens.

## v4.7
- **New: running and jumping, on top of the existing standing/sitting/walking/lying/
  bending activity tracking (section 12).** Running is the same "how far has the body's
  centre moved" signal walking already used, just past a much higher speed
  (`behavior.run_move_frac`, default 1.1, vs walking's 0.5) - a brisk walk should never
  cross it. Jumping instead looks for a quick *vertical* bounce - the body's centre
  moving up and back down within a short window (`behavior.jump_window`, default 0.6s,
  past `behavior.jump_move_frac`, default 0.35) - while the frame still reads as upright
  (not a bend, a sit, or a fall), so it can never be confused with an actual fall.
  Both are logged to behavior.db and shown live on screen exactly like the existing
  activities, and the book/phone/laptop object-assist hint now also applies to running
  (jogging while on the phone shows as "running (phone)"), the same way it already did for
  walking - but not to jumping, which is too brief for a hint to mean anything, the same
  reasoning that already excluded lying and bending.
- **Clarified: a newspaper already shows up as "(reading)".** The stock COCO object model
  SafeGuard's object-assist detector uses has no separate "newspaper" class - only
  "book" - but a held newspaper is visually close enough that the model is expected to
  call it "book" too, so this already works through the existing hint with no code change
  needed.

## v4.6
- **"I'm OK" hand-raise confirmation is much more reliable, and much easier to reach.**
  Two separate problems, both fixed:
  - *Geometry:* a raise used to need the wrist near the very top of the whole body
    (close to head height) before it counted "raised" at all - a full overhead reach.
    Many elders can't straighten an arm all the way up, so a real, deliberate attempt
    often never registered. It now only needs the palm (wrist) and elbow above that
    same arm's own shoulder, by a modest margin - no overhead extension required. Each
    arm is checked against its OWN shoulder keypoint rather than the left/right
    midpoint, which keeps this safe for someone lying on their side too: after a
    90-degree rotation, a resting (not raised) arm can look like it's above the
    shoulder MIDPOINT purely from the rotation, which is exactly the false "safe" the
    old top-of-body check existed to avoid - comparing against the same arm's own
    shoulder avoids that false positive without needing the old, much stricter bar.
  - *Timing:* it used to require the hand to look raised in an unbroken streak of
    frames (only a 0.3s grace for one dropped detection) before it counted - on a real
    camera + pose model that drops the odd frame even while a hand genuinely stays up
    (motion blur, a wrist dipping just under the confidence floor for one frame, or
    just a slow PC running the pose model at only a few FPS, where a single miss is a
    much bigger time gap), that could take far longer than `detection.hand_hold_time`
    to register, or never register before the next "are you okay?"/reminder fired
    again - which read as "doesn't detect right away" and "keeps repeating". It now
    confirms on a majority of frames over that same window instead (new
    `detection.hand_confirm_ratio`, default 0.6) - a brief, non-deliberate flicker
    still correctly fails to confirm, but a real sustained hold with the odd missed
    frame now confirms promptly, which also means the countdown/alarm stops being
    re-announced once someone has actually answered.

  Also loosened the wrist/elbow confidence floor used just for this check (new
  `detection.hand_kpt_conf`, 0.22) - missing a real confirmation is worse here than the
  odd extra "raised" frame from a slightly noisy keypoint, since the window above
  already filters that out.
- **Fixed:** resolving over Telegram (`/ok` or `/resolve`) sent the caregiver a Telegram
  confirmation but never spoke "Thank you. Glad you are okay." in the room itself, unlike
  the physical OK button and the O key, which both already did. It now does too, whenever
  something was actually active (a tracked person mid-alert, or a manual HELP press) - not
  on every stray `/ok` with nothing going on.
- **Fixed:** the fire/gas Telegram alert's evacuation-status line (the door counter hint
  added in v4.5) had been documented in the README and covered by tests, but the actual
  `_occupancy_line()` wiring in `app.py` never made it into the file that got saved - the
  real alert text was missing that line entirely. Re-added and re-verified end to end.
- **New: `/opendoor` remote door + alarm from Telegram.** A caregiver can now open the door
  and sound the hazard buzzer + red LED (section 13) from anywhere, not just the two
  physical panel buttons - a new `REMOTE_ALARM` serial command
  (`safeguard/arduino.py`/`room_safety_monitor.ino`) opens the door and runs the hazard
  buzzer/LED pattern for ~10 seconds with no flame/gas sensor involved; sending it again
  while it's still running extends it instead of restarting. If no Arduino is connected,
  SafeGuard replies that it couldn't, rather than pretending it did.
- `VERSION` (shown in the window title/HUD and `/status`) had been stuck at 4.4 since
  before v4.5 - bumped to match.
- 177 Python tests now (up from 167): a new `tests/test_commands.py` for the `/ok`/
  `/resolve` voice fix and `/opendoor` (9 tests), plus one new fall-logic test simulating a
  genuinely-held hand with a dropped detection on every 3rd frame, which would never have
  confirmed under the old streak-based check. 22 Arduino simulator scenarios now (up from
  20): REMOTE_ALARM opening the door + sounding the buzzer/LED and ending itself, and a
  second REMOTE_ALARM before the first ends extending it instead of restarting.

## v4.5
- **Fire/gas alerts now say whether the room has been evacuated.** A real
  `FIRE_TRIGGERED`/`GAS_TRIGGERED` Telegram message adds one line from the door's people
  counter: nobody currently counted in the room, a count of how many still are (with
  "evacuation NOT confirmed"), or "occupancy counter is off" when `occupancy.enabled` is
  false. It's a hint from the same PIR/IR counter as section 14 of the README, not a
  verified headcount, and it isn't added to the hush or test-drill messages - only to a
  real trigger. New `SafeGuard._occupancy_line()` helper in `app.py`.
- Confirmed fire/gas alerts already use the same `critical` delivery as the fall SOS
  (retried every minute for up to `telegram.critical_retry_minutes`, 30 by default, so one
  still arrives if it's sent while the Wi-Fi is down) - no code change needed there, just
  documented it in the README next to the new evacuation line.
- 167 Python tests now (up from 162): 5 new cases in `test_hazard_occupancy.py` for the
  evacuation line (occupied, empty, singular "1 person", `occupancy.enabled: false`, and
  that a test-drill message never carries it).

## v4.4
- **Fire + gas hush and test-drill buttons.** One physical button per hazard (D9 fire,
  D10 gas), same short-press/long-hold gesture as the existing OK/HELP button on D3:
  - **Short press** hushes just that hazard's buzzer + red LED for 5 minutes
    (`HAZ_SILENCE_MS`) - a real trigger still keeps the door forced open the whole time,
    hushed or not, and a short "silenced at the panel" Telegram note goes out so a
    caregiver knows someone's there. It wears off on its own, or instantly if the sensor
    itself clears.
  - **Holding 3 s** runs a full test drill (buzzer, LED and door all behave exactly like
    the real thing) for 5 seconds (`HAZ_TEST_MS`), with no flame/gas sensor involved at
    all - good for proving the whole chain works, or a demo. Tracked as its own state
    (`hazard_fire_test`/`hazard_gas_test`) so a test is never confused with, or able to
    accidentally clear, a real reading; the Telegram message and on-screen/dashboard label
    are both clearly marked **"(TEST)"**, and a genuine reading always wins the label if
    both happen to be active together.
  - New serial events: `FIRE_SILENCED`, `GAS_SILENCED`, `FIRE_TEST_TRIGGERED`/
    `FIRE_TEST_END`, `GAS_TEST_TRIGGERED`/`GAS_TEST_END`.
- The Arduino simulator gained 5 more scenarios for the hush/test buttons (hushing without
  releasing the door, the hush expiring on its own, and a full test drill with no real
  fire/gas) - 20 scenarios now, all still passing.
- 161 Python tests now (up from 152): the new button events in
  `handle_hazard_and_occupancy()` and the new `_hazard_text()` helper, none of the existing
  tests changed.
- **No more dot/line drawn on anyone's face in the on-screen skeleton overlay.** The pose
  model still uses the nose/eye/ear keypoints internally for the fall and head-angle math
  exactly as before (nothing about detection changed) - they're just never drawn any more,
  on the live window, in the privacy "skeleton only" mode, or in saved incident clips. Only
  the body (shoulders down) is drawn now. 162 Python tests (up from 161): a test that locks
  in "nothing drawn near a face keypoint, body keypoints unaffected."

## v4.3
- **Fire + gas hazard detection.** A flame sensor (D4) and a gas sensor (D5, MQ-2/MQ-5
  style) on the same Arduino. The instant either one trips, the board itself - no PC
  needed - sounds the buzzer in a fast beep-beep-beep...pause pattern (on purpose
  different from the fall alarm's steady pulse) and lights a dedicated red hazard LED
  (D6). The PC is told afterwards (`FIRE_TRIGGERED`/`FIRE_CLEAR`,
  `GAS_TRIGGERED`/`GAS_CLEAR`) to send a Telegram message and a spoken warning -
  `"hazard": {"enabled": false}` turns that part off without touching the physical alarm.
- **Door PIR + IR people counter, with an auto-opening door.** A PIR sensor (entry, D7)
  and a second IR sensor (exit, D12) at the door; either one opens a servo-driven door
  (D11) for a few seconds, extended if it triggers again before closing. The PIR adds to
  the room's people count, the IR subtracts, never below zero - shown on screen ("room
  count N") and on the dashboard. `"occupancy": {"enabled": false}` stops the counting/
  display; the door still opens either way.
- **The door is held open for as long as a fire/gas hazard lasts**, regardless of the
  PIR/IR timers - it never locks someone in during a fire.
- Sensor polarity (which way each module pulls when triggered) is a one-line flip at the
  top of the `.ino` (`FIRE_ACTIVE_LOW`, `GAS_ACTIVE_LOW`, `PIR_ACTIVE_HIGH`,
  `DOOR_IR_ACTIVE_LOW`) for the clone boards that wire it the other way round.
- New settings: `hazard.enabled`/`fire_message`/`gas_message`/`fire_voice`/`gas_voice`,
  `occupancy.enabled`.
- The Arduino simulator (`tests/arduino_sim/sim.cpp`) now also checks the fire/gas
  debounce and triple-beep pattern, the hazard LED, the door opening/closing and
  extending its open window, and the door being forced open during a hazard - with a tiny
  fake `Servo.h` standing in for the real Arduino library.
- 152 Python tests now (up from 143): the new `handle_hazard_and_occupancy()` wiring,
  none of the existing tests changed.

## v4.2
- **Behaviour tracking:** standing, sitting, walking, lying down and bending, worked out
  from the same pose keypoints fall detection already uses - no extra camera, no trained
  classifier. For anyone standing, sitting or walking (not lying down or bending over), a
  small extra check (reusing the `ultralytics` package already installed) notices a book,
  phone or laptop and says so ("sitting (reading)", "standing (laptop)", "walking
  (phone)") - texting while walking across the room counts, not just sitting still - at
  most every couple of seconds per person, to keep the cost down.
- **Named zones.** The existing `--zones` tool (for marking a bed/sofa where lying down
  is normal) can now also give each zone a name ("Desk", "Bed", ...) - press **N** and
  click a zone, or name one right after drawing it. Anywhere outside a named zone is
  "General area". Falls are still suppressed in a zone whether it's named or not.
- **`behavior.db` + `behavior_report.py` (menu 8):** who was in which area, doing what,
  and for how long - per person, with an average per area and per activity. Keyed by
  name once face ID knows someone, so it adds up across visits; a name pinned mid-visit
  moves the time already logged over to it rather than losing it.
- **The presence/visit tracking from the face-ID branch is now in this codebase too:**
  that project's own "who's in the room" tracking (entry/exit times, auto-enrolling
  strangers) now runs from SafeGuard's own camera and process - no need to also run its
  `monitor.py`, which would just fight SafeGuard for the one camera. If `monitor.py` (or
  a second SafeGuard) is already running, this quietly leaves it to them.
- **Shows up live on screen now too**, not just in behavior.db: a second line under each
  person's name/state tag gives their current area and activity ("Desk - sitting
  (reading)"), updating as it changes. `"ui": {"show_behavior": false}` hides just that
  line if you'd rather not see it.
- **`seed_demo_data.py`:** a small edit-the-list-and-run script to add made-up history to
  behavior.db for a demo or presentation, without needing the camera to actually see it
  happen first.
- **Three Desktop shortcuts** (also copied next to `run.py`): `Start Camera.bat` jumps
  straight to the monitor, no menu; `Open Behaviour Database.bat` opens `behavior.db` for
  browsing/editing in whatever program `.db` files are associated with; `Add Demo
  Data.bat` runs `seed_demo_data.py`.
- New settings: `behavior.enabled`, `object_assist.enabled`/`interval`, `ui.show_behavior`,
  `paths.behavior_db`.
- 143 Python tests now (up from 55), covering all of the above plus how it's wired into
  the main loop - none of the existing fall-detection/Telegram/Arduino tests changed.

## v4.1
- **Merged with the face-ID version on your PC.** Alerts and voice use the person's name, or "Someone". It adds `register_person.py` and the `run.py` menu.
- **Fixes from your real log (2 Nov):**
  - **The bot token no longer appears in the log file.** It was in more than 70 error lines.
  - **No internet:** SOS, HELP and reminder alerts keep retrying for 30 minutes, so they arrive when the Wi-Fi comes back. Before, they were dropped after about 2 minutes. Log lines are now short ("no internet connection").
  - **"Fast drop" false impacts:** it no longer triggers when legs come into or leave the picture. That fired more than 1,000 times. IMPACT is no longer written to `events.csv` on its own; the FALL row records it.
- **Face-ID bridge tests skip** when face_recognition_system isn't next to SafeGuard.
- **Getting up no longer cancels the countdown.** Only a confirmation does: a raised hand while lying or standing, the OK button, the O key, or a caregiver. The setting is `alert.require_confirmation`.
- **The countdown keeps running while the person is out of view**, and people who haven't confirmed are never dropped from the list.
- **"Are you okay?" repeats every 7 s and on every fall.** Speech uses Windows' built-in engine, with a fresh process each time. Before, `pyttsx3` only spoke once.
- **Stretching, yawning and arms out are no longer a fall.** Arms are ignored, a head above the shoulders vetoes a fall, and head-and-shoulders views are judged by head position instead of width.
- **No crash without a window.** A headless OpenCV install now logs a fix and keeps running. `install_windows.bat` swaps in the right OpenCV.
- **The dashboard picks a free port** when 8080 is blocked by Windows (WinError 10013).
- **`--test-telegram` explains what's missing** when it isn't configured.
- **New setting `camera.always_on`.**
- **Added `test_telegram.bat`.** The README now has a troubleshooting table and a multi-room design.

## v4.0
- The project is now a package, configured through `config.json`. The Telegram token was moved out of the code.
- **The Arduino link reconnects automatically**, so a USB drop no longer kills the alarm.
- **Re-identification** stops duplicate SOS alerts when the tracker changes a person's ID.
- **Hand raise:** the elbow must be lifted and the hand held up, so lying on your side isn't read as "safe".
- **Impact detection**: fast falls are confirmed quickly, slow lie-downs wait longer.
- **Ignore zones** for a bed or sofa.
- **Telegram is two-way**, with photo and video clip, buttons, commands and reminders. Several caregivers are supported.
- **Arduino:** OK/HELP button, handshake and ACKs, countdown chirp, a fail-safe alarm if the PC dies, and a self-test beep.
- **Also added:**
  - live dashboard
  - face blur
  - incident CSV
  - crash auto-restart
  - MediaPipe backend
  - replay and evaluation tools
  - unit tests and an Arduino simulator
