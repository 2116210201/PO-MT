"""Đọc PDF đơn hàng: MiniStop, WinMart/WinMart+, FineLife, Circle K."""
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime

import pdfplumber

import extra
from pypdf import PdfReader, PdfWriter

# Mã vạch -> (mã TP, giá 1 đơn vị của mã đó)
# Cùng một mã vạch có thể là lốc hoặc hộp: chọn theo đơn giá gần nhất.
BARCODES = {
    "8935117700098": [("TP010050", 21100)],
    "8935117700036": [("TP010053", 27525)],
    "8935117700128": [("TP010058", 21400), ("TP010057", 10700)],
    "8935117700135": [("TP010060", 21500), ("TP010059", 10750)],
    "8935117700012": [("TP010054", 60700)],
    "8935117702016": [("TP050002", 24600)],
    "8935117702023": [("TP050005", 38600)],
    "8935117702030": [("TP050007", 16400)],
    "8935117702047": [("TP050006", 28300)],
    "8935117702306": [("TP050039", 38600)],
    "8935117721000": [("TP020122", 19700)],
    "8935117721017": [("TP020124", 19700)],
    "8935117721031": [("TP020126", 19700)],
    "8935117721024": [("TP020128", 19700)],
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
    hold: str = ""                              # lý do mặc định không lấy
    address: str = ""                           # địa chỉ giao hàng
    file: int = 0                               # file PDF thứ mấy
    pages: list = field(default_factory=list)   # các trang của PO trong file đó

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
            r"^\d+\s+\d+\s+(893\d{10})\s+(\d+(?:,\d+)?)\s+(.+?)\s+([\d.,]+)\s+([\d.,]+)\s*$", t, re.M):
        _add_barcode(o, bc, int(float(qty.replace(",", "."))), _num(price), unit, _num(amt))
    tot = re.search(r"Total excl VAT amount\)\s+([\d.,]+)", t)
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
    d = re.search(r"Entry Date\s*-\s*(\d{1,2}/\s*\d{1,2}/\d\d)", t)
    chain, place = _jda_shop(t)
    o = Order(chain, m[1], s[1] if s else "", d and _date(d[1].replace(" ", ""), "%d/%m/%y"), src)
    if chain in ("COOPSMILE", "COOPCHEERS"):    # giao về kho chung: nhận theo tên trong Notes
        o.store = place.split(" | ")[0]
    o.address = place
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


def _jda_shop(t):
    """Hệ thống và nơi giao của PO mẫu JDA (Saigon Co.op, FineLife)."""
    notes = re.search(r"Notes -\s*(.*?)(?:\s+\* =.*)?\n\s*(.*)", t)
    ship = re.search(r"Ship To:.*\n\s*(.*?)\s+Contact\b", t)
    ship = ship[1] if ship else ""
    text = f"{ship} {notes[1] if notes else ''}".upper()
    if "CHEERS" in text:
        return "COOPCHEERS", f"{notes[1]} | {notes[2]}"
    if "SMILE" in text:
        return "COOPSMILE", f"{notes[1]} | {notes[2]}"
    if "FINELIFE" in text:
        return "FINELIFE", ship
    return "COOPFOOD", ship


def _detect(t):
    if "PHIẾU XUẤT KHO" in t:
        return None
    if "GIAĐÌNHVIỆTNAM" in t.replace(" ", ""):
        return extra.familymart
    if "Satrafoods" in t:
        return extra.satra
    if "SIBA FOOD" in t:
        return extra.siba
    if "3sach" in t:
        return extra.threesach
    if "DH-ÁNH HỒNG" in t:
        return extra.store828
    if "AEON" in t:
        return extra.aeon
    if "MINISTOP" in t:
        return _ministop
    if "WINCOMMERCE" in t:
        return _winmart
    if "circlek" in t.lower() or re.search(r"PR-\d+-[A-Z]+\d+", t):
        return _circlek
    if "P/O Number" in t:
        return _finelife
    return None


def _address(o, t):
    patterns = {
        "MINISTOP": r"^Add:.*?Add:(.*?)(?:\s*Add:|$)",
        "CIRCLEK": r"Store\(Warehouse\):\s*(.*?)\s*Người liên hệ",
        "WINMART": r"^\d{4}\s*-\s*(WM.*?)(?:\s+(?:Email|Ngày giao)\b.*)?$",
        "FINELIFE": r"Ship To:.*?\n\s*(TC .*?)(?:\s{2,}|\s+Contact|$)",
        "SATRAFOOD": r"Nơi giao hàng:\s*(.+)",
        "FAMILYMART": r"GIAO\s*TỚI\s*(.+)",
        "SIBA": r"Nơi nhận hàng:\s*(.+(?:\n.+){0,3})",
        "3SACH": r"WAREHOUSE/ KHO:\s*(.+)",
        "KHAC": r"ĐỊA CHỈ\s*(.+)",
    }
    if o.chain not in patterns:
        return ""
    flags = re.S if o.chain == "CIRCLEK" else re.M
    m = re.search(patterns[o.chain], t, flags)
    return " ".join(m[1].split()) if m else ""


