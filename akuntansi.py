"""Inti akuntansi Switties Bakery: database (SQLite lokal atau Postgres online) + aturan pencatatan."""
import json
import os
import sqlite3
import datetime as dt
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path

DB = Path(__file__).parent / "switties.db"            # dipakai bila DATABASE_URL kosong (mode lokal)
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
PG = DATABASE_URL.startswith(("postgres://", "postgresql://"))
BACKEND = "Postgres online" if PG else "SQLite lokal"
WARNINGS = []
INTEGRITY = (sqlite3.IntegrityError,)
if PG:
    import psycopg2
    import psycopg2.extras
    import psycopg2.pool
    INTEGRITY += (psycopg2.IntegrityError,)
CODES = [("1-100", "Kas", "A", "D"), ("1-110", "Bank", "A", "D"), ("1-120", "Piutang Usaha", "A", "D"),
         ("1-130", "Persediaan Barang", "A", "D"), ("1-140", "Perlengkapan", "A", "D"), ("1-200", "Peralatan", "A", "D"),
         ("1-210", "Akumulasi Penyusutan Peralatan", "A", "C"), ("2-100", "Utang Usaha", "L", "C"),
         ("2-110", "Utang Gaji", "L", "C"), ("2-120", "Pendapatan Diterima Dimuka", "L", "C"),
         ("3-100", "Modal Pemilik", "E", "C"), ("3-200", "Prive", "E", "D"), ("3-300", "Laba Ditahan", "E", "C"),
         ("4-100", "Pendapatan Penjualan", "R", "C"), ("4-200", "Pendapatan Jasa", "R", "C"),
         ("5-100", "Harga Pokok Penjualan", "X", "D"), ("5-200", "Beban Gaji", "X", "D"), ("5-210", "Beban Sewa", "X", "D"),
         ("5-220", "Beban Listrik dan Air", "X", "D"), ("5-230", "Beban Penyusutan", "X", "D"),
         ("5-240", "Beban Perlengkapan", "X", "D")]
ACCS = [dict(code=c, name=n, type=t, nb=b) for c, n, t, b in CODES]
ACC = {a["code"]: a for a in ACCS}
# (nama, akun debit, akun kredit, jenis)
TPL = [("Setoran modal pemilik", "1-110", "3-100", "general"), ("Pendapatan jasa tunai", "1-100", "4-200", "general"),
       ("Bayar beban sewa", "5-210", "1-100", "general"), ("Bayar listrik dan air", "5-220", "1-100", "general"),
       ("Bayar gaji", "5-200", "1-100", "general"), ("Terima pelunasan piutang", "1-100", "1-120", "general"),
       ("Bayar utang usaha", "2-100", "1-100", "general"), ("Beli peralatan (bank)", "1-200", "1-110", "general"),
       ("Prive pemilik", "3-200", "1-100", "general"),
       ("Setoran modal tunai (ke kas)", "1-100", "3-100", "general"), ("Tarik tunai dari bank", "1-100", "1-110", "general"),
       ("Setor tunai ke bank", "1-110", "1-100", "general"), ("Bayar beban sewa dari bank", "5-210", "1-110", "general"),
       ("Bayar gaji dari bank", "5-200", "1-110", "general"), ("Bayar listrik dan air dari bank", "5-220", "1-110", "general"),
       ("Bayar utang usaha dari bank", "2-100", "1-110", "general"), ("Terima pelunasan piutang ke bank", "1-110", "1-120", "general"),
       ("Pendapatan jasa ke bank", "1-110", "4-200", "general"), ("Prive dari bank", "3-200", "1-110", "general"),
       ("Penyusutan peralatan (penyesuaian)", "5-230", "1-210", "adjusting"),
       ("Gaji masih harus dibayar (penyesuaian)", "5-200", "2-110", "adjusting"),
       ("Pemakaian perlengkapan (penyesuaian)", "5-240", "1-140", "adjusting")]
JENIS = {"general": "Umum", "adjusting": "Penyesuaian", "closing": "Penutup", "reversal": "Pembalik"}


def rp(n):
    s = f"{abs(int(n)):,}".replace(",", ".")
    return f"({s})" if n < 0 else s


