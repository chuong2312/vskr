# Kế hoạch: 09 — Chuỗi nhà cung cấp LLM miễn phí làm đường phụ cho Gemini

## 1. Mục tiêu & Điều kiện hoàn thành (Definition of Done)
- **Mục tiêu:** Yêu cầu của chủ dự án: "mình muốn dùng nhiều api key miễn phí của các model khác nhau nếu api này hết lượt thì dùng cái khác". Khi Gemini hết lượt (HTTP 429), lỗi 5xx hoặc quá thời gian chờ, tự chuyển sang nhà cung cấp kế tiếp trong danh sách; hết mọi bên thì giữ đường local (Ollama) như hiện nay. Mỗi nhà cung cấp đúng một khoá API.
- **Điều kiện hoàn thành (DoD):**
  - [ ] Cờ `llm_fallback.enabled: false` mặc định; khi tắt, đường Gemini chạy y như `main` (cùng prompt, cùng hành vi).
  - [ ] Test bằng `httpx.MockTransport` phủ: 429 chuyển bên, `Retry-After` cooldown đúng, 5xx/quá thời gian chờ chuyển bên, hết mọi bên về local, nội dung không qua `shareable_outside` thì không bên nào được gọi, khách không kích hoạt, thiếu khoá thì bỏ qua bên đó, cờ tắt không đổi hành vi.
  - [ ] `vskr doctor` có dòng chỉ báo có/không có khoá của từng bên (không in khoá).
  - [ ] Toàn bộ lệnh kiểm chứng tổng thể ở Mục 6 trả về exit code `0`.

## 2. Kết quả tra cứu (truy cập 2026-12-19)

### 2.1 Nhà cung cấp
Danh sách cộng đồng `cheahjs/free-llm-api-resources`: các địa chỉ `github.com/cheahjs/...` (trang, raw README, API) đều trả HTTP 404 ngày 2026-12-19; chỉ đọc được bản fork cũ `lloydchang/cheahjs-free-llm-api-resources` (model đã lỗi thời, không dùng làm số liệu). Vì vậy mọi con số dưới đây lấy từ trang chính thức của từng bên.

| Bên | API tương thích OpenAI | Hạn mức gói miễn phí (nguồn chính thức) | Chính sách dữ liệu |
|---|---|---|---|
| Google Gemini (đường chính, đã có) | không (REST `generateContent` riêng) | giữ nguyên `gemini.daily_budget` | Điều khoản AI Studio: dịch vụ không trả phí dùng nội dung gửi lên để cải thiện sản phẩm, người duyệt có thể đọc; "Do not submit sensitive, confidential, or personal information to the Unpaid Services" |
| Groq (đề xuất) | có, `https://api.groq.com/openai/v1` | Bảng giới hạn của Groq: `openai/gpt-oss-120b` 10 RPM, 100 RPD, 8K TPM, 200K TPD; `qwen/qwen3.8-27b` (tên model trên trang trông lạ, cần kiểm lại) cùng mức. Có header `retry-after` (giây) chỉ trên 429 | `console.groq.com/docs/your-data`: "By default, Groq does not retain customer data for inference requests"; log độ tin cậy/lạm dụng giữ tới 30 ngày. Trang này KHÔNG nói về huấn luyện; các trang thứ ba nói không huấn luyện nhưng chưa có văn bản chính thức: coi là chưa xác nhận |
| OpenRouter, model có hậu tố `:free` (đề xuất) | có, `https://openrouter.ai/api/v1` | Dưới 10 credit đã mua: 20 RPM, 50 RPD; từ 10 credit: 20 RPM, 1000 RPD. 429 có thể kèm `Retry-After`; 402 khi thiếu credit | Mỗi nhà cung cấp phía sau có chính sách riêng; OpenRouter có cài đặt riêng "cho phép định tuyến tới bên có thể huấn luyện" cho model miễn phí và model trả phí. Chủ dự án phải tắt cài đặt này; khi tắt, một số model `:free` có thể không còn định tuyến được (chưa kiểm) |

Loại khỏi danh sách và lý do:
- Cerebras: trang giới hạn chính thức chỉ có "Free Trial" gồm 5 USD tín dụng hết hạn sau 30 ngày, không phải gói miễn phí thường trực; chưa tìm được văn bản chính thức nói không huấn luyện.
- Mistral La Plateforme: trang tier chính thức hiện ghi chế độ Free "không có API usage" (HTTP 402 cho tới khi nạp tiền); gói Experiment trong bản fork cũ đòi chấp nhận huấn luyện và xác minh số điện thoại, chưa kiểm được trên trang hiện tại.

