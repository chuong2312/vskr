# Báo cáo thí nghiệm truy xuất ngày 2026-12-13

Tài liệu này ghi lại một vòng thí nghiệm của VSKR, viết để dùng cho nghiên cứu khoa học (NCKH). Vòng này kết hợp các cách tìm đoạn đã có, thử thêm các cách đồ thị và embedding mới, rồi chấm mù câu trả lời của cách thắng. Không cấu hình nào được bật trong dự án. Bật hay không là việc chủ dự án quyết (mục 9).

Mọi bảng số ở Phụ lục A được script `make_tables.py` sinh thẳng từ file kết quả JSON, không chép tay. Số trong thân bài lấy từ các bảng đó.

## 0. Tóm tắt

- **Cách thắng:** bge-m3 (ngữ cảnh 8192 token) kết hợp Contextual Retrieval, vẫn dùng BM25, RRF và reranker như cũ. Trên tập đo, với reranker thật (CPU int8), Recall@5 tăng từ 83/96 lên 90/96: thắng 7 câu, không thua câu nào (kiểm định dấu hai phía p = 0,0156). Cách này qua luật "thắng hơn 1 câu" của ROADMAP mục 7.
- **Câu trả lời, chấm mù bởi hai model.** Chỉ chấm 78/96 câu có đáp án mà hai hệ trả lời khác nhau; 18 câu còn lại có câu trả lời giống hệt.
  - Số câu đúng: 58/78 → 64/78 (Opus), 58/78 → 63/78 (Sonnet).
  - Số câu từ chối sai: 11/78 → 5/78 (cả hai người chấm). Trên cả 96 câu có đáp án, số câu bị từ chối (đếm máy) chỉ giảm từ 17 xuống 14.
  - Đổi lại, số câu có ý ngoài nguồn tăng: 8 → 11 (Opus), 12 → 14 (Sonnet).
  - Khi so từng cặp câu, người chấm vẫn chọn hệ gốc là tốt hơn nhiều lần hơn một chút: 13–14 lần so với 11.
  - Mọi khác biệt về câu trả lời đều chưa có ý nghĩa thống kê (p ≥ 0,146).
- **Các cách không thắng:**
  - Đồ thị: đồ thị tri thức hiện có, HippoRAG 2 rút gọn, LinearRAG rút gọn, RAPTOR, LightRAG.
  - Small-to-big.
  - Chia đoạn 256 token.
  - Kết hợp HyDE và multi-query.

  Tất cả đều không thắng khi chọn trên tập chỉnh, rồi kiểm trên tập đo.
- **Ngưỡng từ chối `min_score` = 0,0164**, chọn trên tập chỉnh:
  - Trên tập đo, ngưỡng chặn sớm 17/24 câu không có đáp án.
  - Đổi lại, nó chặn oan 2/96 câu có đáp án.

## 1. Câu hỏi nghiên cứu

1. Kết hợp các cách đã cài (Contextual Retrieval, HyDE, multi-query, đồ thị) có tìm đoạn đúng tốt hơn hệ gốc không?
2. Các cách đồ thị và cách phân cấp được giới thiệu nhiều gần đây (HippoRAG 2, LinearRAG, RAPTOR, LightRAG) có giúp gì cho bài giảng tiếng Việt không? Cách tìm câu nhỏ rồi trả đoạn lớn (small-to-big) có giúp không?
3. Đổi embedding (E5-small sang bge-m3, Vietnamese_Embedding, multilingual-e5-large) có giúp không?
4. Cách tốt nhất về tìm đoạn có làm câu trả lời cuối cùng tốt hơn không?

## 2. Dữ liệu

- **Kho:** 3 video bài giảng tiếng Việt, 218 đoạn (chỉ mục hiện tại). Đoạn có độ dài trung bình 548,9 token, trung vị 444,5 token; 96 đoạn dài hơn 512 token.
- **Câu hỏi:** bộ mở rộng ngày 2026-12-12, gồm 193 câu có đáp án và 48 câu không có đáp án.
  - 84 câu có đáp án lấy từ bộ cũ.
  - Các câu mới do agent soạn từ bản ghi lời giảng. Một agent khác kiểm độc lập: câu bị đánh giá "loại" thì bỏ, câu bị đánh giá "sửa" thì sửa (`expand-questions-2026-12-12.py`).
- **Tập chỉnh (tune) và tập đo (test):**
  - tune: 97 câu có đáp án + 24 câu không có đáp án;
  - test: 96 câu có đáp án + 24 câu không có đáp án.
- **Cách chia** (`split-tune-test-2026-12-12.json`, seed 20261212):
  - câu cũ giữ nguyên phía đã chia;
  - các câu hỏi về cùng một khoảng thời gian (IoU ≥ 0,5, cùng video) được xếp cùng phía;
  - phần còn lại cân bằng theo video và loại câu.

  Cách chia chỉ dựa trên số đếm, không dùng kết quả đo.
- **Đáp án tìm đoạn:** một đoạn được tính là đúng khi khoảng thời gian của nó chồng lên mốc nguồn của câu hỏi (`evaluation.matches_reference`).
- **Chỉ số:** Recall@5 (số câu có đoạn đúng trong top 5), top1 và MRR.

## 3. Hệ gốc

Hệ gốc (ô `base·none·orig`) là cấu hình đang chạy trong dự án:

- vector E5-small (`intfloat/multilingual-e5-small`, 512 token) và BM25;
- gộp bằng RRF (k = 60), lấy 20 ứng viên;
- reranker `BAAI/bge-reranker-v2-m3` chạy cấu hình fast8: CPU, int8 động, xét 8 ứng viên, đọc đoạn trích 256 token liên quan nhất của mỗi đoạn, lô 4;
- trả top 5.

