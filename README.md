# SafeGuard v4.9 – Room Safety Monitor

Fall detection for one or more people. It uses a camera, a pose AI model, an Arduino (IR sensor, buzzer, LED, OK/HELP button, an OLED status screen), voice prompts and Telegram alerts to caregivers. It can also say **who** fell, using face ID from your face_recognition_system project, and it can quietly log **what everyone's doing and where** - standing, sitting, walking, running, jumping, lying down, bending, reading, on the phone - so you can see how someone spends their time in the room (section 12). A fire/gas sensor pair sounds a distinct alarm and messages you the instant either one trips, with no PC needed, with its own hush and test-drill buttons at the panel (section 13), and a PIR + IR sensor pair at the door opens it automatically and keeps a running count of how many people are in the room (also section 13).

```
IR sensor ─► camera on ─► pose model ─► fall? ─► voice + chirps: "Are you okay?"  (repeats until answered)
                                                │ raise a hand / press OK / caregiver "Resolved" → safe
                                                └ no answer → buzzer + Telegram photo + video clip + reminders
```

---

## 1. Quick start (Windows)

1. Install **Python 3.11**. Tick **"Add python.exe to PATH"**.
2. Extract `SafeGuard_v4.zip` into `Downloads`. You get `Downloads\SafeGuard\` with `run.py` and a `safeguard\` folder inside.
3. Put **`yolov8n-pose.pt`** next to `run.py`. This is the default, fast on a laptop CPU. Use `yolov8s-pose.pt` if you have a GPU.
4. Double-click **`install_windows.bat`**. It installs everything, fixes the OpenCV window problem (see section 10) and creates `config.json`.
5. Open `config.json` and add your Telegram token and chat ID (section 4). Then double-click **`test_telegram.bat`**.
6. Upload `arduino\room_safety_monitor\room_safety_monitor.ino` with the **Arduino IDE**. Don't run it with Python; it's Arduino code. It uses the **Servo** library for the door - that comes bundled with the Arduino IDE, nothing extra to install. If you haven't wired the fire/gas/PIR/door-IR sensors or the door servo yet, upload it anyway: those pins just sit idle until you do (section 13).
7. Close the Arduino IDE, then run **`py -3.11 run.py`**. A menu opens:

   ```
   1. Start the room monitor          6. Give a code a name
   2. Start the monitor - no window   7. Mark/name zones (bed, desk, sofa...)
   3. Register a person (webcam)      8. Behaviour report (time per area/activity)
   4. List everyone registered        9. Send a test Telegram message
   5. Picture sheet of all faces     10. Install / update packages
                                      0. Quit
   ```

   Anything typed after `run.py` skips the menu and goes straight to the monitor, e.g. `py -3.11 run.py --headless`. `start_safeguard.bat` still works too.

   Three more double-click shortcuts, also copied straight onto your **Desktop**: **`Start Camera.bat`** jumps straight to the monitor with no menu to click through, **`Open Behaviour Database.bat`** opens `behavior.db` so you can browse or edit it, and **`Add Demo Data.bat`** runs `seed_demo_data.py` for you (see section 12). All three also sit in this folder, next to `run.py`, in case the Desktop copies ever go missing.

```
Downloads\SafeGuard\
  run.py                  start here
  config.json             YOUR settings (Telegram etc.) - never share it
  yolov8n-pose.pt         pose model
  yolov8n.pt              object model (book/phone/laptop) - downloads itself the first
                          time someone's seen standing, sitting, walking or running, no need to
                          put it there yourself
  register_person.py      register a face so alerts can say the name
  behavior_report.py      time-per-area/activity report (menu 8)
  safeguard\              program code (app.py, pose.py, behavior.py, ...)
  arduino\                Arduino sketch
  incidents\              photos, video clips, events.csv
  behavior.db             who was where, doing what, for how long (section 12)
  room_safety.log         log file
