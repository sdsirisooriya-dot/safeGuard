// SafeGuard v4 - Arduino side (Uno / Nano)
//
// Wiring
//   IR sensor OUT  -> D2   (most modules pull LOW when they detect something)
//   OK / HELP button -> D3 and GND   (no resistor needed, internal pull-up)
//        short press = "I'm OK"      hold 3 s = "I need help" (manual SOS)
//   Flame sensor OUT   -> D4   (most flame sensor modules pull LOW when they see a flame)
//   Gas sensor OUT     -> D5   (MQ-2 / MQ-5 style module, digital output - it pulls LOW
//                              past its own onboard threshold; turn that module's own
//                              little potentiometer to change sensitivity, not this code)
//   Hazard LED (red) + 220 Ohm -> D6   (fire/gas only - separate from the status LED,
//                              so a fall alarm and a fire never look the same)
//   PIR sensor OUT (entry) -> D7   (HC-SR501 style - goes HIGH while it sees motion)
//   Buzzer +       -> D8   (active buzzer; for a passive one set PASSIVE_BUZZER 1)
//   Fire hush/test button -> D9 and GND    (no resistor needed, internal pull-up)
//   Gas  hush/test button -> D10 and GND   (same wiring as the OK/HELP button on D3)
//        short press = silence that hazard's buzzer/LED for a few minutes
//        hold 3 s     = run a full test drill for that hazard (buzzer, LED, door, a
//                       Telegram message clearly marked "(TEST)")
//   Door servo signal -> D11   (SG90-style hobby servo; give it its own 5V supply, not
//                              the Arduino's 5V pin, unless it's a tiny micro servo)
//   Door IR sensor OUT (exit) -> D12   (same style as the room's own IR sensor on D2)
//   LED            -> D13  (onboard LED works too)
//   OLED display (SSD1306, 128x64, I2C) -> A4 (SDA), A5 (SCL), plus its own 5V/3.3V
//                              and GND (check the module's own label - some only take
//                              3.3V). Shares the I2C bus, so it needs no digital pin of
//                              its own. Needs the "Adafruit SSD1306" and "Adafruit GFX
//                              Library" libraries (Arduino IDE -> Library Manager). If
//                              the screen stays blank, its I2C address is probably 0x3D
//                              instead of 0x3C - change OLED_ADDRESS below and try again.
//                              Missing or not wired at all is fine too: the sketch keeps
//                              running everything else exactly as before, just without
//                              the display.
//   Bluetooth module (HC-06) -> A1 (RX) / A2 (TX), via SoftwareSerial - this is what the
//                              PC actually talks to now, instead of (or alongside) USB.
//                              Module TXD -> Arduino A1 directly. Module RXD <- Arduino A2,
//                              but through a small voltage divider (e.g. 1k series + 2k to
//                              GND) - the module's RXD pin is only 3.3V-safe and A2 drives
//                              5V. Module VCC -> 5V, GND -> GND. HC-06's factory baud rate
//                              is 9600, matching btSerial.begin(9600) below, so no AT setup
//                              is needed. A1/A2 were picked (instead of the hardware serial
//                              pins D0/D1) specifically so the module can stay wired up
//                              permanently - D0/D1 stay free for USB, so uploading a new
//                              sketch never means disconnecting the Bluetooth module first.
//
// Arduino -> PC : SAFEGUARD READY v4, IR_TRIGGERED, SAFE_BUTTON, HELP_BUTTON, ACK <cmd>,
//                 FIRE_TRIGGERED, FIRE_CLEAR, GAS_TRIGGERED, GAS_CLEAR,
//                 FIRE_SILENCED, GAS_SILENCED,
//                 FIRE_TEST_TRIGGERED, FIRE_TEST_END, GAS_TEST_TRIGGERED, GAS_TEST_END,
//                 ENTRY_TRIGGERED, EXIT_TRIGGERED,
//                 REMOTE_ALARM_TRIGGERED, REMOTE_ALARM_END
// PC -> Arduino : HELLO, PING, SOS_ALERT, ALARM_OFF, COUNTDOWN_ON, COUNTDOWN_OFF,
//                 ROOM_EMPTY, TEST, REMOTE_ALARM
//
//   REMOTE_ALARM: a caregiver sent /opendoor on Telegram. Opens the door and sounds the
//   hazard buzzer + red LED (same signal/pattern as a real fire/gas trip) for
//   REMOTE_ALARM_MS, with no flame/gas sensor involved at all - lets a caregiver get the
//   door open and draw attention to the room from anywhere, same gesture the fire/gas
//   test-drill button already uses locally.
//
// Fail-safes (the board protects the person even if the PC dies):
//   * PC silent while monitoring          -> LED blinks fast ("don't trust me")
//   * PC dies DURING an "are you okay?"   -> the board sounds the alarm by itself
//   * alarm on and PC dead                -> button press still silences it locally
//   * fire / gas: the buzzer + red LED and the door are driven straight from the sensor
//     reading, with no PC involved at all - the PC only hears about it afterwards, to
//     message a caregiver and log it. Even with the PC or USB dead, the physical alarm
//     and the door still work.
//   * the door is held OPEN for as long as a fire/gas hazard is active, whatever the
//     PIR/IR counters are doing - it never locks someone in during a fire.
//   * the hush button only quiets the buzzer/LED - it does NOT close the door early and
//     does NOT un-send a Telegram alert already on its way. A real fire/gas reading keeps
//     the door forced open the whole time, hushed or not.

