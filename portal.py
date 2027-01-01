"""Everything specific to the vendor portal lives here. If their pages change, edit only this file."""
import http.cookiejar, re, ssl, urllib.parse, urllib.request
from html.parser import HTMLParser

STATUS_LABELS = ["Input Power", "IR SMPS 12 V", "Proximity SMPS 24 V", "PC SMPS 19 V", "Computer",
                 "Master Board", "Slave Board", "Proximity Sensor", "IR Temp. Scanner",
                 "Status Updated Time", "Device response time"]

class LoginError(Exception): pass
class ParseError(Exception): pass

def _norm(s):
    return " ".join(s.replace("\xa0", " ").split())

class _Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables, self.hidden, self.tokens, self.inputs = {}, {}, [], set()
        self._table = self._row = self._cell = None
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "table":
            self._table = self.tables.setdefault(a.get("id") or f"t{len(self.tables)}", [])
        elif tag == "tr" and self._table is not None:
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []
        elif tag == "input":
            self.inputs.add(a.get("id") or a.get("name"))
            if a.get("type", "text").lower() == "hidden":
                if a.get("name"):
                    self.hidden[a["name"]] = a.get("value") or ""
            elif a.get("value"):
                self.tokens.append(_norm(a["value"]))

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        elif tag in ("td", "th") and self._cell is not None:
            self._row.append(_norm("".join(self._cell)))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self._table.append(self._row)
            self._row = None
        elif tag == "table":
            self._table = None

    def handle_data(self, data):
        if self._skip:
            return
        if self._cell is not None:
            self._cell.append(data)
        if _norm(data):
            self.tokens.append(_norm(data))

def _page(html):
    p = _Page()
    p.feed(html)
    return p

def _num(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return None

def _key(h):
    return re.sub(r"[^a-z0-9]", "", h.lower().replace("°c", ""))

def _rows(table):
    head = [_key(h) for h in table[0]]
    return [dict(zip(head, r)) for r in table[1:] if len(r) == len(head)]

def parse_status(html):
    """Read the 'HABD Box Status' panel by its labels."""
    t = _page(html).tokens
    wanted = {_key(x): x for x in STATUS_LABELS}
    out = {}
    for i, tok in enumerate(t[:-1]):
        k = _key(tok)
        if tok.endswith(":") and k in wanted and not t[i + 1].endswith(":"):
            out[wanted[k]] = t[i + 1]
    return out

def parse_current_train(html):
    """Returns (summary, axles) or None when the page shows no train."""
    p = _page(html)
    head, body = p.tables.get("cpBody_GridView2"), p.tables.get("cpBody_gvSearch")
    if not head or len(head) < 2:
        return None
    rows = _rows(head)
    if not rows:
        return None
    r = rows[0]
    if "datetime" not in r or "direction" not in r:
        raise ParseError("Summary table columns have changed")
    s = {"train_no": r.get("traincount", ""), "direction": r["direction"], "ts": r["datetime"],
         "total_axle": int(_num(r.get("totalaxle")) or 0), "lh_min": _num(r.get("lhmin")),
         "lh_max": _num(r.get("lhmax")), "lh_diff": _num(r.get("lhdiff")), "rh_min": _num(r.get("rhmin")),
         "rh_max": _num(r.get("rhmax")), "rh_diff": _num(r.get("rhdiff")),
         "max_axle_diff": _num(r.get("maxtempdiffonsameaxle")), "speed": _num(r.get("avgspeedkmh")),
         "rake": r.get("trainrake", ""), "error_code": r.get("errorcode", "")}
    axles, coach = [], ""
    for a in _rows(body) if body else []:
        n = _num(a.get("axlenumber"))
        if n is None:  # separator row carrying the coach position
            coach = a.get("coachwagonposition") or coach
            continue
        axles.append({"axle_no": int(n), "ts": a.get("datetime"), "lh": _num(a.get("lhtemp")),
                      "rh": _num(a.get("rhtemp")), "diff": _num(a.get("lhrhtempdiff")),
                      "lh_side": _num(a.get("lhdiffonsameside")), "rh_side": _num(a.get("rhdiffonsameside")),
                      "speed": _num(a.get("axlepassingspeed")), "coach": coach})
    return s, axles

class Session:
    def __init__(self, base_url, username, password, timeout=25):
        self.base = base_url.rstrip("/") + "/"
        self.user, self.password, self.timeout = username, password, timeout
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
            urllib.request.HTTPSHandler(context=ssl.create_default_context()))

    def _open(self, path, data=None):
        req = urllib.request.Request(urllib.parse.urljoin(self.base, path), data=data,
                                     headers={"User-Agent": "HABD-Collator/1.0 (SWR)"})
        with self.opener.open(req, timeout=self.timeout) as r:
            return r.read().decode("utf-8", "replace")

    def login(self):
        if not self.user or not self.password:
            raise LoginError("No username/password in config.json")
        form = dict(_page(self._open("Default.aspx")).hidden)
        form.update({"Txt_Uname": self.user, "Txt_Pass": self.password, "btnLogin": "Sign In"})
        self._open("Default.aspx", urllib.parse.urlencode(form).encode())

    def get(self, path):
        """Fetch a protected page, logging in only when the session has lapsed."""
        html = self._open(path)
        if "Txt_Pass" in _page(html).inputs:
            self.login()
            html = self._open(path)
            if "Txt_Pass" in _page(html).inputs:
                raise LoginError("Portal rejected the login")
        return html