Số lượng chốt: 2 bên phụ (Groq, OpenRouter) sau Gemini. Thứ tự mặc định: Gemini, Groq, OpenRouter, local.

### 2.2 Điều khoản về nhiều tài khoản/khoá
- Google APIs ToS mục 2(d): "You agree to, and will not attempt to circumvent, such limitations documented with each API" (`developers.google.com/terms`). Điều khoản không nêu riêng "nhiều project", nhưng việc lập thêm project/tài khoản để lách hạn mức có thể bị coi là lách.
- OpenRouter: "Making additional accounts or API keys will not affect your rate limits, as we govern capacity globally" (`openrouter.ai/docs/api-reference/limits`): thêm khoá cũng vô ích.
- Thiết kế: mỗi nhà cung cấp đúng một khoá, một biến môi trường; không có cơ chế xoay vòng nhiều khoá cùng một bên. Tăng sức chứa bằng cách thêm nhà cung cấp khác, không phải thêm khoá.

### 2.3 Mẫu được dùng rộng rãi
LiteLLM Router (`docs.litellm.ai/docs/routing`): `fallbacks` sang nhóm model khác, `cooldown_time` mặc định 5 giây, `allowed_fails`, 429 làm cooldown ngay (hoặc đếm lỗi nếu có `allowed_fails`), 401/404/408 cũng cooldown, backoff mũ cho RateLimitError. Không cài LiteLLM; làm bản tối thiểu bằng `httpx` (đã có trong `backend/requirements`): danh sách có thứ tự, cooldown theo từng bên, bỏ qua bên đang cooldown.

Nguồn đã mở: `console.groq.com/docs/rate-limits`, `console.groq.com/docs/your-data`, `console.groq.com/docs/openai`, `openrouter.ai/docs/api-reference/limits`, `openrouter.ai/docs/api-reference/errors`, `openrouter.ai/docs/guides/privacy/logging`, `inference-docs.cerebras.ai/support/rate-limits`, `docs.mistral.ai/deployment/laplateforme/tier/`, `aistudio.google.com/docs/terms`, `developers.google.com/terms`, `docs.litellm.ai/docs/routing`.

## 3. Thiết kế

### 3.1 Cấu hình (`configs/models.yaml`, mục mới `llm_fallback`)
```yaml
llm_fallback:
  enabled: false                # tắt hẳn thì đường Gemini y như cũ
  cooldown_default_s: ...       # nghỉ khi 429 không có Retry-After
  cooldown_error_s: ...         # nghỉ khi 5xx / quá thời gian chờ / lỗi mạng
  daily_threshold_s: ...        # Retry-After >= số này coi là hết lượt trong ngày: nghỉ tới hết ngày
  providers:                    # thứ tự thử
    - name: groq
      enabled: false            # bật từng model sau khi đo (mục 5)
      base_url: https://api.groq.com/openai/v1
      api_key_env: GROQ_API_KEY
      model: openai/gpt-oss-120b
      temperature: ...
      max_output_tokens: ...
      timeout_s: ...
      num_ctx: ...              # ngân sách nguồn (token, ước 2 ký tự/token như gemini.num_ctx) của riêng bên này
      reset_tz: UTC             # múi giờ tính "hết ngày" của bên này (bắt buộc với bên bật; không có khoá chung)
```
- Mọi con số nằm trong YAML; code không có số dự phòng. Thiếu khoá cấu hình thì ném `ProviderError` nêu đúng tên, ví dụ `llm_fallback.providers[0].model`. Chỉ kiểm bên có `enabled: true`.
- Khoá API chỉ đọc từ biến môi trường do `.env` nạp, mỗi bên một tên biến (`api_key_env`, phải khớp `^[A-Z][A-Z0-9_]*_API_KEY$`); không ghi khoá vào file nào, không đưa khoá vào thông báo lỗi. `base_url` phải `https://` (http chỉ loopback, dùng lại `gemini._check_base_url`).

### 3.2 Luật riêng tư (giống Gemini, không nới)
- Mọi bên ngoài máy chỉ nhận nội dung đã qua `visibility.shareable_outside`: chuỗi chỉ được gọi từ `router.ask_gemini`, mà `Service._ask_gemini`/`_overview_by_gemini` đã lọc trước; không có đường vào khác.
- Khách không bao giờ kích hoạt (`escalation_reason`, `overview_allowed` giữ nguyên kiểm vai trò); giữ nguyên `gemini.escalate_on_refusal_roles`, `deep_roles`, `overview_roles`.
- Cờ `llm_fallback.enabled` chỉ thêm điều kiện "có bên phụ sẵn sàng" vào `available`; vai trò quyết định ai được kích hoạt vẫn là các khoá `gemini.*_roles`.

