"""Pembukuan Switties Bakery (Streamlit). Jalankan: py -m streamlit run app.py"""
import datetime as dt
from pathlib import Path
import pandas as pd
import streamlit as st
import hmac
import os
for _k in ("DATABASE_URL", "APP_PASSWORD"):  # Secrets di hosting dibaca di sini
    try:
        if _k in st.secrets:
            os.environ.setdefault(_k, str(st.secrets[_k]))
    except Exception:
        pass
import akuntansi as ak
import ekspor

st.set_page_config(page_title="Pembukuan Switties Bakery", page_icon="🍪", layout="wide")
_pw = os.environ.get("APP_PASSWORD", "")
if _pw and not st.session_state.get("masuk"):
    st.title("Pembukuan Switties Bakery")
    _in = st.text_input("Kata sandi", type="password")
    if _in and hmac.compare_digest(_in.encode(), _pw.encode()):
        st.session_state["masuk"] = True
        st.rerun()
    elif _in:
        st.error("Kata sandi salah.")
    st.stop()
try:
    ak.init()
except Exception as _e:
    st.error(f"Tidak bisa terhubung ke database ({type(_e).__name__}). Periksa DATABASE_URL di Secrets lalu muat ulang halaman.")
    st.stop()
HERE = Path(__file__).parent
THEME = """[theme]
primaryColor = "#7a4524"
backgroundColor = "#f5e9d3"
secondaryBackgroundColor = "#fffaf0"
textColor = "#3a2214"
font = "sans serif"
"""
_cfg = HERE / ".streamlit" / "config.toml"
if not _cfg.exists():  # folder tersembunyi ini sering tidak ikut tersalin, jadi dibuat otomatis
    _cfg.parent.mkdir(exist_ok=True)
    _cfg.write_text(THEME)
st.markdown("""<style>.stApp{background:#f5e9d3;color:#3a2214}[data-testid=stSidebar]{background:#fffaf0}h1,h2,h3{color:#7a4524}.stButton>button[kind=primary]{border-radius:999px}
[data-testid=stMetric]{background:#fffaf0;border:1px solid #e2cfae;border-radius:14px;padding:10px 14px}</style>""", unsafe_allow_html=True)

PAGES = ["Catat Penjualan", "Produk dan Stok", "Ringkasan", "Jurnal Manual", "Jurnal Umum", "Buku Besar",
         "Neraca Saldo", "Laba Rugi", "Neraca", "Tutup Buku", "Jejak Audit"]
with st.sidebar:
    if (HERE / "logo.png").exists():
        st.image(str(HERE / "logo.png"))
    page = st.radio("Menu", PAGES, label_visibility="collapsed")
    st.caption("Perlakuan pajak dan standar pelaporan perlu diverifikasi akuntan atau konsultan pajak.")
    st.caption(f"Database: {ak.BACKEND}")
    for _w in ak.WARNINGS:
        st.warning(_w)

st.title(page)
if "flash" in st.session_state:
    kind, msg = st.session_state.pop("flash")
    (st.success if kind == "ok" else st.error)(msg)


def flash(kind, msg):
    st.session_state["flash"] = (kind, msg)
    st.rerun()


def unduh(nama, sheets):
    st.download_button("Unduh Excel", ekspor.xlsx(sheets), file_name=f"{nama}_{dt.date.today()}.xlsx", mime=ekspor.XLSX_MIME)


def iso(d):
    return d.isoformat() if d else ""


def table(rows, cols=None, money=()):
    df = pd.DataFrame(rows)
    if cols:
        df = df[cols]
    for m in money:
        df[m] = df[m].map(lambda v: ak.rp(v) if v else "")
    st.dataframe(df, hide_index=True)


def journal_lines(ls):
    return [dict(Akun=f"{l['acc']} {ak.ACC[l['acc']]['name']}", Debit=ak.rp(l["debit"]) if l["debit"] else "",
                 Kredit=ak.rp(l["credit"]) if l["credit"] else "") for l in ls]


