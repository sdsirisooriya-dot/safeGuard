"""Telegram: alerts out (with photo / video clip and buttons) and caregiver commands in.

Outgoing messages go through ONE worker queue with retries and back-off, so a slow
network never freezes the video and messages arrive in order.

Caregiver commands (only from chat ids listed in config):
  /status  - who is in the room + live photo     /photo  - live photo
  /ok      - resolved, switch the alarm off      /coming - "I'm on my way" (stops reminders)
  /pause N - pause fall alerts N minutes         /resume - resume alerts
  /test    - short alarm test                     /help
  /opendoor - remotely open the door + trigger the hazard buzzer/red LED for a few seconds
              (the same signal a real fire/gas trip gives, used here on purpose so a
              caregiver can get the door open from anywhere without needing to be a real
              hazard - see room_safety_monitor.ino's REMOTE_ALARM)
The SOS message also has two buttons: "I'm on my way" and "Resolved - stop alarm".
"""
import json
import logging
import os
import queue
import threading
import time

log = logging.getLogger('safeguard')

BACKOFF = (2, 5, 10, 20, 40, 60)          # ~2 minutes of retries per message


class Telegram:
    def __init__(self, cfg):
        self.cfg = cfg
        self.token = cfg['token']
        self.chat_ids = list(cfg['chat_ids'])
        self.enabled = bool(cfg['enabled'] and self.token and self.chat_ids
                            and 'PUT_' not in self.token)
        self.commands = queue.Queue()       # (command, arg, chat_id, sender_name)
        self._out = queue.Queue()
        self._stop = threading.Event()
        self.last_ok = None
        self.last_error = None
        if not self.enabled:
            # Says exactly WHICH check failed, not just "not configured" - this used to be
            # one generic warning whichever piece was missing, which is how a token+chat_ids
            # that were only ever filled into config.example.json (the template, never
            # copied into the real config.json) went unnoticed for weeks: every startup
            # logged the same unhelpful line and nothing ever pointed at the actual cause.
            if not cfg['enabled']:
                why = '"telegram": {"enabled": false} in config.json'
            elif not self.token or 'PUT_' in self.token:
                why = 'no real token - "telegram.token" in config.json is empty or still the placeholder'
            elif not self.chat_ids:
                why = 'no caregiver chat id - "telegram.chat_ids" in config.json is empty'
            else:
                why = 'misconfigured'
            log.warning("Telegram is NOT configured (%s) - caregivers will not be notified. "
                        "Put a real token + chat_ids under \"telegram\" in the actual "
                        "config.json (not just config.example.json, which is only a template).", why)

    @property
    def base(self):
        return f"https://api.telegram.org/bot{self.token}"

    def start(self):
        if not self.enabled:
            return self
        threading.Thread(target=self._sender, name='tg-send', daemon=True).start()
        if self.cfg['commands']:
            threading.Thread(target=self._poller, name='tg-poll', daemon=True).start()
        return self

    def stop(self):
        self._stop.set()

    # ---------------- outgoing ----------------
    def _clean(self, err):
        """Error text without the bot token (requests puts the full URL, token included,
        into its error messages - the old log file had the token in it 70+ times)."""
        text = str(err)
        if self.token:
            text = text.replace(self.token, '<token>')
        if 'NameResolution' in text or 'getaddrinfo' in text or 'Max retries' in text \
                or 'ConnectionError' in text or 'timed out' in text.lower():
            return 'no internet connection / Telegram unreachable'
        return text[:200]

    def send(self, text, photo=None, video=None, buttons=None, chat_id=None, critical=False):
        if not self.enabled:
            log.info("[Telegram disabled] %s", text.splitlines()[0])
            return
        self._out.put({'text': text, 'photo': photo, 'video': video,
                       'buttons': buttons, 'chat_id': chat_id, 'critical': critical,
                       'queued_at': time.time()})

    def flush(self, timeout=10):
        end = time.time() + timeout
        while not self._out.empty() and time.time() < end:
            time.sleep(0.2)

    def _post(self, method, data, files=None, timeout=20):
        import requests
        r = requests.post(f"{self.base}/{method}", data=data, files=files, timeout=timeout)
        if r.status_code == 429:
            wait = r.json().get('parameters', {}).get('retry_after', 5)
            raise RuntimeError(f"rate limited, retry after {wait}s")
        if r.status_code in (400, 401, 403, 404):
            # permanent errors: wrong token / chat id / bot blocked - retrying won't help
            raise PermissionError(f"{r.status_code} {r.text[:200]}")
        r.raise_for_status()
        return r.json()

    def _deliver(self, msg, chat_id):
        data = {'chat_id': chat_id}
        if msg['buttons']:
            data['reply_markup'] = json.dumps({'inline_keyboard': [
                [{'text': t, 'callback_data': c}] for t, c in msg['buttons']]})
        if msg['video'] and os.path.exists(msg['video']):
            with open(msg['video'], 'rb') as f:
                self._post('sendVideo', dict(data, caption=msg['text'][:1024], supports_streaming='true'),
                           files={'video': f}, timeout=60)
            return
        if msg['photo'] and os.path.exists(msg['photo']):
            with open(msg['photo'], 'rb') as f:
                self._post('sendPhoto', dict(data, caption=msg['text'][:1024]), files={'photo': f})
            return
        self._post('sendMessage', dict(data, text=msg['text']))

    def _sender(self):
        while not self._stop.is_set():
            try:
                msg = self._out.get(timeout=0.5)
            except queue.Empty:
                continue
            targets = [msg['chat_id']] if msg['chat_id'] else self.chat_ids
            # every caregiver gets their own thread: one slow / failing chat must
            # never delay the alert to the others
            threads = [threading.Thread(target=self._deliver_with_retry, args=(msg, cid), daemon=True)
                       for cid in targets]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

    def _deliver_with_retry(self, msg, cid):
        """Normal messages: ~2.5 minutes of retries. CRITICAL ones (SOS, HELP, reminders):
        keep trying every minute for telegram.critical_retry_minutes, so an alert sent
        while the Wi-Fi is down still arrives when it comes back."""
        limit = msg['queued_at'] + 60 * float(self.cfg.get('critical_retry_minutes', 30))
        attempt = 0
        while not self._stop.is_set():
            try:
                self._deliver(msg, cid)
                self.last_ok = time.time()
                late = time.time() - msg['queued_at']
                log.info("Telegram sent to %s: %s%s", cid, msg['text'].splitlines()[0][:60],
                         f"  (delivered {late / 60:.0f} min late)" if late > 90 else '')
                return
            except PermissionError as e:
                self.last_error = self._clean(e)
                log.error("Telegram rejected the message for %s: %s", cid, self.last_error)
                return
            except Exception as e:
                self.last_error = self._clean(e)
                wait = BACKOFF[attempt] if attempt < len(BACKOFF) else (60 if msg.get('critical') else None)
                if wait is None or (msg.get('critical') and time.time() + wait > limit):
                    log.error("Caregiver %s could NOT be notified: %s", cid, self.last_error)
                    return
                if attempt == 0 or attempt % 5 == 0:
                    log.warning("Telegram: %s - %s will be retried%s", self.last_error,
                                'ALERT' if msg.get('critical') else 'message',
                                ' until the connection is back' if msg.get('critical') else '')
                attempt += 1
                time.sleep(wait)

    # ---------------- incoming ----------------
    def _poller(self):
        import requests
        offset = None
        # Skip anything sent while we were offline: an old "/ok" must never silence a NEW alarm.
        try:
            r = requests.get(f"{self.base}/getUpdates", params={'timeout': 0, 'offset': -1}, timeout=10).json()
            if r.get('result'):
                offset = r['result'][-1]['update_id'] + 1
        except Exception as e:
            log.debug("Initial getUpdates failed: %s", e)
        while not self._stop.is_set():
            try:
                r = requests.get(f"{self.base}/getUpdates",
                                 params={'timeout': 25, 'offset': offset,
                                         'allowed_updates': json.dumps(['message', 'callback_query'])},
                                 timeout=35).json()
                for upd in r.get('result', []):
                    offset = upd['update_id'] + 1
                    self._handle_update(upd)
            except Exception as e:
                log.debug("getUpdates failed: %s", e)
                time.sleep(5)

    def _handle_update(self, upd):
        if 'callback_query' in upd:
            cq = upd['callback_query']
            cid = str(cq['message']['chat']['id'])
            name = cq['from'].get('first_name', 'Caregiver')
            try:
                self._post('answerCallbackQuery', {'callback_query_id': cq['id'], 'text': 'Got it'})
            except Exception:
                pass
            if cid in self.chat_ids:
                cmd = {'ack': 'coming', 'resolve': 'ok'}.get(cq.get('data'), cq.get('data'))
                self.commands.put((cmd, '', cid, name))
            return
        msg = upd.get('message') or {}
        text = (msg.get('text') or '').strip()
        cid = str(msg.get('chat', {}).get('id', ''))
        if not text or not cid:
            return
        if cid not in self.chat_ids:
            log.warning("Telegram message from unknown chat %s ignored. To allow it, add \"%s\" "
                        "to telegram.chat_ids in config.json", cid, cid)
            return
        parts = text.lstrip('/').split(maxsplit=1)
        cmd = parts[0].split('@')[0].lower()
        arg = parts[1] if len(parts) > 1 else ''
        self.commands.put((cmd, arg, cid, msg.get('from', {}).get('first_name', 'Caregiver')))

    def pending_commands(self):
        out = []
        while True:
            try:
                out.append(self.commands.get_nowait())
            except queue.Empty:
                return out


SOS_BUTTONS = [("🚶 I'm on my way", 'ack'), ("✅ Resolved - stop alarm", 'resolve')]

HELP_TEXT = ("SafeGuard commands:\n"
             "/status - who is in the room + live photo\n"
             "/photo - live photo\n"
             "/ok - resolved, switch the alarm off\n"
             "/coming - I'm on my way (stops reminders)\n"
             "/pause 30 - pause fall alerts for 30 minutes\n"
             "/resume - resume alerts\n"
             "/test - 2 second alarm test\n"
             "/opendoor - remotely open the door + sound the hazard buzzer/red LED briefly")