```

## 2. What it does

| Situation | What happens |
|---|---|
| Someone falls fast | The fall is confirmed in about 1 s (a fast drop of the hips) |
| Someone lies down slowly on purpose | It waits about 4 s before asking, so there are fewer false alarms |
| Lying on a bed or sofa | Ignored, if you marked that area as a zone (`--zones`) |
| Stretching, yawning, arms out wide | **Not** a fall. Arms are never used in the decision, and a head above the shoulders means upright |
| Fall confirmed | A voice asks "Are you okay?" (or "Peter, are you okay?" when face ID knows the person) **every 7 s** and the buzzer chirps. A countdown starts (10 s) |
| The person gets up but doesn't confirm | **The countdown continues.** Getting up is not a confirmation |
| The person walks out of view | The countdown still runs and the alert still goes out |
| No answer in time | Buzzer alarm, then a Telegram photo with buttons ("Peter has fallen…" or "Someone has fallen…"), then a 10 s video clip. Reminders follow every 60 s |
| No internet when the alert fires | The alert is retried every minute for up to 30 min, so it arrives when the Wi-Fi comes back |
| Confirmation | A hand raised - palm and elbow above the shoulder, lying or standing; no need to straighten the arm fully overhead - a short press of the OK button, the **O** key, a caregiver tapping "Resolved" or sending `/ok`, or the dashboard button |
| HELP button held for 3 s | Manual SOS, even when the camera is off |
| The PC crashes during a countdown | The Arduino raises the alarm by itself |
| The Arduino's USB is unplugged | SafeGuard reconnects automatically and the PC beeps as a backup |
| The IR sensor or Arduino is dead | The camera watches continuously after 15 s, so nobody is missed |
| The program crashes | The caregiver is told and it restarts automatically |

## 3. Wiring (Uno / Nano)

| Part | Pin |
|---|---|
| IR sensor OUT (VCC→5V, GND→GND) | **D2** |
| Push button (other leg to GND, no resistor needed) | **D3**. A short press means "I'm OK"; holding 3 s means HELP |
| Flame sensor OUT | **D4**. Most modules pull LOW when they see a flame - flip `FIRE_ACTIVE_LOW` in the sketch if yours is the other way round |
| Gas sensor OUT (MQ-2 / MQ-5 style module) | **D5**. Digital output, pulls LOW past its own onboard pot threshold - turn that pot to change sensitivity, not the code |
| Hazard LED (red) + 220 Ω | **D6**. Fire/gas only - separate from the status LED below, so a fall alarm and a fire never look the same |
| PIR sensor OUT (door, entry) | **D7**. HC-SR501 style - goes HIGH on motion. Flip `PIR_ACTIVE_HIGH` if yours is wired the other way |
| Active buzzer + (– to GND) | **D8**. For a passive buzzer, set `#define PASSIVE_BUZZER 1` |
| Fire hush/test button (other leg to GND, no resistor needed) | **D9**. Short press = hush just the fire buzzer/LED for a few minutes; holding 3 s = run a full test drill |
| Gas hush/test button (other leg to GND, no resistor needed) | **D10**. Same gesture as D9, for the gas side |
| Door servo signal | **D11**. SG90-style hobby servo - give it its own 5V supply unless it's a tiny micro servo |
| Door IR sensor OUT (exit) | **D12**. Same style as the room's own IR sensor on D2 |
| LED + 220 Ω (or the onboard LED) | **D13** |
| OLED display (SSD1306, 128×64, I²C) | **A4 (SDA) / A5 (SCL)**, plus its own 5V/3.3V and GND - check the module's label. Shares the I²C bus, so it needs no digital pin of its own |
| Bluetooth module (HC-06) | **A1 (RX) / A2 (TX)**, via `SoftwareSerial` - see section 3b. This is what the PC actually talks to |

The OLED needs the **"Adafruit SSD1306"** and **"Adafruit GFX Library"** libraries
(Arduino IDE → Library Manager). If it's not wired at all, the sketch just keeps running
everything else exactly as before, with no display. If the screen stays blank with the
libraries installed, its address is probably `0x3D` instead of `0x3C` - change
`OLED_ADDRESS` near the top of the sketch and re-upload. It shows one short headline plus
a detail line, updated only when the status actually changes: **"SafeGuard / READY"** for
a moment at boot, then **"MONITORING"** the rest of the time until something needs
attention - **"ARE YOU OK"** during the fall countdown, **"EMERGENCY!"** once the alarm is
sounding, **"FIRE!"** / **"GAS LEAK!"** / **"FIRE+GAS!"** for a hazard (section 13),
**"REMOTE ALM"** for a caregiver's `/opendoor`, **"TEST MODE"** for the `/test` command,
and **"PC OFFLINE"** if the board stops hearing from the PC.

What the LED shows:

- Tiny blink every 3 s: monitoring.
- Pulsing with the buzzer: alarm.
- Slow blink with chirps: countdown.
- **Fast blink, no sound: the PC stopped talking.**

The **hazard LED** (D6) is separate: off normally, pulsing red in time with the
beep-beep-beep pattern while the fire or gas sensor is active, regardless of what the
status LED or buzzer are doing for a fall. See section 13.

### 3b. Going wireless: Arduino ↔ PC over Bluetooth (HC-06)

The sketch talks to the PC over an **HC-06** Bluetooth module wired to **A1/A2** (not
the usual D0/D1 hardware serial pins), using the Arduino's `SoftwareSerial` library.
A1-A3 were free (every digital pin D2-D13 is already used, and A4/A5 are the OLED's
I²C bus), and picking analog pins over D0/D1 on purpose means the module can stay
wired up **permanently** - D0/D1 stay free for USB, so uploading a new sketch never
means disconnecting anything first. In the sketch itself this is `btSerial` (see
`BT_RX_PIN`/`BT_TX_PIN` near the top) - everything the PC sends or hears
(`HELLO`/`SAFEGUARD READY v4`, `SOS_ALERT`, `IR_TRIGGERED`, and so on, section 15's
`safeguard\arduino.py` docstring lists the whole set) now goes over this link instead
of hardware Serial.

1. **Wire the module** (HC-06, factory default 9600 baud - matches `btSerial.begin(9600)`
   in the sketch, no AT setup needed):
   - Module **VCC → 5V**, **GND → GND**.
   - Module **TXD → Arduino A1** directly - the module's 3.3V HIGH still reads as
     HIGH to the Arduino.
   - Module **RXD ← Arduino A2** through a small voltage divider (e.g. 1 kΩ in
     series + 2 kΩ to GND) - the Arduino's A2 output is 5V and the module's RXD pin
     is only 3.3V-tolerant; skipping the divider is a common way to damage the module.
2. **Upload the sketch over USB as normal** - A1/A2 don't touch D0/D1 at all, so the
   module can stay wired the whole time; there's nothing to disconnect before an
   upload (unlike a module wired to D0/D1 would need).