def read_pdf(file, name):
    """Trả về (danh sách Order, danh sách cảnh báo). Gộp các trang cùng số PO."""
    pages, warnings, last, tables = {}, [], None, {}
    data = file.read() if hasattr(file, "read") else open(file, "rb").read()
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for i, page in enumerate(pdf.pages, 1):
            # dedupe_chars: PO Circle K in đậm bằng cách in chồng chữ 2 lần
            clean = page.dedupe_chars()
            t = clean.extract_text() or ""
            if "(cid:" in t and "MD ORDER" in t:          # AEON
                try:
                    t = "AEON\n" + extra.ocr(data, i - 1)
                except Exception as e:
                    warnings.append(f"{name}: trang {i} cần OCR nhưng không chạy được ({e})")
                    continue
            if "PHIẾU XUẤT KHO" in t:
                warnings.append(f"{name}: phiếu xuất/trả hàng, không phải đơn đặt hàng - không điền")
                last = None
                continue
            parser = _detect(t)
            if parser is extra.siba:
                tables[i] = clean.extract_tables()
                head = parser(t, name, tables[i])
            else:
                head = parser(t, name) if parser else None
            if head:
                last = (head.chain, head.po)
                pages.setdefault(last, []).append((i, t))
            elif last and t.strip():
                pages[last].append((i, t))     # trang nối tiếp
            else:
                warnings.append(f"{name}: trang {i} không đọc được (ảnh scan hoặc mẫu PO lạ)")
    orders = []
    for found in pages.values():
        texts = [t for _, t in found]
        t = "\n".join(texts)
        parser = _detect(texts[0])
        if parser is extra.siba:
            o = parser(t, name, [tb for i, _ in found for tb in tables.get(i, [])])
        else:
            o = parser(t, name)
        o.pages = [i for i, _ in found]
        o.address = o.address or _address(o, t)
        if not o.items:
            o.problems.append("Không đọc được dòng hàng nào")
        elif o.chain == "3SACH":
            pass                                  # phiếu không ghi giá
        elif o.stated_total is None or abs(o.stated_total - o.lines_total) > 5:
            o.problems.append(
                f"Tổng các dòng đọc được ({o.lines_total:,.0f}) không khớp tổng trên PO "
                f"({o.stated_total or 0:,.0f}) - kiểm tra lại")
        orders.append(o)
    return orders, warnings


# Thứ tự PO trong form và trong file PDF gộp
CHAIN_ORDER = ["MINISTOP", "WINMART", "FINELIFE", "CIRCLEK", "COOPFOOD", "COOPSMILE",
               "COOPCHEERS", "SATRAFOOD", "FAMILYMART", "SIBA", "3SACH", "AEON", "KHAC"]


def sort_orders(orders):
    """Cùng hệ thống đứng cạnh nhau, cùng siêu thị đứng cạnh nhau,
    PO đặt nhiều mã sản phẩm lên trước; bằng nhau thì theo thứ tự cột sản phẩm."""
    most = {}
    for o in orders:
        key = (o.chain, o.store)
        most[key] = max(most.get(key, ()), _rank(o), key=lambda r: (len(r), [_neg(c) for c in r]))

    def key(o):
        best = most[(o.chain, o.store)]
        return (CHAIN_ORDER.index(o.chain), -len(best), best, o.store, -len(o.items), _rank(o))

    return sorted(orders, key=key)


# Thứ tự cột sản phẩm trên form, từ trái qua phải
COLUMN_ORDER = [
    "TP010050", "TP010051", "TP010053", "TP010045", "TP010042", "TP010054", "TP010058",
    "TP010057", "TP010060", "TP010059", "TP050002", "TP050005", "TP050004", "TP050006",
    "TP050007", "TP050061", "TP050062", "TP020122", "TP020124", "TP020126", "TP020128",
    "TP050039", "TP050040", "TP050037", "TP050038", "TP050056",
]


def _rank(o):
    return tuple(sorted(COLUMN_ORDER.index(c) for c in o.items))


def _neg(n):
    return -n


def merge_pdf(files, orders):
    """Gộp trang gốc của các PO đã lên form, đúng thứ tự dòng trong form."""
    readers, writer = {}, PdfWriter()
    for o in orders:
        if o.file not in readers:
            readers[o.file] = PdfReader(io.BytesIO(files[o.file]))
        for i in o.pages:
            writer.add_page(readers[o.file].pages[i - 1])
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()
