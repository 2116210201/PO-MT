from collections import Counter
from datetime import datetime, timedelta, timezone

import pandas as pd
import streamlit as st
from pypdf import PdfReader

from assistant_ui import render as assistant_tab
from fill import fill, find_store, load_stores
from po import merge_pdf, read_pdf, sort_orders

SAME_STORE = "Trùng mã siêu thị, khác số PO"

st.set_page_config(page_title="Xử lý PO → Form MT10", page_icon="📦", layout="wide")
st.title("📦 Xử lý đơn hàng PO → Form MT10")
st.caption("Đọc PDF PO của MiniStop, WinMart, WinMart+, FineLife, Circle K, Co.opFood, Co.opSmile, "
           "Co.opCheers, Satrafoods, FamilyMart, Siba, 3Sạch, AEON và điền vào form. "
           "Cảnh báo PO cũ, PO trùng số và PO trùng mã siêu thị.")


def po_tab():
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

    max_age = st.number_input("PO cũ = ngày đặt cách hôm nay quá (ngày)", 0, 90, 2)
    today = datetime.now(timezone(timedelta(hours=7))).date()

    # đổi file thì xóa kết quả cũ
    signature = tuple(f.file_id for f in (pdfs or [])) + ((template.file_id,) if template else ())
    if st.session_state.get("signature") != signature:
        st.session_state.signature = signature
        st.session_state.pop("parsed", None)
        st.session_state.pop("done", None)

    if st.button("🚀 Chạy xử lý", type="primary", use_container_width=True,
                 disabled=not (pdfs and template)):
        st.session_state.pop("done", None)
        orders, errors, read_ok = [], [], 0
        log = [f"Dùng form mẫu: {template.name}", f"Tìm thấy {len(pdfs)} file PDF PO.", ""]
        with st.spinner("Đang đọc PDF..."):
            for index, f in enumerate(pdfs):
                log.append(f"Đang đọc: {f.name}")
                try:
                    found, warn = read_pdf(f, f.name)
                except Exception as e:
                    errors.append(f"{f.name}: không mở được ({e})")
                    log.append(f"  -> [CẢNH BÁO] không mở được ({e})")
                    continue
                read_ok += 1
                errors += warn
                log.append(f"  -> nhận diện được {len(found)} đơn hàng")
                log += [f"  [CẢNH BÁO] {w}" for w in warn]
                for o in found:
                    o.file = index
                orders += found
            try:
                stores = load_stores(template.getvalue())
            except (KeyError, ValueError) as e:
                st.error(f"File Excel không đúng mẫu: {e}")
                return
        st.session_state.parsed = (sort_orders(orders), stores, errors, read_ok, log)

    if "parsed" not in st.session_state:
        return

    orders, stores, errors, read_ok, log = st.session_state.parsed
    matched = [o for o in orders if find_store(stores, o)]
    unmatched = [o for o in orders if not find_store(stores, o)]

    # cùng siêu thị mà có từ 2 số PO khác nhau (tính trên tất cả PO đọc được)
    numbers = {}
    for o in orders:
        numbers.setdefault((o.chain, o.store), set()).add(o.po)
    same_store = [o for o in orders if len(numbers[(o.chain, o.store)]) > 1]

    st.divider()
    cards = st.columns(6)
    cards[0].metric("File PDF đã đọc", f"{read_ok}/{len(pdfs)}")
    cards[1].metric("PO đọc được", len(orders))
    cards[2].metric("PO khớp MCL", len(matched))
    cards[3].metric("PO chưa khớp MCL", len(unmatched),
                    "cần bổ sung MCL" if unmatched else None, delta_color="inverse")
    cards[4].metric("PO trùng siêu thị, khác số", len(same_store))
    cards[5].metric("Trang / file bị sót", len(errors))
    if errors:
        st.error("\n".join(f"- {e}" for e in errors))

    st.subheader("Soát đơn trước khi xuất file")
    rows, seen = [], set()
    for o in matched:
        notes, take = [], True
        if (o.chain, o.po) in seen:
            notes.append("Trùng số PO")
            take = False
        seen.add((o.chain, o.po))
        if o.ordered and (today - o.ordered).days > max_age:
            notes.append("PO cũ")
            take = False
        if o in same_store:
            notes.append(SAME_STORE)
        notes += o.problems
        if o.hold:
            notes.append(o.hold)
            take = False
        erp, name = find_store(stores, o)
        rows.append({"Lấy": take, "Cảnh báo": " · ".join(notes), "Hệ thống": o.chain,
                     "Siêu thị": name, "Mã CH": o.store, "Số PO": o.po,
                     "Ngày đặt": f"{o.ordered:%d/%m/%Y}" if o.ordered else "",
                     "Số mã SP": len(o.items), "Tiền trước VAT": o.stated_total})

    if not rows:
        st.warning("Không có PO nào thuộc cửa hàng trong sheet MCL.")
        chosen = []
    else:
        table = pd.DataFrame(rows)

        def colour(row):
            note = row["Cảnh báo"]
            if SAME_STORE in note:
                return ["background-color: #ffd59e"] * len(row)     # cam
            if note:
                return ["background-color: #fff3b0"] * len(row)     # vàng
            return [""] * len(row)

        normal = sum(1 for r in rows if r["Lấy"])
        st.caption(f"✅ {normal} đơn tự động lấy · ⚠️ {len(rows) - normal} đơn mặc định KHÔNG lấy "
                   "(PO cũ hoặc trùng số), tích ô đầu dòng nếu muốn lấy. "
                   "Dòng màu cam: trùng mã siêu thị nhưng khác số PO.")
        if st.checkbox("Tích chọn tất cả"):
            table["Lấy"] = [("Trùng số PO" not in r["Cảnh báo"]) for r in rows]
        edited = st.data_editor(
            table.style.apply(colour, axis=1).format({"Tiền trước VAT": "{:,.0f}"}, na_rep=""),
            hide_index=True, use_container_width=True,
            disabled=[c for c in table.columns if c != "Lấy"], key=f"table{max_age}")
        chosen = [o for o, take in zip(matched, edited["Lấy"]) if take]

    if st.button(f"📤 Xuất file ({len(chosen)} đơn)", type="primary",
                 use_container_width=True, disabled=not chosen):
        try:
            with st.spinner("Đang điền form..."):
                out, _ = fill(template.getvalue(), chosen, stores)
                po_pdf = merge_pdf([f.getvalue() for f in pdfs], chosen)
        except ValueError as e:
            st.error(str(e))
            return
        st.session_state.done = (out, po_pdf, [(o.chain, o.po) for o in chosen], today)

    done = st.session_state.get("done")
    if done:
        out, po_pdf, keys, day = done
        if Counter(keys) != Counter((o.chain, o.po) for o in chosen):
            st.info("Bạn vừa đổi danh sách chọn. Bấm **Xuất file** lại để cập nhật.")
        else:
            st.success(f"Đã lên form {len(keys)} PO.")
            a, b = st.columns(2)
            a.download_button("⬇️ Tải Form MT10", out, f"Form_Hang_MT10_{day:%d%m%Y}.xlsx",
                              "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                              type="primary", use_container_width=True)
            b.download_button("⬇️ Tải PDF các PO đã lên form", po_pdf,
                              f"Cac_PO_da_len_form_{day:%d%m%Y}.pdf", "application/pdf",
                              type="primary", use_container_width=True)

    if unmatched:
        with st.expander(f"🔎 {len(unmatched)} PO của cửa hàng CHƯA khớp MCL "
                         "(bổ sung vào MCL hoặc kiểm tra tay)"):
            st.dataframe(pd.DataFrame(
                [{"Hệ thống": o.chain, "Mã CH": o.store, "Địa chỉ": o.address, "Số PO": o.po,
                  "Cảnh báo": " · ".join(filter(None, [SAME_STORE if o in same_store else "",
                                                     o.hold, *o.problems])), "Tiền trước VAT": o.stated_total}
                 for o in unmatched]), hide_index=True, use_container_width=True)

    # trang cần in: chỉ liệt kê file có từ 2 trang trở lên
    page_count = [len(PdfReader(f).pages) for f in pdfs]
    pages = {}
    for o in matched:
        if page_count[o.file] > 1:
            pages.setdefault(o.file, set()).update(o.pages)
    page_list = [{"File": pdfs[i].name, "Trang đã lên form": ",".join(map(str, sorted(n)))}
                 for i, n in sorted(pages.items())]
    with st.expander(f"📄 Danh sách trang đã khớp (trước khi tích chọn): "
                     f"{len(page_list)} file nhiều trang"):
        st.dataframe(pd.DataFrame(page_list), hide_index=True, use_container_width=True)

    stores_missing = dict.fromkeys(
        f"  - {o.chain}||{o.store} ({o.address})" for o in unmatched)
    with st.expander("📋 Xem log gốc đầy đủ (dạng dòng lệnh)"):
        st.code("\n".join(log + [
            "", "=" * 60,
            f"Tổng số file PDF đã đọc : {read_ok}",
            f"Tổng đơn parse được     : {len(orders)}",
            f"Khớp được với MCL       : {len(matched)}",
            f"KHÔNG khớp MCL          : {len(stores_missing)} mã/tên cửa hàng",
            f"PO trùng siêu thị, khác số PO : {len(same_store)}",
            f"Trang/file BỊ SÓT       : {len(errors)}",
            "  Danh sách chưa khớp (cần bổ sung MCL hoặc kiểm tra tay):", *stores_missing,
            "", "Các trang đã lên form (để in), chỉ file từ 2 trang trở lên:",
            *[f"  {r['File']}: {r['Trang đã lên form']}" for r in page_list],
        ]), language=None)

    exchange = [f"{o.chain} {o.store} (PO {o.po}): {n}" for o in matched for n in o.notes]
    if exchange:
        st.info("**Yêu cầu đổi hàng ghi trên PO (chưa điền vào sheet ĐỔI):**\n\n"
                + "\n".join(f"- {n}" for n in exchange))


tab_po, tab_bot = st.tabs(["📦 PO → Form", "🤖 Trợ lý đặt hàng"])
with tab_po:
    po_tab()
with tab_bot:
    assistant_tab()