3. **Pair it in Windows** (Settings → Bluetooth & devices → Add device) - it shows up
   as "HC-06". Pairing PIN is almost always `1234` or `0000` - try one, then the
   other. Windows creates a "Standard Serial over Bluetooth link" COM port; open
   Device Manager → **Ports (COM & LPT)** to see which `COMn` it picked.
4. **Tell SafeGuard about it.** Auto-detect (`"port": "auto"`, the default) also
   matches anything with *bluetooth* or *rfcomm* in its description, so it may just
   find it - but if it doesn't (or you'd rather be explicit), set the COM port from
   step 3 directly in `config.json`:
   ```json
   { "arduino": { "port": "COM7" } }
   ```
5. Run SafeGuard as usual and check the log for `Arduino connected on COM7 -
   SAFEGUARD READY v4`. The same handshake and auto-reconnect behaviour work exactly
   as they did over USB.

Worth knowing: `SoftwareSerial` is a little less rock-solid than true hardware
serial (it can occasionally miss a byte if the board is busy elsewhere, e.g. mid
OLED update), but everything in this project already tolerates an occasional dropped
line - the PC retries `HELLO` every second while connecting, and `PING` keeps the
link honest the rest of the time - so this is unlikely to actually bite in practice.
The fail-safe behaviour on the Arduino itself (buzzer/door driven straight off the
sensors, see section 13) is completely unaffected either way, Bluetooth or USB -
that part never depended on the PC link at all.

## 4. Telegram

1. In **@BotFather**, send `/mybots`, pick your bot, then **API Token → Revoke**, and copy the new token. The old token was written in the v3 code, so treat it as public.
2. Every caregiver opens the bot and presses **Start**. Telegram won't deliver to someone who hasn't.
3. Put the details in **`config.json`**, next to `run.py`. Don't put them in a separate file, and don't put them in the code:

   ```json
   "telegram": {
     "token": "1234567890:AAH-your-new-token",
     "chat_ids": ["123456789", "another-caregiver-id"]
   },
   ```

4. Run `test_telegram.bat`, or `py -3.11 run.py --test-telegram`.

To find a new caregiver's chat ID: while SafeGuard runs, they message the bot. The log shows `Telegram message from unknown chat 123456789 ignored…`, and you add that number to `chat_ids`.

**What caregivers can send:**

| Command | Effect |
|---|---|
| `/status` | who is in the room, plus a live photo |
| `/photo` | live photo |
| `/ok` | resolved: alarm off |
| `/coming` | "I'm on my way": reminders stop |
| `/pause 30` | pause fall alerts for 30 minutes (for example, while visiting) |
| `/resume` | turn alerts back on |
| `/test` | 2 s buzzer test |
| `/opendoor` | remotely open the door + sound the hazard buzzer/red LED for a few seconds (section 13) |
| `/help` | list of commands |

Old messages are ignored at startup, so an old `/ok` can never silence a new alarm. Only chat IDs listed in `config.json` are obeyed.

> In the log, `[Telegram disabled] …` means the message was **not sent**, because `config.json` is missing or empty. `Telegram sent to …` means it was delivered.

## 5. Watching live

| Where | How |
|---|---|
| On the PC | the SafeGuard window, which appears when the camera is on |
| In a browser on the PC | the **dashboard**. The log prints its address, e.g. `Dashboard: http://localhost:8081`. If 8080 is blocked on your PC, it moves to the next free port by itself |
| On your phone at home | set `"dashboard": {"host": "0.0.0.0", "password": "secret"}`, find the PC's IPv4 address with `ipconfig`, and open `http://192.168.x.x:8081/?key=secret`. Allow it through the Windows firewall for private networks |
| From anywhere | send `/photo` to the bot, or install **Tailscale** on the PC and phone and use the PC's Tailscale IP. **Never** open the port on your router |

The dashboard shows the live video, each person's state, Arduino and Telegram status, recent events, and **OK**, **Pause**, **Resume** and **Test** buttons.

There's only live video while the camera is on: after an IR trigger, after pressing **I**, or always if you set `"camera": {"always_on": true}`.

## 6. Keys

| Key | Action |
|---|---|
| **I** | start the camera without the IR sensor |
| **O** | "I'm OK": stops the countdown or alarm |
| **P** | pause or resume alerts for 30 min |
| **Q** | quit |

## 7. Useful commands

```
py -3.11 run.py                          normal start
py -3.11 run.py --test-telegram          send a test message
py -3.11 run.py --zones                  mark/name areas (left-click corners, right-click to finish,
                                          N to name one, U to undo, S to save)
py -3.11 run.py --headless               no window; use the dashboard
py -3.11 run.py --no-arduino             PC only (keyboard + PC beeps)
py -3.11 run.py --backend mediapipe --model pose_landmarker_heavy.task
py -3.11 run.py --replay --source fall.mp4 --save-video checked.mp4     test on a video
py -3.11 tools\evaluate.py videos\       accuracy report (section 9)
py -3.11 behavior_report.py              time per area/activity, everyone (section 12)
py -3.11 behavior_report.py --person Peter    ...just one person
```

## 8. Settings (`config.json`)

Only add what you want to change. Every setting, with comments, is in `safeguard\config.py`.

