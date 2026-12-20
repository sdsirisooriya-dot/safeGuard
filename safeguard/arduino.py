"""Arduino link that survives USB unplug / reset.

v3 opened the port once; when Windows dropped the USB device (see the old log:
~7000 'PermissionError(13)' lines) the alarm was dead until restart. Now a
background thread owns the port, reconnects automatically, and re-sends the
alarm state after every reconnect, so the buzzer can't silently stay off.

This is just a line-based serial link, so it doesn't care whether the bytes
travel over a USB cable or a Bluetooth serial-port-profile (SPP) link such as
an HC-05/HC-06 module - both show up to Windows/pyserial as an ordinary COM
port. KEYWORDS below includes 'bluetooth'/'rfcomm' so auto-detect can find a
paired module's virtual COM port on its own; if it still doesn't, set
"arduino": {"port": "COM<n>"} explicitly in config.json (Device Manager ->
Ports (COM & LPT) shows the number after pairing).

Protocol (one line each, '\n' terminated)
  Arduino -> PC : SAFEGUARD READY v4   (reply to HELLO / on boot)
                  IR_TRIGGERED         person seen by the IR sensor
                  SAFE_BUTTON          physical "I'm OK" button pressed
                  ACK <command>        command received
                  REMOTE_ALARM_TRIGGERED / REMOTE_ALARM_END   (see REMOTE_ALARM below)
  PC -> Arduino : HELLO, PING, SOS_ALERT, ALARM_OFF, COUNTDOWN_ON,
                  COUNTDOWN_OFF, ROOM_EMPTY, TEST,
                  REMOTE_ALARM        caregiver sent /opendoor on Telegram: opens the door
                                      and sounds the hazard buzzer + red LED for a few
                                      seconds, same as a real fire/gas trip, with no sensor
                                      involved
"""
import logging
import queue
import threading
import time

log = logging.getLogger('safeguard')

KEYWORDS = ('arduino', 'ch340', 'ch341', 'usb serial', 'wch', 'cp210', 'ftdi', 'usb-serial',
            'bluetooth', 'standard serial over bluetooth', 'rfcomm')


class ArduinoLink:
    def __init__(self, cfg, serial_factory=None, list_ports=None):
        self.cfg = cfg
        self._factory = serial_factory
        self._list_ports = list_ports
        self._ser = None
        self._inbox = queue.Queue()
        self._outbox = queue.Queue()
        self._stop = threading.Event()
        self.connected = False
        self.port_name = None
        self.firmware = None
        self.alarm = False
        self.countdown = False
        self.monitoring = False
        self.last_ack = {}
        self._thread = threading.Thread(target=self._run, name='arduino', daemon=True)

    # ---------------- public API (thread-safe) ----------------
    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self.send('ALARM_OFF')
        self.send('COUNTDOWN_OFF')
        self.send('ROOM_EMPTY')
        time.sleep(0.3)
        self._stop.set()
        self._thread.join(timeout=2)
        self._close()

    def send(self, cmd):
        self._outbox.put(cmd)

    def set_alarm(self, on):
        if on != self.alarm:
            self.alarm = on
            self.send('SOS_ALERT' if on else 'ALARM_OFF')

    def set_countdown(self, on):
        if on != self.countdown:
            self.countdown = on
            self.send('COUNTDOWN_ON' if on else 'COUNTDOWN_OFF')

    def set_monitoring(self, on):
        self.monitoring = on
        if not on:
            self.send('ROOM_EMPTY')

    def lines(self):
        out = []
        while True:
            try:
                out.append(self._inbox.get_nowait())
            except queue.Empty:
                return out

    def wait_connected(self, timeout):
        end = time.time() + timeout
        while time.time() < end and not self.connected:
            time.sleep(0.1)
        return self.connected

    # ---------------- internals ----------------
    def _candidates(self):
        port = str(self.cfg['port'])
        cands = [] if port.lower() == 'auto' else [port]
        try:
            lp = self._list_ports
            if lp is None:
                from serial.tools import list_ports as lp_mod
                lp = lp_mod.comports
            for p in lp():
                text = f"{p.description} {p.manufacturer} {getattr(p, 'hwid', '')}".lower()
                if p.device not in cands and any(k in text for k in KEYWORDS):
                    cands.append(p.device)
        except Exception as e:
            log.debug("Port scan failed: %s", e)
        return cands

    def _open(self, port):
        if self._factory:
            return self._factory(port, self.cfg['baud'])
        import serial
        return serial.Serial(port, self.cfg['baud'], timeout=0.1, write_timeout=1)

    def _close(self):
        try:
            if self._ser is not None:
                self._ser.close()
        except Exception:
            pass
        self._ser = None
        self.connected = False

    def _connect(self):
        for port in self._candidates():
            try:
                ser = self._open(port)
            except Exception as e:
                log.debug("Could not open %s: %s", port, e)
                continue
            # Opening the port resets most Arduinos: wait for the boot banner / HELLO reply
            deadline = time.time() + 3.5
            ser.write(b'HELLO\n')
            next_hello = time.time() + 1.0
            banner = None
            while time.time() < deadline:
                line = ser.readline().decode('utf-8', 'ignore').strip()
                if line.startswith('SAFEGUARD'):
                    banner = line
                    break
                if line:
                    self._inbox.put(line)
                if time.time() > next_hello:
                    ser.write(b'HELLO\n')
                    next_hello = time.time() + 1.0
            self._ser = ser
            self.port_name = port
            self.firmware = banner or 'old firmware (no handshake)'
            self.connected = True
            log.info("Arduino connected on %s - %s", port, self.firmware)
            # restore state the board may have lost while unplugged; queued commands
            # from the offline period are stale (the state below already covers them)
            while not self._outbox.empty():
                try:
                    self._outbox.get_nowait()
                except queue.Empty:
                    break
            if self.monitoring:
                self._write('PING')
            self._write('SOS_ALERT' if self.alarm else 'ALARM_OFF')
            self._write('COUNTDOWN_ON' if self.countdown else 'COUNTDOWN_OFF')
            return True
        return False

    def _write(self, cmd):
        self._ser.write((cmd + '\n').encode())

    def _run(self):
        last_ping = 0.0
        last_attempt = 0.0
        warned = False
        while not self._stop.is_set():
            if not self.connected:
                if time.time() - last_attempt < self.cfg['reconnect_interval']:
                    time.sleep(0.1)
                    continue
                last_attempt = time.time()
                if not self._connect():
                    if not warned:
                        log.warning("Arduino not found - retrying every %ss in the background "
                                    "(keyboard keys still work)", self.cfg['reconnect_interval'])
                        warned = True
                    continue
                warned = False
            try:
                while True:                                   # flush outgoing commands
                    try:
                        self._write(self._outbox.get_nowait())
                    except queue.Empty:
                        break
                now = time.time()
                if self.monitoring and now - last_ping >= self.cfg['ping_interval']:
                    self._write('PING')
                    if self.alarm:                            # re-assert alarm in case a byte was lost
                        self._write('SOS_ALERT')
                    last_ping = now
                raw = self._ser.readline()
                if raw:
                    line = raw.decode('utf-8', 'ignore').strip()
                    if line.startswith('ACK '):
                        self.last_ack[line[4:]] = now
                    elif line:
                        self._inbox.put(line)
            except Exception as e:
                log.error("Arduino connection lost (%s) - reconnecting...", e)
                self._close()
                last_attempt = 0.0