def _schema():
    pk = "SERIAL PRIMARY KEY" if PG else "INTEGER PRIMARY KEY AUTOINCREMENT"
    return [
        "CREATE TABLE IF NOT EXISTS accounts(code TEXT PRIMARY KEY, name TEXT NOT NULL, type TEXT NOT NULL, nb TEXT NOT NULL)",
        f"CREATE TABLE IF NOT EXISTS journals(id {pk}, no TEXT UNIQUE NOT NULL, tgl TEXT NOT NULL, ket TEXT NOT NULL, ref TEXT DEFAULT '', "
        "jenis TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'Posted', rev_by TEXT DEFAULT '', created_at TEXT NOT NULL)",
        f"CREATE TABLE IF NOT EXISTS lines(id {pk}, journal_id INTEGER NOT NULL REFERENCES journals(id), acc TEXT NOT NULL REFERENCES accounts(code), "
        "debit BIGINT NOT NULL DEFAULT 0, credit BIGINT NOT NULL DEFAULT 0, CHECK(debit>=0 AND credit>=0 AND (debit>0)<>(credit>0)))",
        f"CREATE TABLE IF NOT EXISTS products(id {pk}, name TEXT NOT NULL, price BIGINT NOT NULL, cost BIGINT NOT NULL, "
        "stock BIGINT NOT NULL DEFAULT 0 CHECK(stock>=0))",
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_products_name ON products(lower(name))",
        "CREATE TABLE IF NOT EXISTS stock_moves(journal_id INTEGER REFERENCES journals(id), product_id INTEGER REFERENCES products(id), qty BIGINT NOT NULL)",
        "CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT)",
        f"CREATE TABLE IF NOT EXISTS closings(id {pk}, tgl TEXT, journal_id INTEGER, prev TEXT)",
        f"CREATE TABLE IF NOT EXISTS audit(id {pk}, ts TEXT, action TEXT, detail TEXT)"]


def _triggers():
    """Pengaman: baris jurnal tidak boleh diubah atau dihapus. Kegagalan dicatat sebagai peringatan, bukan dibiarkan diam."""
    if PG:
        stmts = ["CREATE OR REPLACE FUNCTION blok_ubah() RETURNS trigger AS $$ BEGIN RAISE EXCEPTION 'Data jurnal tidak boleh diubah atau dihapus'; END; $$ LANGUAGE plpgsql",
                 "DROP TRIGGER IF EXISTS no_upd_lines ON lines",
                 "CREATE TRIGGER no_upd_lines BEFORE UPDATE OR DELETE ON lines FOR EACH ROW EXECUTE FUNCTION blok_ubah()",
                 "DROP TRIGGER IF EXISTS no_del_j ON journals",
                 "CREATE TRIGGER no_del_j BEFORE DELETE ON journals FOR EACH ROW EXECUTE FUNCTION blok_ubah()",
                 "DROP TRIGGER IF EXISTS no_edit_j ON journals",
                 "CREATE TRIGGER no_edit_j BEFORE UPDATE ON journals FOR EACH ROW WHEN (OLD.tgl IS DISTINCT FROM NEW.tgl OR OLD.ket IS DISTINCT FROM NEW.ket "
                 "OR OLD.no IS DISTINCT FROM NEW.no) EXECUTE FUNCTION blok_ubah()"]
    else:
        stmts = ["CREATE TRIGGER IF NOT EXISTS no_upd_lines BEFORE UPDATE ON lines BEGIN SELECT RAISE(ABORT,'Baris jurnal tidak boleh diubah'); END",
                 "CREATE TRIGGER IF NOT EXISTS no_del_lines BEFORE DELETE ON lines BEGIN SELECT RAISE(ABORT,'Baris jurnal tidak boleh dihapus'); END",
                 "CREATE TRIGGER IF NOT EXISTS no_del_j BEFORE DELETE ON journals BEGIN SELECT RAISE(ABORT,'Jurnal tidak boleh dihapus'); END",
                 "CREATE TRIGGER IF NOT EXISTS no_edit_j BEFORE UPDATE ON journals WHEN OLD.tgl IS NOT NEW.tgl OR OLD.ket IS NOT NEW.ket OR OLD.no IS NOT NEW.no "
                 "BEGIN SELECT RAISE(ABORT,'Isi jurnal tidak boleh diubah'); END"]
    try:
        with db() as c:
            for st in stmts:
                c.execute(st)
    except Exception as e:
        WARNINGS.append(f"Pengaman database (jurnal tidak bisa diubah) gagal dipasang: {type(e).__name__}. Aplikasi tetap menolak edit lewat tampilan.")