| Setting | Default | Meaning |
|---|---|---|
| `arduino.port` | auto | `"auto"` scans for Arduino/CH340/Bluetooth-style COM ports; set `"COM7"` etc. explicitly if auto-detect ever picks the wrong one (section 3b covers Bluetooth) |
| `alert.timeout` | 10 | seconds to answer before the SOS |
| `alert.require_confirmation` | true | getting up does **not** cancel. Set false to let standing up cancel it |
| `alert.reminder_interval` | 60 | caregiver reminder every N s until answered |
| `voice.repeat` | 7 | ask "Are you okay?" again every N s |
| `camera.source` | 0 | `1` for a second webcam, or an `rtsp://…` address for an IP camera |
| `camera.always_on` | false | the camera never sleeps |
| `model.yolo_path` | yolov8n-pose.pt | `yolov8s-pose.pt` is more accurate if the PC has a GPU |
| `model.imgsz` | 416 | 320 if a low-end PC lags; 640 with a GPU |
| `camera.width` / `camera.height` | 640 / 480 | higher resolution costs speed without better detection |
| `face_id.enabled` | true | say the name of the person who fell (section 11) |
| `face_id.project_dir` | ../face_recognition_system | where that project lives on this PC |
| `telegram.critical_retry_minutes` | 30 | how long SOS alerts keep retrying without internet |
| `detection.slow_confirm_time` | 4.0 | raise it if lying down on purpose triggers alerts |
| `detection.head_up_angle` | 55 | lower it (45) if stretching still triggers |
| `detection.fall_ratio` | 0.80 | lower it (0.7) if real falls are missed |
| `detection.hand_confirm_ratio` | 0.6 | share of the last `hand_hold_time` seconds that must show the hand raised to count as "I'm OK" - lower it (e.g. 0.5) if confirming still feels slow or unreliable on a slower PC, where a few FPS makes one missed detection a bigger time gap |
| `privacy.blur_faces` | false | pixelate faces in everything sent or saved |
| `dashboard.port` | 8080 | it moves automatically if the port is blocked |
| `behavior.enabled` | true | log standing/sitting/walking/running/jumping/lying/bending + area to behavior.db (section 12) |
| `behavior.run_move_frac` | 1.1 | how fast (in "body heights" per `move_window`) counts as running rather than walking |
| `behavior.jump_window` / `jump_move_frac` | 0.6 / 0.35 | how quick, and how big, a vertical bounce has to be to read as jumping |
| `object_assist.enabled` | true | notice a book/phone/laptop while someone's standing, sitting, walking or running, and say so ("sitting (reading)", "walking (phone)", "running (phone)") |
| `object_assist.interval` | 2.0 | seconds between checks, per person - raise it to save CPU |
| `ui.show_behavior` | true | show each person's current area/activity as a second line on screen (section 12) |
| `hazard.enabled` | true | Telegram message + spoken warning when fire/gas trips (section 13). The buzzer, red LED and door are never gated by this - only the PC-side notification is |
| `hazard.fire_message` / `gas_message` | see config.py | the text in the Telegram alert |
| `hazard.fire_voice` / `gas_voice` | see config.py | what SafeGuard says out loud |
| `occupancy.enabled` | true | count people in/out with the door's PIR/IR sensors and show it on screen (section 13). The door itself still opens either way |

## 9. Accuracy for your report

Download **UR Fall Detection** or **Le2i**. Name the fall videos `*fall*`, then run:

```
py -3.11 tools\evaluate.py path\to\videos
```

It prints sensitivity, specificity, precision and F1, and saves `evaluation.csv`.

**Tests:**

