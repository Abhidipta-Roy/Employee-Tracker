"""Employee Tracker - run with:  python server.py   then open http://localhost:8000"""
import base64, csv, socket, hashlib, hmac, io, json, math, os, re, secrets, sqlite3, threading, time
from datetime import date, datetime, timedelta
from http.cookies import SimpleCookie
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

BASE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(BASE, "static")
DATA = os.environ.get("TRACKER_DATA", os.path.join(BASE, "data"))
PORT = int(os.environ.get("PORT", "8000"))               # admin site, this computer only
KIOSK_PORT = int(os.environ.get("KIOSK_PORT", "8001"))   # attendance-only site for branch computers (0 = off)
KIOSK_BIND = os.environ.get("KIOSK_BIND", "127.0.0.1")   # 0.0.0.0 = also reachable from other computers in the office
MATCH_LIMIT = 0.50      # face distance: lower = stricter
MATCH_MARGIN = 0.05     # best match must beat the next person by this much
REPEAT_GAP = int(os.environ.get("REPEAT_GAP", "60"))  # seconds: ignores double clicks

os.makedirs(os.path.join(DATA, "photos"), exist_ok=True)
LOCK = threading.Lock()
SESSIONS = {}           # token -> expiry
FAILS = []              # times of wrong PIN attempts

db = sqlite3.connect(os.path.join(DATA, "tracker.db"), check_same_thread=False)
db.row_factory = sqlite3.Row
db.executescript("""
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS employees(
  id INTEGER PRIMARY KEY, code TEXT UNIQUE NOT NULL, name TEXT NOT NULL, department TEXT,
  photo TEXT NOT NULL, faces TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS punches(
  id INTEGER PRIMARY KEY, emp INTEGER NOT NULL REFERENCES employees(id),
  day TEXT NOT NULL, time TEXT NOT NULL, kind TEXT NOT NULL, photo TEXT, manual INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS branches(
  id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, token TEXT NOT NULL, created TEXT NOT NULL);
""")

if "rdate" not in [r[1] for r in db.execute("PRAGMA table_info(punches)")]:
    db.execute("ALTER TABLE punches ADD COLUMN rdate TEXT")   # real calendar date of the click
    db.execute("UPDATE punches SET rdate=day WHERE rdate IS NULL")
    db.commit()
if "branch" not in [r[1] for r in db.execute("PRAGMA table_info(punches)")]:
    db.execute("ALTER TABLE punches ADD COLUMN branch INTEGER")
    db.commit()
SHIFT_MAX = float(os.environ.get("SHIFT_MAX_HOURS", "16")) * 3600  # an entry this recent is closed by the next click

def now():
    return datetime.now()

class Bad(Exception):
    def __init__(self, msg, status=400):
        super().__init__(msg); self.status = status

def rows(sql, *a):
    return [dict(r) for r in db.execute(sql, a)]

def pin_hash(pin, salt):
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), 200_000).hex()

def get_setting(key):
    r = rows("SELECT value FROM settings WHERE key=?", key)
    return r[0]["value"] if r else None

DEV_FAILS = []          # times of wrong device-code attempts

def tok_hash(t):
    return hashlib.sha256(t.encode()).hexdigest()

def branch_for(token):
    token = str(token or "").strip()
    if not token:
        return None
    h = tok_hash(token)
    for b in rows("SELECT id,name,token FROM branches"):
        if hmac.compare_digest(b["token"], h):
            return b
    return None

def check_face(f):
    if not (isinstance(f, list) and len(f) == 128 and all(isinstance(x, (int, float)) and math.isfinite(x) for x in f)):
        raise Bad("Invalid face data")
    return f

def save_photo(data_url):
    m = re.match(r"^data:image/jpeg;base64,([A-Za-z0-9+/=]+)$", data_url or "")
    if not m:
        raise Bad("Invalid photo")
    name = secrets.token_hex(12) + ".jpg"
    with open(os.path.join(DATA, "photos", name), "wb") as fh:
        fh.write(base64.b64decode(m.group(1)))
    return name