class _Res:
    def __init__(self, cur):
        self.cur = cur

    @property
    def lastrowid(self):
        return self.cur.lastrowid

    @staticmethod
    def _fix(r):
        if r is None or not PG:
            return r
        return {k: (int(v) if isinstance(v, Decimal) else v) for k, v in r.items()}

    def fetchone(self):
        return self._fix(self.cur.fetchone())

    def fetchall(self):
        return [self._fix(r) for r in self.cur.fetchall()]

    def __iter__(self):
        return iter(self.fetchall())


class _Conn:
    def __init__(self, raw):
        self.raw = raw

    def execute(self, sql, params=()):
        if PG:
            cur = self.raw.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
            cur.execute(sql.replace("?", "%s"), tuple(params))
        else:
            cur = self.raw.execute(sql, tuple(params))
        return _Res(cur)

    def executemany(self, sql, rows):
        for r in rows:
            self.execute(sql, r)


_pool = None


def _pg_conn():
    global _pool
    if _pool is None:
        _pool = psycopg2.pool.ThreadedConnectionPool(1, 5, DATABASE_URL, connect_timeout=20)
    for _ in range(3):  # Neon menutup koneksi yang menganggur, jadi koneksi usang dibuang
        raw = _pool.getconn()
        try:
            raw.cursor().execute("SELECT 1")
            raw.rollback()
            return raw
        except Exception:
            _pool.putconn(raw, close=True)
    return _pool.getconn()


@contextmanager
def db():
    if PG:
        raw = _pg_conn()
    else:
        raw = sqlite3.connect(DB)
        raw.row_factory = sqlite3.Row
    try:
        yield _Conn(raw)
        raw.commit()
    except Exception:
        raw.rollback()
        raise
    finally:
        if PG:
            _pool.putconn(raw)
        else:
            raw.close()


_inited = False


def init():
    global _inited
    if _inited:
        return
    with db() as c:
        for st in _schema():
            c.execute(st)
        if not c.execute("SELECT 1 AS x FROM accounts").fetchone():
            c.executemany("INSERT INTO accounts VALUES(?,?,?,?)", CODES)
            c.executemany("INSERT INTO settings VALUES(?,?)", [("counter", "0"), ("closed_until", "")])
    _triggers()
    _inited = True


def reset():
    global _inited
    if PG:
        with db() as c:
            c.execute("DROP TABLE IF EXISTS stock_moves, lines, closings, audit, journals, products, settings, accounts CASCADE")
    else:
        DB.unlink(missing_ok=True)
    _inited = False
    init()


def _audit(c, a, d):
    c.execute("INSERT INTO audit(ts,action,detail) VALUES(?,?,?)", (dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), a, d))


def _set(c, k):
    return c.execute("SELECT v FROM settings WHERE k=?", (k,)).fetchone()["v"]


def _next_no(c):
    if PG:  # atomik, aman bila dua orang posting bersamaan
        return int(c.execute("UPDATE settings SET v=CAST(CAST(v AS INTEGER)+1 AS TEXT) WHERE k='counter' RETURNING v").fetchone()["v"])
    n = int(_set(c, "counter")) + 1
    c.execute("UPDATE settings SET v=? WHERE k='counter'", (str(n),))
    return n


def _insert_id(c, sql, params):
    if PG:
        return c.execute(sql + " RETURNING id", params).fetchone()["id"]
    return c.execute(sql, params).lastrowid


def closed_until():
    with db() as c:
        return _set(c, "closed_until")