- Python: `py -3.11 -m unittest discover tests` runs 182 tests: pose (including the shoulder-height, not-fully-overhead hand-raise bar), stretching, countdown, voice, reconnect, Telegram (offline retries, token masking and the `/ok`/`/resolve`/`/opendoor` caregiver commands), face ID timing and presence tracking, named zones, behaviour classification (standing/sitting/walking/running/jumping/lying/bending), the object-assist detector, behavior.db, config, the fire/gas/door-counter wiring (including the hush and test-drill button events and the evacuation-status line), the hand-raise confirmation window, and how all of that is wired into the main loop. 4 more face-ID bridge tests run only when a real `face_recognition_system` (with its models actually downloaded) sits next to the SafeGuard folder.
- Arduino: `g++ -std=c++17 -I. tests/arduino_sim/sim.cpp -o sim && ./sim` (run from inside `tests\arduino_sim`) compiles the real `.ino` against a fake Arduino, a fake Servo library, fake Wire/Adafruit OLED libraries and a fake `SoftwareSerial` (sharing the same rx/tx log the fake hardware Serial uses, so the 20 scenarios below test the Bluetooth link exactly as they'd test a USB one) and runs it - fire/gas debounce and the triple-beep pattern, the hazard LED, the door opening for the PIR/IR sensors and auto-closing, a re-trigger extending the open window, the door being forced open during a hazard, the fire/gas hush + test-drill buttons (hushing the buzzer/LED without releasing the door, and a full test drill with no real fire/gas at all), the remote `/opendoor` alarm, and the OLED status screen (boot splash, then MONITORING/ARE YOU OK/EMERGENCY!/FIRE!/GAS LEAK!/FIRE+GAS!/REMOTE ALM/TEST MODE as each state comes and goes) (section 13), on top of everything the fall-detection side already checked.

## 10. Troubleshooting (everything we hit so far)

| Message / problem | Fix |
|---|---|
| `SyntaxError` when running the `.ino` with Python | The `.ino` is Arduino code. Upload it with the Arduino IDE; Python runs `run.py` |
| `can't open file ... run.py` | You're in the wrong folder, or the zip was extracted *inside* the old folder. Find it with `Get-ChildItem C:\Users\<you>\Downloads -Recurse -Filter run.py` |
| `No module named 'safeguard'` | The `safeguard\` code folder isn't next to `run.py`. Re-extract the zip. The folder must be named exactly `safeguard`, all lowercase |
| `The function is not implemented … Rebuild the library with Windows` | The "headless" OpenCV is installed. Run `py -3.11 -m pip uninstall -y opencv-python-headless opencv-python`, then `py -3.11 -m pip install opencv-python`. SafeGuard keeps running without a window until you do |
| `Dashboard could not start on port 8080: WinError 10013` | Windows reserved the port. v4.1 moves to 8081 or later by itself; the log shows where |
| `Telegram is NOT configured` / `[Telegram disabled]` | Since v4.9 the log line also says *why* (no token, no chat ids, disabled, or still the placeholder). The most common cause: the token/chat_ids were filled into `config.example.json` instead of the real `config.json` - `config.example.json` is only a template, SafeGuard never reads it. Copy the `telegram` section over into `config.json`, next to `run.py`. See section 4 |
| `Telegram: no internet connection` | The PC is offline. Normal messages are retried for about 2 min, and SOS/HELP alerts for 30 min. Check the Wi-Fi |
| Test message `FAILED: 401` | Wrong or revoked token |
| Test message `FAILED: 400/403` | Wrong chat ID, or that person never pressed **Start** in the bot |
| `Arduino not found` / `ARDUINO OFFLINE` | Plug it in and close the Arduino IDE's Serial Monitor. It reconnects by itself |
| Running over Bluetooth, but `Arduino not found` | Confirm it's actually paired (Device Manager → Ports (COM & LPT) should show a "Standard Serial over Bluetooth link" COM port) and set that exact port in `config.json` - `"arduino": {"port": "COM7"}` - rather than relying on auto-detect. See section 3b |
| Rename fails: "being used by another process" | Close VS Code and Explorer windows on that folder, or restart the PC |
| "Are you okay?" spoken only once | Fixed in v4.1, which uses Windows' built-in speech. Check with: `Add-Type -AssemblyName System.Speech; (New-Object System.Speech.Synthesis.SpeechSynthesizer).Speak('test')` |
| Stretching or yawning detected as a fall | Fixed in v4.1. If it still happens, send the debug line shown under the person (`torso … head …`), or lower `detection.head_up_angle` |
| Getting up stopped the countdown | Fixed in v4.1. Only a confirmation stops it |
| Real falls missed | Mount the camera high in a corner so the floor is visible, and lower `detection.fall_ratio` |
| Raising a hand to confirm "I'm OK" feels slow, unreliable, or it keeps asking again after you've already raised it | v4.6 only needs the palm and elbow above the shoulder (not a full overhead reach - easier for elders who can't straighten the arm all the way up), and confirms on a majority of recent frames instead of requiring an unbroken streak, which is much more tolerant of a dropped detection. If it's still slow, lower `detection.hand_confirm_ratio` (e.g. to 0.5), make sure the raised arm is in frame and lit, and try `yolov8s-pose.pt` or a lower `model.imgsz` if the PC is running the pose model at only a few FPS to begin with |
| `face_id.project_dir … person names are OFF` | Point `face_id.project_dir` in `config.json` at your face_recognition_system folder. Everything else keeps working without names |
| Alerts say "Someone" for a person you know | They aren't registered *by name*. Use menu 3 (register), or menu 5 to find their code and menu 6 to name it |
| Fire/gas alert never happens, or happens constantly | Your module's polarity doesn't match the sketch's assumption. Flip `FIRE_ACTIVE_LOW` / `GAS_ACTIVE_LOW` / `PIR_ACTIVE_HIGH` / `DOOR_IR_ACTIVE_LOW` in the `.ino` (section 13) and re-upload |
| The door never opens | Check the servo has its own power if it's bigger than a micro servo - the Arduino's 5V pin often can't supply enough current on its own |
| People count drifts over time | PIR/IR sensors occasionally miss someone, same as any single-sensor counter - there's no fix besides a plausibility check of your own; it's accurate for "is anyone in here" more than for an exact long-run total |
| OLED screen stays blank | Install the **"Adafruit SSD1306"** and **"Adafruit GFX Library"** libraries (Arduino IDE → Library Manager) and re-upload. Still blank? Try address `0x3D` instead of `0x3C` (`OLED_ADDRESS` near the top of the `.ino`), and double-check SDA→A4, SCL→A5. Everything else in the sketch works fine with no OLED at all - it's entirely optional |
| Fire/gas hush button does nothing | It only silences the buzzer/LED while that hazard is genuinely active (or mid test-drill) - pressing it with nothing tripped has nothing to hush. It also only lasts `HAZ_SILENCE_MS` (5 min by default) before the alarm can resume |
| Fire/gas test-drill button didn't send a Telegram message | Check `hazard.enabled` in `config.json` - like a real event, the test's Telegram message and spoken warning are gated by it too (the buzzer/LED/door drill itself never is) |

## 11. Knowing who fell (face ID)

SafeGuard borrows the people and the lightweight face model from your **face_recognition_system** project. Nobody is registered twice, and no TensorFlow is needed.

```json
"face_id": {
  "enabled": true,
  "project_dir": "C:\\Users\\YourName\\Downloads\\face_recognition_system"
}
```

- **When it checks:** a new person's face is checked once. If a registered name matches, it is **pinned** for 10 min (`recheck_interval`). Until someone is recognised, it retries every 3 s (`retry_interval`). It never runs on every frame.
- **Where the name is used:** the voice ("Peter, are you okay?"), the SOS ("Peter has fallen…"), reminders, `/status`, and photo and clip file names.
- **Unknown people:** strangers, and people who only have an auto-code like `V0003`, are called **"Someone"**. A tracker number means nothing to the person reading the alert. The on-screen label still shows `#7` so you can tell people apart.
- **Registering someone:** use menu **3**, or `py -3.11 register_person.py "Peter"`.
- **Naming someone after the fact:** menu **5** shows the picture sheet with each face's code, and menu **6** gives a code a name. SafeGuard picks up renames within 60 s.
- **If anything is missing:** if that project's folder or model is missing, SafeGuard logs one warning and keeps working without names. A fall is never missed because of face ID.
- **Read-only:** SafeGuard only *reads* face_recognition_system's data.
- **If it mixes people up, or doesn't recognise someone it should:** this is tuned in face_recognition_system's **own** `config.py` (not SafeGuard's `config.json`), not here - there's a `THRESHOLD` setting (how close a match has to be), and it shows a live distance number under each face on screen so you can watch it while you tune: raise `THRESHOLD` a little if a known person keeps showing up as a new code, lower it if two people get mixed up as each other. Registering 2-3 photos from different angles per person also helps a lot.

## 12. Behaviour tracking: who's doing what, and where

SafeGuard can also log standing, sitting, walking, running, jumping, lying down and
bending - and, for anyone standing, sitting, walking or running (so not lying down,
bending over or jumping), whether there's a book, phone or laptop in view ("sitting
(reading)", "standing (laptop)", "walking (phone)", "running (phone)") - plus **which
area** of the room they're in, if you've named any zones. Someone doesn't have to be
sitting still to be on their phone - standing at a desk, walking across the room or
jogging in place all count too. A folded newspaper isn't its own category - the stock
object model has no "newspaper" class, just "book" - but it's close enough visually that
a newspaper is expected to be picked up as "book" too, so it still shows as "(reading)".
It's all geometry from the same pose model fall detection already uses (shoulders, hips,
knees, ankles), plus one small, occasional extra check for the book/phone/laptop - no
extra camera, no separate training. Running and walking are the same "how far did the
body's centre move" check, just at two different speeds; jumping instead looks for a
quick *vertical* bounce rather than sideways movement.

**It shows up live on screen, too** - not just in the database. Under each person's
name/state tag you'll see a second line with their current area and activity, e.g.
`Desk - sitting (reading)`, updating as it changes. Set `"ui": {"show_behavior": false}`
if you'd rather not see that line (the name/fall-state line above it, and the database
logging, are unaffected either way).

