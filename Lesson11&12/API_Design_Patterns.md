# Bài tập về nhà Buổi 11–12: API Design Patterns

## 1. Giới thiệu API

Em chọn GitHub REST API để phân tích. Đây là API công khai cho phép các ứng dụng quản lý repository, issue, pull request và nhận thông báo về các sự kiện trên GitHub.

Base URL: `https://api.github.com`

## 2. Các design pattern được sử dụng

| Pattern | Ví dụ | Phân tích |
|---|---|---|
| Standard Methods | `GET /repos/{owner}/{repo}/issues`, `POST /repos/{owner}/{repo}/issues`, `PATCH /repos/{owner}/{repo}/issues/{issue_number}` | Sử dụng các HTTP method nhất quán để liệt kê, tạo và cập nhật issue. |
| Partial Update | `PATCH /repos/{owner}/{repo}/issues/42` với body `{"title":"Fix login"}` | Chỉ thay đổi tiêu đề, giữ nguyên các trường không được gửi. |
| Filtering | `GET /repos/{owner}/{repo}/issues?state=open&labels=bug` | Lọc các issue đang mở có nhãn bug, không cần tạo endpoint riêng cho từng điều kiện. |
| Pagination | `GET /repos/{owner}/{repo}/issues?page=2&per_page=30` | Chia danh sách thành các trang nhỏ. Header `Link` hướng dẫn client truy cập trang tiếp theo nếu có. |
| Nested Resources | `GET /repos/{owner}/{repo}/issues/42/comments` | Comment được truy cập trong ngữ cảnh issue mà nó thuộc về. |
| Cross References | Trường `user.id` trong response của issue | Định danh người tạo issue bằng ID, đồng thời nhúng một số thông tin người dùng để tiện hiển thị. |
| Webhook | `POST /repos/{owner}/{repo}/hooks`, đăng ký sự kiện `push` hoặc `issues` | GitHub gửi thông báo đến callback URL khi có sự kiện, giúp client giảm việc polling liên tục. |



## 3. Anti-pattern

GitHub REST API phân trang theo số trang. Cách này đơn giản nhưng nếu có issue được thêm hoặc xóa trong lúc người dùng chuyển trang thì kết quả có thể bị trùng hoặc thiếu.

Có thể khắc phục bằng Cursor Pagination để lấy dữ liệu từ vị trí cuối của trang trước thay vì dựa vào số trang.

## 4. Kết luận

GitHub REST API kết hợp nhiều pattern giúp endpoint dễ sử dụng, giảm dữ liệu truyền tải và hỗ trợ tích hợp theo sự kiện. Với danh sách thường xuyên thay đổi, cursor pagination là một hướng cải thiện phù hợp để hạn chế nhược điểm của phân trang theo số trang.


