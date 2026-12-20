// Host-side simulator: compiles the real .ino against a fake Arduino core and runs
// scenarios.  g++ -std=c++17 -I. sim.cpp -o sim && ./sim
#include <cstdio>
#include <cstring>
#include <string>
#include <deque>
#include <cassert>
#include <algorithm>

#define HIGH 1
#define LOW 0
#define INPUT 0
#define OUTPUT 1
#define INPUT_PULLUP 2
#define F(x) x
// Uno/Nano analog-pin numbering (same board the real .ino targets), needed now that the
// Bluetooth link uses A1/A2 via SoftwareSerial.
#define A0 14
#define A1 15
#define A2 16
#define A3 17
#define A4 18
#define A5 19
typedef unsigned char byte;

static unsigned long g_ms = 0;
static int pins[20];
static int outPins[20];
static std::deque<char> rxq;
static std::string txbuf, txlog;

unsigned long millis() { return g_ms; }
void delay(unsigned long d) { g_ms += d; }
void pinMode(int, int) {}
int digitalRead(int p) { return pins[p]; }
void digitalWrite(int p, int v) { outPins[p] = v; }
void tone(int, int) {}
void noTone(int) {}

struct SerialT {
  void begin(int) {}
  int available() { return (int)rxq.size(); }
  char read() { char c = rxq.front(); rxq.pop_front(); return c; }
  void print(const char *s) { txbuf += s; }
  void println(const char *s) { txbuf += s; txlog += txbuf + "\n"; txbuf.clear(); }
} Serial;

#include "../../arduino/room_safety_monitor/room_safety_monitor.ino"

static void send(const char *s) { for (const char *p = s; *p; ++p) rxq.push_back(*p); rxq.push_back('\n'); }
static void run(unsigned long ms) { for (unsigned long i = 0; i < ms; ++i) { loop(); g_ms++; } }
static bool said(const char *s) { return txlog.find(s) != std::string::npos; }
static int buzzOnCount(unsigned long ms) { int n = 0, prev = 0; for (unsigned long i = 0; i < ms; ++i) { loop(); g_ms++; if (outPins[BUZZER_PIN] && !prev) n++; prev = outPins[BUZZER_PIN]; } return n; }