## 4. Các cách thử

Mỗi ô của lưới được đặt tên theo dạng `chỉ mục·bảng thứ ba·câu hỏi`.

**Chỉ mục:**
- `base`: chữ của đoạn.
- `ctx`: Contextual Retrieval (Anthropic, 2024). qwen3.5:9b viết một câu ngữ cảnh cho mỗi đoạn. Câu này chỉ dùng để nhúng và cho BM25, không đưa vào prompt trả lời.

**Bảng thứ ba trong RRF:**
- `none`: không có bảng thứ ba.
- `kg`: đồ thị tri thức hiện có.
- `hippo`, `linear`, `raptor`, `lightrag`, `s2b`: các cách ở bảng dưới.

**Câu hỏi:**
- `orig`: câu gốc.
- `hyde`: thêm đoạn giả định do LLM viết.
- `mq`: thêm các câu hỏi viết lại (RAG-Fusion).
- `hyde_mq`: cả hai.

| Cách | Nguồn | Cài trong thí nghiệm | Sai khác chính so với bản gốc | Gọi LLM lúc hỏi |
|---|---|---|---|---|
| Đồ thị hiện có (`kg`) | mã VSKR | 6 tuỳ chọn; chọn `semantic` trên tập chỉnh | – | 0 |
| HippoRAG 2 rút gọn (`hippo`) | Gutiérrez và cộng sự, arXiv 2502.14802 (ICML 2025) | Nút cụm từ và nút đoạn, cạnh đồng nghĩa, Personalized PageRank (PPR) với damping 0,5 | Không có OpenIE và không có bước LLM lọc triple. Triple lấy từ vài chục quan hệ có kiểu mà Ollama trích lúc dựng chỉ mục VSKR, thêm cạnh đồng xuất hiện. Thực thể lấy từ từ khoá có sẵn. Embedder là E5-small | 0 |
| LinearRAG rút gọn (`linear`) | arXiv 2510.10114 (ICLR 2026), repo DEEP-PolyU/LinearRAG | Tri-Graph thực thể–câu–đoạn, lan kích hoạt rồi PPR | Không có NER tiếng Việt. Tham số lấy theo repo, không theo bài báo (damping 0,5) | 0 |
| RAPTOR (`raptor`) | Sarthi và cộng sự, ICLR 2024, repo parthsarthi03/raptor | GMM chọn số cụm theo BIC; cây tóm tắt 122 nút (1596 giây gọi LLM); tìm kiểu collapsed tree; nút tóm tắt được bung ra thành đoạn lá | PCA thay UMAP (không cài thêm thư viện); lá là đoạn VSKR có sẵn, khoảng 600 token (bài gốc cắt lá khoảng 100 token), nên cây khác cây của bài; nhúng bằng E5-small; prompt tóm tắt thêm yêu cầu viết tiếng Việt | 0 |
| LightRAG (`lightrag`) | Guo và cộng sự, 2024, repo HKUDS/LightRAG | qwen3.5:9b rút thực thể và quan hệ của 218/218 đoạn; lúc hỏi rút từ khoá mức thấp và mức cao; chế độ hybrid | Không có vòng rút bổ sung (gleaning); không dùng LLM để tóm tắt mô tả khi gộp thực thể; prompt gốc tiếng Anh, chỉ yêu cầu đầu ra tiếng Việt | 1 (lưu sẵn) |
| Small-to-big (`s2b`) | LlamaIndex SentenceWindow, LangChain ParentDocumentRetriever | Tìm trên câu, trả về đoạn cha | – | 0 |
| Embedding mới (`emb:*`) | BAAI/bge-m3; AITeamVN/Vietnamese_Embedding; intfloat/multilingual-e5-large (revision ghim trong file đăng ký) | Chỉ thay vector của đoạn và câu hỏi; BM25, RRF và reranker giữ nguyên. Đo ở 512 token, và thêm bản dài: bge-m3 8192 token, Vietnamese_Embedding 2048 token | – | 0 |
| Chia đoạn 256 token | Cách gom lời nói liên tiếp tới khoảng 256 token (utterance-packed) | `chunk256`: chỉ gom lời nói. `chunk256x`: tính cả chữ màn hình | Chỉ mục tạm, chỉ dùng hệ gốc | 0 |
| `min_score` | ngưỡng điểm của reranker | Từ chối khi điểm cao nhất nhỏ hơn t | – | 0 |

Mô tả đầy đủ từng sai khác nằm trong docstring của `scratchpad/exp/graph_rankers.py` và `scratchpad/exp/extra_rankers.py`.

**Các cách không thử, kèm lý do** (ghi trong file đăng ký trước):
- GraphRAG global và LazyGraphRAG: dành cho câu hỏi tóm tắt toàn kho, trong khi bộ câu hỏi chủ yếu là câu chi tiết.
- Late chunking: bài gốc báo kết quả giảm trên các embedder cùng loại.
- Proposition chunking: trùng hướng với Contextual Retrieval.
- NodeRAG và PathRAG: nặng và nhắm vào câu hỏi nhiều bước.
- Self-RAG và CRAG: thuộc phần sinh câu trả lời.

## 5. Quy trình

