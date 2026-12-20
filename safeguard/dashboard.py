"""Tiny live dashboard (standard library only): open http://127.0.0.1:8080
Shows the live video, everyone's state, recent incidents, and has OK / pause buttons.
Set dashboard.host to "0.0.0.0" (and a password) to open it from a phone on the same Wi-Fi."""
import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

log = logging.getLogger('safeguard')

PAGE = """<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>SafeGuard</title>
<style>
body{margin:0;font-family:system-ui,sans-serif;background:#111;color:#eee}
header{padding:12px 16px;display:flex;gap:12px;align-items:center;flex-wrap:wrap}
h1{font-size:18px;margin:0;flex:1}
.pill{padding:4px 10px;border-radius:99px;background:#333;font-size:13px}
.ok{background:#1b5e20}.warn{background:#e65100}.bad{background:#b71c1c;animation:b 1s infinite}
@keyframes b{50%{opacity:.5}}
main{display:grid;grid-template-columns:minmax(0,2fr) minmax(0,1fr);gap:16px;padding:0 16px 16px}
@media(max-width:800px){main{grid-template-columns:1fr}}
img{width:100%;border-radius:8px;background:#000}
section{background:#1c1c1c;border-radius:8px;padding:12px;margin-bottom:12px}
h2{font-size:14px;margin:0 0 8px;color:#aaa}
button{font-size:15px;padding:10px 14px;border:0;border-radius:6px;margin:4px 4px 0 0;cursor:pointer}
.g{background:#2e7d32;color:#fff}.y{background:#555;color:#fff}
table{width:100%;font-size:13px;border-collapse:collapse}td{padding:3px 4px;border-bottom:1px solid #2a2a2a}
</style></head><body>
<header><h1>SafeGuard room monitor</h1><span id="sys" class="pill">...</span><span id="ard" class="pill">...</span>
<span id="tg" class="pill">...</span><span id="haz" class="pill">...</span><span id="occ" class="pill">...</span></header>
<main><div><img id="v" src="stream?key=KEY" alt="live video"></div><div>
<section><h2>People</h2><div id="people">-</div></section>
<section><h2>Actions</h2><button class="g" onclick="act('ok')">Person is OK - stop alarm</button>
<button class="y" onclick="act('pause',30)">Pause 30 min</button><button class="y" onclick="act('resume')">Resume</button>
<button class="y" onclick="act('test')">Test alarm</button></section>
<section><h2>Recent events</h2><table id="ev"></table></section></div></main>
<script>
const K="KEY";
function esc(s){return String(s).replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]))}
async function act(c,a){await fetch('api/'+c+'?key='+K+(a?'&arg='+a:''),{method:'POST'})}
async function tick(){try{const s=await (await fetch('status?key='+K)).json();
const sys=document.getElementById('sys');sys.textContent=s.mode+(s.paused?' (paused)':'');
sys.className='pill '+(s.alarm?'bad':s.asking?'warn':'ok');
const a=document.getElementById('ard');a.textContent='Arduino: '+s.arduino;a.className='pill '+(s.arduino=='connected'?'ok':'warn');
const t=document.getElementById('tg');t.textContent='Telegram: '+s.telegram;t.className='pill '+(s.telegram=='ok'?'ok':'warn');
const hz=s.hazard||{};const haz=document.getElementById('haz');
if(hz.fire||hz.gas||hz.fire_test||hz.gas_test){
haz.textContent=[hz.fire?'🔥 FIRE':hz.fire_test?'🔥 (TEST)':'',hz.gas?'☣️ GAS LEAK':hz.gas_test?'☣️ (TEST)':''].filter(Boolean).join(' + ');
haz.className='pill '+(hz.fire||hz.gas?'bad':'warn');
}else{haz.textContent='No hazard';haz.className='pill ok';}
const occ=document.getElementById('occ');occ.textContent='Room count: '+(s.occupancy??'-');occ.className='pill';
document.getElementById('people').innerHTML=s.people.length?s.people.map(p=>'<div class="pill '+
(p.state=='EMERGENCY'?'bad':p.state=='ASKING'||p.state=='POSSIBLE'?'warn':'ok')+'" style="display:inline-block;margin:2px">#'+
p.id+' '+esc(p.label)+'</div>').join(''):'nobody';
document.getElementById('ev').innerHTML=s.events.map(e=>'<tr><td>'+esc(e.time.slice(11))+'</td><td>'+esc(e.event)+
'</td><td>'+esc(e.person)+'</td><td>'+esc(e.detail)+'</td></tr>').join('')}catch(e){}}
setInterval(tick,1000);tick();
</script></body></html>"""