def _post(c, tgl, ket, ref, jenis, lines, stock=(), bypass=False):
    """lines = [(akun, debit, kredit)]. Semua pemeriksaan dilakukan sebelum data ditulis."""
    if not tgl:
        raise ValueError("Tanggal wajib diisi.")
    if not str(ket).strip():
        raise ValueError("Keterangan wajib diisi.")
    cu = _set(c, "closed_until")
    if not bypass and cu and tgl <= cu:
        raise ValueError(f"Periode sampai {cu} sudah ditutup. Pakai tanggal setelahnya.")
    lines = [(a, int(d or 0), int(k or 0)) for a, d, k in lines if a or d or k]
    if len(lines) < 2:
        raise ValueError("Jurnal minimal punya 2 baris.")
    for a, d, k in lines:
        if a not in ACC:
            raise ValueError("Setiap baris harus memilih akun yang valid.")
        if (d > 0) == (k > 0):
            raise ValueError("Setiap baris harus berisi debit atau kredit saja, tidak boleh kosong atau keduanya.")
    D, K = sum(x[1] for x in lines), sum(x[2] for x in lines)
    if D != K:
        raise ValueError(f"Tidak seimbang: debit {rp(D)}, kredit {rp(K)}, selisih {rp(abs(D - K))}.")
    no = f"JU-{_next_no(c):05d}"
    jid = _insert_id(c, "INSERT INTO journals(no,tgl,ket,ref,jenis,created_at) VALUES(?,?,?,?,?,?)",
                     (no, tgl, str(ket).strip(), ref or "", jenis, dt.datetime.now().isoformat()))
    c.executemany("INSERT INTO lines(journal_id,acc,debit,credit) VALUES(?,?,?,?)", [(jid, a, d, k) for a, d, k in lines])
    for pid, q in stock:
        c.execute("INSERT INTO stock_moves VALUES(?,?,?)", (jid, pid, q))
    _audit(c, "Posting", f"{no} {ket}")
    return jid, no


def post_manual(tgl, ket, ref, jenis, lines):
    with db() as c:
        return _post(c, tgl, ket, ref, jenis, lines)[1]


def reverse(jid, tgl):
    try:
        with db() as c:
            j = c.execute("SELECT * FROM journals WHERE id=?", (jid,)).fetchone()
            if not j or j["status"] != "Posted" or j["jenis"] == "closing":
                raise ValueError("Jurnal ini tidak bisa dibalik.")
            ls = c.execute("SELECT acc,debit,credit FROM lines WHERE journal_id=?", (jid,)).fetchall()
            for m in c.execute("SELECT product_id,qty FROM stock_moves WHERE journal_id=?", (jid,)).fetchall():
                c.execute("UPDATE products SET stock=stock+? WHERE id=?", (m["qty"], m["product_id"]))
            _, no = _post(c, tgl, f"Pembalik {j['no']}: {j['ket']}", j["ref"], "reversal",
                          [(l["acc"], l["credit"], l["debit"]) for l in ls])
            c.execute("UPDATE journals SET status='Reversed', rev_by=? WHERE id=?", (no, jid))
            _audit(c, "Balik jurnal", f"{j['no']} dibalik oleh {no}")
            return no
    except INTEGRITY:
        raise ValueError("Tidak bisa dibalik: stok produk akan menjadi minus.")


# ---------- Produk dan penjualan ----------
def products():
    with db() as c:
        return [dict(r) for r in c.execute("SELECT * FROM products ORDER BY name")]


def add_product(name, price, cost):
    name = (name or "").strip()
    if not name:
        raise ValueError("Nama produk wajib diisi.")
    if price < 1 or cost < 1:
        raise ValueError("Harga jual dan harga beli wajib diisi.")
    try:
        with db() as c:
            c.execute("INSERT INTO products(name,price,cost) VALUES(?,?,?)", (name, int(price), int(cost)))
            _audit(c, "Produk baru", name)
    except INTEGRITY:
        raise ValueError("Produk dengan nama itu sudah ada.")


def stock_in(pid, qty, cost, how, tgl):
    if qty < 1 or cost < 1:
        raise ValueError("Jumlah dan harga beli wajib diisi.")
    with db() as c:
        p = c.execute("SELECT * FROM products WHERE id=?", (pid,)).fetchone()
        if not p:
            raise ValueError("Produk tidak ditemukan.")
        tot = int(qty) * int(cost)
        _post(c, tgl, f"Beli stok {p['name']} x{qty}", "", "general",
              [("1-130", tot, 0), ("2-100" if how == "kredit" else "1-100", 0, tot)], stock=[(pid, -int(qty))])
        avg = round((p["stock"] * p["cost"] + tot) / (p["stock"] + qty))
        c.execute("UPDATE products SET stock=stock+?, cost=? WHERE id=?", (int(qty), avg, pid))


