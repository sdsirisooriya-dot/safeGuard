// Fake Wire.h for the host-side simulator (tests/arduino_sim/sim.cpp) - just enough of
// TwoWire's API (begin()) for the Adafruit_SSD1306 stub below to call. On real hardware
// the Arduino IDE's own bundled Wire library is used instead - nothing here ships to the
// board.
#pragma once

class TwoWireFake {
public:
  void begin() {}
};

TwoWireFake Wire;
