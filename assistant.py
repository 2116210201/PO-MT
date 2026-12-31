"""Trợ lý đặt hàng: đọc báo cáo bán hàng ERP, khuyên tăng/giảm từng PO, dự báo target.

Tính theo quy tắc (không gọi AI bên ngoài), nên mọi con số đều giải thích được.
"""
import calendar
import io
import re
from datetime import date, datetime, timedelta

import openpyxl
import pandas as pd

SALE = "ĐƠN HÀNG BÁN"
EXCHANGE = "ĐƠN ĐỔI HÀNG"
# tên cột trong báo cáo ERP -> tên dùng trong chương trình
COLUMNS = {
    "mã khách hàng": "erp", "tên khách hàng": "store", "nhóm khách hàng": "chain",
    "mã số kd": "rep", "loại đơn hàng": "type", "số đơn hàng": "so",
    "ngày đơn hàng": "date", "diễn giải/ghi chú trên đơn hàng": "note",
    "tóm tắt đơn hàng": "summary", "mã sản phẩm": "tp", "tên sản phẩm": "product",
    "đơn vị tính": "unit", "số lượng": "qty",
    "giá đơn hàng chưa giảm (nguyên tệ)": "price",
    "thành tiền sau chiết khấu (nguyên tệ)": "amount", "trạng thái đơn hàng": "status",
}
EXCHANGE_DAYS = 45      # xét hàng đổi trong bao nhiêu ngày gần đây
HIGH_EXCHANGE = 0.10    # đổi từ 10% lượng bán trở lên là cao


def _date(v):
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    m = re.search(r"(\d{1,2})[-/](\d{1,2})[-/](\d{4})", str(v or ""))
    return date(int(m[3]), int(m[2]), int(m[1])) if m else None


def _read(file, name):
    wb = openpyxl.load_workbook(file, read_only=True, data_only=True)
    for ws in wb.worksheets:
        rows = ws.iter_rows(values_only=True)
        report_day, header = None, None
        for i, row in enumerate(rows):
            cells = [str(c or "").strip().lower() for c in row]
            for c in cells:
                if c.startswith("ngày báo cáo"):
                    report_day = _date(c)
            if "mã khách hàng" in cells and "mã sản phẩm" in cells:
                header = {COLUMNS[c]: j for j, c in enumerate(cells) if c in COLUMNS}
                break
            if i > 30:
                break
        if header is None:
            continue
        missing = [k for k, v in COLUMNS.items() if v not in header]
        if missing:
            raise ValueError(f"{name}: thiếu cột {', '.join(missing)}")
        data = [{k: (row[j] if j < len(row) else None) for k, j in header.items()}
                for row in rows]
        return data, report_day
    raise ValueError(f"{name}: không thấy bảng có cột 'Mã Khách hàng', 'Mã sản phẩm'")


def load_history(files):
    """files: [(tên, bytes)]. Đơn có trong nhiều file thì lấy theo file báo cáo mới nhất."""
    loaded = []
    for name, data in files:
        rows, day = _read(io.BytesIO(data), name)
        loaded.append((day or date.min, rows))
    by_order = {}
    for _, rows in sorted(loaded, key=lambda x: x[0]):
        fresh = {}
        for r in rows:
            r["date"] = _date(r["date"])
            if not (r["erp"] and r["tp"] and r["date"]):
                continue
            if "HỦY" in str(r["status"] or "").upper():
                continue
            for k in ("erp", "tp", "type", "so", "rep", "chain", "store"):
                r[k] = str(r[k] or "").strip()
            r["type"] = r["type"].upper()
            for k in ("qty", "price", "amount"):
                r[k] = float(r[k] or 0)
            fresh.setdefault(r["so"], []).append(r)
        by_order.update(fresh)
    df = pd.DataFrame([r for rows in by_order.values() for r in rows])
    if df.empty:
        raise ValueError("File không có dòng đơn hàng nào.")
    return df


def prices(df):
    """Giá trước VAT của từng mã, lấy từ các dòng bán (dùng để tính giá trị hàng đổi)."""
    sold = df[(df["type"] == SALE) & (df["price"] > 0)]
    return sold.groupby("tp")["price"].median().to_dict()


def month_working_days(day, holidays=()):
    last = calendar.monthrange(day.year, day.month)[1]
    return [d for d in (date(day.year, day.month, i) for i in range(1, last + 1))
            if d.weekday() != 6 and d not in holidays]


