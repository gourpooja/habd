"""HABD Collator. Run:  python app.py        (then open http://127.0.0.1:8080)
Import saved pages:  python app.py --import page.html --site WFD"""
import argparse, concurrent.futures as cf, csv, datetime as dt, io, json, os, random, threading, time, urllib.error, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import portal
from store import Store, now

HERE = os.path.dirname(os.path.abspath(__file__))

class Config:
    """Re-read whenever the file changes, so locations and limits can be edited while running."""
    def __init__(self, path):
        self.path, self.mtime, self.data, self.error = path, 0, None, ""
    def get(self):
        try:
            m = os.path.getmtime(self.path)
            if m != self.mtime:
                with open(self.path, encoding="utf-8-sig") as f:
                    d = json.load(f)
                for loc in d["locations"]:
                    loc["code"], loc["url"]
                self.data, self.mtime, self.error = d, m, ""
        except (OSError, ValueError, KeyError) as e:
            self.error = f"config.json problem: {e}"
            if self.data is None:
                raise SystemExit(self.error)
        return self.data

class Collector:
    def __init__(self, cfg, store):
        self.cfg, self.store = cfg, store
        self.sessions, self.due, self.busy, self.fails = {}, {}, set(), {}
        self.pool = cf.ThreadPoolExecutor(max_workers=6)

    def poll(self, loc):
        c, code = self.cfg.get(), loc["code"]
        user = loc.get("username") or c.get("username", "")
        pwd = loc.get("password") or c.get("password", "")
        sig = (loc["url"], user, pwd)
        t0 = time.time()
        try:
            if code not in self.sessions or self.sessions[code][0] != sig:
                self.sessions[code] = (sig, portal.Session(loc["url"], user, pwd))
            s = self.sessions[code][1]
            html = s.get(loc.get("train_page", "CurrentTrain.aspx"))
            ms = int((time.time() - t0) * 1000)
            parsed = portal.parse_current_train(html)
            box, note = portal.parse_status(html), ""
            if loc.get("status_page") or c.get("status_page"):
                try:
                    box = portal.parse_status(s.get(loc.get("status_page") or c["status_page"]))
                    if not box:
                        note = "Status page had no readable fields"
                except (OSError, portal.LoginError) as e:
                    note = f"Status page: {e}"
            if parsed:
                r = self.store.save_train(code, *parsed)
                if r:
                    print(f"{now()} {code}: {r} {parsed[0]['train_no']} ({len(parsed[1])} axles)", flush=True)
            elif "cpBody_" not in html:
                raise portal.ParseError("Page is not the expected Current Train page")
            self.store.set_state(code, "online", note, ms, box)
            self.fails[code] = 0
        except Exception as e:  # one bad location must never stop the others
            state = ("login_failed" if isinstance(e, portal.LoginError) else
                     "unreachable" if isinstance(e, (urllib.error.URLError, OSError)) else "error")
            self.fails[code] = self.fails.get(code, 0) + 1
            self.store.set_state(code, state, str(e)[:200])
            print(f"{now()} {code}: {state}: {e}", flush=True)
        finally:
            base = max(30, float(c.get("poll_seconds", 45)))
            if self.fails.get(code):  # back off, so a dead site or wrong password is not hammered
                base = 900 if self.store.q("SELECT state FROM state WHERE site=?", (code,))[0]["state"] == "login_failed" else min(base * 2 ** self.fails[code], 900)
            self.due[code] = time.time() + base + random.uniform(0, 5)
            self.busy.discard(code)

    def run(self):
        while True:
            for i, loc in enumerate(self.cfg.get()["locations"]):
                code = loc["code"]
                if loc.get("enabled", True) and code not in self.busy:
                    if time.time() >= self.due.setdefault(code, time.time() + i):
                        self.busy.add(code)
                        self.pool.submit(self.poll, loc)
            time.sleep(1)

