"""Giao diện tab Trợ lý đặt hàng."""
import pandas as pd
import streamlit as st

import assistant as tl
from fill import find_store

COLOURS = {"GIẢM": "#ffc9c9", "TĂNG": "#c3f0ca", "MỚI": "#cfe8ff"}


@st.cache_data(show_spinner="Đang đọc báo cáo bán hàng...")
def _history(files):
    return tl.load_history(files)


def money(x):
    return f"{x:,.0f} đ".replace(",", ".")


def render():
    st.subheader("Báo cáo bán hàng (BCDonHangBanTrongKyNPP)")
    uploads = st.file_uploader(
        "Đổ file hàng ngày. Có file các tháng trước thì chọn thêm, trợ lý khuyên chính xác hơn.",
        type=["xlsm", "xlsx"], accept_multiple_files=True, key="erp")
    if not uploads:
        st.info("Chọn file báo cáo để trợ lý bắt đầu.")
        return
    try:
        df = _history(tuple((f.name, f.getvalue()) for f in uploads))
    except Exception as e:
        st.error(f"Không đọc được báo cáo: {e}")
        return

    reps = df["rep"].value_counts()
    a, b = st.columns(2)
    rep = a.selectbox("Mã số KD", list(reps.index) + ["Tất cả"])
    if rep != "Tất cả":
        df = df[df["rep"] == rep]
    as_of = b.date_input("Tính đến ngày", df["date"].max(), format="DD/MM/YYYY")

    # ---------- Target ----------
    st.subheader(f"🎯 Target tháng {as_of:%m/%Y}")
    key = f"t{as_of:%Y%m}_{rep}".replace(" ", "")
    saved = st.query_params.get(key, "0")
    a, b = st.columns(2)
    target = a.number_input("Doanh số target, trước VAT (đồng)", 0, None,
                            int(saved) if saved.isdigit() else 0, step=1_000_000, key=key)
    if target:
        st.query_params[key] = str(target)
        a.caption(f"= **{money(target)}**. Lưu dấu trang (bookmark) sau khi nhập để lần sau "
                  "mở lại vẫn còn target.")
    else:
        a.caption("Nhập target đầu tháng để xem % hoàn thành.")
    workdays = tl.month_working_days(as_of)
    holidays = b.multiselect("Ngày nghỉ lễ (Chủ nhật đã tự trừ)", workdays,
                             format_func=lambda d: f"{d:%d/%m}", key=f"nghi{as_of:%Y%m}")

    f = tl.forecast(df, as_of, target, set(holidays))
    cards = st.columns(4)
    cards[0].metric("Đã đạt", money(f["actual"]),
                    f"{f['done_pct']:.1%} target" if target else None, delta_color="off")
    cards[1].metric("Dự kiến cuối tháng", money(f["expected"]))
    cards[2].metric("% hoàn thành dự kiến",
                    f"{f['expected_pct']:.1%}" if target else "—",
                    money(f["expected"] - target) if target else None)
    cards[3].metric("Cần bán mỗi ngày còn lại",
                    money(f["need_per_day"]) if f["need_per_day"] is not None else "—",
                    f"còn {f['left']} ngày", delta_color="off")
    if target:
        st.progress(min(f["actual"] / target, 1.0))
    st.caption(f"Cách tính: bình quân {money(f['rate'])}/ngày × {f['total_days']} ngày làm việc "
               f"(đã qua {f['passed']}, tính cả ngày {as_of:%d/%m}). Doanh số = thành tiền trước VAT "
               f"của đơn bán. Hàng đổi trong tháng trị giá khoảng {money(f['exchange_value'])}.")
    if f["passed"] < 6:
        st.warning("Mới qua ít ngày nên dự báo còn dao động mạnh.")
    with st.expander("Doanh số theo hệ thống và theo ngày"):
        a, b = st.columns(2)
        if len(f["by_chain"]):
            a.bar_chart(f["by_chain"].rename("Doanh số"), horizontal=True)
            daily = f["by_day"].rename("Doanh số")
            daily.index = [f"{d:%d}" for d in daily.index]
            b.bar_chart(daily)

    # ---------- PO hôm nay ----------
    st.divider()
    st.subheader("📦 PO hôm nay: nên đặt thêm hay bớt")
    advice = []
    if "parsed" not in st.session_state:
        st.info("Sang tab **PO → Form**, tải PDF + file mẫu và bấm **Chạy xử lý**, "
                "rồi quay lại đây.")
    else:
        orders, stores = st.session_state.parsed[:2]
        seen = set()
        for o in orders:
            found = find_store(stores, o)
            if not found or (o.chain, o.po) in seen:
                continue
            seen.add((o.chain, o.po))
            erp, name = found
            rows, in_erp = tl.advise_po(df, erp, o.po, o.ordered, o.items, as_of)
            for r in rows:
                advice.append({
                    "Khuyên": r["action"], "Cửa hàng": name, "Số PO": o.po,
                    "Sản phẩm": r["product"], "ĐVT": r["unit"], "SL trên PO": r["qty"],
                    "SL gợi ý": r["suggest"], "Tin cậy": r["confidence"], "Lý do": r["why"],
                    "Đã có trên ERP": ", ".join(in_erp)})
    order = ["Khuyên", "Cửa hàng", "Sản phẩm", "SL trên PO", "SL gợi ý", "Lý do",
             "Tin cậy", "Số PO", "ĐVT", "Đã có trên ERP"]
    advice = pd.DataFrame(advice, columns=order if advice else None)
    if len(advice):
        counts = advice["Khuyên"].value_counts()
        st.caption(" · ".join(f"**{k}**: {counts.get(k, 0)} dòng"
                              for k in ("GIẢM", "TĂNG", "GIỮ", "MỚI")))
        done = advice[advice["Đã có trên ERP"] != ""]["Số PO"].nunique()
        if done:
            st.warning(f"{done} PO đã thấy trên ERP (cột cuối ghi số đơn), tránh nhập trùng.")
        only = st.checkbox("Chỉ hiện dòng cần thay đổi")
        view = advice[advice["Khuyên"].isin(["GIẢM", "TĂNG"])] if only else advice
        st.dataframe(view.style.apply(
            lambda r: [f"background-color: {COLOURS[r['Khuyên']]}" if r["Khuyên"] in COLOURS else ""]
            * len(r), axis=1).format({"SL trên PO": "{:g}", "SL gợi ý": "{:g}"}),
            hide_index=True, use_container_width=True)

    # ---------- Nhắc đặt, đổi hàng ----------
    st.divider()
    due = tl.due_stores(df, as_of)
    st.subheader(f"⏰ {len(due)} cửa hàng đã tới chu kỳ mà chưa đặt lại")
    if len(due):
        if "parsed" in st.session_state:
            orders, stores = st.session_state.parsed[:2]
            waiting = {found[0] for o in orders if (found := find_store(stores, o))}
            due.insert(3, "Có PO vừa tải", ["✔" if m in waiting else "" for m in due["Mã KH"]])
        st.caption(f"Nếu các cửa hàng này đặt đủ như thường lệ: thêm khoảng "
                   f"{money(due['Giá trị gợi ý'].sum())}.")
        st.dataframe(due.style.format({"Giá trị gợi ý": "{:,.0f}",
                                       "Đặt gần nhất": lambda d: f"{d:%d/%m}"}),
                     hide_index=True, use_container_width=True)

    by_store, by_product = tl.exchange_tables(df, as_of)
    st.subheader(f"🔁 Hàng đổi {tl.EXCHANGE_DAYS} ngày gần nhất")
    a, b = st.columns(2)
    for col, title, table in ((a, "Cửa hàng hay đổi", by_store), (b, "Mã hàng hay đổi", by_product)):
        col.markdown(f"**{title}**")
        if len(table):
            col.dataframe(table.style.format({"Giá trị đổi": "{:,.0f}", "SL đổi": "{:g}",
                                              "SL bán": "{:g}", "Tỷ lệ đổi %": "{:.1f}"}, na_rep="—"),
                          hide_index=True, use_container_width=True)
        else:
            col.caption("Không có.")

    summary = pd.DataFrame(
        [("Tính đến ngày", f"{as_of:%d/%m/%Y}"), ("Target", target),
         ("Đã đạt", round(f["actual"])), ("Dự kiến cuối tháng", round(f["expected"])),
         ("% hoàn thành dự kiến", f"{f['expected_pct']:.1%}" if target else "chưa nhập target")],
        columns=["Chỉ tiêu", "Giá trị"])
    sheets = {"Tong quan": summary, "PO hom nay": advice, "Can nhac dat": due,
              "Doi theo cua hang": by_store, "Doi theo ma": by_product}
    st.download_button("⬇️ Tải báo cáo trợ lý (Excel)",
                       tl.to_excel({k: v for k, v in sheets.items() if len(v.columns)}),
                       f"Tro_ly_dat_hang_{as_of:%d%m%Y}.xlsx", type="primary",
                       use_container_width=True)
