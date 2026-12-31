"""Mẫu PO bổ sung: FamilyMart, Satrafoods, Siba, 3Sạch, AEON (OCR), cửa hàng 828A.

Dùng các hàm chung trong po.py (được import khi gọi).
"""
import re

import pypdfium2
import pytesseract


def familymart(t, src):
    from po import Order, _add_barcode, _date, _num
    m = re.search(r"SỐ\s*ĐƠN\s*ĐẶT\s*HÀNG\s+(\d+)", t)
    if not m:
        return None
    s = re.search(r"SỐ\s*CỬA\s+(\d{5})", t)
    d = re.search(r"NGÀY\s*ĐẶT\s*HÀNG\s+([\d/]{10})", t)
    o = Order("FAMILYMART", m[1], s[1] if s else "", d and _date(d[1], "%d/%m/%Y"), src)
    for bc, qty, price, amt in re.findall(
            r"^(893\d{10})\s.*?\s\d+\s+\d+\s+(\d+)\s+([\d,]+)\s+([\d,]+)\s*$", t, re.M):
        _add_barcode(o, bc, int(qty), _num(price), "ly", _num(amt))
    tot = re.search(r"TỔNG\s*GIÁ\s*TRỊ.*?\s([\d,]{4,})\s*$", t, re.M)
    o.stated_total = _num(tot[1]) if tot else None
    return o


def satra(t, src):
    from po import Order, _add_barcode, _date, _num
    m = re.search(r"P-(\d{6,})", t)
    if not m:
        return None
    d = re.search(r"Ngày đặt hàng:\s*([\d/]{10})", t)
    o = Order("SATRAFOOD", "P-" + m[1], "", d and _date(d[1], "%m/%d/%Y"), src)
    for bc, unit, qty, price, amt in re.findall(
            r"^\d+\s+\d+\s+(?:02)?(893\d{10})\s.*?\s(\S+)\s+(\d+),000\s+"
            r"(\d{1,3}(?: \d{3})*),00\s+(\d{1,3}(?: \d{3})*),00", t, re.M):
        price, amt = float(price.replace(" ", "")), float(amt.replace(" ", ""))
        _add_barcode(o, bc, int(qty), price, unit, amt)
    tot = re.search(r"Tổng cộng\s+[\d ]+,000\s+(\d{1,3}(?: \d{3})*),00", t)
    o.stated_total = float(tot[1].replace(" ", "")) if tot else None
    s = re.search(r"Nơi giao hàng:\s*(.+)", t)
    o.store = s[1].split(",")[0].strip() if s else ""
    if "ĐỔI HÀNG" in t:
        o.notes.append("Phiếu có mục ĐỔI HÀNG, xem PDF")
    return o


def siba(t, src, tables):
    from po import Order, _add_barcode, _date, _num
    m = re.search(r"Số đơn hàng:\s*(\d+)", t)
    if not m:
        return None
    d = re.search(r"Ngày đặt hàng:\s*([\d/]{10})", t)
    s = re.search(r"Nơi nhận hàng:\s*(\w+)", t)
    o = Order("SIBA", m[1], s[1] if s else "", d and _date(d[1], "%d/%m/%Y"), src)
    for row in (r for table in tables for r in table):
        cells = [str(c or "") for c in row]
        bc = re.sub(r"\s", "", cells[2]) if len(cells) >= 10 else ""
        if re.fullmatch(r"893\d{10}", bc):
            _add_barcode(o, bc, int(cells[5]), _num(cells[7]), cells[4], _num(cells[9]))
    tot = re.search(r"Tổng giá trị trước thuế:\s*([\d,]+)", t)
    o.stated_total = _num(tot[1]) if tot else None
    return o


def threesach(t, src):
    from po import Order, _add_barcode, _date
    m = re.search(r"PO\d{6,}", t)
    if not m:
        return None
    w = re.search(r"WAREHOUSE/ KHO:\s*(.+)", t)
    d = re.search(r"(\d\d/\d\d/\d{4})", t)
    o = Order("3SACH", m[0], w[1].strip() if w else "", d and _date(d[1], "%d/%m/%Y"), src)
    for unit, qty, bc in re.findall(
            r"\s(Ly|Lốc|Hộp|Gói|Bịch)\s+(\d+)[.,]000\s+\S+\s*\n\s*(893\d{10})", t):
        _add_barcode(o, bc, int(qty), 0, unit, 0)
    if "GOODS RECEIPT NOTE" in t:
        o.hold = "Phiếu nhận hàng (đã giao), không phải PO"
    return o


def store828(t, src):
    from po import Order, _add_barcode, _date, _num
    s = re.search(r"STORE\s+(\d+)", t)
    d = re.search(r"Ngày đặt hàng\s*:\s*([\d/]{10})", t)
    if not s:
        return None
    day = d and _date(d[1], "%d/%m/%Y")
    o = Order("KHAC", f"{s[1]}-{day:%d%m%y}" if day else s[1], s[1], day, src)
    for bc, price, qty, amt in re.findall(
            r"^\d+\s+(893\d{10})\s.*?\s\d+\.00\s+([\d,]+)\s+\S+\s+\S+\s+(\d+)\.00\s+[\d.]+\s+([\d,]+)",
            t, re.M):
        _add_barcode(o, bc, int(qty), _num(price), "lốc", _num(amt))
    tot = re.search(r"TOTAL\s+\d+\s+\d+\s+([\d,]+)", t)
    o.stated_total = _num(tot[1]) if tot else None
    if "BÁO ĐỔI" in t:
        o.notes.append("Phiếu có ghi BÁO ĐỔI, xem PDF")
    return o


def ocr(data, index):
    """Đọc chữ từ ảnh trang (dùng cho PO AEON: font không trích được chữ)."""
    image = pypdfium2.PdfDocument(data)[index].render(scale=4).to_pil()
    return pytesseract.image_to_string(image, lang="vie", config="--psm 6")


def aeon(t, src):
    from po import Order, _add_barcode, _num
    m = re.search(r"\b(\d{14})\b", t)
    if not m:
        return None
    s = re.search(r"(\d{4})\s+AEON", t)
    o = Order("AEON", m[1], s[1] if s else m[1][:4], None, src)
    for line in t.splitlines():
        bc = re.search(r"893\d{10}", line)
        if not bc:
            continue
        size = re.search(r"CARTON\s*(\d+)", line)
        money = re.findall(r"\d{1,3}(?:\.\d{3})+", line)
        if not size or len(money) < 2:
            o.problems.append(f"OCR không đọc đủ dòng mã {bc[0]} - nhập tay")
            continue
        price, amt = _num(money[-2]), _num(money[-1])
        pieces = int(size[1])                    # số lốc/gói trong 1 thùng
        _add_barcode(o, bc[0], round(amt / price) * pieces, price / pieces, "lốc", amt)
    tot = re.search(r"Chưa Thuế\D*?(\d{1,3}(?:\.\d{3})+)", t)
    o.stated_total = _num(tot[1]) if tot else None
    o.problems.append("PO đọc bằng OCR - đối chiếu lại số lượng và ngày đặt")
    return o
