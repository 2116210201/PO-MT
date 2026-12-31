"""Điền đơn hàng vào file Excel mẫu.

Sửa thẳng XML trong file xlsx để giữ định dạng, công thức, hình ảnh, và để không
phải nạp sheet ĐỔI (hàng trăm MB vì định dạng tới dòng 1.048.576) vào RAM.
"""
import io
import posixpath
import re
import unicodedata
import zipfile

import openpyxl
from lxml import etree
from openpyxl.formula.translate import Translator
from openpyxl.utils import column_index_from_string as col_idx
from openpyxl.utils import get_column_letter as col_letter

NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
RNS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
q = lambda tag: f"{{{NS}}}{tag}"
FIRST = 9
QTY_COLS = [col_letter(i) for i in range(col_idx("G"), col_idx("AG") + 1)]


def norm(v):
    return re.sub(r"\.0$", "", str(v or "").strip()).upper()


def plain(text):
    """Bỏ dấu, ký hiệu: để so tên đường."""
    text = str(text or "").upper().replace("Đ", "D")
    text = "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c))
    return f" {' '.join(re.findall(r'[A-Z0-9]+', text))} "


def load_stores(data):
    """MCL: tra theo mã cửa hàng; chuỗi không có mã thì tra theo số nhà + tên đường."""
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    codes, rows = {}, []
    for r in wb["MCL"].iter_rows(min_row=4, max_col=10, values_only=True):
        r = list(r) + [None] * (10 - len(r))
        erp, name, number, street, chain, code = r[2], r[3], r[4], r[5], r[8], r[9]
        if not (erp and chain):
            continue
        chain = norm(chain).replace("+", "").replace(" ", "")
        entry = (str(erp).strip(), name)
        if norm(code) not in ("", "0", "NONE"):
            codes.setdefault((chain, norm(code)), entry)
        rows.append((chain, entry, number, street, name))
    wb.close()
    return codes, rows


def find_store(stores, o):
    codes, rows = stores
    hit = codes.get((o.chain, norm(o.store)))
    if hit:
        return hit
    if o.chain == "AEON" and o.store == "8001":          # kho tổng
        only = [r[1] for r in rows if r[0] == "AEON"]
        return only[0] if len(only) == 1 else None
    if o.chain not in ("SATRAFOOD", "COOPSMILE", "COOPCHEERS", "COOPFOOD", "3SACH", "SIBA"):
        return None
    where, found = plain(o.address), set()
    for chain, entry, number, street, name in rows:
        if chain != o.chain:
            continue
        # tên trong MCL sau chữ chỉ hệ thống, vd "177 - SATRAFOODS HẢI THƯỢNG LÃN ÔNG"
        tail = re.split(r" (?:SATRAFOODS?|CHEERS|COOPSMILE|OPSMILE|3SACH) ", plain(name))[-1]
        head = re.match(r" (\d+(?: \d+)?) ", plain(name))
        numbers = [plain(number), head[0] if head else ""]
        streets = [plain(street), tail]
        if any(s.strip() and len(s) > 7 and s in where for s in streets) and \
                any(n.strip() and n in where for n in numbers):
            found.add(entry)
        elif len(tail) > 9 and tail in where:            # vd "416 DUONG QUANG HAM", "TRESOR"
            found.add(entry)
    return found.pop() if len(found) == 1 else None


def product_columns(data):
    """Mã TP ở dòng 7 sheet BÁN -> chữ cái cột."""
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True)
    row = next(wb["BÁN"].iter_rows(min_row=7, max_row=7, values_only=True))
    wb.close()
    out = {}
    for i, v in enumerate(row, 1):
        if str(v or "").startswith("TP"):
            out.setdefault(str(v).strip(), col_letter(i))
    return out


def sheet_paths(z):
    wb = etree.fromstring(z.read("xl/workbook.xml"))
    rels = etree.fromstring(z.read("xl/_rels/workbook.xml.rels"))
    target = {r.get("Id"): r.get("Target") for r in rels}
    out = {}
    for s in wb.iter(q("sheet")):
        t = target[s.get(f"{{{RNS}}}id")]
        out[s.get("name")] = t.lstrip("/") if t.startswith("/") else posixpath.join("xl", t)
    return out