#define PASSIVE_BUZZER 0

// Flip any of these to 0 if your particular sensor module is wired the other way round -
// cheap clone boards aren't all consistent about this, so check yours against its own
// little indicator LED (most light up when triggered) if the serial log looks backwards.
#define FIRE_ACTIVE_LOW     1   // flame sensor:  LOW  = flame seen      (most modules)
#define GAS_ACTIVE_LOW      1   // gas sensor:    LOW  = over threshold  (most modules)
#define PIR_ACTIVE_HIGH     1   // PIR sensor:    HIGH = motion          (HC-SR501 and similar)
#define DOOR_IR_ACTIVE_LOW  1   // door IR:       LOW  = someone there   (same style as D2)

#include <Servo.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include <SoftwareSerial.h>

const int BT_RX_PIN = A1;   // Arduino receives here  <- HC-06 TXD
const int BT_TX_PIN = A2;   // Arduino transmits here -> HC-06 RXD (through the divider)
SoftwareSerial btSerial(BT_RX_PIN, BT_TX_PIN);

#define OLED_WIDTH   128
#define OLED_HEIGHT  64     // most 0.96" modules; a 128x32 module works too, it just
                            // leaves the bottom of the screen unused
#define OLED_RESET   -1     // most I2C OLEDs share the Arduino's own reset
#define OLED_ADDRESS 0x3C   // the other common address is 0x3D - see the wiring note above

Adafruit_SSD1306 oled(OLED_WIDTH, OLED_HEIGHT, &Wire, OLED_RESET);
bool oledOk = false;       // false the whole time if no OLED is wired up - every showOled()
                            // call below then just does nothing, same as any other optional
                            // peripheral in this sketch
int oledState = -1;        // never matches a real state below, so the first pass through
                            // loop() always draws

const int IR_PIN = 2;
const int BUTTON_PIN = 3;
const int FIRE_PIN = 4;
const int GAS_PIN = 5;
const int HAZARD_LED_PIN = 6;
const int PIR_PIN = 7;
const int BUZZER_PIN = 8;
const int FIRE_BUTTON_PIN = 9;
const int GAS_BUTTON_PIN = 10;
const int SERVO_PIN = 11;
const int DOOR_IR_PIN = 12;
const int LED_PIN = 13;

const int SERVO_OPEN_ANGLE = 90;
const int SERVO_CLOSED_ANGLE = 0;

const unsigned long PULSE_MS        = 500;    // alarm on/off speed
const unsigned long FAULT_MS        = 150;    // fault blink speed
const unsigned long CHIRP_EVERY_MS  = 2000;   // countdown chirp period
const unsigned long CHIRP_LEN_MS    = 80;
const unsigned long IR_DEBOUNCE_MS  = 100;
const unsigned long BTN_DEBOUNCE_MS = 40;
const unsigned long HELP_HOLD_MS    = 3000;
const unsigned long PC_TIMEOUT_MS   = 10000;  // no PING for this long = PC is dead
const unsigned long TEST_MS         = 2000;
const unsigned long HAZ_DEBOUNCE_MS   = 200;  // fire/gas modules are noisier than the IR sensor
const unsigned long ENTRY_DEBOUNCE_MS = 100;  // same debounce as the room's own IR sensor
const unsigned long DOOR_OPEN_MS      = 3000; // how long the door stays open per trigger -
                                                // a new trigger while it's open extends this
