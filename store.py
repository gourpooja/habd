import json, sqlite3, threading, datetime as dt

SCHEMA = """
CREATE TABLE IF NOT EXISTS trains(id INTEGER PRIMARY KEY, site TEXT, train_no TEXT, direction TEXT, ts TEXT,
 total_axle INT, lh_min REAL, lh_max REAL, lh_diff REAL, rh_min REAL, rh_max REAL, rh_diff REAL,
 max_axle_diff REAL, speed REAL, rake TEXT, error_code TEXT, imported_at TEXT, UNIQUE(site, ts, direction));
CREATE TABLE IF NOT EXISTS axles(train_id INT, axle_no INT, ts TEXT, lh REAL, rh REAL, diff REAL,
 lh_side REAL, rh_side REAL, speed REAL, coach TEXT, PRIMARY KEY(train_id, axle_no));
CREATE TABLE IF NOT EXISTS state(site TEXT PRIMARY KEY, state TEXT, message TEXT, ms INT, checked TEXT,
 last_ok TEXT, box TEXT);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, site TEXT, ts TEXT, state TEXT, message TEXT);
CREATE INDEX IF NOT EXISTS i_tr ON trains(site, ts);
"""
TR = ["train_no", "direction", "ts", "total_axle", "lh_min", "lh_max", "lh_diff", "rh_min", "rh_max",
      "rh_diff", "max_axle_diff", "speed", "rake", "error_code"]
AX = ["axle_no", "ts", "lh", "rh", "diff", "lh_side", "rh_side", "speed", "coach"]

def now():
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)

    def q(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args)]

    def save_train(self, site, s, axles):
        """'new', 'updated' (more axles arrived since last poll) or None (already held)."""
        with self.lock, self.db:
            row = self.db.execute("SELECT id,(SELECT COUNT(*) FROM axles WHERE train_id=t.id) n FROM trains t "
                                  "WHERE site=? AND ts=? AND direction=?", (site, s["ts"], s["direction"])).fetchone()
            if row and len(axles) <= row["n"]:
                return None
            vals = [s[k] for k in TR]
            if row:
                tid = row["id"]
                self.db.execute(f"UPDATE trains SET {','.join(k+'=?' for k in TR)} WHERE id=?", vals + [tid])
            else:
                tid = self.db.execute(f"INSERT INTO trains(site,imported_at,{','.join(TR)}) VALUES(?,?,{','.join('?'*len(TR))})",
                                      [site, now()] + vals).lastrowid
            self.db.executemany(f"INSERT OR REPLACE INTO axles(train_id,{','.join(AX)}) VALUES(?,{','.join('?'*len(AX))})",
                                [[tid] + [a[k] for k in AX] for a in axles])
            return "updated" if row else "new"

    def set_state(self, site, state, message="", ms=None, box=None):
        with self.lock, self.db:
            old = self.db.execute("SELECT * FROM state WHERE site=?", (site,)).fetchone()
            t = now()
            if not old or old["state"] != state:
                self.db.execute("INSERT INTO events(site,ts,state,message) VALUES(?,?,?,?)", (site, t, state, message))
            last_ok = t if state == "online" else (old["last_ok"] if old else None)
            boxj = json.dumps(box) if box else (old["box"] if old else None)
            self.db.execute("INSERT OR REPLACE INTO state VALUES(?,?,?,?,?,?,?)",
                            (site, state, message, ms, t, last_ok, boxj))