def _calc(c, items):
    need, prods = {}, {}
    for n, q in items:
        n, q = (n or "").strip(), int(q or 0)
        if not n and not q:
            continue
        p = c.execute("SELECT * FROM products WHERE lower(name)=lower(?)", (n,)).fetchone()
        if not p:
            raise ValueError(f"Produk “{n}” belum terdaftar. Daftarkan dulu di Produk dan Stok.")
        if q < 1:
            raise ValueError(f"Jumlah {p['name']} minimal 1.")
        need[p["id"]] = need.get(p["id"], 0) + q
        prods[p["id"]] = p
    if not need:
        raise ValueError("Isi minimal satu produk dan jumlahnya.")
    rows, omzet, cogs = [], 0, 0
    for pid, q in need.items():
        p = prods[pid]
        if q > p["stock"]:
            raise ValueError(f"Stok {p['name']} tidak cukup (sisa {p['stock']}, diminta {q}).")
        omzet += q * p["price"]
        cogs += q * p["cost"]
        rows.append(dict(pid=pid, produk=p["name"], jumlah=q, harga=p["price"], subtotal=q * p["price"]))
    return rows, omzet, cogs


def _sale_lines(omzet, cogs, paid):
    ls = [("1-100" if paid else "1-120", omzet, 0), ("4-100", 0, omzet)]
    if cogs > 0:
        ls += [("5-100", cogs, 0), ("1-130", 0, cogs)]
    return ls


def preview_sale(items, paid=True):
    with db() as c:
        rows, omzet, cogs = _calc(c, items)
    return rows, omzet, cogs, _sale_lines(omzet, cogs, paid)


def sell(items, paid, tgl, who=""):
    with db() as c:
        rows, omzet, cogs = _calc(c, items)
        names = ", ".join(f"{r['produk']} x{r['jumlah']}" for r in rows)
        _post(c, tgl, f"Penjualan{' ke ' + who if who else ''}: {names}", "", "general",
              _sale_lines(omzet, cogs, paid), stock=[(r["pid"], r["jumlah"]) for r in rows])
        for r in rows:
            c.execute("UPDATE products SET stock=stock-? WHERE id=?", (r["jumlah"], r["pid"]))
    return omzet


# ---------- Laporan ----------
def balances(to="", frm="", excl=()):
    q = "SELECT l.acc, SUM(l.debit) d, SUM(l.credit) k FROM lines l JOIN journals j ON j.id=l.journal_id WHERE 1=1"
    p = []
    if to:
        q += " AND j.tgl<=?"; p.append(to)
    if frm:
        q += " AND j.tgl>=?"; p.append(frm)
    for e in excl:
        q += " AND j.jenis<>?"; p.append(e)
    with db() as c:
        return {r["acc"]: (r["d"], r["k"]) for r in c.execute(q + " GROUP BY l.acc", p)}


def val(a, m):
    d, k = m.get(a["code"], (0, 0))
    return d - k if a["type"] in "AX" else k - d


def trial_balance(mode="adj", to=""):
    m = balances(to, "", {"unadj": ("adjusting", "closing"), "adj": ("closing",), "post": ()}[mode])
    rows = []
    for a in ACCS:
        d, k = m.get(a["code"], (0, 0))
        if d or k:
            n = d - k
            rows.append(dict(kode=a["code"], akun=a["name"], debit=max(n, 0), kredit=max(-n, 0)))
    return rows, sum(r["debit"] for r in rows), sum(r["kredit"] for r in rows)


def income_statement(frm="", to=""):
    m = balances(to, frm, ("closing",))
    out = {}
    for t in "RX":
        out[t] = [(a["code"], a["name"], val(a, m)) for a in ACCS if a["type"] == t and m.get(a["code"], (0, 0)) != (0, 0)]
    rev, exp = sum(x[2] for x in out["R"]), sum(x[2] for x in out["X"])
    return out["R"], out["X"], rev, exp


def balance_sheet(to=""):
    m = balances(to)
    g = {t: [(a["code"], a["name"], val(a, m)) for a in ACCS if a["type"] == t and m.get(a["code"], (0, 0)) != (0, 0)] for t in "ALE"}
    laba = sum(val(a, m) for a in ACCS if a["type"] == "R") - sum(val(a, m) for a in ACCS if a["type"] == "X")
    ta, tl, te = (sum(x[2] for x in g[t]) for t in "ALE")
    return g, laba, ta, tl, te + laba