const unsigned long HAZ_BEEP_MS  = 120;       // fire/gas buzzer: beep-beep-beep ... pause,
const unsigned long HAZ_GAP_MS   = 120;       // on purpose different from the fall alarm's
const unsigned long HAZ_PAUSE_MS = 600;       // steady pulse, so you can tell them apart by ear
const unsigned long HAZ_CYCLE_MS = 3 * HAZ_BEEP_MS + 2 * HAZ_GAP_MS + HAZ_PAUSE_MS;
const unsigned long HAZ_SILENCE_MS = 5UL * 60UL * 1000UL;  // short press: hush this long
const unsigned long HAZ_TEST_MS    = 5000;                 // held 3 s: run a test drill this long
const unsigned long REMOTE_ALARM_MS = 10000;                // REMOTE_ALARM from the PC (/opendoor
                                                              // on Telegram): door + hazard buzzer/
                                                              // LED stay on this long

Servo doorServo;

bool roomOccupied = false;
bool rearmPending = false;
bool alarmOn = false;
bool countdownOn = false;
bool monitoring = false;
bool localAlarm = false;       // alarm raised by the board itself (PC died mid-countdown)
bool pulseState = false;
unsigned long lastPulse = 0, lastPing = 0, irLowSince = 0, chirpAt = 0, testUntil = 0;
unsigned long doorOpenUntil = 0;

// button
bool btnStable = HIGH, btnLast = HIGH, helpSent = false;
unsigned long btnChanged = 0, btnDownAt = 0;

// fire / gas / entry (PIR) / exit (door IR) - simple debounced edge-triggers, each
// independent of the others and of the IR sensor's own "wait for the PC to say
// ROOM_EMPTY" latch above: these just report the sensor as it is, with nothing to rearm.
struct Debounced { bool active = false, raw = false; unsigned long changedAt = 0; };
Debounced fireD, gasD, pirD, doorIrD;

// fire/gas hush + test buttons - same short-press/long-hold shape as the OK/HELP button,
// just reusable (readHazardButton() below) instead of duplicated twice.
struct ButtonState { bool stable = true, last = true, longSent = false; unsigned long changedAt = 0, downAt = 0; };
ButtonState fireBtn, gasBtn;
unsigned long fireSilenceUntil = 0, gasSilenceUntil = 0;   // short press: hush until this time
unsigned long fireTestUntil = 0, gasTestUntil = 0;         // long hold: test drill until this time
unsigned long remoteAlarmUntil = 0;                        // REMOTE_ALARM from the PC, see above

char rx[24];
byte rxLen = 0;

void buzzer(bool on) {
#if PASSIVE_BUZZER
  if (on) tone(BUZZER_PIN, 2000); else noTone(BUZZER_PIN);
#else
  digitalWrite(BUZZER_PIN, on ? HIGH : LOW);
#endif
}

void outputs(bool led, bool buzz) {
  digitalWrite(LED_PIN, led ? HIGH : LOW);
  buzzer(buzz);
}

void setAlarm(bool on) {
  alarmOn = on;
  if (!on) localAlarm = false;
  pulseState = on;
  lastPulse = millis();
  outputs(on, on);
}

void ack(const char *cmd) {
  btSerial.print(F("ACK "));
  btSerial.println(cmd);
}