def trim_sheet(stream, keep=300):
    """Bỏ các dòng trống (chỉ có định dạng) sau dòng `keep`, đọc theo khối."""
    out, buf, body = io.BytesIO(), b"", False
    while True:
        chunk = stream.read(1 << 20)
        buf += chunk
        if not body:
            i = buf.find(b"<sheetData>")
            if i < 0:
                if chunk:
                    continue
                return buf
            out.write(buf[: i + 11])
            buf, body = buf[i + 11:], True
        pos = 0
        while buf.startswith(b"<row ", pos):
            gt = buf.find(b">", pos)
            if gt < 0:
                break
            if buf[gt - 1:gt] == b"/":
                end = gt + 1
            else:
                end = buf.find(b"</row>", gt)
                if end < 0:
                    break
                end += 6
            row = buf[pos:end]
            r = int(re.search(rb' r="(\d+)"', row[: gt - pos + 1])[1])
            if r <= keep or re.search(rb"<(v|f|is)[ >/]", row):
                out.write(row)
            pos = end
        buf = buf[pos:]
        if not chunk:
            out.write(buf)
            return out.getvalue()


class Sheet:
    def __init__(self, xml):
        self.root = etree.fromstring(xml, etree.XMLParser(huge_tree=True))
        self.data = self.root.find(q("sheetData"))
        self.rows = {int(r.get("r")): r for r in self.data.findall(q("row"))}
        self._unshare()

    def _unshare(self):
        """Đổi công thức dùng chung thành công thức riêng từng ô."""
        masters = {}
        for f in self.data.iter(q("f")):
            if f.get("t") == "shared" and f.text:
                masters[f.get("si")] = (f.text, f.getparent().get("r"))
        for f in list(self.data.iter(q("f"))):
            if f.get("t") == "shared":
                text, origin = masters[f.get("si")]
                here = f.getparent().get("r")
                f.text = Translator("=" + text, origin=origin).translate_formula(here)[1:]
                for a in ("t", "si", "ref"):
                    f.attrib.pop(a, None)

    def cell(self, col, row):
        r = self.rows.get(row)
        if r is None:
            r = etree.Element(q("row"), r=str(row))
            after = [n for n in self.rows if n < row]
            if after:
                self.rows[max(after)].addnext(r)
            else:
                self.data.insert(0, r)
            self.rows[row] = r
        ref, n = f"{col}{row}", col_idx(col)
        for c in r.findall(q("c")):
            k = col_idx(re.match(r"[A-Z]+", c.get("r"))[0])
            if k == n:
                return c
            if k > n:
                new = etree.Element(q("c"), r=ref)
                c.addprevious(new)
                return new
        return etree.SubElement(r, q("c"), r=ref)

    def set(self, col, row, value=None, formula=None):
        c = self.cell(col, row)
        for child in list(c):
            c.remove(child)
        c.attrib.pop("t", None)
        if formula:
            etree.SubElement(c, q("f")).text = formula
        elif isinstance(value, str):
            c.set("t", "inlineStr")
            etree.SubElement(etree.SubElement(c, q("is")), q("t")).text = value
        elif value is not None:
            etree.SubElement(c, q("v")).text = str(value)

    def clone_row(self, src, dst):
        new = etree.fromstring(etree.tostring(self.rows[src]))
        new.set("r", str(dst))
        for c in new.findall(q("c")):
            old = c.get("r")
            here = re.match(r"[A-Z]+", old)[0] + str(dst)
            c.set("r", here)
            f = c.find(q("f"))
            if f is not None and f.text:
                f.text = Translator("=" + f.text, origin=old).translate_formula(here)[1:]
                if f.get("ref"):
                    f.set("ref", here)
        self.rows[dst - 1].addnext(new)
        self.rows[dst] = new

    def replace_in_formulas(self, pattern, repl):
        for f in self.data.iter(q("f")):
            if f.text:
                f.text = re.sub(pattern, repl, f.text)

    def xml(self):
        for c in self.data.iter(q("c")):        # bỏ giá trị cũ để Excel tính lại
            if c.find(q("f")) is not None:
                v = c.find(q("v"))
                if v is not None:
                    c.remove(v)
                c.attrib.pop("t", None)
        for r in self.rows.values():
            r.attrib.pop("hidden", None)
        return etree.tostring(self.root, xml_declaration=True, encoding="UTF-8", standalone=True)