def ledger(code, frm="", to=""):
    sign = 1 if ACC[code]["nb"] == "D" else -1
    opening = 0
    with db() as c:
        if frm:
            r = c.execute("SELECT COALESCE(SUM(l.debit-l.credit),0) s FROM lines l JOIN journals j ON j.id=l.journal_id WHERE l.acc=? AND j.tgl<?", (code, frm)).fetchone()
            opening = sign * r["s"]
        q = "SELECT j.tgl, j.no, j.ket, l.debit, l.credit AS kredit FROM lines l JOIN journals j ON j.id=l.journal_id WHERE l.acc=?"
        p = [code]
        if frm:
            q += " AND j.tgl>=?"; p.append(frm)
        if to:
            q += " AND j.tgl<=?"; p.append(to)
        rows = [dict(r) for r in c.execute(q + " ORDER BY j.tgl, j.id, l.id", p)]
    run = opening
    for r in rows:
        run += sign * (r["debit"] - r["kredit"])
        r["saldo"] = run
    return opening, rows, run


def journals(limit=200):
    with db() as c:
        js = [dict(r) for r in c.execute("SELECT * FROM journals ORDER BY tgl DESC, id DESC LIMIT ?", (limit,))]
        for j in js:
            j["lines"] = [dict(r) for r in c.execute("SELECT acc,debit,credit FROM lines WHERE journal_id=? ORDER BY id", (j["id"],))]
    return js


def audit_log(limit=200):
    with db() as c:
        return [dict(r) for r in c.execute("SELECT ts,action,detail FROM audit ORDER BY id DESC LIMIT ?", (limit,))]


def integrity():
    m = balances()
    D, K = sum(v[0] for v in m.values()), sum(v[1] for v in m.values())
    g, laba, ta, tl, tle = balance_sheet()
    with db() as c:
        bad = c.execute("SELECT COUNT(*) n FROM (SELECT journal_id FROM lines GROUP BY journal_id HAVING SUM(debit)<>SUM(credit)) t").fetchone()["n"]
    return [("Setiap jurnal seimbang", bad == 0, f"{bad} jurnal tidak seimbang"),
            ("Neraca saldo seimbang", D == K, f"debit {rp(D)}, kredit {rp(K)}"),
            ("Aset = Liabilitas + Ekuitas", ta == tl + tle, f"{rp(ta)} vs {rp(tl + tle)}")]


# ---------- Tutup buku ----------
def close_books(tgl):
    with db() as c:
        cu = _set(c, "closed_until")
        if not tgl or (cu and tgl <= cu):
            raise ValueError("Tanggal harus diisi dan setelah penutupan sebelumnya.")
        m = balances(tgl)
        lines = []
        for a in ACCS:
            if a["type"] in "RX":
                b = val(a, m)
                if b:
                    debit = (a["type"] == "R") == (b > 0)
                    lines.append((a["code"], abs(b) if debit else 0, 0 if debit else abs(b)))
        if not lines:
            raise ValueError("Tidak ada saldo pendapatan atau beban untuk ditutup.")
        ld, lk = sum(x[1] for x in lines), sum(x[2] for x in lines)
        lines.append(("3-300", 0, ld - lk) if ld > lk else ("3-300", lk - ld, 0))
        jid, no = _post(c, tgl, f"Jurnal penutup s.d. {tgl}", "", "closing", lines)
        c.execute("INSERT INTO closings(tgl,journal_id,prev) VALUES(?,?,?)", (tgl, jid, cu))
        c.execute("UPDATE settings SET v=? WHERE k='closed_until'", (tgl,))
        _audit(c, "Tutup buku", f"s.d. {tgl} ({no})")


def reopen(why):
    if not (why or "").strip():
        raise ValueError("Alasan wajib diisi.")
    with db() as c:
        cl = c.execute("SELECT * FROM closings ORDER BY id DESC LIMIT 1").fetchone()
        if not cl:
            raise ValueError("Belum ada periode yang ditutup.")
        j = c.execute("SELECT * FROM journals WHERE id=?", (cl["journal_id"],)).fetchone()
        ls = c.execute("SELECT acc,debit,credit FROM lines WHERE journal_id=?", (j["id"],)).fetchall()
        _, no = _post(c, cl["tgl"], f"Pembalik {j['no']} (buka periode): {why}", "", "closing",
                      [(l["acc"], l["credit"], l["debit"]) for l in ls], bypass=True)
        c.execute("UPDATE journals SET status='Reversed', rev_by=? WHERE id=?", (no, j["id"]))
        c.execute("UPDATE settings SET v=? WHERE k='closed_until'", (cl["prev"],))
        c.execute("DELETE FROM closings WHERE id=?", (cl["id"],))
        _audit(c, "Buka periode", f"{cl['tgl']}. Alasan: {why}")