void handleCommand(char *cmd) {
  if (strcmp(cmd, "HELLO") == 0) {
    btSerial.println(F("SAFEGUARD READY v4"));
    return;
  }
  if (strcmp(cmd, "PING") == 0) {
    monitoring = true;
    lastPing = millis();
    return;                                  // no ACK for pings (keeps the line quiet)
  }
  lastPing = millis();                       // any command proves the PC is alive
  if (strcmp(cmd, "SOS_ALERT") == 0) {
    if (!alarmOn) setAlarm(true);
    localAlarm = false;
  } else if (strcmp(cmd, "ALARM_OFF") == 0) {
    setAlarm(false);
  } else if (strcmp(cmd, "COUNTDOWN_ON") == 0) {
    countdownOn = true;
    chirpAt = millis();
  } else if (strcmp(cmd, "COUNTDOWN_OFF") == 0) {
    countdownOn = false;
  } else if (strcmp(cmd, "ROOM_EMPTY") == 0) {
    monitoring = false;
    countdownOn = false;
    rearmPending = true;
    setAlarm(false);
  } else if (strcmp(cmd, "TEST") == 0) {
    testUntil = millis() + TEST_MS;
  } else if (strcmp(cmd, "REMOTE_ALARM") == 0) {
    if (!remoteAlarmUntil) btSerial.println(F("REMOTE_ALARM_TRIGGERED"));
    remoteAlarmUntil = millis() + REMOTE_ALARM_MS;     // sending it again just extends it
  } else {
    return;                                  // unknown: ignore silently
  }
  ack(cmd);
}

void readSerial() {
  while (btSerial.available() > 0) {
    char c = btSerial.read();
    if (c == '\n') {
      rx[rxLen] = '\0';
      if (rxLen) handleCommand(rx);
      rxLen = 0;
    } else if (c != '\r' && rxLen < sizeof(rx) - 1) {
      rx[rxLen++] = c;
    }
  }
}

void readButton(unsigned long now, bool pcDead) {
  bool r = digitalRead(BUTTON_PIN);
  if (r != btnLast) { btnLast = r; btnChanged = now; }
  if (now - btnChanged >= BTN_DEBOUNCE_MS && r != btnStable) {
    btnStable = r;
    if (r == LOW) {                          // pressed
      btnDownAt = now;
      helpSent = false;
    } else if (!helpSent) {                  // released after a short press = I'm OK
      btSerial.println(F("SAFE_BUTTON"));
      if (pcDead || localAlarm) setAlarm(false);
      countdownOn = false;
    }
  }
  if (btnStable == LOW && !helpSent && now - btnDownAt >= HELP_HOLD_MS) {
    helpSent = true;                         // held 3 s = I need help
    btSerial.println(F("HELP_BUTTON"));
    if (pcDead || !monitoring) { setAlarm(true); localAlarm = true; }
  }
}

// Same short-press / long-hold shape as readButton() above, generalised so the fire and
// gas hush/test buttons don't each need their own copy of the debounce logic. Returns
// 1 for a short press (released before `holdMs`), 2 the instant the hold reaches
// `holdMs`, 0 otherwise.
int readHazardButton(ButtonState &b, int pin, unsigned long now, unsigned long holdMs) {
  bool r = digitalRead(pin);
  int result = 0;
  if (r != b.last) { b.last = r; b.changedAt = now; }
  if (now - b.changedAt >= BTN_DEBOUNCE_MS && r != b.stable) {
    b.stable = r;
    if (r == LOW) {                          // pressed
      b.downAt = now;
      b.longSent = false;
    } else if (!b.longSent) {                // released before the hold threshold
      result = 1;
    }
  }
  if (b.stable == LOW && !b.longSent && now - b.downAt >= holdMs) {
    b.longSent = true;
    result = 2;
  }
  return result;
}

// Debounced edge-trigger for a simple digital sensor. `activeLow` picks the sensor's
// polarity (see the #define block up top - pass !XXX_ACTIVE_HIGH for an active-high one).
// Returns true the instant it becomes active (after `ms` of a steady reading); sets
// `justCleared` true the instant it stops being active. Same idea as the IR sensor's own
// debounce above, just reusable for four sensors instead of one.
bool poll(Debounced &d, int pin, bool activeLow, unsigned long now, unsigned long ms, bool &justCleared) {
  bool r = activeLow ? (digitalRead(pin) == LOW) : (digitalRead(pin) == HIGH);
  justCleared = false;
  if (r != d.raw) { d.raw = r; d.changedAt = now; }
  if (now - d.changedAt >= ms) {
    if (d.raw && !d.active) { d.active = true; return true; }
    if (!d.raw && d.active) { d.active = false; justCleared = true; }
  }
  return false;
}