### 3.3 Ngân sách ngữ cảnh khác nhau giữa các bên
Đường Hỏi sâu/từ chối dùng `gemini.num_ctx` (32768); đường tóm tắt cả video dùng `gemini.overview_num_ctx` (32768 token). Groq `gpt-oss-120b` chỉ có 8K TPM nên một lần gọi 32768 token chắc chắn bị 429.
- Hỏi sâu / từ chối: gói lại theo `min(ngân sách yêu cầu, providers[].num_ctx)` bằng `qa.build_messages` (prompt giống hệt, chỉ nguồn bị rút gọn nhiều hơn).
- Tóm tắt cả video: bỏ qua bên có `num_ctx` nhỏ hơn ngân sách yêu cầu. Lý do: ghi chú gửi kèm khẳng định "toàn bộ nội dung" đúng sự thật chỉ khi mọi phần vừa ngân sách (`time_range.chunks_fit`); gói lại nhỏ hơn sẽ làm ghi chú sai. Bên bị bỏ qua không bị cooldown.

### 3.4 Cooldown
- 429 có `Retry-After` (giây): nghỉ đúng số giây đó. `Retry-After >= daily_threshold_s` hoặc 402/401/403: nghỉ tới nửa đêm theo `reset_tz`. 429 không có `Retry-After`: `cooldown_default_s`.
- 5xx, quá thời gian chờ, lỗi mạng: `cooldown_error_s`. Lỗi 4xx khác (400...) do yêu cầu: chuyển bên nhưng không cooldown.
- Trạng thái cooldown lưu trong bộ nhớ tiến trình (khởi động lại thì xoá; không ghi file). Giới hạn đã biết: hai tiến trình (`vskr serve` và CLI) không chia sẻ cooldown.

### 3.5 Ghi nhận và chẩn đoán
- `answered_by` ghi nhà cung cấp (`gemini`, `groq`, `openrouter`; `local` như cũ); thêm `answered_model` ghi model. `info` của lần gọi có `provider`, `model`, và `tried` (danh sách bên đã thử cùng lý do bỏ qua, không có khoá). Admin xem chi tiết, người học chỉ thấy ghi chú chung "dịch vụ ngoài máy".
- `vskr doctor` thêm dòng "LLM phụ": mỗi bên bật/tắt, "có khoá"/"CHƯA có <TÊN_BIẾN>"; không gọi mạng, không in khoá.
- Không cache phản hồi của bên phụ (Gemini có cache đĩa; bên phụ chưa, ghi là giới hạn).

## 4. Phạm vi file được phép sửa (Allowlist)
- `docs/plans/09-llm-fallback-chain-2026-12-19.md` — kế hoạch này
- `configs/models.yaml` — mục `llm_fallback` (tắt)
- `backend/src/vskr/llm/fallback.py` (mới) — chuỗi nhà cung cấp, cooldown, gọi `/chat/completions`
- `backend/src/vskr/llm/router.py` — `ask_gemini` thử chuỗi khi Gemini lỗi; `escalation_reason`/`overview_allowed` tính thêm bên phụ
- `backend/src/vskr/service.py` — `answered_by` theo nhà cung cấp (2 chỗ), thêm `answered_model`
- `backend/src/vskr/doctor.py` — dòng báo
- `backend/src/vskr/api/public.py`, `web/user/app.js`, `web/admin/admin.js` — hiển thị ghi chú bên ngoài (bước cuối, làm sau cùng)
- `tests/test_llm_fallback.py` (mới), `tests/test_doctor.py` — test
- `docs/ARCHITECTURE.md` — thêm `fallback` vào dòng danh mục `backend/src/vskr/llm/` (bổ sung khi soát tích hợp)
- `.env.example` — 2 dòng mẫu để trống `GROQ_API_KEY=`, `OPENROUTER_API_KEY=` (bổ sung khi soát tích hợp)

## 5. Giao thức đo trước khi bật từng model (chủ dự án chạy, agent KHÔNG gọi API thật)
Chỉ chạy khi chủ dự án đã có khoá. Mỗi model đo riêng, mặc định `providers[].enabled: false` cho tới khi đạt.
1. Bộ câu: các câu hỏi đã dùng trong đo Gemini (193 câu mở rộng, nhóm test), chỉ nguồn `shareable_outside`; chạy cùng prompt cho model ứng viên và baseline (Gemini đã bật).
2. Chấm mù độc lập 2 người chấm (`grader-opus`, `grader-sonnet`), mỗi người không biết bên nào trả lời, theo tiêu chí có sẵn của đợt đo Gemini (đúng, có trích dẫn, không bịa).
3. Luật quyết định đặt TRƯỚC khi chạy: bật model khi (a) tỉ lệ câu đúng không thấp hơn baseline Gemini quá 5 điểm phần trăm theo cả hai người chấm, (b) tỉ lệ câu có khẳng định không có trong nguồn không cao hơn baseline, (c) cả hai người chấm cùng kết luận. Không đạt một điều kiện: giữ tắt. Số 5 điểm là ngưỡng thiết kế, chủ dự án có thể đổi trước khi đo.
4. Ghi số liệu và quyết định vào `docs/STATUS.md` sau khi đo (không nằm trong phạm vi của agent làm kế hoạch này).