def forecast(df, as_of, target, holidays=()):
    """Dự báo doanh số tháng của as_of = đã bán + bình quân ngày làm việc x ngày còn lại."""
    start = as_of.replace(day=1)
    month = df[(df["date"] >= start) & (df["date"] <= as_of)]
    sold = month[month["type"] == SALE]
    back = month[month["type"] == EXCHANGE]
    days = month_working_days(as_of, holidays)
    passed = sum(d <= as_of for d in days)
    left = len(days) - passed
    actual = sold["amount"].sum()
    rate = actual / passed if passed else 0
    expected = actual + rate * left
    price = prices(df)
    exchange_value = sum(q * price.get(tp, 0) for tp, q in zip(back["tp"], back["qty"]))
    return {
        "actual": actual, "expected": expected, "rate": rate, "passed": passed,
        "left": left, "total_days": len(days), "target": target,
        "done_pct": actual / target if target else None,
        "expected_pct": expected / target if target else None,
        "need_per_day": max(target - actual, 0) / left if target and left else None,
        "exchange_value": exchange_value,
        "by_chain": sold.groupby("chain")["amount"].sum().sort_values(ascending=False),
        "by_day": sold.groupby("date")["amount"].sum(),
    }


def _stats(sales):
    """Thói quen đặt 1 mã của 1 cửa hàng, từ các dòng bán."""
    per_day = sales.groupby("date")["qty"].sum().sort_index()
    if per_day.empty:
        return None
    days = list(per_day.index)
    out = {"times": len(days), "last": days[-1], "last_qty": per_day.iloc[-1],
           "avg": per_day.mean(), "cycle": None, "rate": None}
    span = (days[-1] - days[0]).days
    if span >= 5:  # quá sát nhau thì chưa đủ để tính chu kỳ
        out["cycle"] = span / (len(days) - 1)
        out["rate"] = per_day.iloc[:-1].sum() / span
    return out


def _round(x, unit):
    if str(unit).strip().lower() == "ly":      # thạch ly đặt theo lốc 6
        return int(x / 6 + 0.5) * 6
    return int(x + 0.5)


def _exchanged(df, as_of):
    since = as_of - timedelta(days=EXCHANGE_DAYS)
    recent = df[(df["date"] > since) & (df["date"] <= as_of)]
    return (recent[recent["type"] == EXCHANGE].groupby(["erp", "tp"])["qty"].sum(),
            recent[recent["type"] == SALE].groupby(["erp", "tp"])["qty"].sum())


def advise_po(df, erp, po, ordered, items, as_of):
    """Khuyên cho từng mã trong 1 PO. Trả về (các dòng, số SO nếu PO đã nhập ERP)."""
    ref = ordered or as_of
    store = df[df["erp"] == erp]
    same = pd.Series(False, index=store.index)
    if po:
        text = store["summary"].fillna("").astype(str) + " " + store["note"].fillna("").astype(str)
        same = text.str.contains(rf"(?<![\w-]){re.escape(po)}(?![\w-])", regex=True)
    in_erp = sorted(set(store[same]["so"]))
    before = store[(~same) & (store["type"] == SALE) & (store["date"] < ref)]
    exchanged, sold = _exchanged(df, as_of)
    units = dict(zip(df["tp"], df["unit"]))
    names = dict(zip(df["tp"], df["product"]))
    rows = []
    for tp, qty in items.items():
        s = _stats(before[before["tp"] == tp])
        back = float(exchanged.get((erp, tp), 0))
        base_sold = float(sold.get((erp, tp), 0))
        ratio = back / base_sold if base_sold else (1.0 if back else 0.0)
        unit = units.get(tp, "")
        action, suggest, why = "GIỮ", qty, []
        if s:
            gap = (ref - s["last"]).days
            why.append(f"lần trước {s['last']:%d/%m} đặt {s['last_qty']:g} (cách {gap} ngày), "
                       f"TB {s['avg']:.1f}/lần qua {s['times']} lần")
            need = s["avg"]
            if s["rate"]:
                # lượng cần = sức bán/ngày x số ngày đã trôi qua, không lệch quá 2 lần TB
                need = min(max(s["rate"] * gap, 0.5 * s["avg"]), 2 * s["avg"])
                why.append(f"chu kỳ ~{s['cycle']:.0f} ngày, ước cần {need:.0f}")
            elif gap <= 3:
                need = max(s["avg"] - s["last_qty"] / 2, s["avg"] / 2)
                why.append("vừa mới đặt")
            if qty >= 1.5 * need and qty - need >= 2:
                action, suggest = "GIẢM", _round(need, unit)
            elif qty <= 0.6 * need and need - qty >= 2:
                action, suggest = "TĂNG", _round(need, unit)
        else:
            why.append("chưa từng đặt mã này trước đó")
            action = "MỚI"
        if back:
            why.append(f"đổi {back:g} trong {EXCHANGE_DAYS} ngày"
                       + (f" ({ratio:.0%} lượng bán)" if base_sold else ""))
            if ratio >= HIGH_EXCHANGE:
                action = "GIẢM"
                suggest = max(_round(min(suggest, qty) - back, unit), 0)
                if suggest >= qty:
                    suggest = max(qty - (6 if unit == "Ly" else 1), 0)
            elif action == "TĂNG":
                action, suggest = "GIỮ", qty
        confidence = "Thấp" if not s or s["times"] == 1 else "Vừa" if s["times"] == 2 else "Khá"
        rows.append({"tp": tp, "product": names.get(tp, tp), "unit": unit, "qty": qty,
                     "action": action, "suggest": suggest, "confidence": confidence,
                     "why": "; ".join(why)})
    return rows, in_erp


