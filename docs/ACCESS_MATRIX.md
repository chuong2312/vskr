# Ma trận quyền truy cập VSKR

Ma trận này là danh sách tường minh để đối chiếu quyền ở server. Route `/api/*`
mới phải được phân loại trước khi được thêm vào ứng dụng; không suy luận quyền
từ việc ẩn nút hoặc đường dẫn trong giao diện.

## Route giao diện

| Method | Route | Quyền mục tiêu | Dữ liệu cần bảo vệ |
|---|---|---|---|
| `GET` | `/` | Public | Trả app người dùng; khách được hỏi trên thư viện chung, không có lịch sử đã lưu. Không chứa HTML/JS của quản trị. |
| `GET` | `/login`, `/register` | Public | Form đăng nhập hoặc tự đăng ký người học; phản hồi không được lưu trong browser HTTP cache. |
| `GET` | `/favicon.ico` | Public | Icon của ứng dụng người học. |
| `GET` | `/user/assets/*` | Public | Chỉ bundle người dùng; không chứa endpoint quản trị. |
| `GET` | `/admin/login` | Public | Chỉ trang đăng nhập; không tải bundle quản trị trước xác thực. |
| `GET` | `/admin/login/assets/*` | Public | Chỉ CSS/JS tối thiểu của form đăng nhập; không chứa logic quản trị. |
| `GET` | `/admin`, `/admin/` | Admin session | Phiên hợp lệ nhận HTML quản trị; chưa đăng nhập được chuyển hướng tới `/admin/login`. |
| `GET` | `/admin/assets/*` | Admin session | JS/CSS/assets quản trị; bảo vệ tại route, không mount static công khai. |

## API

