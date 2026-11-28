"""Ekspor laporan ke file Excel (.xlsx) tanpa perlu memasang library tambahan."""
import io
import zipfile
from xml.sax.saxutils import escape

import akuntansi as ak

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
RNS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
STYLES = (HEAD + f'<styleSheet xmlns="{NS}"><fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>'
          '<font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
          '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
          '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
          '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
          '<cellXfs count="4"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
          '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
          '<xf numFmtId="3" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
          '<xf numFmtId="3" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1" applyNumberFormat="1"/></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')


class B(list):
    """Baris yang dicetak tebal (judul kolom atau total)."""


def _col(i):
    s, i = "", i + 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def _sheet_xml(rows):
    widths = {}
    body = []
    for r, row in enumerate(rows, 1):
        bold = isinstance(row, B)
        cells = []
        for c, v in enumerate(row):
            if v is None or v == "":
                continue
            ref = f"{_col(c)}{r}"
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                cells.append(f'<c r="{ref}" s="{3 if bold else 2}"><v>{v}</v></c>')
                n = len(f"{v:,}")
            else:
                cells.append(f'<c r="{ref}" t="inlineStr" s="{1 if bold else 0}"><is><t xml:space="preserve">{escape(str(v))}</t></is></c>')
                n = len(str(v))
            widths[c] = max(widths.get(c, 0), n)
        body.append(f'<row r="{r}">{"".join(cells)}</row>')
    cols = "".join(f'<col min="{c + 1}" max="{c + 1}" width="{min(max(w + 2, 10), 55)}" customWidth="1"/>' for c, w in sorted(widths.items()))
    return HEAD + f'<worksheet xmlns="{NS}">' + (f"<cols>{cols}</cols>" if cols else "") + f'<sheetData>{"".join(body)}</sheetData></worksheet>'


def xlsx(sheets):
    """sheets = {nama_sheet: [baris, ...]} -> isi file .xlsx (bytes)."""
    names = [n[:31].translate(str.maketrans("", "", "[]:*?/\\")) or "Sheet" for n in sheets]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", HEAD + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                   '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
                   + "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>' for i in range(1, len(names) + 1))
                   + "</Types>")
        z.writestr("_rels/.rels", HEAD + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        z.writestr("xl/workbook.xml", HEAD + f'<workbook xmlns="{NS}" xmlns:r="{RNS}"><sheets>'
                   + "".join(f'<sheet name="{escape(n)}" sheetId="{i}" r:id="rId{i}"/>' for i, n in enumerate(names, 1)) + "</sheets></workbook>")
        z.writestr("xl/_rels/workbook.xml.rels", HEAD + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   + "".join(f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in range(1, len(names) + 1))
                   + f'<Relationship Id="rId{len(names) + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>')
        z.writestr("xl/styles.xml", STYLES)
        for i, rows in enumerate(sheets.values(), 1):
            z.writestr(f"xl/worksheets/sheet{i}.xml", _sheet_xml(rows))
    return buf.getvalue()


# ---------- Isi tiap laporan ----------
def jurnal():
    rows = [B(["No", "Tanggal", "Jenis", "Status", "Keterangan", "Akun", "Nama akun", "Debit", "Kredit"])]
    for j in reversed(ak.journals(1000000)):
        for l in j["lines"]:
            rows.append([j["no"], j["tgl"], ak.JENIS[j["jenis"]], j["status"], j["ket"], l["acc"], ak.ACC[l["acc"]]["name"], l["debit"] or "", l["credit"] or ""])
    return rows


def neraca_saldo(mode="adj", to=""):
    r, D, K = ak.trial_balance(mode, to)
    return [B(["Kode", "Akun", "Debit", "Kredit"])] + [[x["kode"], x["akun"], x["debit"] or "", x["kredit"] or ""] for x in r] + [B(["", "Total", D, K])]


def laba_rugi(frm="", to=""):
    R, X, rev, exp = ak.income_statement(frm, to)
    rows = [B(["Laporan Laba Rugi", ""]), B(["Pendapatan", ""])] + [[f"{c} {n}", v] for c, n, v in R]
    rows += [B(["Total pendapatan", rev]), B(["Beban", ""])] + [[f"{c} {n}", v] for c, n, v in X]
    return rows + [B(["Total beban", exp]), B(["Laba bersih" if rev >= exp else "Rugi bersih", rev - exp])]


def neraca(to=""):
    g, laba, ta, tl, te = ak.balance_sheet(to)
    rows = [B(["Neraca", ""])]
    for t, title, tot in [("A", "Aset", ta), ("L", "Liabilitas", tl), ("E", "Ekuitas", te)]:
        rows.append(B([title, ""]))
        rows += [[f"{c} {n}", v] for c, n, v in g[t]]
        if t == "E":
            rows.append(["Laba berjalan (belum ditutup)", laba])
        rows.append(B([f"Total {title.lower()}", tot]))
    return rows


def buku_besar(code, frm="", to=""):
    op, r, end = ak.ledger(code, frm, to)
    rows = [B([f"{code} {ak.ACC[code]['name']}"]), B(["Tanggal", "Jurnal", "Keterangan", "Debit", "Kredit", "Saldo"]), ["", "", "Saldo awal", "", "", op]]
    rows += [[x["tgl"], x["no"], x["ket"], x["debit"] or "", x["kredit"] or "", x["saldo"]] for x in r]
    return rows + [B(["", "", "Saldo akhir", "", "", end])]


def semua():
    return {"Jurnal": jurnal(), "Neraca Saldo": neraca_saldo(), "Laba Rugi": laba_rugi(), "Neraca": neraca()}