def ranked_matches(face):
    out = []
    for e in rows("SELECT * FROM employees WHERE active=1"):
        out.append((min(math.dist(face, f) for f in json.loads(e["faces"])), e["id"], e))
    return sorted(out, key=lambda t: t[:2])

def mark(body, kiosk=False):
    branch = branch_for(body.get("device"))
    if str(body.get("device") or "").strip() and not branch:
        raise Bad("This computer's setup code is no longer valid. Ask the admin for a new code.", 403)
    if kiosk and not branch:
        raise Bad("This computer is not set up for a branch yet. Click 'Set up this device' and enter the code from the admin.", 403)
    face = check_face(body.get("face"))
    found = ranked_matches(face)
    if not found or found[0][0] > MATCH_LIMIT:
        raise Bad("Face not recognised. Look straight at the camera, or ask the admin to register you.")
    if len(found) > 1 and found[1][0] - found[0][0] < MATCH_MARGIN:
        raise Bad("Not sure who this is. Move closer, face the light and try again.")
    e = found[0][2]
    n = now()
    today = n.date().isoformat()
    last = rows("SELECT * FROM punches WHERE emp=? ORDER BY rdate DESC, time DESC, id DESC LIMIT 1", e["id"])
    last = last[0] if last else None
    ago = (n - datetime.fromisoformat(last["rdate"] + "T" + last["time"])).total_seconds() if last else None
    if last and 0 <= ago < REPEAT_GAP:
        return {"name": e["name"], "code": e["code"], "kind": last["kind"], "time": last["time"], "repeat": True, "branch": branch["name"] if branch else ""}
    if last and last["kind"] == "IN" and 0 <= ago < SHIFT_MAX:
        kind, day = "OUT", last["day"]      # closes the open shift, even after midnight
    else:
        kind, day = "IN", today
    t = n.strftime("%H:%M:%S")
    db.execute("INSERT INTO punches(emp,day,rdate,time,kind,photo,branch) VALUES(?,?,?,?,?,?,?)",
               (e["id"], day, today, t, kind, save_photo(body.get("photo")), branch["id"] if branch else None))
    db.commit()
    return {"name": e["name"], "code": e["code"], "kind": kind, "time": t, "repeat": False, "branch": branch["name"] if branch else ""}

def register(body):
    code = str(body.get("code", "")).strip()
    name = str(body.get("name", "")).strip()
    dept = str(body.get("department", "")).strip()
    faces = body.get("faces")
    if not code or not name:
        raise Bad("Employee ID and name are required")
    if not isinstance(faces, list) or not 1 <= len(faces) <= 5:
        raise Bad("Capture the face first")
    faces = [check_face(f) for f in faces]
    if rows("SELECT 1 FROM employees WHERE lower(code)=lower(?)", code):
        raise Bad("This employee ID is already registered")
    for f in faces:
        hit = ranked_matches(f)
        if hit and hit[0][0] <= MATCH_LIMIT:
            raise Bad("This face is already registered as %s (%s)" % (hit[0][2]["name"], hit[0][2]["code"]))
    db.execute("INSERT INTO employees(code,name,department,photo,faces,created) VALUES(?,?,?,?,?,?)",
               (code, name, dept, save_photo(body.get("photo")), json.dumps(faces), datetime.now().isoformat(" ", "seconds")))
    db.commit()
    return {"ok": True}

def stamp(p):
    return datetime.fromisoformat(p["rdate"] + "T" + p["time"])

def shown(p):   # time text, marked when it falls on the day after the shift began
    return p["time"] + (" (next day)" if p["rdate"] != p["day"] else "")

