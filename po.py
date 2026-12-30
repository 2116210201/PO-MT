"""Đọc PDF đơn hàng: MiniStop, WinMart/WinMart+, FineLife, Circle K."""
import re
from dataclasses import dataclass, field
from datetime import date, datetime

import pdfplumber

# Mã vạch -> (mã TP, giá 1 đơn vị của mã đó)
# Cùng một mã vạch có thể là lốc hoặc hộp: chọn theo đơn giá gần nhất.
BARCODES = {
    "8935117700098": [("TP010050", 21100)],
    "8935117700036": [("TP010053", 27525)],
    "8935117700128": [("TP010058", 21400), ("TP010057", 10700)],
    "8935117700135": [("TP010060", 21500), ("TP010059", 10750)],
}
# Thạch dừa ly 190g: PO đặt theo LY. (mã lốc 6, mã ly)
CUPS = {
    "8935117702115": ("TP050005", "TP050004"),  # nguyên chất: đủ lốc thì ghi lốc
}
FLAVOR_CUPS = {  # dưa lưới, đào: (mã lốc, mã ly), giữ nguyên số ly
    "8935117702252": ("TP050039", "TP050040"),
    "8935117702177": ("TP050037", "TP050038"),
}
# Mã hàng FineLife (lấy từ dòng 2 sheet ĐỔI)
FINELIFE_SKU = {
    "3098253": "TP010050", "3098275": "TP010053", "3098254": "TP010054",
    "3418233": "TP010058", "3501144": "TP010060", "3182634": "TP050005",
    "3437211": "TP050006", "3437206": "TP050007", "3596800": "TP050039",
    "3596799": "TP050037",
}


@dataclass
class Order:
    chain: str
    po: str
    store: str
    ordered: date | None
    source: str
    items: dict = field(default_factory=dict)   # mã TP -> số lượng
    lines_total: float = 0                      # cộng từ các dòng hàng
    stated_total: float | None = None           # tổng trước thuế in trên PO
    notes: list = field(default_factory=list)
    problems: list = field(default_factory=list)

    def add(self, code, qty):
        self.items[code] = self.items.get(code, 0) + qty


def _num(s):
    """'27,525' / '10.700' / '21100.00' -> số."""
    s = re.sub(r"[.,]00$", "", s.strip())
    return float(re.sub(r"[.,]", "", s))


def _date(s, fmt):
    try:
        return datetime.strptime(s, fmt).date()
    except ValueError:
        return None