| Method | Route | Quyền mục tiêu | Trường nhạy cảm / quy tắc response |
|---|---|---|---|
| `GET` | `/api/videos` | Public guest, learner session hoặc admin session | Khách chỉ thấy video dùng chung; learner thấy nội dung dùng chung và của mình; admin thấy toàn bộ. Chỉ nội dung đã index sẵn sàng; bỏ job, lỗi, đường dẫn và metadata nội bộ. Như `/api/catalog`: riêng mục của chính người xem có thêm `visibility` và `review_note`. |
| `GET` | `/api/catalog` *(mới)* | Public guest, learner session hoặc admin session | Khách chỉ thấy thư viện dùng chung; learner thấy nội dung dùng chung và của mình; admin thấy toàn bộ. Không trả filename nội bộ, đường dẫn, trạng thái hay job; riêng mục của chính người xem có thêm `visibility` và `review_note` (lý do admin trả lại), người khác không nhận hai trường này. Mỗi video có `chapter_count`, mỗi tài liệu có `file_type` (chỉ đuôi file như PDF, không phải tên file) cho thẻ ở trang Thư viện. |
| `POST` | `/api/ingest` | Guest hoặc learner session | Bắt buộc truyền `project_id` thuộc owner; nội dung mới mặc định `private`. Guest ghi dữ liệu bị giới hạn 10 request/IP/giờ, ngoài hạn mức theo vai trò. Guest URL ingest mặc định tắt; chỉ cho phép khi `ingest.guest_url_ingest_enabled` và `VSKR_EGRESS_FIREWALL_CONFIRMED=true`. Learner URL ingest cũng cần `VSKR_EGRESS_FIREWALL_CONFIRMED=true` (chưa có thì 403, upload file vẫn được), trừ khi chủ dự án bật `ingest.learner_url_ingest_without_firewall` để chấp nhận rủi ro (SECURITY-REVIEW #7). URL chỉ cho phép domain cấu hình; native HTTP transport kiểm tra/pin IP và redirect; FFmpegFD/HlsFD cùng downloader không allowlist bị từ chối. Egress firewall/container chặn địa chỉ không global trên IPv4/IPv6 vẫn là điều kiện bắt buộc. Admin không dùng route này. |
| `POST` | `/api/documents` | Guest hoặc learner session | Bắt buộc truyền `project_id` thuộc owner; tài liệu mới mặc định `private`. Guest ghi dữ liệu bị giới hạn 10 request/IP/giờ, ngoài hạn mức theo vai trò. Admin không dùng route này. |
| `GET` | `/api/jobs/{job_id}` | Chủ job (admin session xem đầy đủ) | Người học chỉ xem job do tài khoản mình tạo, response tối thiểu; admin dùng session quản trị để xem diagnostic. |
| `GET` | `/api/videos/{video_id}/file` | Public guest, learner session hoặc admin session | Khách chỉ mở file video dùng chung; learner mở nội dung dùng chung và của mình; admin mở toàn bộ. Admin mở video chưa công khai (riêng tư hoặc chờ duyệt) thì ghi `content.view` vào audit, mỗi video tối đa một lần trong `audit.view_window_s` giây. Kiểm tra trạng thái index và vị trí file. |
| `GET` | `/api/videos/{video_id}/outline` | Public guest, learner session hoặc admin session | Chương (`chapters.json`), lời giảng (`transcript.json`) và chữ trên màn hình của video cho các tab ở khung video; quyền như route file video (khách chỉ nội dung dùng chung, learner dùng chung và của mình, admin toàn bộ; không được xem thì 404 như không có video). Chữ màn hình lấy đúng phần chỉ mục dùng (`index.screen_sources`): đã lọc chữ rác và dòng có dãy số dài. Admin xem video chưa công khai thì ghi `content.view` như route file video. |
| `GET` | `/api/documents/{document_id}/sections/{section}` | Public guest, learner session hoặc admin session | Khách chỉ mở mục tài liệu dùng chung; learner mở nội dung dùng chung và của mình; admin mở toàn bộ. Admin mở tài liệu chưa công khai thì ghi `content.view` vào audit như route file video. |
| `POST` | `/api/ask` | Public guest; learner session + CSRF; hoặc admin session + CSRF | Khách tìm nội dung dùng chung và private do chính guest cookie còn hạn sở hữu (hạn trượt 30 ngày, server kiểm bằng bảng `guest_identities`; token quá hạn bị coi là khách mới), không lưu lịch sử; không được đọc private của guest khác. Learner tìm nội dung dùng chung và của mình, lưu lượt hỏi theo tài khoản. Không nhận retrieval mode từ client; learner/guest dùng hybrid vector + BM25. Response chỉ chứa nguồn được phép xem; nếu không có citation hợp lệ thì `sources` là mảng rỗng. Trường tuỳ chọn `intent` (chỉ nhận `"overview"`, giá trị khác 422; khi `retrieval.overview_route` bật thì coi câu hỏi là tóm tắt cả video, nếu không chọn một video thì trả câu nhắc `notice: true`) cho mọi vai trò, không thêm quyền xem. Trường tuỳ chọn `time_from`/`time_to` (giây, 0 đến `retrieval.time_max_s`, `time_to` không nhỏ hơn `time_from`, sai thì 422) chỉ có tác dụng khi `source_type` là `video` và `scope_type` là `source`; đoạn theo thời gian vẫn lọc bằng cùng `allowed_sources` và `visibility.is_visible`, không thêm quyền. Câu hỏi theo khoảng của khách chỉ được tối đa `limits.guest.time_max_windows` phần map-reduce (learner theo `retrieval.time_max_windows`); quá thì trả câu nhắc `notice: true`, không gọi LLM. Với câu hỏi theo khoảng `map_reduce` có kết quả, response có thêm `part_summaries` (danh sách bản tóm tắt tự động của từng phần lá đã lọc link an toàn và lọc cùng quyền xem với `sources`, bỏ qua khi `no_sources`). Khi `gemini.enabled` và vai trò nằm trong `gemini.escalate_on_refusal_roles` (khách không bao giờ), câu hỏi thường mà Ollama từ chối dù có nguồn được server chuyển lên Gemini, chỉ kèm nguồn qua `visibility.shareable_outside` (`public` không có chủ hoặc admin đã duyệt) trong số nguồn người hỏi được xem; mặc định chỉ `admin` (câu hỏi cũng được gửi đi); response có thêm `answered_by: "gemini"` khi Gemini trả lời, không có chi tiết Gemini. |
| `GET` | `/api/conversations` | Learner session | Chỉ danh sách cuộc trò chuyện của tài khoản hiện tại. |
| `GET` | `/api/conversations/{conversation_id}` | Learner session | Chỉ nội dung hỏi đáp, `sources` và (nếu có) `part_summaries` đã làm sạch link của chủ cuộc trò chuyện; ID của tài khoản khác trả `404`. |
| `PATCH` | `/api/conversations/{conversation_id}` | Learner session + CSRF | Đổi tên cuộc trò chuyện của chính tài khoản hiện tại; tối đa 72 ký tự. |
| `DELETE` | `/api/conversations/{conversation_id}` | Learner session + CSRF | Chỉ chủ sở hữu có thể xóa cuộc trò chuyện; xóa theo cascade các lượt hỏi đáp đã lưu. |
| `PUT` | `/api/feedback` | Learner session + CSRF | Đặt 👍 (`1`), 👎 (`-1`) hoặc bỏ chọn (`0`) cho một lượt của chính tài khoản; lượt của người khác trả `404`; khách và admin không có quyền (`401`/`403`). Mỗi lượt giữ một dòng, không lưu IP hay ghi chú, xoá theo cascade khi xoá hội thoại. Hạn mức `limits.user.feedback_per_hour` theo tài khoản, vượt thì `429` kèm `Retry-After`. |
| `GET` | `/api/admin/feedback` | Admin session | Chỉ đọc, lọc theo `rating` (`-1` mặc định hoặc `1`), phân trang `limit`/`offset`. Trả câu hỏi, câu trả lời rút gọn, nguồn và ngày (không có giờ) của các lượt bị đánh giá; không trả `user_id`, `conversation_id` hay `turn_id` (admin không biết ai bấm). Còn lại có chủ ý: câu hỏi do người học tự gõ (có thể chứa tên) và tiêu đề nguồn (có thể là học liệu riêng; admin vốn xem được mọi học liệu); người học được báo trước bằng dòng thông báo dưới nút. |
| `POST` | `/api/admin/ask` *(mới)* | Admin session + CSRF | Cho phép chọn retrieval mode, lọc theo một `video_id` (và `intent`: `"overview"` như `/api/ask`) kèm khoảng `time_from`/`time_to` (giây, 0 đến `retrieval.time_max_s`, `time_to` không nhỏ hơn `time_from`; thiếu `video_id` hoặc sai mốc trả 422, không thấy video trả 404) và trả timing/diagnostic cho màn thử hỏi. Trường `deep` ("Hỏi sâu") chuyển câu hỏi lên Gemini khi `admin` nằm trong `gemini.deep_roles`, chỉ với nguồn qua `visibility.shareable_outside`; response có `answered_by` và mục `gemini` (lý do, trạng thái, model, lỗi đã bỏ khoá). Không trả path hoặc exception thô. |
| `GET` | `/api/status` | Public guest, learner session hoặc admin session | Chỉ `{"ready": bool}`. Không lộ `error`, `phase`, `gpu_busy` hay chi tiết kết nối. |
| `GET` | `/api/auth/me` | Public | Không có phiên: `{"admin": false}`; có phiên hợp lệ: `{"admin": true, "csrf_token": ..., "admin_url": "/admin"}` để UI chỉ hiện liên kết quản trị sau khi xác thực. Không trả session token. |
| `POST` | `/api/auth/login` | Public | Throttle theo IP và username. Thông báo lỗi chung; không trả hash hoặc chi tiết xác thực. Cookie session chỉ qua `Set-Cookie`, không trả token trong JSON. Thiếu hoặc rỗng tên đăng nhập thì trả 422 và ghi audit `auth.login.failure` (`invalid_request`), không còn lỗi 500. |
| `POST` | `/api/auth/logout` | Public auth route; yêu cầu phiên hợp lệ và CSRF | Thu hồi session phía server và xóa cookie; không nhận session token trong body. |
| `POST` | `/api/user/auth/register` | Public + rate limit | Người học tự tạo tài khoản và đăng nhập ngay, không cần admin duyệt hoặc mã mời. Mật khẩu được băm Argon2id; không trả hash/session token. |
| `POST` | `/api/user/auth/login` | Public + rate limit | Thông báo lỗi chung, cookie HttpOnly và CSRF token riêng; không trả session token. |
| `GET` | `/api/user/auth/config` | Public | Cho biết đăng ký người học đang mở; không có quy trình cấp mã mời. |
| `GET` | `/api/user/me` | Public hoặc learner session | Trả tài khoản hiện tại hoặc `null`, CSRF token, hạn mức hiệu lực và cờ tính năng giao diện (`features.overview_route`). |
| `GET` | `/api/user/auth/me` | Learner session | Tên tài khoản, CSRF token, hạn mức và cờ tính năng giao diện (`features.overview_route`); không trả session token. |
| `POST` | `/api/user/auth/logout` | Learner session + CSRF | Thu hồi phiên server-side và xóa cookie. |
| `GET` | `/api/my/jobs`, `/api/jobs/{job_id}` | Chủ job hoặc guest cookie | Chỉ trả tác vụ do danh tính hiện tại tạo; admin dùng `/api/admin/jobs`. |
| `GET` | `/api/projects` | Guest hoặc learner session | Liệt kê project của owner hiện tại; GET không tạo project mặc định. Danh tính guest chỉ được lưu trong HttpOnly cookie, không trả owner ID. Cookie có max-age 30 ngày ở trình duyệt; server chưa thực thi hết hạn cho token đã bị sao chép và gửi lại. |
| `POST` | `/api/projects` | Guest hoặc learner session | Tạo project cho owner hiện tại; giới hạn 20 project mỗi owner. Guest bị giới hạn 10 lần tạo project/IP/giờ kể cả khi tự đổi cookie. |
| `POST` | `/api/my/content/{kind}/{id}/visibility` | Chủ nội dung | Chỉ chuyển `private` hoặc `pending`; admin duyệt sang `public`. Xoá lý do trả lại cũ (`review_note`). Gửi duyệt (`pending`) thì ghi `submitted_at`, rút về `private` thì xoá. |
| `DELETE` | `/api/my/content/{kind}/{id}` | Chủ nội dung | Chỉ xóa nội dung do danh tính hiện tại tạo. |
| `GET` | `/api/admin/content` | Admin session | Liệt kê nội dung theo visibility, ưu tiên nội dung chờ duyệt. Kèm lý do trả lại, lúc chủ gửi duyệt (`submitted_at`), thời lượng, nguồn và đường dẫn gốc của video, loại file của tài liệu; không có đường dẫn file trên máy. |
| `POST` | `/api/admin/content/{kind}/{id}/visibility` | Admin session + CSRF | Duyệt, từ chối hoặc thay đổi visibility; ghi audit. Ghi thêm `visibility_set_by: admin` (chủ nội dung đổi thì ghi `owner`); chỉ học liệu `public` không có chủ hoặc có dấu admin này mới được gửi ra dịch vụ ngoài như Gemini (`visibility.shareable_outside`). Đưa nội dung có chủ về `private` (trả lại, gỡ công khai) bắt buộc `note` 1–500 ký tự, lưu thành `review_note`; duyệt hoặc chủ gửi lại thì xoá. |
| `GET` | `/api/library` | Admin session | Có job, trạng thái, URL nguồn, filename và thông tin quản lý; chỉ hiển thị cho admin. Loại đường dẫn filesystem, exception/stack trace và chuỗi lỗi thô. |
| `POST` | `/api/jobs/{job_id}/retry` | Admin session + CSRF | Chỉ trả ID/trạng thái tác vụ mới; không trả nguồn hoặc đường dẫn trên đĩa. |
| `DELETE` | `/api/jobs/{job_id}` | Admin session + CSRF | Kết quả xóa tối thiểu; không phản chiếu `_source` hoặc path. |
| `DELETE` | `/api/videos/{video_id}` | Admin session + CSRF | Kết quả xóa tối thiểu; thông báo lỗi không chứa path hoặc stack trace. `reload_warning` là `null` khi đã nạp lại chỉ mục, hoặc câu cảnh báo khi đã xoá mà chưa nạp được chỉ mục mới. |
| `DELETE` | `/api/documents/{document_id}` | Admin session + CSRF | Kết quả xóa tối thiểu; thông báo lỗi không chứa path hoặc stack trace. `reload_warning` như route xoá video. |
| `POST` | `/api/reload` | Admin session + CSRF | Trả trạng thái đã làm sạch; chi tiết lỗi kỹ thuật chỉ ở log/admin diagnostic an toàn. Nạp lỗi thì trả 500 (service cũ, nếu có, vẫn chạy) và audit `index.reload` ghi `error`. |
| `GET` | `/api/admin/status` *(mới)* | Admin session | Trạng thái đầy đủ cho dashboard: `ready`, phase, GPU busy, `gpu_waiting` (số câu hỏi và số bước job đang xếp hàng chờ khoá GPU), số lượng nội dung, index và Ollama. Không trả stack trace, path hoặc exception thô. |
| `GET` | `/api/eval/questions` | Admin session | Bộ câu hỏi và nguồn tham chiếu; chỉ dành cho admin. |
| `GET` | `/api/eval/results` | Admin session | Kết quả và cấu hình evaluation; chỉ dành cho admin. |
| `POST` | `/api/eval/questions` | Admin session + CSRF | Ghi bộ câu hỏi; lỗi validation không tiết lộ file path. |
| `POST` | `/api/eval/questions/import` | Admin session + CSRF | Xác thực trước khi parse multipart; body JSONL tối đa 5 MB và lỗi parse được làm sạch. |
| `DELETE` | `/api/eval/questions/{question_id}` | Admin session + CSRF | Xóa câu hỏi; response tối thiểu. |
| `POST` | `/api/eval/run` | Admin session + CSRF | Có thể chiếm tài nguyên retrieval; chỉ admin. Kết quả evaluation không chứa path nội bộ. |
| `GET` | `/api/graph` | Admin session | Truy vấn, nội dung node/edge, IDs và điểm retrieval chỉ dành cho admin. |
| `GET` | `/api/audit` *(mới)* | Admin session | Tối đa 200 sự kiện gần nhất; không bao giờ chứa mật khẩu, cookie, token hoặc IP thô. |
| `GET` | `/api/admin/users` | Admin session | Tên tài khoản, ngày tạo và trạng thái; không trả hash hay session. |
| `POST` | `/api/admin/users/{user_id}/disable`, `/enable` | Admin session + CSRF | Thu hồi phiên tài khoản bị tắt; không xóa dữ liệu học tập. |

## Quy tắc áp dụng

- Các route quản trị ghi dữ liệu cần cookie session hợp lệ, `Origin` cùng host và
  `X-CSRF-Token` khớp session.
- Mọi route `/api/*` phải được phân loại là public auth, learner session hoặc
  admin session; route chưa phân loại phải làm kiểm thử đỏ.
- Các route mới `/api/catalog`, `/api/admin/status` và `/api/audit` được thêm để
  giữ response public tối thiểu trong khi vẫn đáp ứng dashboard quản trị.
- `/api/admin/ask` là route thử hỏi của quản trị; nó không mở rộng quyền của
  endpoint public `/api/ask`.
- Middleware `UploadBodyLimitMiddleware` giới hạn body của mọi route không phải upload ở
  `limits.max_json_body_bytes` (1 MiB) trước khi request tới route; vượt thì trả 413, kể cả
  body không có `Content-Length`. Ba route upload (`/api/ingest`, `/api/documents`,
  `/api/eval/questions/import`) giữ giới hạn theo vai và chỉ chúng mới tra phiên ở middleware.
- Danh tính khách (cookie `vskr_guest`) hết hạn phía server sau 30 ngày kể từ lần cookie được đặt lại gần nhất; chỉ các route đặt cookie (`GET`/`POST /api/projects`, `POST /api/ingest`, `POST /api/documents`) gia hạn, route chỉ đọc thì không (SECURITY-REVIEW #2).
- Truy xuất luôn áp dụng visibility ở server, kể cả khi có `project_id` hoặc
  danh sách nguồn được yêu cầu. Thiếu `visibility` được xem là `private`;
  migration một lần ghi tường minh `public` cho dữ liệu legacy không có owner
  (giữ hành vi thư viện chung cũ) và `private` cho metadata có owner. Admin ask
  là luồng duy nhất được bỏ qua lọc visibility.
- Chủ sở hữu và quyền xem chỉ đọc từ metadata của học liệu, qua một chỗ duy nhất là
  `access/visibility.py` (`owner_of`, `owned_by`, `is_visible`). Thư viện (kể cả tab
  "Của tôi"), tìm kiếm, mở file/dàn ý/mục tài liệu, hỏi theo nguồn và thao tác của chủ
  (xoá, đổi quyền xem) dùng chung luật này; chủ dạng cũ `u:<id>` được coi là người học
  `<id>` ở mọi nơi. Chủ ghi trên đoạn đã lập chỉ mục (bản chép từ meta lúc `vskr index`)
  không mở thêm quyền xem; nó chỉ được tính là "có chủ" ở đường gửi ra ngoài
  (`shareable_outside`). Kiểm từng điểm vào ở `tests/access/test_owner_rule.py`
  (kế hoạch 07).
