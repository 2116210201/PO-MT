from datetime import datetime, timedelta, timezone

import pandas as pd
import streamlit as st

from fill import fill, find_store, load_stores
from po import read_pdf

st.set_page_config(page_title="Xử lý PO → Form MT10", page_icon="📦", layout="wide")
st.title("📦 Xử lý đơn hàng PO → Form MT10")
st.caption("Đọc PDF PO của MiniStop, WinMart, WinMart+, FineLife, Circle K và điền vào form. "
           "Cảnh báo PO cũ và PO trùng số.")
st.divider()

left, right = st.columns(2)
with left:
    st.subheader("1️⃣ File PDF đơn hàng")
    pdfs = st.file_uploader("PDF", type="pdf", accept_multiple_files=True,
                            label_visibility="collapsed")
    if pdfs:
        st.caption(f"Đã chọn **{len(pdfs)}** file.")
with right:
    st.subheader("2️⃣ File Excel mẫu")
    template = st.file_uploader("Excel", type="xlsx", label_visibility="collapsed")
    if template:
        st.caption(f"Đã chọn: **{template.name}**")

max_age = st.number_input("Cảnh báo PO đặt cách đây hơn (ngày)", 1, 90, 7)
keep_unknown = st.checkbox("Điền cả PO của cửa hàng không có trong sheet MCL", value=False)
today = datetime.now(timezone(timedelta(hours=7))).date()

if st.button("🚀 Chạy xử lý", type="primary", use_container_width=True,
             disabled=not (pdfs and template)):
    st.session_state.pop("done", None)
    orders, warnings, seen = [], [], {}
    try:
        with st.spinner("Đang đọc PDF và điền form..."):
            for f in pdfs:
                try:
                    found, warn = read_pdf(f, f.name)
                except Exception as e:
                    warnings.append(f"{f.name}: không mở được ({e})")
                    continue
                warnings += warn
                for o in found:
                    key = (o.chain, o.po)
                    if key in seen:
                        warnings.append(f"PO trùng số {o.po}: có ở {seen[key]} và {o.source} "
                                        "- chỉ điền 1 lần")
                        continue
                    seen[key] = o.source
                    orders.append(o)
            if not orders:
                st.error("Không đọc được PO nào.")
                st.stop()
            data = template.getvalue()
            stores = load_stores(data)
            skipped = []
            if not keep_unknown:
                skipped = [o for o in orders if not find_store(stores, o)]
                orders = [o for o in orders if find_store(stores, o)]
            if not orders:
                st.error("Không có PO nào thuộc cửa hàng trong sheet MCL.")
                st.stop()
            out, result = fill(data, orders, stores)
    except ValueError as e:
        st.error(str(e))
        st.stop()

    for o, row in zip(orders, result):
        if row["Mã ERP"] == "CHƯA CÓ":
            warnings.append(f"PO {o.po}: mã cửa hàng {o.store} ({o.chain}) chưa có trong sheet MCL")
        if o.ordered and (today - o.ordered).days > max_age:
            warnings.append(f"PO cũ {o.po} ({o.chain}): đặt ngày {o.ordered:%d/%m/%Y}")
        warnings += [f"PO {o.po}: {p}" for p in o.problems]
    notes = [f"{o.chain} {o.store} (PO {o.po}): {n}" for o in orders for n in o.notes]
    skipped = [{"Hệ thống": o.chain, "Mã CH": o.store, "Số PO": o.po,
                "Tiền trên PO": o.stated_total, **o.items, "File": o.source} for o in skipped]
    st.session_state.done = (out, result, skipped, warnings, notes, today)

if "done" in st.session_state:
    out, result, skipped, warnings, notes, day = st.session_state.done
    st.divider()
    st.success(f"Đã điền {len(result)} PO.")
    st.download_button("⬇️ Tải Form MT10", out, f"Form_Hang_MT10_{day:%d%m%Y}.xlsx",
                       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       type="primary", use_container_width=True)
    if warnings:
        st.warning("**Cần kiểm tra:**\n\n" + "\n".join(f"- {w}" for w in warnings))
    if notes:
        st.info("**Yêu cầu đổi hàng ghi trên PO (chưa điền vào sheet ĐỔI):**\n\n"
                + "\n".join(f"- {n}" for n in notes))
    st.dataframe(pd.DataFrame(result), hide_index=True, use_container_width=True)
    if skipped:
        with st.expander(f"⚠️ {len(skipped)} PO bị bỏ qua vì cửa hàng không có trong sheet MCL"):
            st.dataframe(pd.DataFrame(skipped), hide_index=True, use_container_width=True)