1. **Đăng ký trước** (pre-registration). Các file `combo-prereg-2026-12-13.json` và `extra-methods-prereg-2026-12-13.json` ghi cách chọn trước khi đo. Mọi sửa đổi về sau đều ghi kèm thời điểm và những số đã thấy lúc đó:
   - thêm bản embedding dài, ghi sau khi đếm số token và trước khi có số đo nào;
   - chuyển sang đo bằng GPU, ghi sau khi đã thấy số tập chỉnh của 25/32 ô CPU;
   - thêm `chunk256x`: ghi sau một lần chạy thử, lúc đó chỉ mới biết số đoạn và độ dài đoạn, và trước khi có số đo tìm đoạn nào.

   Ngoài ra, một agent độc lập đã review thiết kế trước khi chạy lưới và ghi chú vào file đăng ký: trong `Retriever` thật của dự án chỉ có các ô `base/ctx·none·orig`, `base/ctx·none·hyde` và `base/ctx·kg·orig`; các ô khác là thiết kế mới, chỉ có trong code thí nghiệm. Cách thắng cuối cùng chỉ đổi embedder. Phần câu trả lời của nó (mục 6.6) chạy bằng `Retriever` thật của dự án, với embedder bge-m3 trên một bản sao của chỉ mục `ctx`.
2. **Chọn chỉ trên tập chỉnh**, theo thứ tự ưu tiên:
   - Recall@5;
   - nếu hoà, MRR;
   - nếu vẫn hoà, ít lần gọi LLM lúc hỏi hơn;
   - nếu vẫn hoà, ít thành phần hơn.

   Riêng embedding: hoà thì giữ E5-small.

   Kết quả chọn gồm P1 (tốt nhất trong mọi ô) và P2 (tốt nhất trong các ô không gọi LLM lúc hỏi).
3. **Luật giữ** (ROADMAP mục 7): so P1/P2 với hệ gốc trên tập đo. Chỉ giữ khi thắng hơn 1 câu. Số tập đo của các ô khác chỉ để tham khảo.
4. **Sàng lọc bằng GPU, xác nhận bằng CPU:**
   - Để chạy nhanh, mọi ô được đo với reranker fp16 trên GPU.
   - P1/P2 được đo lại bằng reranker thật (CPU int8) trước khi áp luật giữ.
   - Trên 25 ô có cả hai lượt đo, hai cách cho xếp hạng tập chỉnh gần như trùng nhau: Spearman của Recall@5 là 0,988; Recall@5 bằng nhau ở 20/25 ô và lệch nhiều nhất 1 câu.
5. **Câu trả lời đầu-cuối:**
   - qwen3.5:9b trả lời các câu của tập đo với hai hệ: hệ gốc và cách thắng.
   - Chỉ những câu có đáp án mà hai hệ trả lời khác nhau (78 câu) được trộn mù, với seed 20261213.
   - Ba agent Opus và ba agent Sonnet chấm độc lập. Người chấm không biết câu trả lời nào thuộc hệ nào.
   - Người viết thay đổi không chấm.
   - Câu không có đáp án được đếm máy theo cờ `found`.
6. **Thống kê:** kiểm định dấu chính xác hai phía (tương đương McNemar chính xác) trên các câu chỉ một bên đúng.

**Phần cứng:** RTX 4060 Laptop 8 GB, 20 luồng CPU, WSL2 có 11 GB RAM. Nhiều lượt đo chạy song song, nên thời gian chạy trong JSON không dùng để so tốc độ.

## 6. Kết quả

### 6.1. Lưới 32 ô (bảng A2)

- **Tuỳ chọn đồ thị hiện có:** chọn `semantic` (tập chỉnh 89/97).
- **Kết quả chọn của lưới:** P1 = P2 = `ctx·none·orig` (tập chỉnh 92/97). Trên tập đo, ô này thắng 5 câu và thua 2 câu so với hệ gốc. Với reranker CPU int8, kết quả vẫn là +5/−2: thắng hơn 1 câu theo luật, nhưng p = 0,453.
- **Đồ thị và HyDE:** không ô nào vượt `ctx·none·orig` trên tập chỉnh.

### 6.2. Cách mới và embedding (bảng A3, A4)

- **RAPTOR, LightRAG, small-to-big:** trên tập chỉnh đạt 85–91/97, không vượt `ctx·none·orig`.
  - Trên tập đo, LightRAG kém hệ gốc: `base·lightrag` 78/96, thắng 1 câu và thua 6 câu.
- **Embedding:**
  - Mọi bản `ctx` của bge-m3 và Vietnamese_Embedding đạt 92/97 trên tập chỉnh.
  - Hoà Recall@5 thì xét MRR, nên chọn được P1 = P2 = `emb:bge-m3-long·ctx·none·orig` (MRR tập chỉnh 0,7820). bge-m3 512 token đạt 0,7804 và Vietnamese_Embedding 2048 token đạt 0,7756. P1 thắng nhờ luật hoà, với chênh lệch MRR rất nhỏ, chứ không vượt trội rõ.
- **Đoạn dài hơn giới hạn của embedder:**
  - Ở giới hạn 512 token: 96–109/218 đoạn bị cắt.
  - bge-m3 ở 8192 token: không đoạn nào bị cắt.

### 6.3. Xác nhận bằng reranker thật (bảng A5)

`emb:bge-m3-long·ctx·none·orig` so với hệ gốc, cả hai chạy reranker CPU int8:

- **Recall@5, tập đo:** 90/96 so với 83/96 (thắng 7, thua 0; p = 0,0156). **Qua luật giữ.**
- **MRR, tập đo:** 0,7759 so với 0,7630.
- **top1, tập đo:** 65 so với 66, tức kém 1 câu.
- **Thời gian nhúng câu hỏi bằng bge-m3:** đo được khoảng 91–376 ms mỗi câu. Riêng lượt CPU đo được 261 ms. Các lượt đo này chạy trong lúc máy đang làm việc khác, nên cần đo lại khi máy rảnh.

### 6.4. Chia đoạn 256 token (bảng A7)

- **Kiểm tra trước:** dựng lại cách chia hiện tại cho đúng 218/218 đoạn.
- **`chunk256`** (123 đoạn, trung bình 834,3 token):
  - tập chỉnh 88/97 (hệ gốc 86/97);
  - tập đo 83/96, bằng hệ gốc (thắng 4, thua 4).