def _add_barcode(o, barcode, qty, price, unit, amount):
    o.lines_total += amount
    if barcode in BARCODES:
        code, _ = min(BARCODES[barcode], key=lambda c: abs(c[1] - price))
        o.add(code, qty)
    elif barcode in CUPS or barcode in FLAVOR_CUPS:
        pack, cup = CUPS.get(barcode) or FLAVOR_CUPS[barcode]
        if unit.lower() != "ly":
            o.add(pack, qty)
        elif barcode in CUPS and qty % 6 == 0:
            o.add(pack, qty // 6)
        else:
            o.add(cup, qty)
    else:
        o.problems.append(f"Mã vạch lạ {barcode} (SL {qty}) - chưa điền")


def _ministop(t, src):
    m = re.search(r"(\d{4}-\d{12,})\s+\d+\s+(\d\d-\d\d-\d{4})", t)
    s = re.search(r"NHẬT\s+(\w+)\s+-", t)
    if not m:
        return None
    o = Order("MINISTOP", m[1], s[1] if s else m[1][:4], _date(m[2], "%d-%m-%Y"), src)
    for bc, unit, price, qty, amt in re.findall(
            r"^\d+\s+\d+\s+(893\d{10})\s.*?(\S+)\s+([\d,]+)\s+(\d+)\s+([\d,]+)\s*$", t, re.M):
        _add_barcode(o, bc, int(qty), _num(price), unit, _num(amt))
    tot = re.search(r"Sum/Tổng\s+\d+\s+([\d,]+)", t)
    o.stated_total = _num(tot[1]) if tot else None
    if "đổi các sản phẩm" in t:
        note = t.split("đổi các sản phẩm", 1)[1].split("Thông tin")[0]
        o.notes.append("Đổi hàng: " + " ".join(note.replace("sau", "", 1).split()))
    return o


def _winmart(t, src):
    m = re.search(r"\(PO No\.\)\s+(\d+)", t)
    s = re.search(r"^(\d{4})\s*-\s*WM", t, re.M)
    if not m:
        return None
    d = re.search(r"\(PO date\)\s+([\d.]{10})", t)
    o = Order("WINMART", m[1], s[1] if s else "", d and _date(d[1], "%d.%m.%Y"), src)
    for bc, qty, unit, price, amt in re.findall(
            r"^\d+\s+\d+\s+(893\d{10})\s+(\d+)\s+(\S+)\s+([\d,]+)\s+([\d,]+)\s*$", t, re.M):
        _add_barcode(o, bc, int(qty), _num(price), unit, _num(amt))
    tot = re.search(r"Total excl VAT amount\)\s+([\d,]+)", t)
    o.stated_total = _num(tot[1]) if tot else None
    return o


def _circlek(t, src):
    m = re.search(r"PR-\d+-[A-Z]+\d+", t)
    if not m:
        return None
    s = re.search(r"Store Code:\s*(\w+)", t)
    d = re.search(r"Date:\s*([\d.]{10})", t)
    o = Order("CIRCLEK", m[0], s[1] if s else m[0].split("-")[-1],
              d and _date(d[1], "%d.%m.%Y"), src)
    for bc, unit, price, amt in re.findall(
            r"^\d+\s+\d+\s+(893\d{10}).*?\s([A-Z]+)\s+\d+\s+\d+\s+[\d.]+,\d\d\s+([\d.]+)\s+([\d.]+)\s",
            t, re.M):
        price, amt = _num(price), _num(amt)
        _add_barcode(o, bc, round(amt / price), price, unit, amt)
    tot = re.search(r"Net total amount\s+([\d.]+)", t)
    o.stated_total = _num(tot[1]) if tot else None
    return o


def _finelife(t, src):
    m = re.search(r"P/O Number:\s*(\d+)", t)
    if not m:
        return None
    s = re.search(r"P/O Location:\s*(\d+)", t)
    d = re.search(r"Entry Date\s*-\s*(\d\d/\d\d/\d\d)", t)
    o = Order("FINELIFE", m[1], s[1] if s else "", d and _date(d[1], "%d/%m/%y"), src)
    for sku, rest in re.findall(r"^\s*(\d{7})-\d\s+(.+)$", t, re.M):
        # cuối dòng: ... Cost  NetCost  Qty/CS  Qty/Pcs  Rec  Extended
        n = rest.split()
        if len(n) < 4:
            continue
        qty, amt = int(float(n[-3])), _num(n[-1])
        o.lines_total += amt
        if sku in FINELIFE_SKU:
            o.add(FINELIFE_SKU[sku], qty)
        else:
            o.problems.append(f"Mã hàng lạ {sku} (SL {qty}) - chưa điền")
    tot = re.search(r"Sub Total\s*-.*?([\d,]+\.\d\d)\s*$", t, re.M)
    o.stated_total = _num(tot[1]) if tot else None
    if "DOI HANG" in t:
        o.notes.append("Đổi hàng: " + "; ".join(
            x.strip() for x in t.split("DOI HANG", 1)[1].lstrip(" :").splitlines() if x.strip()))
    return o


def _detect(t):
    if "MINISTOP" in t:
        return _ministop
    if "WINCOMMERCE" in t:
        return _winmart
    if "circlek" in t.lower() or re.search(r"PR-\d+-[A-Z]+\d+", t):
        return _circlek
    if "P/O Number" in t:
        return _finelife
    return None


def read_pdf(file, name):
    """Trả về (danh sách Order, danh sách cảnh báo). Gộp các trang cùng số PO."""
    pages, warnings, last = {}, [], None
    with pdfplumber.open(file) as pdf:
        for i, page in enumerate(pdf.pages, 1):
            # dedupe_chars: PO Circle K in đậm bằng cách in chồng chữ 2 lần
            t = page.dedupe_chars().extract_text() or ""
            parser = _detect(t)
            head = parser(t, name) if parser else None
            if head:
                last = (head.chain, head.po)
                pages.setdefault(last, []).append(t)
            elif last and t.strip():
                pages[last].append(t)          # trang nối tiếp
            else:
                warnings.append(f"{name}: trang {i} không đọc được (ảnh scan hoặc mẫu PO lạ)")
    orders = []
    for texts in pages.values():
        t = "\n".join(texts)
        o = _detect(texts[0])(t, name)
        if not o.items:
            o.problems.append("Không đọc được dòng hàng nào")
        elif o.stated_total is None or abs(o.stated_total - o.lines_total) > 5:
            o.problems.append(
                f"Tổng các dòng đọc được ({o.lines_total:,.0f}) không khớp tổng trên PO "
                f"({o.stated_total or 0:,.0f}) - kiểm tra lại")
        orders.append(o)
    return orders, warnings