if page == "Catat Penjualan":
    prods = ak.products()
    if not prods:
        st.warning("Belum ada produk. Daftarkan di menu Produk dan Stok, atau muat contoh data di menu Ringkasan.")
    st.caption("Pilih produk dan isi jumlahnya. Jurnal, buku besar, dan laporan dibuat otomatis.")
    n = st.session_state.setdefault("sale_n", 0)
    edited = st.data_editor(pd.DataFrame({"Produk": pd.Series([], dtype="str"), "Jumlah": pd.Series([], dtype="int")}),
        num_rows="dynamic", key=f"sale{n}", column_config={
            "Produk": st.column_config.SelectboxColumn(options=[p["name"] for p in prods], required=True),
            "Jumlah": st.column_config.NumberColumn(min_value=1, step=1, format="%d", required=True)})
    c1, c2, c3 = st.columns(3)
    tgl = c1.date_input("Tanggal", dt.date.today())
    who = c2.text_input("Nama pembeli (boleh kosong)")
    paid = c3.radio("Pembayaran", ["Sudah dibayar", "Belum dibayar (tagihan)"]) == "Sudah dibayar"
    items = [(r["Produk"], r["Jumlah"]) for _, r in edited.iterrows() if pd.notna(r["Produk"]) and pd.notna(r["Jumlah"])]
    try:
        rows, omzet, cogs, ls = ak.preview_sale(items, paid)
        table(rows, ["produk", "jumlah", "harga", "subtotal"], money=("harga", "subtotal"))
        st.write(f"**Total tagihan: Rp {ak.rp(omzet)}**. Perkiraan laba kotor Rp {ak.rp(omzet - cogs)}. "
                 + ("Uang masuk ke Kas." if paid else "Dicatat sebagai piutang."))
        with st.expander("Lihat catatan akuntansi otomatis"):
            st.table(journal_lines([dict(acc=a, debit=d, credit=k) for a, d, k in ls]))
        ok = True
    except ValueError as e:
        st.info(str(e)); ok = False
    if st.button("Simpan penjualan", type="primary", disabled=not ok):
        try:
            total = ak.sell(items, paid, iso(tgl), who.strip())
            st.session_state["sale_n"] = n + 1
            flash("ok", f"Penjualan Rp {ak.rp(total)} tersimpan dan sudah masuk ke jurnal.")
        except ValueError as e:
            st.error(str(e))

elif page == "Produk dan Stok":
    with st.form("newp", clear_on_submit=True):
        st.subheader("Daftarkan produk baru")
        a, b, c = st.columns([2, 1, 1])
        name = a.text_input("Nama produk")
        price = b.number_input("Harga jual (Rp)", 0, step=1000)
        cost = c.number_input("Harga beli per satuan (Rp)", 0, step=1000)
        if st.form_submit_button("Tambah produk"):
            try:
                ak.add_product(name, price, cost); flash("ok", "Produk ditambahkan. Silakan isi stoknya.")
            except ValueError as e:
                st.error(str(e))
    prods = ak.products()
    if prods:
        st.subheader("Tambah stok (tercatat otomatis sebagai pembelian)")
        a, b, c, d = st.columns(4)
        sel = a.selectbox("Produk", prods, format_func=lambda p: p["name"])
        qty = b.number_input("Jumlah", 0, step=1)
        cst = c.number_input("Harga beli per satuan", 0, value=int(sel["cost"]), step=1000, key=f"c{sel['id']}")
        how = d.radio("Bayar", ["tunai", "kredit"], format_func=lambda x: "Tunai" if x == "tunai" else "Utang ke pemasok")
        if st.button("Tambah stok", type="primary"):
            try:
                ak.stock_in(sel["id"], qty, cst, how, dt.date.today().isoformat()); flash("ok", "Stok bertambah dan pembelian tercatat.")
            except ValueError as e:
                st.error(str(e))
        st.subheader("Daftar produk")
        table(prods, ["name", "stock", "price", "cost"], money=("price", "cost"))
        st.caption("Harga beli dirata-ratakan setiap ada stok masuk.")

