// Fake Adafruit_SSD1306.h for the host-side simulator (tests/arduino_sim/sim.cpp) - just
// enough of its API (begin/setTextColor/clearDisplay/setTextSize/setCursor/println/
// display) for room_safety_monitor.ino's showOled() to compile and run, plus lastLine1/
// lastLine2 so sim.cpp can check what the OLED was last told to show. On real hardware
// the real "Adafruit SSD1306" + "Adafruit GFX Library" libraries are used instead (install
// both from the Arduino IDE's Library Manager) - nothing here ships to the board.
#pragma once
#include <string>
#include "Wire.h"

#define SSD1306_SWITCHCAPVCC 2
#define SSD1306_WHITE 1
#define SSD1306_BLACK 0

class Adafruit_SSD1306 {
public:
  Adafruit_SSD1306(int, int, TwoWireFake *, int) {}
  bool begin(int, int) { return true; }   // simulator: always "present and answering"
  void setTextColor(int) {}
  void clearDisplay() { pendingLine1.clear(); pendingLine2.clear(); line = 0; }
  void setTextSize(int) {}
  void setCursor(int, int) {}
  void println(const char *s) {
    if (line == 0) pendingLine1 = s;
    else if (line == 1) pendingLine2 = s;
    line++;
  }
  void display() { lastLine1 = pendingLine1; lastLine2 = pendingLine2; }

  std::string lastLine1, lastLine2;

private:
  std::string pendingLine1, pendingLine2;
  int line = 0;
};
