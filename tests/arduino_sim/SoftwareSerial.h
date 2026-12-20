// Fake SoftwareSerial for the host-side simulator (tests/arduino_sim/sim.cpp). A real
// SoftwareSerial talks over whichever two pins its constructor names, using the AVR's
// pin-change interrupts - the simulator doesn't model any of that, so this just shares
// the same rx queue / tx log the fake hardware Serial above (in sim.cpp, which includes
// the real .ino right after declaring them) already uses. That means sim.cpp's
// send()/said() helpers test btSerial exactly as they'd test real incoming/outgoing
// bytes, whether those bytes actually travelled over USB or a Bluetooth module's
// SoftwareSerial link - the .ino's own logic can't tell the difference either way.
// On real hardware the Arduino IDE's own bundled SoftwareSerial library is used
// instead - nothing here ships to the board.
#pragma once

class SoftwareSerial {
public:
  SoftwareSerial(int, int) {}
  void begin(int) {}
  int available() { return (int)rxq.size(); }
  char read() { char c = rxq.front(); rxq.pop_front(); return c; }
  void print(const char *s) { txbuf += s; }
  void println(const char *s) { txbuf += s; txlog += txbuf + "\n"; txbuf.clear(); }
};