elif page == "Ringkasan":
    m, mp = ak.balances(), ak.balances("", "", ("closing",))
    v = lambda c, mm=m: ak.val(ak.ACC[c], mm)
    rev = sum(ak.val(a, mp) for a in ak.ACCS if a["type"] == "R"); exp = sum(ak.val(a, mp) for a in ak.ACCS if a["type"] == "X")
    cols = st.columns(6)
    for col, (k, x) in zip(cols, [("Kas dan bank", v("1-100") + v("1-110")), ("Piutang", v("1-120")), ("Utang usaha", v("2-100")),
                                  ("Pendapatan", rev), ("Beban", exp), ("Laba bersih", rev - exp)]):
        col.metric(k, ak.rp(x))
    st.subheader("Pemeriksaan integritas")
    for name, ok, d in ak.integrity():
        (st.success if ok else st.error)(f"{name}. {d}")
    st.caption(f"Periode ditutup sampai: {ak.closed_until() or 'belum ada'}")
    st.subheader("Unduh semua laporan")
    unduh("laporan-lengkap", ekspor.semua())
    st.subheader("Cadangan data")
    st.download_button("Unduh cadangan (JSON)", ak.backup_json(), file_name=f"cadangan-switties-{dt.date.today()}.json", mime="application/json")
    st.caption("Simpan file ini di tempat aman. Paket gratis tidak punya cadangan otomatis, jadi unduh rutin, misalnya tiap minggu.")
    with st.expander("Pulihkan dari cadangan"):
        up = st.file_uploader("Pilih file cadangan (.json)", type="json")
        if up and st.checkbox("Saya paham data sekarang akan diganti seluruhnya") and st.button("Pulihkan"):
            try:
                ak.restore_json(up.getvalue()); flash("ok", "Data dipulihkan dari cadangan.")
            except ValueError as e:
                st.error(str(e))
    st.subheader("Mulai")
    st.write("Daftarkan produk, isi stok, lalu catat penjualan. Biaya lain dan penyesuaian lewat Jurnal Manual.")
    if st.button("Muat contoh data (mengganti semua data)"):
        ak.load_sample(); flash("ok", "Contoh data dimuat.")
    with st.expander("Hapus semua data"):
        if st.checkbox("Saya yakin ingin menghapus semuanya") and st.button("Hapus semua data"):
            ak.reset(); flash("ok", "Semua data dihapus.")

elif page == "Jurnal Manual":
    st.caption("Untuk biaya, pelunasan, dan penyesuaian. Pilih templat atau isi jurnal bebas.")
    names = ["(jurnal bebas)"] + [t[0] for t in ak.TPL]
    a, b, c = st.columns(3)
    tp = a.selectbox("Templat", names)
    amt = b.number_input("Nominal (Rp)", 0, step=1000)
    tgl = c.date_input("Tanggal", dt.date.today())
    x = next((t for t in ak.TPL if t[0] == tp), None)
    ket = st.text_input("Keterangan", value=tp.split(" (")[0] if x else "")
    ref = st.text_input("No. dokumen (opsional)")
    opts = [f"{a['code']} {a['name']}" for a in ak.ACCS]
    lab = lambda code: f"{code} {ak.ACC[code]['name']}"
    base = pd.DataFrame([{"Akun": lab(x[1]), "Debit": amt, "Kredit": 0}, {"Akun": lab(x[2]), "Debit": 0, "Kredit": amt}] if x
                        else [{"Akun": None, "Debit": 0, "Kredit": 0}] * 2)
    ed = st.data_editor(base, num_rows="dynamic", key=f"man-{tp}-{amt}", column_config={
        "Akun": st.column_config.SelectboxColumn(options=opts), "Debit": st.column_config.NumberColumn(min_value=0, step=1, format="%d"),
        "Kredit": st.column_config.NumberColumn(min_value=0, step=1, format="%d")})
    lines = [((r["Akun"] or "").split(" ")[0], int(r["Debit"] or 0), int(r["Kredit"] or 0)) for _, r in ed.iterrows()]
    D, K = sum(l[1] for l in lines), sum(l[2] for l in lines)
    (st.success if D == K and D > 0 else st.warning)(f"Debit {ak.rp(D)} · Kredit {ak.rp(K)}")
    if st.button("Posting jurnal", type="primary"):
        try:
            no = ak.post_manual(iso(tgl), ket, ref, x[3] if x else "general", lines); flash("ok", f"Terposting sebagai {no}.")
        except ValueError as e:
            st.error(str(e))

elif page == "Jurnal Umum":
    js = ak.journals()
    if not js:
        st.info("Belum ada jurnal.")
    else:
        unduh("jurnal", {"Jurnal": ekspor.jurnal()})
    for j in js:
        tag = f"Dibalik oleh {j['rev_by']}" if j["status"] == "Reversed" else j["status"]
        with st.expander(f"{j['no']} · {j['tgl']} · {ak.JENIS[j['jenis']]} · {tag} · {j['ket']}"):
            st.table(journal_lines(j["lines"]))
            if j["status"] == "Posted" and j["jenis"] != "closing":
                c1, c2 = st.columns([1, 3])
                rd = c1.date_input("Tanggal pembalik", dt.date.today(), key=f"rd{j['id']}")
                if c2.button("Balik jurnal", key=f"rb{j['id']}"):
                    try:
                        no = ak.reverse(j["id"], iso(rd)); flash("ok", f"{j['no']} dibalik oleh {no}.")
                    except ValueError as e:
                        st.error(str(e))