def fill(template: bytes, orders, stores):
    """Trả về (bytes file Excel, bảng kết quả từng PO)."""
    z = zipfile.ZipFile(io.BytesIO(template))
    paths = sheet_paths(z)
    for need in ("BÁN", "ĐỔI", "TỔNG HỢP", "MCL"):
        if need not in paths:
            raise ValueError(f"File mẫu thiếu sheet '{need}'")

    columns = product_columns(template)
    ban = Sheet(z.read(paths["BÁN"]))
    total = ban.cell("G", 8).find(q("f"))
    last = int(re.search(r":G(\d+)", total.text)[1])     # SUBTOTAL(109,G9:G59)
    old_last, need = last, FIRST + len(orders) - 1
    if need > last:
        for r in range(last + 1, need + 1):
            ban.clone_row(last, r)
        last = need
    extend = lambda prefix: (rf"({prefix}:\$?[A-Z]+\$?){old_last}\b", rf"\g<1>{last}")
    if last != old_last:
        ban.replace_in_formulas(*extend(""))

    result, codes = [], []
    for i, r in enumerate(range(FIRST, last + 1)):
        for col in ["C", "F", *QTY_COLS, "AL", "AM", "AN"]:
            ban.set(col, r)
        if i >= len(orders):
            continue
        o = orders[i]
        hit = find_store(stores, o)
        if hit:
            ban.set("C", r, hit[0])
            codes.append(hit[0])
        else:
            ban.set("D", r, f"CHƯA CÓ TRONG MCL: {o.chain} {o.store}")
            ban.set("AH", r, o.chain)
        for code, qty in o.items.items():
            if code not in columns:
                raise ValueError(f"Sheet BÁN không có cột mã {code} ở dòng 7")
            ban.set(columns[code], r, qty)
        ban.set("AL", r, o.po)
        if o.stated_total is not None:
            ban.set("AN", r, int(o.stated_total))
        ban.set("AM", r, formula=f'IF(AN{r}="","Không tìm thấy",ABS(AN{r}-AI{r})<=50)')
        result.append({"Dòng": r, "Hệ thống": o.chain, "Số PO": o.po, "Mã CH": o.store,
                       "Mã ERP": hit[0] if hit else "CHƯA CÓ",
                       "Siêu thị": hit[1] if hit else "", **o.items,
                       "Tiền trên PO": o.stated_total})

    th = Sheet(z.read(paths["TỔNG HỢP"]))
    if last != old_last:
        th.replace_in_formulas(*extend(r"BÁN!\$?[A-Z]+\$?\d+"))
    unique = list(dict.fromkeys(codes))
    th_last = max(n for n in th.rows if th.cell("C", n).find(q("f")) is not None)
    if len(unique) > th_last - FIRST + 1:
        raise ValueError(f"Sheet TỔNG HỢP chỉ đủ {th_last - FIRST + 1} siêu thị")
    for i, r in enumerate(range(FIRST, th_last + 1)):
        th.set("B", r, unique[i] if i < len(unique) else None)

    with z.open(paths["ĐỔI"]) as s:
        doi = Sheet(trim_sheet(s))
    for r in [n for n in doi.rows if n >= FIRST]:       # xóa hàng đổi của đợt cũ
        for col in ["B", "E", "F", *QTY_COLS[:-1]]:
            c = doi.cell(col, r)
            if c.find(q("f")) is None and len(c):
                doi.set(col, r)

    new = {paths["BÁN"]: ban.xml(), paths["TỔNG HỢP"]: th.xml(), paths["ĐỔI"]: doi.xml()}
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zo:
        for item in z.infolist():
            name = item.filename
            if name == "xl/calcChain.xml":
                continue
            data = new.get(name) or z.read(name)
            if name in ("[Content_Types].xml", "xl/_rels/workbook.xml.rels"):
                data = re.sub(rb"<(Override|Relationship) [^>]*calcChain[^>]*/>", b"", data)
            if name == "xl/workbook.xml":
                data = re.sub(rb"<calcPr ", b'<calcPr fullCalcOnLoad="1" ', data, count=1)
            zo.writestr(name, data)
    return out.getvalue(), result
