// Fake Servo.h for the host-side simulator (tests/arduino_sim/sim.cpp) - the real Arduino
// Servo library isn't available here, and isn't needed: this is just enough of its API
// for room_safety_monitor.ino (attach() + write()) so the sketch compiles unchanged and
// sim.cpp can read back lastAngle to check what the sketch commanded the door to do.
// On real hardware, the Arduino IDE's own bundled Servo library is used instead - nothing
// here ships to the board.
#pragma once

class Servo {
public:
  int pin = -1;
  int lastAngle = -1;
  void attach(int p) { pin = p; }
  void write(int angle) { lastAngle = angle; }
};