- **`chunk256x`** (819 đoạn, trung bình 343,9 token): kém rõ ở cả hai tập, 75/97 và 76/96.
- **Lưu ý (ROADMAP mục 7):** `chunk256` có đoạn dài hơn hiện tại, nên phần tăng ở tập chỉnh có thể là tăng ảo.

### 6.5. Ngưỡng `min_score` (bảng A8)

- **Cách chọn:** luật được đặt trước khi đo. t là ngưỡng lớn nhất sao cho trên tập chỉnh có tối đa 1 câu bị chặn oan, tức câu có đoạn đúng trong top 5. Ngưỡng chọn được là t = 0,0164.
- **Trên tập đo:**
  - Chặn sớm 17/24 câu không có đáp án.
  - Chặn oan 1 câu có đoạn đúng trong top 5, và 2/96 nếu tính mọi câu có đáp án.
- **Trung vị điểm cao nhất của reranker:**
  - câu có đáp án: khoảng 0,8;
  - câu không có đáp án: 0,001–0,004.

### 6.6. Câu trả lời đầu-cuối (bảng A9)

78 câu có đáp án được trả lời khác nhau giữa hai hệ. Kết quả chấm:

| Nhãn | Hệ gốc (Opus / Sonnet) | bge-m3 + ctx (Opus / Sonnet) |
|---|---|---|
| đúng | 58 / 58 | 64 / 63 |
| từ chối sai | 11 / 11 | 5 / 5 |
| có ý ngoài nguồn | 8 / 12 | 11 / 14 |

- **Được chấm tốt hơn:** hệ gốc 13 (Opus) và 14 (Sonnet); bge-m3 + ctx 11 và 11; ngang 54 và 53.
- **Mức đồng ý giữa hai người chấm:**
  - nhãn đúng/một phần/sai/từ chối sai khớp 153/156;
  - nhãn "có ý ngoài nguồn" chỉ khớp 143/156, nên các kết luận về ý ngoài nguồn kém chắc chắn hơn kết luận về độ đúng.
- **So từng cặp, chỉ một bên đúng:**
  - Opus: bge-m3 + ctx đúng 9 câu mà hệ gốc sai, ngược lại 3 câu (p = 0,146).
  - Sonnet: 7 câu so với 2 câu (p = 0,180).
- **Câu không có đáp án:** cả hai hệ từ chối đúng 24/24.
- **Câu có đáp án mà hệ từ chối:** 17/96 (hệ gốc) và 14/96 (bge-m3 + ctx), đếm máy.

- **Nguồn của phần chênh lệch** (bảng A9, tách theo nguồn):
  - 52/96 câu có đáp án được hai hệ lấy đúng cùng một bộ nguồn. 34 câu trong số đó vẫn có câu trả lời khác nhau, nghĩa là chỉ khác vì LLM lấy mẫu ngẫu nhiên.
  - Ở 34 câu cùng nguồn, hai hệ gần như ngang nhau: hệ gốc đúng nhiều hơn 1 câu theo cả hai người chấm.
  - Mọi câu bge-m3 + ctx đúng mà hệ gốc sai đều nằm ở 44 câu có nguồn khác nhau: Opus 9 so với 2, Sonnet 7 so với 1.

Kết luận: cách mới đúng nhiều hơn và từ chối sai ít hơn, nhưng có thêm ý ngoài nguồn, và người chấm không chọn nó là tốt hơn nhiều lần hơn. Chưa chiều nào có ý nghĩa thống kê.

## 7. Quan sát ngoài luật (không dùng để chọn lại)

Ba điểm dưới đây chỉ thấy được sau khi đã xem tập đo. Dùng chúng để đổi cách chọn là "nhìn trộm" tập đo, nên chúng chỉ là giả thuyết cho vòng sau.

- **Multi-query tốt trên tập đo nhưng không nổi trên tập chỉnh.**
  - `base·none·mq`: tập đo 89/96 (thắng 7, thua 1); tập chỉnh 87/97.
  - `ctx·none·mq`: tập đo 89/96 (thắng 8, thua 2).
- **multilingual-e5-large với `ctx` đạt cao nhất trên tập đo.** Ô này đạt 92/96 (thắng 9, thua 0, đo bằng GPU), nhưng trên tập chỉnh chỉ 91/97, kém P1 1 câu.
- **Các embedder khác cũng thắng tương tự trên tập đo:**
  - `vn-emb·ctx` 91/96 (+8/−0);
  - `bge-m3·ctx` 90/96 (+7/−0);
  - `e5-large·base` 90/96 (+8/−1).

  Như vậy phần tăng đến từ việc thay E5-small bằng một embedder lớn hơn. Chưa có bằng chứng bge-m3 tốt hơn các embedder lớn khác.
- **Tập chỉnh và tập đo lệch nhau nhiều.** Ví dụ `base·kg·orig` đạt 89/97 trên tập chỉnh nhưng chỉ 81/96 trên tập đo. Với khoảng 97 câu mỗi tập, chênh 1–3 câu trên tập chỉnh nằm trong mức nhiễu. Vì vậy vòng sau cần nhiều câu hỏi hơn, hoặc kiểm chéo nhiều lần chia (cross-validation).

## 8. Giới hạn