## 6. Các bước thực thi (tối đa 1–2 file mỗi bước)
1. Kế hoạch này (commit riêng, trước khi sửa code).
2. `configs/models.yaml` + `backend/src/vskr/llm/fallback.py` + test lõi: mục cấu hình tắt, kiểm cấu hình, gọi `/chat/completions`, cooldown, chuỗi chuyển bên.
3. `backend/src/vskr/llm/router.py` (+ test): nối chuỗi vào `ask_gemini`, `available` mở rộng, gói lại ngân sách hoặc bỏ qua theo mục 3.3.
4. `backend/src/vskr/service.py`: `answered_by`/`answered_model` theo nhà cung cấp.
5. `backend/src/vskr/doctor.py` + `tests/test_doctor.py`: dòng chẩn đoán.
6. (nếu còn thời gian) giao diện: ghi chú "do dịch vụ ngoài máy trả lời".

Lệnh verify mỗi bước: `PYTHONPATH=backend/src ~/vskr/.venv/bin/python -m unittest tests.test_llm_fallback tests.test_gemini_router`

## 7. Lệnh kiểm chứng tổng thể trước khi commit
```bash
VSKR_COOKIE_SECURE=false PYTHONPATH=backend/src ~/vskr/.venv/bin/python -m unittest discover -s tests -t .
node tests/web/test_admin_url_safety.cjs && node --check web/admin/admin.js && node --check web/admin/url-safety.js && node --check web/user/app.js && node --check web/user/login.js && node --check web/user/sw.js && node --check web/shared/api.js
```

## 8. Phạm vi cấm đụng (Denylist) & rủi ro
- Không sửa `docs/STATUS.md`, `docs/DECISIONS.md`, `data/eval/questions.jsonl`, `backend/requirements/*.txt`, `backend/pyproject.toml`. Không cài thư viện, không gọi API thật, không đọc `.env` hay `data/` thật.
- **Rủi ro chính:** gửi nội dung công khai tới thêm bên thứ ba (đã chặn bằng `shareable_outside`, mặc định tắt cả cờ chung lẫn từng bên); chất lượng tiếng Việt của model bên phụ chưa đo (nên từng bên tắt tới khi đạt mục 5); Groq chưa xác nhận bằng văn bản chính thức về huấn luyện; cooldown chỉ trong bộ nhớ.
- **Mốc commit trước khi sửa:** `fa36870` (origin/main lúc bắt đầu).
- **Cách rollback:** `git revert` từng commit; vì cờ tắt mặc định nên đường Gemini không đổi nếu chưa bật.

## 9. Soát khi tích hợp (2026-12-19)
- **Cờ tắt:** `ask_gemini` gọi thẳng `generate` như trước, `info` không có `provider`, nên `answered_by` vẫn là `gemini` và người học vẫn thấy "do Gemini trả lời". Khác biệt duy nhất: payload của Service có thêm khoá `answered_model` (chỉ admin thấy; `/api/ask` của người học dựng lại response từng khoá và test chặn khoá này).
- **Riêng tư:** bên phụ dùng đúng danh sách `hits` mà `Service._ask_gemini`/`_overview_by_gemini` đã lọc bằng `shareable_outside` (`service.py:346`, `:387`); không có đường gọi khác.
- **PWA:** `app.js` có thêm ghi chú "dịch vụ AI ngoài máy", nhưng ghi chú này chỉ hiện khi cờ bật, nên nhánh này không tăng phiên bản. PR giao diện T5 (kế hoạch 11) đã tăng lên v40/r23, và service worker luôn lấy bản mới qua mạng trước.
- **Tài liệu:** thêm `fallback` vào danh mục `llm/` trong `docs/ARCHITECTURE.md` và thêm 2 dòng khoá mẫu vào `.env.example`. Hợp đồng API chưa ghi `answered_by` nên chưa cần sửa.
- **Kiểm chứng:** 1253 test OK, 7 lệnh kiểm JS exit 0.