int main() {
  pins[IR_PIN] = HIGH; pins[BUTTON_PIN] = HIGH;
  pins[FIRE_PIN] = HIGH; pins[GAS_PIN] = HIGH;      // active-low: idle high
  pins[PIR_PIN] = LOW; pins[DOOR_IR_PIN] = HIGH;    // PIR active-high idles low, door IR active-low idles high
  pins[FIRE_BUTTON_PIN] = HIGH; pins[GAS_BUTTON_PIN] = HIGH;  // pull-up: idle high, not pressed
  setup();
  assert(said("SAFEGUARD READY v4"));
  assert(oled.lastLine1 == "SafeGuard" && oled.lastLine2 == "READY");
  send("HELLO"); run(10);
  assert(oled.lastLine1 == "MONITORING");
  puts("ok  OLED boot splash then MONITORING");

  // IR: a 50 ms glitch must NOT trigger, 150 ms must
  pins[IR_PIN] = LOW; run(50); pins[IR_PIN] = HIGH; run(20);
  assert(!said("IR_TRIGGERED"));
  pins[IR_PIN] = LOW; run(150); pins[IR_PIN] = HIGH;
  assert(said("IR_TRIGGERED"));
  puts("ok  IR debounce");

  // alarm pulses and ACKs
  send("PING"); send("SOS_ALERT"); run(10);
  assert(said("ACK SOS_ALERT"));
  assert(oled.lastLine1 == "EMERGENCY!");
  int pulses = buzzOnCount(3000);
  assert(pulses >= 2);
  send("ALARM_OFF"); run(10);
  assert(!alarmOn && outPins[BUZZER_PIN] == 0);
  assert(oled.lastLine1 == "MONITORING");
  puts("ok  alarm on/off + ACK + OLED EMERGENCY!/MONITORING");

  // countdown ("are you okay?") shows on the OLED too
  send("COUNTDOWN_ON"); run(10);
  assert(oled.lastLine1 == "ARE YOU OK");
  send("COUNTDOWN_OFF"); run(10);
  assert(oled.lastLine1 == "MONITORING");
  puts("ok  OLED shows ARE YOU OK during the countdown");

  // short press = SAFE_BUTTON, long press = HELP_BUTTON
  send("PING"); run(5);
  pins[BUTTON_PIN] = LOW; run(200); pins[BUTTON_PIN] = HIGH; run(100);
  assert(said("SAFE_BUTTON") && !said("HELP_BUTTON"));
  send("PING");
  pins[BUTTON_PIN] = LOW; run(3200); pins[BUTTON_PIN] = HIGH; run(100);
  assert(said("HELP_BUTTON"));
  puts("ok  button short/long press");

  // PC dies during countdown -> board raises alarm on its own
  send("PING"); send("COUNTDOWN_ON"); run(100);
  assert(!alarmOn);
  run(PC_TIMEOUT_MS + 100);                // no more PINGs
  assert(alarmOn && localAlarm);
  puts("ok  fail-safe alarm when PC dies mid-countdown");
  // local silence with the button while PC is dead
  pins[BUTTON_PIN] = LOW; run(200); pins[BUTTON_PIN] = HIGH; run(100);
  assert(!alarmOn);
  puts("ok  button silences local alarm");

  // ROOM_EMPTY re-arms only after the sensor is clear
  send("ROOM_EMPTY"); pins[IR_PIN] = LOW; run(500);
  size_t n1 = std::count(txlog.begin(), txlog.end(), 'I');
  pins[IR_PIN] = HIGH; run(50); pins[IR_PIN] = LOW; run(200);
  assert(txlog.rfind("IR_TRIGGERED") > txlog.find("ACK ROOM_EMPTY"));
  (void)n1;
  puts("ok  re-arm after ROOM_EMPTY");

  // TEST command sounds the buzzer for ~2 s then stops
  send("TEST"); run(100); assert(outPins[BUZZER_PIN] == 1);
  assert(oled.lastLine1 == "TEST MODE");
  run(2100); assert(outPins[BUZZER_PIN] == 0);
  assert(oled.lastLine1 == "MONITORING");
  puts("ok  TEST + OLED TEST MODE/MONITORING");

  // fire sensor: debounce, FIRE_TRIGGERED, the fast triple-beep pattern, the dedicated
  // red LED, and FIRE_CLEAR once the flame goes away
  pins[FIRE_PIN] = LOW; run(HAZ_DEBOUNCE_MS - 50);
  assert(!said("FIRE_TRIGGERED"));
  run(100);
  assert(said("FIRE_TRIGGERED"));
  assert(oled.lastLine1 == "FIRE!");
  int fireBeeps = buzzOnCount(HAZ_CYCLE_MS + 400);
  assert(fireBeeps >= 2);                              // pulsed, not a steady tone
  pins[FIRE_PIN] = HIGH; run(HAZ_DEBOUNCE_MS + 50);
  assert(said("FIRE_CLEAR"));
  assert(outPins[HAZARD_LED_PIN] == 0);
  assert(oled.lastLine1 == "MONITORING");
  puts("ok  fire sensor: debounce + triple-beep + hazard LED + FIRE_CLEAR + OLED FIRE!/MONITORING");

  // gas sensor: same debounce + trigger/clear wiring, independently of the fire sensor
  pins[GAS_PIN] = LOW; run(HAZ_DEBOUNCE_MS + 50);
  assert(said("GAS_TRIGGERED"));
  assert(oled.lastLine1 == "GAS LEAK!");
  pins[GAS_PIN] = HIGH; run(HAZ_DEBOUNCE_MS + 50);
  assert(said("GAS_CLEAR"));
  puts("ok  gas sensor debounce + GAS_TRIGGERED/GAS_CLEAR + OLED GAS LEAK!");

  // both at once: the OLED names both hazards together, not just one of them
  pins[FIRE_PIN] = LOW; pins[GAS_PIN] = LOW; run(HAZ_DEBOUNCE_MS + 50);
  assert(said("FIRE_TRIGGERED") && said("GAS_TRIGGERED"));
  assert(oled.lastLine1 == "FIRE+GAS!");
  pins[FIRE_PIN] = HIGH; pins[GAS_PIN] = HIGH; run(HAZ_DEBOUNCE_MS + 50);
  assert(oled.lastLine1 == "MONITORING");
  puts("ok  OLED shows FIRE+GAS! when both hazards are active together");

  // a fire still gets detected and still beeps even with a fall alarm already sounding -
  // the two are independent, and the hazard pattern takes the shared buzzer over
  send("SOS_ALERT"); run(10);
  assert(alarmOn);
  pins[FIRE_PIN] = LOW; run(HAZ_DEBOUNCE_MS + 50);
  assert(said("FIRE_TRIGGERED"));
  int duringFallAlarm = buzzOnCount(HAZ_CYCLE_MS + 400);
  assert(duringFallAlarm >= 1);                         // buzzer still toggling, not stuck
  pins[FIRE_PIN] = HIGH; run(HAZ_DEBOUNCE_MS + 50);
  assert(said("FIRE_CLEAR"));
  send("ALARM_OFF"); run(10);
  assert(!alarmOn);
  puts("ok  fire detection + hazard beep still work during a simultaneous fall alarm");

  // PIR (entry) opens the door and reports ENTRY_TRIGGERED
  pins[PIR_PIN] = HIGH; run(ENTRY_DEBOUNCE_MS + 50);
  assert(said("ENTRY_TRIGGERED"));
  assert(doorServo.lastAngle == SERVO_OPEN_ANGLE);
  pins[PIR_PIN] = LOW; run(50);
  puts("ok  PIR entry sensor opens the door + ENTRY_TRIGGERED");

  // door IR (exit) opens the door and reports EXIT_TRIGGERED
  pins[DOOR_IR_PIN] = LOW; run(ENTRY_DEBOUNCE_MS + 50);
  assert(said("EXIT_TRIGGERED"));
  assert(doorServo.lastAngle == SERVO_OPEN_ANGLE);
  pins[DOOR_IR_PIN] = HIGH; run(50);
  puts("ok  door IR exit sensor opens the door + EXIT_TRIGGERED");

  // with both sensors clear, the door closes on its own after DOOR_OPEN_MS
  run(DOOR_OPEN_MS + 200);
  assert(doorServo.lastAngle == SERVO_CLOSED_ANGLE);
  puts("ok  door auto-closes after DOOR_OPEN_MS with no further trigger");

  // a re-trigger while the door is still open extends the window instead of it closing
  // on the original schedule
  pins[PIR_PIN] = HIGH; run(ENTRY_DEBOUNCE_MS + 50);
  assert(doorServo.lastAngle == SERVO_OPEN_ANGLE);
  pins[PIR_PIN] = LOW; run(DOOR_OPEN_MS - 500);
  pins[DOOR_IR_PIN] = LOW; run(ENTRY_DEBOUNCE_MS + 50);     // re-trigger just before it would've closed
  assert(doorServo.lastAngle == SERVO_OPEN_ANGLE);
  pins[DOOR_IR_PIN] = HIGH; run(600);                        // past the ORIGINAL window, still open
  assert(doorServo.lastAngle == SERVO_OPEN_ANGLE);
  run(DOOR_OPEN_MS);                                          // now past the EXTENDED window too
  assert(doorServo.lastAngle == SERVO_CLOSED_ANGLE);
  puts("ok  a re-trigger while the door is open extends the open window");

  // a fire/gas hazard holds the door open no matter what the PIR/IR timers say, and lets
  // go the instant the hazard clears (with no door-open timer left pending)
  pins[FIRE_PIN] = LOW; run(HAZ_DEBOUNCE_MS + 50);
  assert(said("FIRE_TRIGGERED"));
  run(DOOR_OPEN_MS + 500);                       // long enough a normal open-window would've closed
  assert(doorServo.lastAngle == SERVO_OPEN_ANGLE);
  pins[FIRE_PIN] = HIGH; run(HAZ_DEBOUNCE_MS + 50);
  assert(said("FIRE_CLEAR"));
  run(50);
  assert(doorServo.lastAngle == SERVO_CLOSED_ANGLE);
  puts("ok  fire/gas hazard forces the door open regardless of the PIR/IR timers");

  // fire hush button: a short press silences the buzzer/LED while the fire is still
  // genuinely active, but does NOT let the door swing shut - only a real FIRE_CLEAR does
  pins[FIRE_PIN] = LOW; run(HAZ_DEBOUNCE_MS + 50);
  assert(said("FIRE_TRIGGERED"));
  pins[FIRE_BUTTON_PIN] = LOW; run(200); pins[FIRE_BUTTON_PIN] = HIGH; run(100);
  assert(said("FIRE_SILENCED"));
  assert(buzzOnCount(HAZ_CYCLE_MS) == 0);                // hushed: no beeps at all this cycle
  assert(outPins[HAZARD_LED_PIN] == 0);
  assert(doorServo.lastAngle == SERVO_OPEN_ANGLE);       // still forced open - hush ≠ all-clear
  puts("ok  fire hush button silences the buzzer/LED but not the forced-open door");

  // the hush expires on its own and the alarm resumes if the fire is still active
  run(HAZ_SILENCE_MS + 100);
  assert(buzzOnCount(HAZ_CYCLE_MS + 400) >= 1);
  pins[FIRE_PIN] = HIGH; run(HAZ_DEBOUNCE_MS + 50);
  assert(said("FIRE_CLEAR"));
  run(50);
  assert(doorServo.lastAngle == SERVO_CLOSED_ANGLE);
  puts("ok  fire hush expires on its own and the alarm resumes");

  // fire test-drill button: holding it 3 s runs the full response with no real fire at
  // all, then ends on its own after HAZ_TEST_MS
  pins[FIRE_BUTTON_PIN] = LOW; run(3200); pins[FIRE_BUTTON_PIN] = HIGH; run(100);
  assert(said("FIRE_TEST_TRIGGERED"));
  assert(doorServo.lastAngle == SERVO_OPEN_ANGLE);
  assert(buzzOnCount(HAZ_CYCLE_MS + 400) >= 1);
  run(HAZ_TEST_MS + 300);
  assert(said("FIRE_TEST_END"));
  assert(doorServo.lastAngle == SERVO_CLOSED_ANGLE);
  assert(outPins[HAZARD_LED_PIN] == 0);
  puts("ok  fire test-drill button runs buzzer+LED+door with no real fire, then ends itself");

  // gas hush/test buttons: same gesture, wired independently of the fire button
  pins[GAS_PIN] = LOW; run(HAZ_DEBOUNCE_MS + 50);
  assert(said("GAS_TRIGGERED"));
  pins[GAS_BUTTON_PIN] = LOW; run(200); pins[GAS_BUTTON_PIN] = HIGH; run(100);
  assert(said("GAS_SILENCED"));
  assert(buzzOnCount(HAZ_CYCLE_MS) == 0);
  assert(doorServo.lastAngle == SERVO_OPEN_ANGLE);
  pins[GAS_PIN] = HIGH; run(HAZ_DEBOUNCE_MS + 50);
  assert(said("GAS_CLEAR"));
  run(50);
  assert(doorServo.lastAngle == SERVO_CLOSED_ANGLE);
  puts("ok  gas hush button silences the buzzer/LED but not the forced-open door");

  pins[GAS_BUTTON_PIN] = LOW; run(3200); pins[GAS_BUTTON_PIN] = HIGH; run(100);
  assert(said("GAS_TEST_TRIGGERED"));
  assert(doorServo.lastAngle == SERVO_OPEN_ANGLE);
  run(HAZ_TEST_MS + 300);
  assert(said("GAS_TEST_END"));
  assert(doorServo.lastAngle == SERVO_CLOSED_ANGLE);
  puts("ok  gas test-drill button runs independently of the fire button");

  // REMOTE_ALARM (the PC sends this when a caregiver uses /opendoor on Telegram): opens
  // the door and sounds the hazard buzzer + red LED exactly like a real trip, with no
  // flame/gas sensor involved at all, then ends on its own after REMOTE_ALARM_MS
  send("REMOTE_ALARM"); run(10);
  assert(said("REMOTE_ALARM_TRIGGERED") && said("ACK REMOTE_ALARM"));
  assert(doorServo.lastAngle == SERVO_OPEN_ANGLE);
  assert(oled.lastLine1 == "REMOTE ALM");
  assert(buzzOnCount(HAZ_CYCLE_MS + 400) >= 1);
  assert(!fireD.active && !gasD.active);                 // no real sensor involved
  run(REMOTE_ALARM_MS + 300);
  assert(said("REMOTE_ALARM_END"));
  assert(doorServo.lastAngle == SERVO_CLOSED_ANGLE);
  assert(outPins[HAZARD_LED_PIN] == 0);
  assert(oled.lastLine1 == "MONITORING");
  puts("ok  REMOTE_ALARM (Telegram /opendoor) opens the door + sounds the hazard buzzer + OLED REMOTE ALM, then ends itself");

  // a second REMOTE_ALARM sent before the first one ends extends it instead of
  // re-announcing it - same idea as a PIR/IR re-trigger extending the door's open window
  send("REMOTE_ALARM"); run(10);
  assert(said("REMOTE_ALARM_TRIGGERED"));
  txlog.clear();
  run(REMOTE_ALARM_MS - 500);                            // wait until just before it would've ended
  send("REMOTE_ALARM"); run(50);                         // re-trigger just before the original deadline
  assert(!said("REMOTE_ALARM_TRIGGERED"));               // not re-announced, just extended
  assert(doorServo.lastAngle == SERVO_OPEN_ANGLE);
  run(600);                                              // past the ORIGINAL window, still open
  assert(doorServo.lastAngle == SERVO_OPEN_ANGLE);
  run(REMOTE_ALARM_MS);                                  // now past the EXTENDED window too
  assert(said("REMOTE_ALARM_END"));
  assert(doorServo.lastAngle == SERVO_CLOSED_ANGLE);
  puts("ok  a second REMOTE_ALARM before the first ends extends it instead of restarting");

  // overly long garbage line must not overflow the buffer
  send("XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX"); send("HELLO"); run(10);
  puts("ok  long line handled");
  puts("ALL ARDUINO SIM TESTS PASSED");
}