```json
"behavior": { "enabled": true },
"object_assist": { "enabled": true, "interval": 2.0 }
```

**Naming areas.** Zones (menu 7 / `--zones`) already existed for marking a bed or sofa
where lying down is normal; they can now be given a name too: after drawing a shape
(right-click to finish), type a name and press Enter, or press **N** any time and click
inside an existing zone - including an old, unnamed one from before this feature existed
- to name or rename it. Anywhere outside a named zone, or inside one you never named, is
just **"General area"**. A zone still suppresses fall alerts whether it's named or not,
exactly as before - naming one is only about the behaviour report below.

**Who it's logged against.** Once a person is identified by face ID (section 11), their
behaviour is logged under their name, so it adds up across visits - lose the pose
tracker's number (e.g. after leaving and coming back) and it's still the same person.
Until then, it's logged under that temporary tracker number instead - useful for "who's
in the room right now", less so for a long-term average.

**Seeing it:** menu **8**, or:

```
py -3.11 behavior_report.py
py -3.11 behavior_report.py --person Peter
```

```
Peter
-----
  Right now: Desk - sitting (reading) (for 12m 30s)
  Time per area:
    Desk                       3h 20m   (9 visits, avg 22m 13s)
    Bed                        8h 05m   (2 visits, avg 4h 2m)
  Time per activity:
    sitting (reading)          1h 45m   (4 visits, avg 26m 15s)
    lying                      8h 05m   (2 visits, avg 4h 2m)
    walking (phone)               15m   (11 visits, avg 1m 22s)
    standing                     40m    (6 visits, avg 6m 40s)
```

It reads straight from **`behavior.db`** (a separate SQLite file - nothing is shared with
face_recognition_system's own `faces.db`), so it's safe to run the report while SafeGuard
itself is running. To browse or edit it directly instead of just reading the report,
double-click **`Open Behaviour Database.bat`** (on your Desktop, or in this folder) - it
opens `behavior.db` in DB Browser for SQLite, if that's installed and is the program
Windows has `.db` files associated with (the first run may ask you to pick).

- **Turning it off:** `"behavior": {"enabled": false}` stops all of this; fall detection
  is completely unaffected either way. `"object_assist": {"enabled": false}` keeps the
  standing/sitting/walking/running/jumping/lying/bending part but drops the
  book/phone/laptop check (a little lighter on a slow PC).
- **During `--replay` (testing on a video file):** behaviour logging is off by default,
  the same way face ID's presence tracking is, so a test run never mixes fake numbers
  into real history.
- **If anything is missing:** if the extra object model can't load (no internet for its
  one-time download, say), someone's just logged as plain "sitting"/"standing"/"walking"
  instead of "sitting (reading)"/"standing (laptop)"/"walking (phone)" - everything else
  keeps working.