- **Kho nhỏ:** chỉ 3 video và 218 đoạn. Kết quả chưa chắc đúng với kho lớn hơn hoặc với môn học khác.
- **Câu hỏi do agent soạn:** câu mới do agent soạn từ chính bản ghi lời giảng rồi được agent khác kiểm. Chủ dự án chưa kiểm hết.
- **Mỗi hệ chỉ sinh câu trả lời một lần.** Ollama lấy mẫu với temperature 0,1 và không cố định seed. Câu trả lời của hệ gốc được dùng lại từ lượt ngày 2026-12-12, còn câu trả lời của bge-m3 + ctx sinh ngày 2026-12-13. DECISIONS 2026-12-07 khuyên chạy 3 lần cho mỗi cấu hình. Lần này không làm vậy, để tiết kiệm thời gian.
- **Không có người chấm:** các nhãn do agent chấm; chưa có người kiểm mẫu.
- **Các bản "rút gọn" của đồ thị khác bài gốc ở nhiều chỗ** (mục 4): không có OpenIE/NER tiếng Việt, PCA thay UMAP, không có gleaning. Kết quả âm ở đây chỉ nói về các bản rút gọn này, chưa bác bỏ được phương pháp gốc.
- **Các mốc chọn sau khi đã thấy số:** việc chuyển sang đo bằng GPU được ghi sau khi đã thấy số tập chỉnh của 25 ô chạy CPU, trong đó `ctx·none·orig` đứng đầu. Trong 25 ô có cả hai lượt đo, CPU và GPU cùng xếp ô này đứng đầu (bảng A6). Tuy vậy, các ô embedding mới chỉ được chọn trong lượt GPU; với chúng, CPU chỉ đo lại P1.
- **Thời gian chạy** đo trong lúc máy chạy song song nhiều việc, nên không dùng để so tốc độ.
- **Nhiễu lấy mẫu của LLM:** 34/78 câu được chấm chỉ khác nhau vì LLM lấy mẫu ngẫu nhiên (mục 6.6).
- **Câu hỏi soạn từ chính bản ghi lời giảng:** từ ngữ trong câu hỏi có thể trùng với từ trong đoạn, nên có thể có lợi cho BM25 và cho chỉ mục có câu ngữ cảnh. Chưa kiểm.
- **So sánh nhiều lần:** bảng phụ lục có số tập đo của hơn 40 ô. p = 0,0156 chỉ đúng cho một ô đã được chọn trước trên tập chỉnh, chưa hiệu chỉnh cho việc so nhiều ô. Không được dùng p này cho các ô nêu ở mục 7.

## 9. Kết luận và việc chờ quyết định

- **bge-m3 (8192 token) + Contextual Retrieval** qua luật giữ về tìm đoạn: thắng 7, thua 0, p = 0,016. Các embedder lớn khác cho kết quả tương tự (mục 7). Về câu trả lời, cách này đúng nhiều hơn và từ chối sai ít hơn, nhưng có thêm ý ngoài nguồn, và không được chấm là tốt hơn nhiều lần hơn.
  - Gợi ý: có thể bật, kèm một bước giảm ý ngoài nguồn, rồi đo lại câu trả lời với 3 lần chạy.
  - Bật cần dựng lại chỉ mục thật, và cần nhúng câu hỏi bằng bge-m3 (khoảng 261 ms mỗi câu trên CPU).
- **`min_score` = 0,0164:** chặn sớm phần lớn câu không có đáp án, nhưng chặn oan khoảng 1–2% câu có đáp án.
- **Không bật** các cách đồ thị, RAPTOR, LightRAG, small-to-big, HyDE hoặc chia đoạn 256 token.
- **Việc cho vòng sau:** đo multi-query và multilingual-e5-large trên bộ câu hỏi mới, chưa dùng để chọn.

## 10. Tái lập

**Nơi lưu.** Mọi file nằm ở `data/eval/experiments-2026-12-13/`. Thư mục này nằm trong `data/` nên bị git bỏ qua và chỉ có ở máy chủ dự án.
- `MANIFEST.sha256` ghi mã băm SHA-256 của từng file, dùng để kiểm file không bị đổi.
- Thư mục này không vào repo vì câu ngữ cảnh do LLM sinh có thể chứa tên riêng xuất hiện trong video.

**Các file trong `drafts/`.**
- Đăng ký trước: `combo-prereg-2026-12-13.json`, `extra-methods-prereg-2026-12-13.json`.
- Script đo:
  - `combo-retrieval-2026-12-13.py` (lưới 32 ô);
  - `extra-retrieval-2026-12-13.py` (cách mới và embedding);
  - `chunk256-retrieval-2026-12-13.py`;
  - `minscore-2026-12-13.py`.

  Đặt biến môi trường `VSKR_EXP_GPU_RERANK=1` thì script đo bằng GPU, chạy qua `scratchpad/exp/run_gpu.py` bằng python của `.venv-vlm`.
- Kết quả: các file `*-2026-12-13.json` và `*-2026-12-13-gpu.json`.
- Câu trả lời và chấm mù:
  - script `e2e-bgectx-answers-2026-12-13.py`, `e2e-bgectx-blind_build-2026-12-13.py`, `e2e-bgectx-unblind-2026-12-13.py`;
  - file chấm `e2e-bgectx-grades-{opus,sonnet}-{a,b,c}.jsonl`;
  - khoá mù `e2e-bgectx-blind-key-test-2026-12-13.json`.

**Các file trong `scratchpad/`.**
- Code các cách thử: `scratchpad/exp/` (`graph_rankers.py`, `extra_rankers.py`, kèm test).
- Cache:
  - cây RAPTOR;
  - kết quả rút thực thể của LightRAG;
  - vector của các embedding;
  - chỉ mục `ctx` (`scratchpad/ctx-index/`).
- Mã gốc RAPTOR, LightRAG và LlamaIndex đã đọc khi cài: `scratchpad/src/`.

**Lệnh sinh lại bảng:** `python3 make_tables.py > tables.md`.

---