def hours(punches):
    total, start = 0, None
    for p in punches:
        if p["kind"] == "IN":
            start = start or stamp(p)
        elif start:
            total += (stamp(p) - start).total_seconds(); start = None
    return "%d:%02d" % (total // 3600, total % 3600 // 60)

def report(q):
    n = now()
    try:
        a = date.fromisoformat(q.get("from") or n.date().isoformat())
        b = date.fromisoformat(q.get("to") or a.isoformat())
    except ValueError:
        raise Bad("Invalid date")
    if b < a or (b - a).days > 366:
        raise Bad("Choose a date range of up to one year")
    emp = q.get("emp")
    bf = q.get("branch") or ""
    names = {b["id"]: b["name"] for b in rows("SELECT id,name FROM branches")}
    emps = [e for e in rows("SELECT id,code,name,department,photo,active,created FROM employees ORDER BY name")
            if not emp or str(e["id"]) == emp]
    by = {}
    for p in rows("SELECT * FROM punches WHERE day BETWEEN ? AND ? ORDER BY rdate,time,id", a.isoformat(), b.isoformat()):
        if bf and str(p["branch"]) != bf:
            continue
        by.setdefault((p["day"], p["emp"]), []).append(p)
    open_now = set()    # people whose latest click is a recent entry (still on a shift)
    for e in emps:
        l = rows("SELECT * FROM punches WHERE emp=? ORDER BY rdate DESC, time DESC, id DESC LIMIT 1", e["id"])
        if l and l[0]["kind"] == "IN" and 0 <= (n - stamp(l[0])).total_seconds() < SHIFT_MAX:
            open_now.add(e["id"])
    out = []
    d = min(b, n.date())
    while d >= a:
        day = d.isoformat()
        for e in emps:
            ps = by.get((day, e["id"]), [])
            # absent rows only for active employees who were already registered that day
            if not ps and (bf or not (e["active"] and e["created"][:10] <= day)):
                continue
            if not ps and d == n.date() and e["id"] in open_now:
                continue    # still inside from a shift that began yesterday
            ins = [shown(p) for p in ps if p["kind"] == "IN"]
            outs = [shown(p) for p in ps if p["kind"] == "OUT"]
            if not ps: status = "Absent"
            elif ps[-1]["kind"] == "OUT": status = "Left"
            else: status = "Inside" if 0 <= (n - stamp(ps[-1])).total_seconds() < SHIFT_MAX else "Exit missing"
            out.append({"day": day, "emp": e["id"], "code": e["code"], "name": e["name"],
                        "department": e["department"], "status": status,
                        "branches": ", ".join(sorted({names.get(p["branch"], "") for p in ps} - {""})),
                        "first_in": ins[0] if ins else "", "last_out": outs[-1] if outs else "",
                        "hours": hours(ps),
                        "punches": [dict({k: p[k] for k in ("id", "kind", "time", "photo", "manual")},
                                         next_day=p["rdate"] != p["day"], branch=names.get(p["branch"], "")) for p in ps]})
        d -= timedelta(days=1)
    return out

def to_csv(q):
    def safe(v):   # stops Excel treating typed text as a formula
        v = str(v or "")
        return "'" + v if v[:1] in ("=", "+", "-", "@") else v
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Date", "Employee ID", "Name", "Department", "Branches", "Status", "First entry", "Last exit",
                "Hours inside", "All entries and exits"])
    for r in report(q):
        w.writerow([safe(x) for x in (r["day"], r["code"], r["name"], r["department"], r["branches"], r["status"], r["first_in"],
                    r["last_out"], r["hours"], " | ".join(f'{p["kind"]} {p["time"]}' + (" (next day)" if p["next_day"] else "") + (f' [{p["branch"]}]' if p["branch"] else "") for p in r["punches"]))])
    return buf.getvalue().encode("utf-8-sig")