elif page == "Buku Besar":
    code = st.selectbox("Akun", [a["code"] for a in ak.ACCS], format_func=lambda c: f"{c} {ak.ACC[c]['name']}")
    a, b = st.columns(2)
    frm, to = iso(a.date_input("Dari", None)), iso(b.date_input("Sampai", None))
    op, rows, end = ak.ledger(code, frm, to)
    st.caption(f"Saldo normal: {'Debit' if ak.ACC[code]['nb'] == 'D' else 'Kredit'}. Saldo awal: {ak.rp(op)}")
    if rows:
        table(rows, ["tgl", "no", "ket", "debit", "kredit", "saldo"], money=("debit", "kredit", "saldo"))
    else:
        st.info("Tidak ada mutasi pada filter ini.")
    st.metric("Saldo akhir", ak.rp(end))
    unduh(f"buku-besar-{code}", {"Buku Besar": ekspor.buku_besar(code, frm, to)})

elif page == "Neraca Saldo":
    a, b = st.columns(2)
    mode = a.selectbox("Versi", ["unadj", "adj", "post"], index=1, format_func={"unadj": "Sebelum penyesuaian", "adj": "Setelah penyesuaian", "post": "Setelah penutupan"}.get)
    to = iso(b.date_input("Per tanggal", None))
    rows, D, K = ak.trial_balance(mode, to)
    if rows:
        table(rows, money=("debit", "kredit"))
    (st.success if D == K else st.error)(f"Total debit {ak.rp(D)} · kredit {ak.rp(K)}. " + ("Seimbang." if D == K else "Tidak seimbang."))
    unduh("neraca-saldo", {"Neraca Saldo": ekspor.neraca_saldo(mode, to)})

elif page == "Laba Rugi":
    a, b = st.columns(2)
    frm, to = iso(a.date_input("Dari", None)), iso(b.date_input("Sampai", None))
    R, X, rev, exp = ak.income_statement(frm, to)
    st.subheader("Pendapatan"); table([dict(akun=f"{c} {n}", jumlah=ak.rp(v)) for c, n, v in R] or [dict(akun="-", jumlah="")])
    st.subheader("Beban"); table([dict(akun=f"{c} {n}", jumlah=ak.rp(v)) for c, n, v in X] or [dict(akun="-", jumlah="")])
    c1, c2, c3 = st.columns(3)
    c1.metric("Total pendapatan", ak.rp(rev)); c2.metric("Total beban", ak.rp(exp)); c3.metric("Laba bersih" if rev >= exp else "Rugi bersih", ak.rp(rev - exp))
    st.caption("Jurnal penutup tidak dihitung di laporan ini.")
    unduh("laba-rugi", {"Laba Rugi": ekspor.laba_rugi(frm, to)})

elif page == "Neraca":
    to = iso(st.date_input("Per tanggal", None))
    g, laba, ta, tl, te = ak.balance_sheet(to)
    for t, title in [("A", "Aset"), ("L", "Liabilitas"), ("E", "Ekuitas")]:
        st.subheader(title)
        rows = [dict(akun=f"{c} {n}", jumlah=ak.rp(v)) for c, n, v in g[t]]
        if t == "E":
            rows.append(dict(akun="Laba berjalan (belum ditutup)", jumlah=ak.rp(laba)))
        table(rows or [dict(akun="-", jumlah="")])
    c1, c2, c3 = st.columns(3)
    c1.metric("Total aset", ak.rp(ta)); c2.metric("Total liabilitas", ak.rp(tl)); c3.metric("Total ekuitas", ak.rp(te))
    (st.success if ta == tl + te else st.error)("Aset = Liabilitas + Ekuitas" if ta == tl + te else f"Tidak seimbang, selisih {ak.rp(abs(ta - tl - te))}")
    unduh("neraca", {"Neraca": ekspor.neraca(to)})

elif page == "Tutup Buku":
    st.write(f"Terkunci sampai: **{ak.closed_until() or 'belum ada'}**")
    st.caption("Saldo pendapatan dan beban dipindahkan ke Laba Ditahan. Pastikan jurnal penyesuaian sudah diposting.")
    d = st.date_input("Tutup sampai tanggal", dt.date.today())
    if st.button("Buat jurnal penutup dan kunci", type="primary"):
        try:
            ak.close_books(iso(d)); flash("ok", f"Periode ditutup sampai {d}.")
        except ValueError as e:
            st.error(str(e))
    st.subheader("Buka kembali periode terakhir")
    why = st.text_input("Alasan (wajib)")
    if st.button("Buka kembali", disabled=not ak.last_closing()):
        try:
            ak.reopen(why); flash("ok", "Periode dibuka kembali.")
        except ValueError as e:
            st.error(str(e))

else:
    rows = ak.audit_log()
    table(rows) if rows else st.info("Belum ada aktivitas.")