def last_closing():
    with db() as c:
        r = c.execute("SELECT tgl FROM closings ORDER BY id DESC LIMIT 1").fetchone()
        return r["tgl"] if r else ""


# ---------- Contoh data ----------
def load_sample():
    reset()
    y = dt.date.today().year
    d = lambda n: f"{y}-11-{n:02d}"
    t = {x[0].split(" (")[0]: x for x in TPL}

    def man(dd, ket, name, amt):
        x = t[name]
        post_manual(d(dd), ket, "", x[3], [(x[1], amt, 0), (x[2], 0, amt)])

    man(1, "Setoran modal awal", "Setoran modal pemilik", 100000000)
    man(2, "Beli rak dan komputer", "Beli peralatan", 24000000)
    for n, p, cst, q in [("Choco Chip Cookies", 25000, 12000, 400), ("Red Velvet Cookies", 28000, 14000, 300), ("Brownies Box", 45000, 25000, 200)]:
        add_product(n, p, cst)
        stock_in([x for x in products() if x["name"] == n][0]["id"], q, cst, "kredit", d(3))
    sell([("Choco Chip Cookies", 60), ("Red Velvet Cookies", 40)], True, d(4))
    sell([("Choco Chip Cookies", 100), ("Brownies Box", 80)], False, d(5), "PT Maju")
    sell([("Choco Chip Cookies", 80), ("Red Velvet Cookies", 70), ("Brownies Box", 50)], True, d(6))
    sell([("Red Velvet Cookies", 100)], True, d(12))
    man(6, "Bayar sewa toko", "Bayar beban sewa", 5000000)
    man(8, "Pelunasan sebagian piutang PT Maju", "Terima pelunasan piutang", 4000000)
    man(9, "Bayar sebagian utang pemasok", "Bayar utang usaha", 5000000)
    man(10, "Gaji karyawan", "Bayar gaji", 2000000)
    man(11, "Listrik dan air", "Bayar listrik dan air", 500000)
    man(12, "Pendapatan jasa pesanan kue", "Pendapatan jasa tunai", 1500000)
    man(13, "Prive pemilik", "Prive pemilik", 1000000)
    man(15, "Penyusutan peralatan bulan ini", "Penyusutan peralatan", 400000)
    man(15, "Gaji masih harus dibayar", "Gaji masih harus dibayar", 1000000)


# ---------- Cadangan dan pemulihan ----------
TABLES = ["accounts", "settings", "products", "journals", "lines", "stock_moves", "closings", "audit"]
_BY_ID = ("products", "journals", "lines", "closings", "audit")


def backup_data():
    with db() as c:
        tb = {t: [dict(r) for r in c.execute(f"SELECT * FROM {t}" + (" ORDER BY id" if t in _BY_ID else ""))] for t in TABLES}
    return {"versi": 1, "dibuat": dt.datetime.now().isoformat(timespec="seconds"), "tabel": tb}


def backup_json():
    return json.dumps(backup_data(), ensure_ascii=False, indent=1).encode("utf-8")


def restore_json(raw):
    try:
        d = json.loads(raw)
        tb = d["tabel"]
        ok = d.get("versi") == 1 and all(t in tb for t in TABLES)
    except Exception:
        ok = False
    if not ok:
        raise ValueError("File cadangan tidak dikenali.")
    sums = {}
    for l in tb["lines"]:
        x = sums.setdefault(l["journal_id"], [0, 0]); x[0] += int(l["debit"]); x[1] += int(l["credit"])
    if any(a != b for a, b in sums.values()):
        raise ValueError("Cadangan ditolak: ada jurnal yang tidak seimbang. Data Anda tidak diubah.")
    reset()
    with db() as c:
        c.execute("DELETE FROM settings")
        for t in TABLES:
            if t == "accounts":
                continue
            for r in tb[t]:
                cols = list(r)
                c.execute(f"INSERT INTO {t}({','.join(cols)}) VALUES({','.join('?' * len(cols))})", [r[k] for k in cols])
        if PG:
            for t in _BY_ID:
                c.execute(f"SELECT setval(pg_get_serial_sequence('{t}','id'), COALESCE((SELECT MAX(id) FROM {t}),1), (SELECT MAX(id) FROM {t}) IS NOT NULL)")
        _audit(c, "Pulihkan cadangan", str(d.get("dibuat", "")))