- **Adding made-up history for a demo/presentation:** edit the list at the top of
  **`seed_demo_data.py`** (person, area, activity, start and end time for each stretch of
  time), then either run `py -3.11 seed_demo_data.py` or double-click **`Add Demo
  Data.bat`** (on your Desktop, or in this folder). It writes straight into `behavior.db`,
  the same table SafeGuard itself writes to, so it shows up in menu 8 exactly like real
  data. Give every entry both a start and an end so it reads as already finished, except
  the one entry (at most, per person) you want the report to show as "happening right
  now" - leave just that one's end blank, and make sure its start time isn't still in the
  future by the time you actually show the report. It only ever adds rows, so running it
  twice duplicates whatever's in the list.
- **If activity labels come out wrong:** the geometry thresholds are in `config.json`
  under `"behavior"` - `knee_bent_angle` (default 150°) is the standing/sitting line, raise
  it if standing reads as sitting or lower it the other way; `smooth_window` (1.2s) raise
  it if the label flickers between two things; `walk_move_frac`/`run_move_frac` (0.5/1.1)
  are the walking/running speed lines, and `jump_window`/`jump_move_frac` (0.6s/0.35) are
  how quick and how big a vertical bounce has to be to read as jumping - raise any of
  these if everyday movement is too easily crossing into the next category, or lower them
  if real running/jumping isn't registering. For the reading/phone/laptop check,
  `object_assist.conf` (0.40) and `object_assist.imgsz` (320, raise to 640 for more
  accuracy at a CPU cost) are the two knobs that matter most - this part is the least
  precise of everything here, since it's a small model working off a cropped image.

## 13. Fire, gas and the door counter

Two more sensor pairs on the same Arduino, wired in section 3:

**Fire + gas.** A flame sensor and a gas sensor (MQ-2/MQ-5 style), each a simple digital
on/off module. The instant either one trips, the Arduino itself - with no PC involved at
all - sounds the buzzer in a fast **beep-beep-beep...pause** pattern (deliberately not the
fall alarm's steady pulse, so you can tell them apart by ear) and turns on the dedicated
red hazard LED (D6). The door is also held **open** for as long as the hazard lasts,
whatever the PIR/IR counters below are doing - it never locks someone in during a fire.
Only afterwards does the PC hear about it (`FIRE_TRIGGERED`/`FIRE_CLEAR`,
`GAS_TRIGGERED`/`GAS_CLEAR`), to send a Telegram message and say a spoken warning:

```json
"hazard": {
  "enabled": true,
  "fire_message": "Fire sensor triggered in the room!",
  "gas_message": "Gas leak detected in the room!"
}
```

`hazard.enabled: false` only turns off that Telegram message and spoken warning - the
buzzer, the red LED and the door keep responding immediately regardless, even with the PC
off or the USB unplugged, the same way the fall alarm's own fail-safes do (section 2).

A real fire or gas alert is sent with the same `critical` delivery the fall SOS uses: if
there's no internet right at that moment, it keeps retrying every minute for up to
`telegram.critical_retry_minutes` (30 by default) instead of giving up, so it still arrives
once the Wi-Fi comes back.

The alert also adds one line on whether the door's people counter (below) currently
shows anyone still in the room, so the caregiver doesn't have to ask:

- Counter at zero - *"Door counter shows nobody currently in the room (not a verified
  headcount)."*
- Counter above zero - *"⚠️ Door counter shows 2 people still in the room - evacuation NOT
  confirmed."*
- `occupancy.enabled: false` - *"Occupancy counter is off - evacuation status unknown."*

This is a hint from the same door PIR/IR counter described below, not a confirmed
headcount - it can drift the same way that counter can - so it's phrased as something to
act on, never a guarantee. It's only added to a real `FIRE_TRIGGERED`/`GAS_TRIGGERED`
alert, not to the hush or test-drill messages below.

**Fire/gas hush + test-drill buttons (D9, D10).** One physical button per hazard, same
short-press/long-hold gesture as the OK/HELP button on D3:

- **Short press** hushes just that hazard's buzzer and red LED for 5 minutes
  (`HAZ_SILENCE_MS` in the sketch) - the same idea as the hush button on a real smoke
  detector. It does **not** close the door early and does not un-send a Telegram alert
  already on its way: a genuinely active sensor keeps the door forced open the whole time,
  hushed or not, and the hush itself sends a short "silenced at the panel" Telegram note so
  a caregiver knows someone's there and dealing with it. It wears off on its own, or
  instantly if the sensor itself clears first.
- **Holding 3 s** runs a full test drill for that hazard - buzzer, red LED and the door all
  behave exactly as they would for the real thing, for 5 seconds (`HAZ_TEST_MS`), with no
  flame or gas needed at all. Useful to prove the whole chain works, or for a demo. The
  Telegram message and the on-screen/dashboard label are both clearly marked **"(TEST)"**
  so a remote caregiver is never alarmed for real; a genuine reading always takes priority
  over the test label if both happen to be active at once.