## Phụ lục A. Bảng số đầy đủ (sinh bằng `make_tables.py`)

Tên bảng T0–T9 trong phụ lục tương ứng với A0–A9 nhắc ở thân bài. Các ô đo bằng GPU fp16 trừ khi ghi CPU int8. "test so base" là số câu thắng/thua trên tập đo so với hệ gốc đo cùng loại reranker.

### A0. Bộ câu hỏi

- tune: 97 câu có đáp án; test: 96 câu có đáp án; seed chia 20261212; câu không có đáp án: tune 24, test 24

### A1. Tuỳ chọn đồ thị tri thức (GPU fp16, chỉ tập chỉnh)

| tuỳ chọn | R@5 tune | top1 | MRR | giây |
|---|---|---|---|---|
| plain | 86/97 | 62 | 0.7332 | 41.3 |
| ppr | 86/97 | 66 | 0.7593 | 40.6 |
| semantic | 89/97 | 65 | 0.7704 | 73.7 |
| idf | 86/97 | 62 | 0.7332 | 14.0 |
| clean | 87/97 | 64 | 0.7491 | 21.1 |
| all | 87/97 | 63 | 0.7546 | 49.9 |

Chọn trên tune: **semantic**

### A2. Lưới 32 ô (reranker GPU fp16)

Số tập đo của các ô không được chọn chỉ để tham khảo: luật chọn chỉ dùng tập chỉnh.

| ô (text·đồ thị·câu hỏi) | tune R@5 | top1 | MRR | test R@5 | top1 | MRR | test so base | LLM/câu |
|---|---|---|---|---|---|---|---|---|
| base·none·orig | 86/97 | 62 | 0.7418 | 83/96 | 66 | 0.7622 | +0/−0 | 0 |
| base·none·hyde | 86/97 | 63 | 0.7515 | 80/96 | 63 | 0.7352 | +1/−4 | 1 |
| base·none·mq | 87/97 | 62 | 0.7481 | 89/96 | 71 | 0.8132 | +7/−1 | 1 |
| base·none·hyde_mq | 87/97 | 61 | 0.7412 | 89/96 | 70 | 0.8111 | +8/−2 | 2 |
| base·kg·orig | 89/97 | 65 | 0.7704 | 81/96 | 66 | 0.7547 | +2/−4 | 0 |
| base·kg·hyde | 87/97 | 66 | 0.7727 | 78/96 | 63 | 0.7200 | +2/−7 | 1 |
| base·kg·mq | 83/97 | 60 | 0.7160 | 83/96 | 67 | 0.7703 | +6/−6 | 1 |
| base·kg·hyde_mq | 85/97 | 65 | 0.7603 | 85/96 | 68 | 0.7807 | +6/−4 | 2 |
| base·hippo·orig | 89/97 | 64 | 0.7636 | 80/96 | 65 | 0.7408 | +0/−3 | 0 |
| base·hippo·hyde | 87/97 | 66 | 0.7722 | 81/96 | 65 | 0.7472 | +1/−3 | 1 |
| base·hippo·mq | 86/97 | 61 | 0.7344 | 87/96 | 69 | 0.7924 | +6/−2 | 1 |
| base·hippo·hyde_mq | 86/97 | 61 | 0.7326 | 86/96 | 68 | 0.7845 | +6/−3 | 2 |
| base·linear·orig | 85/97 | 61 | 0.7314 | 81/96 | 65 | 0.7483 | +3/−5 | 0 |
| base·linear·hyde | 87/97 | 66 | 0.7699 | 80/96 | 67 | 0.7552 | +3/−6 | 1 |
| base·linear·mq | 84/97 | 60 | 0.7285 | 88/96 | 69 | 0.8021 | +7/−2 | 1 |
| base·linear·hyde_mq | 85/97 | 62 | 0.7438 | 88/96 | 69 | 0.8021 | +7/−2 | 2 |
| ctx·none·orig | 92/97 | 63 | 0.7644 | 86/96 | 65 | 0.7649 | +5/−2 | 0 |
| ctx·none·hyde | 91/97 | 64 | 0.7701 | 86/96 | 66 | 0.7738 | +6/−3 | 1 |
| ctx·none·mq | 87/97 | 61 | 0.7349 | 89/96 | 72 | 0.8207 | +8/−2 | 1 |
| ctx·none·hyde_mq | 88/97 | 62 | 0.7443 | 88/96 | 68 | 0.7913 | +8/−3 | 2 |
| ctx·kg·orig | 88/97 | 61 | 0.7405 | 84/96 | 66 | 0.7611 | +5/−4 | 0 |
| ctx·kg·hyde | 88/97 | 63 | 0.7555 | 86/96 | 68 | 0.7802 | +6/−3 | 1 |
| ctx·kg·mq | 91/97 | 61 | 0.7524 | 88/96 | 71 | 0.8111 | +7/−2 | 1 |
| ctx·kg·hyde_mq | 90/97 | 61 | 0.7459 | 87/96 | 69 | 0.7898 | +8/−4 | 2 |
| ctx·hippo·orig | 91/97 | 63 | 0.7593 | 84/96 | 66 | 0.7646 | +5/−4 | 0 |
| ctx·hippo·hyde | 91/97 | 64 | 0.7675 | 84/96 | 67 | 0.7663 | +5/−4 | 1 |
| ctx·hippo·mq | 89/97 | 62 | 0.7481 | 86/96 | 68 | 0.7811 | +7/−4 | 1 |
| ctx·hippo·hyde_mq | 90/97 | 63 | 0.7576 | 84/96 | 66 | 0.7634 | +6/−5 | 2 |
| ctx·linear·orig | 85/97 | 59 | 0.7182 | 83/96 | 66 | 0.7595 | +4/−4 | 0 |
| ctx·linear·hyde | 86/97 | 62 | 0.7431 | 83/96 | 67 | 0.7708 | +5/−5 | 1 |
| ctx·linear·mq | 88/97 | 60 | 0.7383 | 86/96 | 69 | 0.7898 | +7/−4 | 1 |
| ctx·linear·hyde_mq | 89/97 | 62 | 0.7524 | 87/96 | 68 | 0.7951 | +7/−3 | 2 |

