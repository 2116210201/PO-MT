# Xử lý PO -> Form MT10

## Chạy trên máy tính
1. Cài Python 3.11 trở lên (python.org, nhớ tick "Add to PATH").
2. Mở cửa sổ lệnh trong thư mục này:
       pip install -r requirements.txt
       python -m streamlit run app.py

## Đưa lên mạng để có link
1. Tạo tài khoản github.com, tạo repository (chọn Private), tải toàn bộ file lên
   (gồm cả thư mục .streamlit). KHÔNG tải file PO và file Excel lên.
2. Vào share.streamlit.io, đăng nhập bằng GitHub, Create app, chọn repository, file chính app.py.

## Khi cần sửa
- Sản phẩm mới / mã vạch mới: bảng BARCODES, CUPS, FLAVOR_CUPS, FINELIFE_SKU đầu file po.py.
- Cửa hàng mới: thêm vào sheet MCL của file mẫu (cột "Hệ thống" và "MÃ CH THEO HỆ THỐNG").
- Chuỗi siêu thị mới: gửi PDF PO mẫu để viết thêm phần đọc.