DEFAULT_LIMITS = {"temp_warning": 60, "temp_critical": 70, "lr_diff": 15, "side_diff": 20}
LEVEL = """CASE WHEN MAX(IFNULL(a.lh,0),IFNULL(a.rh,0))>=:temp_critical THEN 2
 WHEN MAX(IFNULL(a.lh,0),IFNULL(a.rh,0))>=:temp_warning OR IFNULL(a.diff,0)>=:lr_diff
   OR MAX(IFNULL(a.lh_side,0),IFNULL(a.rh_side,0))>=:side_diff THEN 1 ELSE 0 END"""
TRAIN_SQL = f"""SELECT t.*, COUNT(a.axle_no) axles, MAX(IFNULL(t.lh_max,0),IFNULL(t.rh_max,0)) max_temp,
 IFNULL(SUM(({LEVEL})=1),0) warn, IFNULL(SUM(({LEVEL})=2),0) crit
 FROM trains t LEFT JOIN axles a ON a.train_id=t.id"""

class API:
    def __init__(self, cfg, store):
        self.cfg, self.store = cfg, store

    def limits(self):
        return {**DEFAULT_LIMITS, **self.cfg.get().get("limits", {})}

    def where(self, p):
        cond, args = ["1=1"], self.limits()
        if p.get("site"):
            cond.append("t.site=:site"); args["site"] = p["site"]
        if p.get("from"):
            cond.append("t.ts>=:f"); args["f"] = p["from"]
        if p.get("to"):
            cond.append("t.ts<=:u"); args["u"] = p["to"] + " 99"
        return " AND ".join(cond), args

    def overview(self, p):
        c, lim = self.cfg.get(), self.limits()
        states = {r["site"]: r for r in self.store.q("SELECT * FROM state")}
        today, out = dt.date.today().isoformat(), []
        for loc in c["locations"]:
            code = loc["code"]
            st = states.get(code, {})
            last = self.store.q(TRAIN_SQL + " WHERE t.site=:site GROUP BY t.id ORDER BY t.ts DESC LIMIT 1", {**lim, "site": code})
            day = self.store.q("SELECT COUNT(DISTINCT t.id) trains, COUNT(a.axle_no) axles, MAX(MAX(IFNULL(a.lh,0),IFNULL(a.rh,0))) max_temp,"
                               f" IFNULL(SUM(({LEVEL})=1),0) warn, IFNULL(SUM(({LEVEL})=2),0) crit FROM trains t LEFT JOIN axles a ON a.train_id=t.id"
                               " WHERE t.site=:site AND t.ts>=:d", {**lim, "site": code, "d": today})[0]
            nums = [int("".join(filter(str.isdigit, r["train_no"])) or 0) for r in self.store.q(
                "SELECT train_no FROM trains WHERE site=? AND ts>=? ORDER BY ts", (code, today))]
            missed = sum(b - a - 1 for a, b in zip(nums, nums[1:]) if b > a + 1)
            out.append({"code": code, "name": loc.get("name", code), "enabled": loc.get("enabled", True),
                        "state": st.get("state", "waiting"), "message": st.get("message", ""), "ms": st.get("ms"),
                        "checked": st.get("checked"), "last_ok": st.get("last_ok"),
                        "box": json.loads(st.get("box") or "{}"), "last": last[0] if last else None,
                        "today": day, "missed": missed})
        return {"sites": out, "limits": lim, "config_error": self.cfg.error, "now": now()}

    def trains(self, p):
        w, args = self.where(p)
        having = " HAVING warn+crit>0" if p.get("alerts") == "1" else ""
        return self.store.q(f"{TRAIN_SQL} WHERE {w} GROUP BY t.id{having} ORDER BY t.ts DESC LIMIT 500", args)

    def train(self, p):
        args = {**self.limits(), "id": int(p.get("id", 0))}
        t = self.store.q(TRAIN_SQL + " WHERE t.id=:id GROUP BY t.id", args)
        return {"train": t[0] if t else None,
                "axles": self.store.q(f"SELECT a.*, {LEVEL} level FROM axles a WHERE a.train_id=:id ORDER BY a.axle_no", args)}

    def analytics(self, p):
        w, args = self.where(p)
        join = f"FROM trains t JOIN axles a ON a.train_id=t.id WHERE {w}"
        agg = (f"COUNT(DISTINCT t.id) trains, COUNT(*) axles, ROUND(AVG((IFNULL(a.lh,0)+IFNULL(a.rh,0))/2),1) avg_temp,"
               f" MAX(MAX(IFNULL(a.lh,0),IFNULL(a.rh,0))) max_temp, ROUND(AVG(a.diff),1) avg_diff,"
               f" SUM(({LEVEL})=1) warn, SUM(({LEVEL})=2) crit")
        return {"sites": self.store.q(f"SELECT t.site, {agg} {join} GROUP BY t.site ORDER BY max_temp DESC", args),
                "daily": self.store.q(f"SELECT substr(t.ts,1,10) day, {agg} {join} GROUP BY day ORDER BY day", args),
                "hot": self.store.q(f"SELECT t.id, t.site, t.ts, t.train_no, t.direction, a.axle_no, a.coach, a.lh, a.rh, a.diff, {LEVEL} level "
                                    f"{join} ORDER BY MAX(IFNULL(a.lh,0),IFNULL(a.rh,0)) DESC LIMIT 20", args),
                "events": self.store.q("SELECT * FROM events ORDER BY id DESC LIMIT 100")}

    def export(self, p):
        w, args = self.where(p)
        args = {k: v for k, v in args.items() if k in ("site", "f", "u")}
        rows = self.store.q("SELECT t.site,t.train_no,t.direction,t.ts train_time,t.rake,a.coach,a.axle_no,a.ts axle_time,a.lh,a.rh,a.diff,"
                            f"a.lh_side,a.rh_side,a.speed FROM trains t JOIN axles a ON a.train_id=t.id WHERE {w} ORDER BY t.ts,t.site,a.axle_no", args)
        buf = io.StringIO()
        if rows:
            wr = csv.DictWriter(buf, rows[0].keys())
            wr.writeheader()
            for r in rows:  # stop spreadsheet formula injection from portal text
                wr.writerow({k: ("'" + v if isinstance(v, str) and v[:1] in "=+-@" else v) for k, v in r.items()})
        return buf.getvalue()