**Remote door + alarm from Telegram (`/opendoor`).** A caregiver can also send `/opendoor`
(section 4) from anywhere - not just the two physical panel buttons above. It sends a new
`REMOTE_ALARM` command to the Arduino, which opens the door and sounds the hazard buzzer +
red LED for about 10 seconds, exactly like a real trip, with **no flame or gas sensor
involved at all**. There's nothing to hush here (it was never a sensor reading to begin
with), and sending it again while it's still running just extends the 10 seconds rather
than restarting it. Useful to let someone in, draw attention to the room, or just prove the
door/buzzer/LED still work from your phone without walking over to the panel. Like the
test-drill buttons, it still only works for a chat ID already in `telegram.chat_ids`, and
if no Arduino is connected SafeGuard just replies that it couldn't open the door instead of
pretending it did.

**Door PIR + IR people counter.** A PIR sensor (entry, D7) and a second IR sensor (exit,
D12) at the door. Either one opens the door (a servo, D11, held open for a few seconds -
`DOOR_OPEN_MS` in the sketch - and extended if it triggers again before closing). The PIR
adds one to the room's people count, the IR subtracts one, never below zero:

```json
"occupancy": { "enabled": true }
```

The running count shows up as "room count N" in the on-screen bar and on the dashboard
(`occupancy.enabled: false` ignores the two sensors for counting/display - the door still
opens for them either way, since that part is handled on the Arduino, not gated by config).
This is a simple two-sensor counter, not a verified headcount: an occasional missed
PIR/IR trigger can make it drift over time, the same as any similar DIY counter would.

**If your sensor is wired the other way round:** cheap clone boards aren't all
consistent about polarity. `FIRE_ACTIVE_LOW`, `GAS_ACTIVE_LOW`, `PIR_ACTIVE_HIGH` and
`DOOR_IR_ACTIVE_LOW` at the top of the `.ino` each flip to match - check your module's own
indicator LED (most light up when triggered) against the serial log if it looks backwards.

## 14. Scaling to many rooms (design)

For many rooms, use one central PC with a GPU and cheap devices in each room:

```
Room N:  IP camera (RTSP)  +  ESP32 (IR, buzzer, LED, OK/HELP button) ── Wi-Fi/MQTT ──►  central PC
                                                                                         ├ one shared pose model (batched)
                                                                                         ├ fall logic per room (this code)
                                                                                         ├ dashboard: grid of all rooms
                                                                                         └ one Telegram bot: "🚨 Room 3 – Bedroom"
```

- **Room hardware:** each ESP32 replaces a USB Arduino. It uses the same commands, sent over MQTT, and keeps the same fail-safes.
- **Cameras:** IP cameras replace webcams. `camera.source` already accepts `rtsp://` addresses.
- **Capacity, roughly:**
  - Laptop CPU: 2–3 rooms with `yolov8n`.
  - PC with a mid-range NVIDIA GPU: 10–15 rooms with `yolov8s`.
  - Beyond that: a Raspberry Pi 5 with an AI accelerator in each room.
- **Code changes needed:**
  - a list of rooms in `config.json`
  - one worker per room
  - Arduino link over serial *or* MQTT
  - room names in every alert and command
  - "room offline" alerts
  - escalation to the next caregiver
  - a SQLite history
- **Reliability:** the central PC needs a UPS and must auto-start on boot.

## 15. Files

| File | Purpose |
|---|---|
| `run.py` | start here: menu (monitor, register, names, zones, behaviour report, Telegram test, install) |
| `register_person.py` | register a face by name (webcam) |
| `behavior_report.py` | time per area/activity, from behavior.db (section 12) |
| `seed_demo_data.py` | add made-up history to behavior.db for a demo/presentation (section 12) |
| `Start Camera.bat` | double-click shortcut (also on your Desktop): starts the monitor, no menu |
| `Open Behaviour Database.bat` | double-click shortcut (also on your Desktop): opens behavior.db |
| `Add Demo Data.bat` | double-click shortcut (also on your Desktop): runs seed_demo_data.py |
| `safeguard\faceid.py` | bridge to face_recognition_system: who is this? also runs its presence/visit tracking from SafeGuard's own camera |
| `safeguard\app.py` | main loop, events, commands, crash restart |
| `safeguard\pose.py` | is this body lying down? is a hand raised? (arms ignored for falls). Also: named zones, knee/joint angle helpers |
| `safeguard\fall_logic.py` | per-person state: possible fall, asking, emergency, safe |
| `safeguard\behavior.py` | standing/sitting/walking/running/jumping/lying/bending, from the same pose keypoints |
| `safeguard\object_assist.py` | the small extra book/phone/laptop check for someone standing, sitting, walking or running |
| `safeguard\behavior_db.py` | behavior.db: who, where, doing what, since when |
| `safeguard\arduino.py` | serial link with auto-reconnect |
| `safeguard\notify.py` | Telegram alerts, buttons and commands |
| `safeguard\media.py` | voice, PC beeper, video clips, face blur, incident log |
| `safeguard\dashboard.py` | live web page |
| `safeguard\detectors.py` | YOLOv8-pose or MediaPipe |
| `safeguard\camera.py` | lag-free camera reader, video replay |
| `safeguard\config.py` | every setting, with comments |
| `arduino\…\room_safety_monitor.ino` | Arduino sketch |
| `tools\evaluate.py` | accuracy on video datasets |
| `tests\` | Python tests and the Arduino simulator |

> SafeGuard is a student project and an assistive aid, not a certified medical alarm. Tell people the room is monitored, and don't rely on it as the only safety measure.