P1 = ctx·none·orig, P2 = ctx·none·orig

### A3. Phương pháp và embedding mới (reranker GPU fp16)

| ô | tune R@5 | top1 | MRR | test R@5 | top1 | MRR | test so base (GPU) | LLM/câu | ms/câu | ms nhúng câu hỏi |
|---|---|---|---|---|---|---|---|---|---|---|
| check:base·none·orig | 86/97 | 62 | 0.7418 | 83/96 | 66 | 0.7622 | +0/−0 | 0 | 137.8 |  |
| base·s2b·orig | 86/97 | 65 | 0.7536 | 86/96 | 67 | 0.7807 | +6/−3 | 0 | 251.8 |  |
| ctx·s2b·orig | 91/97 | 63 | 0.7607 | 84/96 | 66 | 0.7632 | +5/−4 | 0 | 249.2 |  |
| base·raptor·orig | 88/97 | 62 | 0.7512 | 83/96 | 66 | 0.7599 | +4/−4 | 0 | 134.2 |  |
| ctx·raptor·orig | 91/97 | 63 | 0.7588 | 85/96 | 66 | 0.7667 | +7/−5 | 0 | 167.4 |  |
| emb:bge-m3·base·none·orig | 85/97 | 61 | 0.7314 | 86/96 | 70 | 0.8047 | +5/−2 | 0 | 169.4 | 375.9 |
| emb:bge-m3·ctx·none·orig | 92/97 | 65 | 0.7804 | 90/96 | 69 | 0.8073 | +7/−0 | 0 | 140.4 | 375.9 |
| emb:vn-emb·base·none·orig | 88/97 | 65 | 0.7615 | 87/96 | 70 | 0.8050 | +5/−1 | 0 | 125.9 | 97.7 |
| emb:vn-emb·ctx·none·orig | 92/97 | 63 | 0.7739 | 91/96 | 69 | 0.8080 | +8/−0 | 0 | 106.7 | 97.7 |
| emb:bge-m3-long·base·none·orig | 87/97 | 64 | 0.7564 | 87/96 | 71 | 0.8116 | +6/−2 | 0 | 53.4 | 91.1 |
| emb:bge-m3-long·ctx·none·orig | 92/97 | 65 | 0.7820 | 90/96 | 69 | 0.8050 | +7/−0 | 0 | 51.3 | 91.1 |
| emb:vn-emb-long·base·none·orig | 89/97 | 65 | 0.7667 | 87/96 | 71 | 0.8108 | +6/−2 | 0 | 57.0 | 95.3 |
| emb:vn-emb-long·ctx·none·orig | 92/97 | 63 | 0.7756 | 89/96 | 69 | 0.8054 | +7/−1 | 0 | 53.9 | 95.3 |
| emb:e5-large·base·none·orig | 89/97 | 66 | 0.7744 | 90/96 | 70 | 0.8189 | +8/−1 | 0 | 83.4 | 100.3 |
| emb:e5-large·ctx·none·orig | 91/97 | 64 | 0.7677 | 92/96 | 71 | 0.8311 | +9/−0 | 0 | 82.9 | 100.3 |
| base·lightrag·orig | 85/97 | 63 | 0.7352 | 78/96 | 64 | 0.7252 | +1/−6 | 1 | 223.8 |  |
| ctx·lightrag·orig | 90/97 | 65 | 0.7687 | 83/96 | 65 | 0.7493 | +5/−5 | 1 | 222.3 |  |

Chọn trên tune trong toàn bộ ô: P1 = emb:bge-m3-long·ctx·none·orig, P2 = emb:bge-m3-long·ctx·none·orig

Top 10 trên tune:

| hạng | ô | R@5 tune | MRR tune |
|---|---|---|---|
| 1 | emb:bge-m3-long·ctx·none·orig | 92 | 0.782 |
| 2 | emb:bge-m3·ctx·none·orig | 92 | 0.7804 |
| 3 | emb:vn-emb-long·ctx·none·orig | 92 | 0.7756 |
| 4 | emb:vn-emb·ctx·none·orig | 92 | 0.7739 |
| 5 | ctx·none·orig | 92 | 0.7644 |
| 6 | ctx·none·hyde | 91 | 0.7701 |
| 7 | emb:e5-large·ctx·none·orig | 91 | 0.7677 |
| 8 | ctx·hippo·hyde | 91 | 0.7675 |
| 9 | ctx·s2b·orig | 91 | 0.7607 |
| 10 | ctx·hippo·orig | 91 | 0.7593 |

### A4. Số đoạn dài hơn giới hạn token của embedder (218 đoạn)

| model | chỉ mục | max_seq | đoạn vượt |
|---|---|---|---|
| bge-m3 | base | 512 | 96 |
| bge-m3 | ctx | 512 | 108 |
| vn-emb | base | 512 | 96 |
| vn-emb | ctx | 512 | 108 |
| bge-m3-long | base | 8192 | 0 |
| bge-m3-long | ctx | 8192 | 0 |
| vn-emb-long | base | 2048 | 2 |
| vn-emb-long | ctx | 2048 | 3 |
| e5-large | base | 512 | 97 |
| e5-large | ctx | 512 | 109 |

### A5. Xác nhận bằng reranker thật (CPU int8 fast8)