def handler(api):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def send(self, body, ctype, code=200, extra=()):
            b = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "no-store")
            for k, v in extra:
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(b)
        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            p = dict(urllib.parse.parse_qsl(u.query))
            try:
                if u.path == "/":
                    with open(os.path.join(HERE, "static", "index.html"), encoding="utf-8") as f:
                        self.send(f.read(), "text/html")
                elif u.path == "/api/export.csv":
                    self.send("\ufeff" + api.export(p), "text/csv", extra=[("Content-Disposition", "attachment; filename=habd_axles.csv")])
                elif u.path in ("/api/overview", "/api/trains", "/api/train", "/api/analytics"):
                    self.send(json.dumps(getattr(api, u.path[5:])(p)), "application/json")
                else:
                    self.send("Not found", "text/plain", 404)
            except ValueError:
                self.send("Bad request", "text/plain", 400)
    return H

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=os.path.join(HERE, "config.json"))
    ap.add_argument("--db", default=os.path.join(HERE, "habd.db"))
    ap.add_argument("--import", dest="files", nargs="+", help="load saved Current Train pages")
    ap.add_argument("--site", help="location code for --import")
    ap.add_argument("--no-poll", action="store_true", help="show stored data only")
    a = ap.parse_args()
    store = Store(a.db)
    if a.files:
        if not a.site:
            ap.error("--import needs --site")
        for fn in a.files:
            with open(fn, encoding="utf-8", errors="replace") as f:
                parsed = portal.parse_current_train(f.read())
            print(fn, "->", store.save_train(a.site, *parsed) or "already held" if parsed else "no train found")
        return
    cfg = Config(a.config)
    c = cfg.get()
    if not a.no_poll:
        threading.Thread(target=Collector(cfg, store).run, daemon=True).start()
    host, port = c.get("host", "127.0.0.1"), c.get("port", 8080)
    print(f"Dashboard: http://{'127.0.0.1' if host == '0.0.0.0' else host}:{port}", flush=True)
    ThreadingHTTPServer((host, port), handler(API(cfg, store))).serve_forever()

if __name__ == "__main__":
    main()
