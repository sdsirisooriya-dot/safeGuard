// Fake Adafruit_GFX.h for the host-side simulator (tests/arduino_sim/sim.cpp). The real
// Adafruit_SSD1306 library extends this one on real hardware, but room_safety_monitor.ino
// only ever calls through the fake Adafruit_SSD1306 class below, so this header just
// needs to exist for its #include line to resolve - nothing here ships to the board.
#pragma once