// Fast "beep-beep-beep ... pause" pattern for fire/gas - deliberately not the fall
// alarm's steady pulse, so the two are never confused by ear.
bool hazardBeepOn(unsigned long now) {
  unsigned long t = now % HAZ_CYCLE_MS;
  for (int i = 0; i < 3; i++) {
    unsigned long start = i * (HAZ_BEEP_MS + HAZ_GAP_MS);
    if (t >= start && t < start + HAZ_BEEP_MS) return true;
  }
  return false;
}

// Two-line OLED status: a short, large headline (fits ~10 capital letters at text size
// 2 on a 128px-wide screen) plus a smaller detail line underneath (fits ~21 characters at
// text size 1). Does nothing at all if the OLED never answered in setup() - every other
// sensor, button, LED, buzzer and the servo work exactly the same with or without it.
void showOled(const char *line1, const char *line2) {
  if (!oledOk) return;
  oled.clearDisplay();
  oled.setTextSize(2);
  oled.setCursor(0, 0);
  oled.println(line1);
  oled.setTextSize(1);
  oled.setCursor(0, 20);
  oled.println(line2);
  oled.display();
}

void setup() {
  Serial.begin(9600);     // free for USB debugging later if you ever want it - the actual
                          // PC link below is on A1/A2, so this never conflicts with it
  btSerial.begin(9600);   // HC-06's factory baud rate - no AT setup needed
  pinMode(IR_PIN, INPUT);
  pinMode(BUTTON_PIN, INPUT_PULLUP);
  pinMode(FIRE_PIN, INPUT);
  pinMode(GAS_PIN, INPUT);
  pinMode(PIR_PIN, INPUT);
  pinMode(DOOR_IR_PIN, INPUT);
  pinMode(FIRE_BUTTON_PIN, INPUT_PULLUP);
  pinMode(GAS_BUTTON_PIN, INPUT_PULLUP);
  pinMode(HAZARD_LED_PIN, OUTPUT);
  pinMode(LED_PIN, OUTPUT);
  pinMode(BUZZER_PIN, OUTPUT);
  doorServo.attach(SERVO_PIN);
  doorServo.write(SERVO_CLOSED_ANGLE);

  // OLED splash - "Display 'Safe Guard Ready' on OLED" from the flowchart. If the screen
  // never answers (not wired, or at the other I2C address) this just leaves oledOk false
  // and every showOled() call for the rest of the sketch quietly does nothing.
  oledOk = oled.begin(SSD1306_SWITCHCAPVCC, OLED_ADDRESS);
  // TEMP DIAGNOSTIC - remove once the display is confirmed working. Watch this over the
  // USB Serial Monitor (9600 baud); no Bluetooth or Python needed. Prints right after the
  // Arduino resets from upload, every time.
  Serial.println(oledOk ? F("OLED init: FOUND - oled.begin() succeeded")
                         : F("OLED init: NOT FOUND - oled.begin() failed (check wiring/I2C address)"));
  if (oledOk) {
    oled.setTextColor(SSD1306_WHITE);
    oled.clearDisplay();
    oled.setTextSize(1);
    oled.setCursor(0, 0);
    oled.println(F("SafeGuard"));
    oled.setTextSize(2);
    oled.setCursor(0, 16);
    oled.println(F("READY"));
    oled.display();
    delay(900);                     // hold the splash just long enough to read it
  }

  setAlarm(false);
  // short self-test so you can see/hear that the buzzer and both LEDs work after power-on
  outputs(true, true);
  digitalWrite(HAZARD_LED_PIN, HIGH);
  delay(120);
  outputs(false, false);
  digitalWrite(HAZARD_LED_PIN, LOW);
  btSerial.println(F("SAFEGUARD READY v4"));
}