class Dashboard:
    def __init__(self, cfg, command_sink):
        self.cfg = cfg
        self.sink = command_sink               # queue.Queue shared with Telegram commands
        self._jpeg = None
        self._jpeg_t = 0.0
        self._cond = threading.Condition()
        self.status = {}
        self.server = None

    def update_frame(self, frame, now):
        if self.server is None or now - self._jpeg_t < 0.2:      # ~5 fps is plenty
            return
        import cv2
        ok, buf = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 70])
        if ok:
            with self._cond:
                self._jpeg, self._jpeg_t = buf.tobytes(), now
                self._cond.notify_all()

    def start(self):
        if not self.cfg['enabled']:
            return self
        dash = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _auth(self, q):
                pw = dash.cfg['password']
                if pw and q.get('key', [''])[0] != pw:
                    self.send_error(403, 'add ?key=<password> to the address')
                    return False
                return True

            def do_GET(self):
                u = urlparse(self.path)
                q = parse_qs(u.query)
                if not self._auth(q):
                    return
                key = q.get('key', [''])[0]
                if u.path == '/':
                    body = PAGE.replace('KEY', json.dumps(key)[1:-1]).encode()
                    self.send_response(200)
                    self.send_header('Content-Type', 'text/html; charset=utf-8')
                    self.end_headers()
                    self.wfile.write(body)
                elif u.path == '/status':
                    body = json.dumps(dash.status, default=str).encode()
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/json')
                    self.end_headers()
                    self.wfile.write(body)
                elif u.path == '/snapshot.jpg' and dash._jpeg:
                    self.send_response(200)
                    self.send_header('Content-Type', 'image/jpeg')
                    self.end_headers()
                    self.wfile.write(dash._jpeg)
                elif u.path == '/stream':
                    self.send_response(200)
                    self.send_header('Content-Type', 'multipart/x-mixed-replace; boundary=f')
                    self.end_headers()
                    try:
                        while True:
                            with dash._cond:
                                dash._cond.wait(timeout=5)
                                jpg = dash._jpeg
                            if jpg is None:
                                continue
                            self.wfile.write(b'--f\r\nContent-Type: image/jpeg\r\nContent-Length: ' +
                                             str(len(jpg)).encode() + b'\r\n\r\n' + jpg + b'\r\n')
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        return
                else:
                    self.send_error(404)

            def do_POST(self):
                u = urlparse(self.path)
                q = parse_qs(u.query)
                if not self._auth(q):
                    return
                if u.path.startswith('/api/'):
                    cmd = u.path[5:]
                    if cmd in ('ok', 'pause', 'resume', 'test'):
                        dash.sink.put((cmd, q.get('arg', [''])[0], None, 'Dashboard'))
                        self.send_response(204)
                        self.end_headers()
                        return
                self.send_error(404)

        # Windows often reserves port ranges (Hyper-V / WSL / Docker) -> WinError 10013.
        # Try the configured port, then the next few, then a few common free ones.
        first = int(self.cfg['port'])
        ports = list(range(first, first + 5)) + [8765, 8090, 5050, 18080]
        last_err = None
        for port in ports:
            try:
                self.server = ThreadingHTTPServer((self.cfg['host'], port), H)
                break
            except OSError as e:
                last_err = e
                self.server = None
        if self.server is None:
            log.warning("Dashboard could not start (tried ports %s): %s", ports, last_err)
            return self
        if port != first:
            log.warning("Port %s is blocked on this PC - dashboard moved to port %s", first, port)
        self.cfg = dict(self.cfg, port=port)
        try:
            self.server.daemon_threads = True
            threading.Thread(target=self.server.serve_forever, name='dashboard', daemon=True).start()
            host = 'localhost' if self.cfg['host'] in ('127.0.0.1', '0.0.0.0') else self.cfg['host']
            log.info("Dashboard: http://%s:%s", host, self.cfg['port'])
            if self.cfg['host'] == '0.0.0.0' and not self.cfg['password']:
                log.warning("Dashboard is open to the whole network WITHOUT a password - set dashboard.password")
        except OSError as e:
            log.warning("Dashboard could not start on port %s: %s", self.cfg['port'], e)
            self.server = None
        return self

    def stop(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