class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=STATIC, **k)

    def log_message(self, *a):
        pass

    def send(self, status, body, ctype="application/json", headers=()):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(status)
        for k, v in (("Content-Type", ctype), ("Content-Length", str(len(body))), ("Cache-Control", "no-store"), *headers):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def kiosk(self):
        return getattr(self.server, "kiosk", False)

    def local(self):
        if self.kiosk():     # branch port: reached through the secure tunnel, so any host name is fine
            return True
        return self.headers.get("Host", "") in (f"localhost:{PORT}", f"127.0.0.1:{PORT}")

    def admin(self):
        c = SimpleCookie(self.headers.get("Cookie", ""))
        return "session" in c and SESSIONS.get(c["session"].value, 0) > time.time()

    def need_admin(self):
        if not self.admin():
            raise Bad("Admin PIN required", 401)

    def do_GET(self):
        if not self.local():
            return self.send(403, {"error": "Open this site as http://localhost:%d" % PORT})
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if self.kiosk() and (u.path.startswith("/photos/") or (u.path.startswith("/api/") and u.path != "/api/state")):
            return self.send(403, {"error": "Not available here"})
        if not u.path.startswith(("/api/", "/photos/")):
            return super().do_GET()
        try:
            with LOCK:
                if u.path == "/api/state":
                    return self.send(200, {"setup": get_setting("pin") is None and not self.kiosk(),
                                           "admin": self.admin() and not self.kiosk(), "kiosk": self.kiosk()})
                self.need_admin()
                if u.path == "/api/employees":
                    return self.send(200, rows("SELECT id,code,name,department,photo,active FROM employees ORDER BY name"))
                if u.path == "/api/branches":
                    return self.send(200, rows("SELECT b.id,b.name,(SELECT COUNT(*) FROM punches p WHERE p.branch=b.id) AS punches "
                                               "FROM branches b ORDER BY b.name"))
                if u.path == "/api/report":
                    return self.send(200, report(q))
                if u.path == "/api/export":
                    return self.send(200, to_csv(q), "text/csv",
                                     [("Content-Disposition", "attachment; filename=attendance.csv")])
                m = re.match(r"^/photos/([0-9a-f]{24}\.jpg)$", u.path)
                if m and os.path.exists(os.path.join(DATA, "photos", m.group(1))):
                    with open(os.path.join(DATA, "photos", m.group(1)), "rb") as fh:
                        return self.send(200, fh.read(), "image/jpeg")
                raise Bad("Not found", 404)
        except Bad as e:
            self.send(e.status, {"error": str(e)})

    def do_POST(self):
        try:
            # JSON-only + local Host stops other websites from posting to this server
            if not self.local() or self.headers.get("Content-Type") != "application/json":
                raise Bad("Forbidden", 403)
            n = int(self.headers.get("Content-Length", 0))
            if not 0 <= n <= 3_000_000:
                raise Bad("Too large", 413)
            body = json.loads(self.rfile.read(n) or b"{}")
            with LOCK:
                self.route_post(urlparse(self.path).path, body)
        except Bad as e:
            self.send(e.status, {"error": str(e)})
        except (ValueError, TypeError, AttributeError, KeyError):
            self.send(400, {"error": "Invalid request"})

    def route_post(self, path, body):
        if self.kiosk() and path not in ("/api/mark", "/api/device"):
            raise Bad("Not available here", 403)
        if path == "/api/mark":
            return self.send(200, mark(body, self.kiosk()))
        if path == "/api/device":    # a branch computer checks its setup code
            now_t = time.time()
            DEV_FAILS[:] = [t for t in DEV_FAILS if now_t - t < 300]
            if len(DEV_FAILS) >= 10:
                raise Bad("Too many wrong tries. Wait 5 minutes.", 429)
            b = branch_for(body.get("code"))
            if not b:
                DEV_FAILS.append(now_t)
                raise Bad("Wrong or expired code", 403)
            return self.send(200, {"branch": b["name"]})
        if path == "/api/login":
            pin = str(body.get("pin", ""))
            tnow = time.time()
            FAILS[:] = [t for t in FAILS if tnow - t < 300]
            if len(FAILS) >= 5:
                raise Bad("Too many wrong tries. Wait 5 minutes.", 429)
            stored = get_setting("pin")
            if stored is None:
                if len(pin) < 4:
                    raise Bad("PIN must be at least 4 characters")
                salt = secrets.token_hex(16)
                db.execute("INSERT INTO settings VALUES('pin',?)", (salt + ":" + pin_hash(pin, salt),))
                db.commit()
            else:
                salt, digest = stored.split(":")
                if not hmac.compare_digest(digest, pin_hash(pin, salt)):
                    FAILS.append(tnow)
                    raise Bad("Wrong PIN", 401)
            token = secrets.token_urlsafe(32)
            SESSIONS[token] = tnow + 1800
            return self.send(200, {"ok": True},
                             headers=[("Set-Cookie", f"session={token}; HttpOnly; SameSite=Strict; Path=/")])
        self.need_admin()
        if path == "/api/logout":
            SESSIONS.clear()
            return self.send(200, {"ok": True})
        if path == "/api/register":
            return self.send(200, register(body))
        if path in ("/api/branch/add", "/api/branch/code"):
            code = secrets.token_urlsafe(12)
            if path == "/api/branch/add":
                name = str(body.get("name", "")).strip()
                if not name or len(name) > 40:
                    raise Bad("Enter a branch name (up to 40 letters)")
                if rows("SELECT 1 FROM branches WHERE lower(name)=lower(?)", name):
                    raise Bad("This branch already exists")
                db.execute("INSERT INTO branches(name,token,created) VALUES(?,?,?)",
                           (name, tok_hash(code), now().isoformat(" ", "seconds")))
            else:
                db.execute("UPDATE branches SET token=? WHERE id=?", (tok_hash(code), int(body["id"])))
            db.commit()
            return self.send(200, {"code": code})
        if path == "/api/branch/delete":
            i = int(body["id"])
            if rows("SELECT 1 FROM punches WHERE branch=?", i):
                raise Bad("This branch has attendance records, so it cannot be deleted")
            db.execute("DELETE FROM branches WHERE id=?", (i,))
            db.commit()
            return self.send(200, {"ok": True})
        if path == "/api/active":
            db.execute("UPDATE employees SET active=? WHERE id=?", (1 if body["active"] else 0, int(body["id"])))
        elif path == "/api/punch/add":   # correction when someone forgot to mark
            day = date.fromisoformat(body["day"])   # the day the shift began
            t = datetime.strptime(body["time"], "%H:%M").strftime("%H:%M:%S")
            if body["kind"] not in ("IN", "OUT"):
                raise Bad("Choose Entry or Exit")
            if not rows("SELECT 1 FROM employees WHERE id=?", int(body["emp"])):
                raise Bad("Unknown employee")
            real = day
            if body["kind"] == "OUT":   # an exit earlier than that day's entry means after midnight
                ins = rows("SELECT time FROM punches WHERE emp=? AND day=? AND kind='IN' ORDER BY rdate DESC, time DESC LIMIT 1",
                           int(body["emp"]), day.isoformat())
                if ins and ins[0]["time"] > t:
                    real = day + timedelta(days=1)
            if datetime.fromisoformat(f"{real}T{t}") > now():
                raise Bad("That time is in the future")
            db.execute("INSERT INTO punches(emp,day,rdate,time,kind,manual) VALUES(?,?,?,?,?,1)",
                       (int(body["emp"]), day.isoformat(), real.isoformat(), t, body["kind"]))
        elif path == "/api/punch/delete":
            db.execute("DELETE FROM punches WHERE id=?", (int(body["id"]),))
        else:
            raise Bad("Not found", 404)
        db.commit()
        self.send(200, {"ok": True})

def lan_addresses():
    found = set()
    try:    # the address this computer uses on the office network (no data is sent)
        u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        u.connect(("10.255.255.255", 1)); found.add(u.getsockname()[0]); u.close()
    except OSError:
        pass
    try:
        found.update(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        pass
    return sorted(a for a in found if not a.startswith("127."))

if __name__ == "__main__":
    print(f"Employee Tracker is running. Open http://localhost:{PORT} in Chrome or Edge.")
    if KIOSK_PORT:
        kiosk = ThreadingHTTPServer((KIOSK_BIND, KIOSK_PORT), Handler)
        kiosk.kiosk = True
        threading.Thread(target=kiosk.serve_forever, daemon=True).start()
        if KIOSK_BIND == "127.0.0.1":
            print(f"Attendance-only page: port {KIOSK_PORT} (this computer only).")
        else:
            print("Other computers in the office can mark attendance at:")
            for ip in lan_addresses():
                print(f"      http://{ip}:{KIOSK_PORT}")
    print("Keep this window open. Press Ctrl+C to stop.")
    main = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    main.kiosk = False
    main.serve_forever()