def due_stores(df, as_of):
    """Cửa hàng đã tới / quá chu kỳ mà chưa đặt lại -> nên nhắc."""
    exchanged, sold = _exchanged(df, as_of)
    price = prices(df)
    out = []
    for erp, g in df[(df["type"] == SALE) & (df["date"] <= as_of)].groupby("erp"):
        days = sorted(set(g["date"]))
        span = (days[-1] - days[0]).days
        if len(days) < 2 or span < 5:
            continue
        cycle = span / (len(days) - 1)
        gap = (as_of - days[-1]).days
        if gap < max(cycle, 5) or gap > max(3 * cycle, 30):
            continue
        suggest, value = [], 0
        for tp, lines in g.groupby("tp"):
            s = _stats(lines)
            back = float(exchanged.get((erp, tp), 0))
            base = float(sold.get((erp, tp), 0))
            if s["times"] < 2 or (base and back / base >= HIGH_EXCHANGE):
                continue
            unit = lines["unit"].iloc[0]
            q = _round(s["avg"], unit)
            if q:
                suggest.append(f"{lines['product'].iloc[0]}: {q}")
                value += q * price.get(tp, 0)
        out.append({"Mã KH": erp, "Cửa hàng": g["store"].iloc[0], "Hệ thống": g["chain"].iloc[0],
                    "Đặt gần nhất": days[-1], "Đã qua (ngày)": gap,
                    "Chu kỳ (ngày)": round(cycle), "Giá trị gợi ý": value,
                    "Gợi ý đặt": "; ".join(suggest)})
    return pd.DataFrame(sorted(out, key=lambda r: -r["Giá trị gợi ý"]))


def exchange_tables(df, as_of):
    """Cửa hàng và mã hàng hay đổi (EXCHANGE_DAYS ngày gần nhất)."""
    since = as_of - timedelta(days=EXCHANGE_DAYS)
    recent = df[(df["date"] > since) & (df["date"] <= as_of)]
    price = prices(df)

    def table(keys, labels):
        out = []
        for key, g in recent.groupby(keys):
            back = g[g["type"] == EXCHANGE]
            if back.empty:
                continue
            sold = g[g["type"] == SALE]["qty"].sum()
            out.append(dict(zip(labels, key if isinstance(key, tuple) else (key,)))
                       | {"SL đổi": back["qty"].sum(), "Số lần đổi": back["so"].nunique(),
                          "SL bán": sold,
                          "Tỷ lệ đổi %": round(100 * back["qty"].sum() / sold, 1) if sold else None,
                          "Giá trị đổi": sum(q * price.get(t, 0)
                                             for t, q in zip(back["tp"], back["qty"]))})
        return pd.DataFrame(sorted(out, key=lambda r: -r["Giá trị đổi"]))

    return (table(["erp", "store"], ["Mã KH", "Cửa hàng"]),
            table(["tp", "product"], ["Mã SP", "Sản phẩm"]))


def to_excel(sheets):
    out = io.BytesIO()
    with pd.ExcelWriter(out, engine="openpyxl") as writer:
        for name, table in sheets.items():
            table.to_excel(writer, sheet_name=name, index=False)
            ws = writer.sheets[name]
            ws.freeze_panes = "A2"
            for i, col in enumerate(table.columns, 1):
                longest = max([len(str(col))] + [len(str(v)) for v in table[col]])
                letter = openpyxl.utils.get_column_letter(i)
                ws.column_dimensions[letter].width = min(longest + 2, 70)
                for cell in ws[letter][1:]:
                    if isinstance(cell.value, (int, float)) and cell.value >= 1000:
                        cell.number_format = "#,##0"
                    elif isinstance(cell.value, date):
                        cell.number_format = "dd/mm/yyyy"
    return out.getvalue()