| ô | tune R@5 | top1 | MRR | test R@5 | top1 | MRR | test so base | p (dấu, 2 phía) | thắng | thua |
|---|---|---|---|---|---|---|---|---|---|---|
| base·none·orig | 86/97 | 63 | 0.7423 | 83/96 | 66 | 0.7630 | +0/−0 |  | – | – |
| ctx·none·orig | 92/97 | 63 | 0.7667 | 86/96 | 63 | 0.7531 | +5/−2 | 0.4531 | n-pg1-01, n-pg1-22, n-pg1-28, n-pg3-16, x-m2 | n-sq-05, pgt-01 |
| emb:bge-m3-long·ctx·none·orig | 92/97 | 67 | 0.7962 | 90/96 | 65 | 0.7759 | +7/−0 | 0.0156 | n-pg1-01, n-pg1-15, n-pg1-22, n-pg1-28, n-pg3-04, n-pg3-16, x-m2 | – |

Luật giữ (ROADMAP §7): thắng hơn 1 câu trên tập đo.

### A6. Khớp xếp hạng tune giữa CPU int8 và GPU fp16

- số ô có cả hai: 25; Spearman R@5 = 0.988; Spearman MRR = 0.767; R@5 bằng nhau ở 20/25 ô; lệch R@5 lớn nhất 1 câu
- ô đứng đầu tập chỉnh trong 25 ô chung: CPU ctx·none·orig, GPU ctx·none·orig

### A7. Chia đoạn 256 token (CPU int8, chỉ mục tạm)

- dựng lại cách chia hiện tại: 218/218 đoạn, khớp đúng: True

| cách chia | số đoạn | token TB | token trung vị | giây TB | đoạn > 512 token |
|---|---|---|---|---|---|
| real | 218 | 548.9 | 444.5 | 38.6 | 96 |
| chunk256 | 123 | 834.3 | 658.0 | 64.1 | 86 |
| chunk256x | 819 | 343.9 | 290.0 | 9.0 | 89 |

| ô | tune R@5 | top1 | MRR | test R@5 | top1 | MRR |
|---|---|---|---|---|---|---|
| check:base·none·orig | 86/97 | 63 | 0.7423 | 83/96 | 66 | 0.7630 |
| chunk256·base·none·orig | 88/97 | 61 | 0.7460 | 83/96 | 64 | 0.7526 |
| chunk256x·base·none·orig | 75/97 | 60 | 0.6842 | 76/96 | 60 | 0.6939 |

### A8. Ngưỡng từ chối min_score (điểm reranker CPU int8)

- luật: t lớn nhất sao cho tập chỉnh có <= 1 câu có đáp án (đoạn đúng trong top 5) bị chặn oan; t = 0.0164

| tập | chặn oan (đoạn đúng trong top 5) | chặn oan (mọi câu có đáp án) | số câu có đáp án | câu không đáp án bị chặn sớm |
|---|---|---|---|---|
| tune | 1 | 1 | 97 | 16/24 |
| test | 1 | 2 | 96 | 17/24 |

Trung vị điểm cao nhất: tune có đáp án 0.820, không đáp án 0.0014; test có đáp án 0.784, không đáp án 0.0035

### A9. Câu trả lời đầu-cuối, chấm mù (tập đo)

| nhãn | base Opus | base Sonnet | bge_ctx Opus | bge_ctx Sonnet |
|---|---|---|---|---|
| đúng | 58 | 58 | 64 | 63 |
| một phần | 8 | 8 | 7 | 8 |
| sai | 1 | 1 | 2 | 2 |
| từ chối sai | 11 | 11 | 5 | 5 |
| unsupported>0 | 8 | 12 | 11 | 14 |
| citation_wrong | 3 | 2 | 3 | 2 |
| được chấm tốt hơn | 13 | 14 | 11 | 11 |
| ngang | 54 | 53 |  |  |

Số câu có đáp án mà hai hệ trả lời khác nhau (được chấm): 78; khớp nhãn đúng/một phần/sai/từ chối sai giữa hai người chấm: 153/156

| người chấm | chỉ một bên 'đúng' (bge_ctx vs base) | p | chỉ một bên có ý ngoài nguồn (bge_ctx vs base) | p |
|---|---|---|---|---|
| opus | 9 vs 3 | 0.146 | 8 vs 5 | 0.581 |
| sonnet | 7 vs 2 | 0.180 | 9 vs 7 | 0.804 |

Số dòng câu trả lời: 120; khoá trong mỗi dòng: ['answerable', 'base', 'bge_ctx', 'ctx', 'evidence', 'expected', 'id', 'kind', 'part', 'question', 'same_prompt_as_base', 'type']

| hệ | từ chối đúng (câu không có đáp án) | từ chối (câu có đáp án) |
|---|---|---|
| base | 24/24 | 17/96 |
| ctx | 23/24 | 15/96 |
| bge_ctx | 24/24 | 14/96 |

Đếm máy theo cờ `found` của câu trả lời (không qua người chấm).

- câu có đáp án mà hai hệ lấy nguồn giống hệt: 52/96; trong đó trả lời khác (được chấm): 34
- câu trả lời giống hệt (không chấm): 18, trong đó cả hai cùng từ chối: 10

| người chấm | nhóm | số câu chấm | chỉ một bên 'đúng' (bge_ctx vs base) |
|---|---|---|---|
| opus | nguồn giống | 34 | 0 vs 1 |
| opus | nguồn khác | 44 | 9 vs 2 |
| sonnet | nguồn giống | 34 | 0 vs 1 |
| sonnet | nguồn khác | 44 | 7 vs 1 |

Khớp nhãn 'có ý ngoài nguồn' giữa hai người chấm: 143/156