void loop() {
  unsigned long now = millis();
  bool irActive = (digitalRead(IR_PIN) == LOW);
  bool pcDead = monitoring && (now - lastPing > PC_TIMEOUT_MS);

  readSerial();
  readButton(now, pcDead);

  // 1. re-arm after the PC finished a session (sensor must be clear first)
  if (rearmPending && !irActive) { rearmPending = false; roomOccupied = false; }

  // 2. IR with debounce -> ask the PC to start the camera
  if (!roomOccupied && !rearmPending) {
    if (irActive) {
      if (irLowSince == 0) irLowSince = now;
      if (now - irLowSince >= IR_DEBOUNCE_MS) {
        roomOccupied = true;
        irLowSince = 0;
        btSerial.println(F("IR_TRIGGERED"));
      }
    } else {
      irLowSince = 0;
    }
  }

  // 3. PC died in the middle of "are you okay?" -> the board raises the alarm itself
  if (pcDead && countdownOn && !alarmOn) {
    countdownOn = false;
    setAlarm(true);
    localAlarm = true;
  }

  // 4. outputs (priority: test > alarm > countdown chirp > fault blink > idle)
  if (testUntil && (long)(testUntil - now) > 0) {
    outputs(true, true);
  } else if (testUntil) {
    testUntil = 0;
    outputs(false, false);
    if (alarmOn) setAlarm(true);
  } else if (alarmOn) {
    if (now - lastPulse >= PULSE_MS) {
      lastPulse = now;
      pulseState = !pulseState;
      outputs(pulseState, pulseState);
    }
  } else if (countdownOn) {
    if (now - chirpAt >= CHIRP_EVERY_MS) chirpAt = now;
    bool on = (now - chirpAt) < CHIRP_LEN_MS;
    outputs(((now / 500) % 2) == 0, on);
  } else if (pcDead) {
    if (now - lastPulse >= FAULT_MS) {
      lastPulse = now;
      pulseState = !pulseState;
      digitalWrite(LED_PIN, pulseState ? HIGH : LOW);
    }
    buzzer(false);
  } else {
    outputs(monitoring && (now % 3000) < 60, false);   // tiny heartbeat blink while watching
  }

  // 5. fire / gas - independent of everything above and of the PC: a dedicated red LED
  // plus the shared buzzer in the fast beep-beep-beep pattern. Takes the buzzer back from
  // whatever block 4 just set it to (a fire matters more than a fall alarm); never
  // touches LED_PIN, so the status LED keeps telling the truth about fall-monitoring too.
  bool justCleared;
  if (poll(fireD, FIRE_PIN, FIRE_ACTIVE_LOW, now, HAZ_DEBOUNCE_MS, justCleared))
    btSerial.println(F("FIRE_TRIGGERED"));
  else if (justCleared) {
    btSerial.println(F("FIRE_CLEAR"));
    fireSilenceUntil = 0;                    // a stale hush shouldn't carry into next time
  }
  if (poll(gasD, GAS_PIN, GAS_ACTIVE_LOW, now, HAZ_DEBOUNCE_MS, justCleared))
    btSerial.println(F("GAS_TRIGGERED"));
  else if (justCleared) {
    btSerial.println(F("GAS_CLEAR"));
    gasSilenceUntil = 0;
  }

  // fire/gas hush + test buttons - short press hushes just the buzzer/LED for this
  // hazard for a few minutes; holding 3 s runs a full test drill (buzzer, LED, door and,
  // on the PC side, a Telegram message clearly marked "(TEST)"), same gesture as the
  // OK/HELP button.
  int fireBtnEvt = readHazardButton(fireBtn, FIRE_BUTTON_PIN, now, HELP_HOLD_MS);
  if (fireBtnEvt == 1) {
    fireSilenceUntil = now + HAZ_SILENCE_MS;
    btSerial.println(F("FIRE_SILENCED"));
  } else if (fireBtnEvt == 2) {
    fireTestUntil = now + HAZ_TEST_MS;
    btSerial.println(F("FIRE_TEST_TRIGGERED"));
  }
  int gasBtnEvt = readHazardButton(gasBtn, GAS_BUTTON_PIN, now, HELP_HOLD_MS);
  if (gasBtnEvt == 1) {
    gasSilenceUntil = now + HAZ_SILENCE_MS;
    btSerial.println(F("GAS_SILENCED"));
  } else if (gasBtnEvt == 2) {
    gasTestUntil = now + HAZ_TEST_MS;
    btSerial.println(F("GAS_TEST_TRIGGERED"));
  }
  if (fireTestUntil && now >= fireTestUntil) { fireTestUntil = 0; btSerial.println(F("FIRE_TEST_END")); }
  if (gasTestUntil && now >= gasTestUntil)   { gasTestUntil = 0;  btSerial.println(F("GAS_TEST_END")); }
  if (remoteAlarmUntil && now >= remoteAlarmUntil) { remoteAlarmUntil = 0; btSerial.println(F("REMOTE_ALARM_END")); }

  bool fireTesting = fireTestUntil && now < fireTestUntil;
  bool gasTesting  = gasTestUntil  && now < gasTestUntil;
  bool remoteAlarming = remoteAlarmUntil && now < remoteAlarmUntil;
  // the hush only mutes the buzzer/LED - a genuinely active sensor (or a running test
  // drill) still counts for the door below, hushed or not. A remote /opendoor isn't tied
  // to either hush button at all - it isn't a fire or gas reading, so there is nothing to
  // silence; it just runs for REMOTE_ALARM_MS and stops.
  bool fireAlarmed = (fireD.active || fireTesting) && now >= fireSilenceUntil;
  bool gasAlarmed  = (gasD.active  || gasTesting)  && now >= gasSilenceUntil;
  bool hazardOn = fireAlarmed || gasAlarmed || remoteAlarming;
  bool doorHazard = fireD.active || gasD.active || fireTesting || gasTesting || remoteAlarming;
  if (hazardOn) {
    bool on = hazardBeepOn(now);
    buzzer(on);
    digitalWrite(HAZARD_LED_PIN, on ? HIGH : LOW);
  } else {
    digitalWrite(HAZARD_LED_PIN, LOW);
  }

  // 6. entry / exit counter + door - PIR (entry) and a second IR sensor (exit) at the
  // door; either one opens the door. The Arduino doesn't keep the people count itself -
  // it just reports the raw edges, and safeguard/app.py's handle_hazard_and_occupancy()
  // does the counting (PIR adds, door IR subtracts, never below zero).
  if (poll(pirD, PIR_PIN, !PIR_ACTIVE_HIGH, now, ENTRY_DEBOUNCE_MS, justCleared)) {
    btSerial.println(F("ENTRY_TRIGGERED"));
    doorOpenUntil = now + DOOR_OPEN_MS;
  }
  if (poll(doorIrD, DOOR_IR_PIN, DOOR_IR_ACTIVE_LOW, now, ENTRY_DEBOUNCE_MS, justCleared)) {
    btSerial.println(F("EXIT_TRIGGERED"));
    doorOpenUntil = now + DOOR_OPEN_MS;
  }
  bool doorShouldBeOpen = doorHazard || (doorOpenUntil && now < doorOpenUntil);
  doorServo.write(doorShouldBeOpen ? SERVO_OPEN_ANGLE : SERVO_CLOSED_ANGLE);
  if (doorOpenUntil && now >= doorOpenUntil) doorOpenUntil = 0;

  // 7. OLED status - "Display 'Monitoring...' on OLED" from the flowchart, extended to
  // the sketch's other states using the SAME priority the buzzer/LED already follow: a
  // fire or gas hazard always wins (see block 5's comment on this), then a PC-driven
  // TEST, then a fall alarm, the "are you okay?" countdown, a dead PC, and plain
  // "MONITORING" the rest of the time. Only redraws when the state actually changes, so
  // the screen isn't repushed over I2C on every single pass through loop().
  int newOledState;
  if (hazardOn) {
    newOledState = (fireAlarmed && gasAlarmed) ? 6 : fireAlarmed ? 4 : gasAlarmed ? 5 : 7;
  } else if (testUntil && (long)(testUntil - now) > 0) {
    newOledState = 8;
  } else if (alarmOn) {
    newOledState = 3;
  } else if (countdownOn) {
    newOledState = 2;
  } else if (pcDead) {
    newOledState = 1;
  } else {
    newOledState = 0;
  }
  if (newOledState != oledState) {
    oledState = newOledState;
    switch (oledState) {
      case 4: showOled("FIRE!",       "Door open, alarm on");  break;
      case 5: showOled("GAS LEAK!",   "Door open, alarm on");  break;
      case 6: showOled("FIRE+GAS!",   "Door open, alarm on");  break;
      case 7: showOled("REMOTE ALM",  "/opendoor from PC");    break;
      case 8: showOled("TEST MODE",   "Buzzer/LED/door test"); break;
      case 3: showOled("EMERGENCY!",  "Press OK when safe");   break;
      case 2: showOled("ARE YOU OK",  "Raise hand / press OK"); break;
      case 1: showOled("PC OFFLINE",  "Stand-alone mode");     break;
      default: showOled("MONITORING", "");                     break;
    }
  }
}
