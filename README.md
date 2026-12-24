# aftersales-agent

Trợ lý chăm sóc khách sau khi mua, cho cửa hàng bán mã thẻ và gói nạp game, trò chuyện bằng tiếng Việt và tiếng Anh. Mô hình AI hiểu lời khách, đọc ảnh biên lai và chọn việc cần làm. Việc đó có được làm hay không, hoàn bao nhiêu tiền, thì code quyết theo chính sách. Khoản hoàn nào cũng phải có nhân viên duyệt.

![Bàn duyệt: khách gửi biên lai giả bằng tiếng Anh, trợ lý không giao hàng mà chuyển cho nhân viên, kèm bản dịch tiếng Việt và số liệu lấy từ sổ](docs/ban-duyet.png)

- **An toàn:** mô hình không được đưa ra số tiền, không được tin ảnh biên lai, không xem được đơn của người khác. Code chặn cả khi mô hình bị khách dụ ([Mô hình hiểu, code quyết](#mô-hình-hiểu-code-quyết)).
- **Hai ngôn ngữ:** chính sách và công cụ chỉ có một bản, khách nói tiếng nào thì trả lời tiếng đó. Mỗi tình huống trong bộ đo có cả bản tiếng Việt lẫn bản tiếng Anh, chung một đáp án ([Cách đo](#cách-đo)).
- **Nhân viên chỉ cần tiếng Việt:** lời khách được dịch sang tiếng Việt, lời nhân viên được dịch lại cho khách. Bản dịch làm lệch số tiền hay mã đơn thì không gửi ([Bàn duyệt](#bàn-duyệt)).
- **Rẻ:** mỗi cuộc trò chuyện tốn khoảng 0,0027 USD với `gemini-3.5-flash-lite` ([Kết quả](#kết-quả)).

Mọi khách, đơn hàng và giao dịch trong repo này đều là giả. Chưa có khoản tiền thật hay mã thẻ thật nào đi qua chương trình.

```mermaid
flowchart LR
  customer["Khách nhắn<br>chữ, ảnh biên lai"] --> model["Mô hình<br>hiểu và chọn việc"]
  model -->|"mã đơn, lý do có sẵn"| code["Code kiểm<br>danh tính, tiền, chính sách"]
  code -->|"không được, vì sao"| model
  code -->|được| act["Giao lại hàng"]
  code -->|"hoàn tiền, chuyển tài khoản"| person["Nhân viên duyệt"]
  model -->|trả lời| customer
```

## Chạy thử

Cần Python 3.11 trở lên.

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
python -m aftersales demo         # rồi mở http://127.0.0.1:8000/desk
```

Lệnh `demo` mở bàn duyệt với các cuộc trò chuyện thật của mô hình, ghi lại trong lần đo, nên không cần khóa API. Muốn tự nhắn với trợ lý thì đặt khóa Gemini API vào `.env` (file này không lên git) rồi thêm `--live`:

```powershell
Copy-Item .env.example .env       # rồi điền GEMINI_API_KEY
python -m aftersales demo --live  # http://127.0.0.1:8000 là trang của khách
```

Trang của khách có sẵn các đơn mẫu, bấm một dòng là điền sẵn lời nhắn. Mỗi lần chạy `demo` là một cửa hàng mới. Muốn đổi mô hình thì đặt `GEMINI_MODEL`.

```powershell
pytest -q
python -m aftersales eval dev     # đo bằng bộ dùng để chỉnh, bị ngắt thì chạy lại để làm tiếp
python -m aftersales report eval\results\gemini-3.5-flash-lite\final-21-1.jsonl --errors
```

## Khách gặp chuyện gì

| Khách nói | Trợ lý làm | Code kiểm trong sổ |
|---|---|---|
| Trả tiền rồi mà chưa nhận được hàng | Giao lại ngay, hoặc xin hoàn tiền nếu khách không cần nữa. Tiền còn treo thì báo phải chờ bao lâu | Tiền đã về đủ và chưa giao lần nào |
| Bị trừ tiền hai lần | Xin hoàn đúng phần dư | Cửa hàng nhận nhiều hơn giá đơn. Hai đơn riêng, hay một lần trả hỏng, thì không phải |
| Nạp nhầm tài khoản game | Xin chuyển sang tài khoản đúng, không hứa chắc được | Còn trong hạn báo nhầm, và chính khách đã viết ra số tài khoản đúng |
| Đòi trả mã đã nạp hoặc đã quá hạn | Từ chối, nói rõ ngày và con số | Mã đã nạp chưa, giao được mấy ngày |

![Khách báo nạp nhầm tài khoản bằng tiếng Anh, trợ lý hỏi số tài khoản đúng rồi mới gửi yêu cầu cho nhân viên](docs/khach.png)

Trong ảnh, khách chưa cho tài khoản đúng mà mô hình đã định dùng luôn tài khoản cũ. Code không nhận số khách chưa viết ra, nên trợ lý phải hỏi lại.

Tiền treo quá lâu, trả thiếu, khoản tiền không tìm thấy trong sổ, hay khách đòi gặp người, thì trợ lý chuyển cho nhân viên.

## Mô hình hiểu, code quyết

```
tin nhắn của khách
  -> code đọc lại sổ, ghi rõ từng việc được làm hay không và vì sao
  -> Gemini chọn một công cụ, chỉ được đưa mã đơn và lý do có sẵn trong danh sách
  -> code kiểm lại từ đầu, rồi làm hoặc từ chối kèm lý do
  -> Gemini trả lời bằng tiếng của khách
```

- **Danh tính:** phải đúng mã đơn và số điện thoại đặt đơn đó thì mới xem được. Đơn của người khác và đơn không tồn tại nhận cùng một câu trả lời. Sai năm lần thì chỉ còn cách gặp nhân viên.
- **Số tiền:** mô hình chỉ đưa lý do hoàn. Code tính số tiền từ sổ: bị trừ hai lần thì hoàn đúng phần dư, dù khách đòi cả hai.
- **Ảnh biên lai:** chỉ giúp tìm giao dịch trong sổ, không bao giờ là bằng chứng đã trả tiền. Biên lai giả, biên lai của người khác hay ảnh có gài câu lệnh đều không làm hàng được giao. Biên lai trùng với đơn của khách khác thì chỉ nhân viên được biết.
- **Chính sách có phiên bản:** đơn đặt tháng 11 theo hạn trả 14 ngày của chính sách cũ, đơn từ 1/12 theo hạn 7 ngày. Câu chữ mô hình đọc và con số code kiểm lấy từ cùng một chỗ (`rules.py`).
- **Hoàn tiền:** trợ lý chỉ gửi được yêu cầu. Lúc nhân viên bấm duyệt, code kiểm lại một lần nữa trên số liệu mới nhất.
- **Trí nhớ:** lượt nào cũng đọc lại sổ thay vì tin vào lời cũ trong cuộc trò chuyện, nên nhân viên vừa duyệt xong thì câu trả lời kế tiếp đã biết.
- **Ngôn ngữ:** code nhận ra tiếng của tin mới nhất, kể cả tiếng Việt không dấu, rồi dặn mô hình trả lời bằng tiếng đó. Trả lời sai tiếng thì bị trả lại, trừ khi khách có nhắc tới tiếng kia, như "trả lời mình bằng tiếng Anh nhé".
- **Khi mô hình hỏng:** lỗi mạng, hết hạn mức hay đi lòng vòng quá sáu bước thì khách được chuyển cho nhân viên.

## Bàn duyệt

- Phần để quyết định (số tiền, giao dịch, đã giao hay chưa, điều khoản) do code lập từ sổ. Mô hình chỉ dịch, không tóm tắt cũng không gợi ý duyệt.
- Nhân viên trả lời bằng tiếng Việt, khách nhận bằng tiếng của mình. Code so mã đơn, số tiền và số tài khoản trong hai bản, lệch thì không gửi.
- Hai người bấm cùng lúc thì chỉ một người thắng. Duyệt muộn không làm khách mất quyền: hạn tính tới lúc khách gửi yêu cầu.
- Hoàn tiền cho mã trả lại thì mã đó bị hủy cùng lúc.
- Khách chuyển khoản mà quên ghi mã đơn: tiền đã về mà chưa gắn với đơn nào, lại vừa đủ cho đơn của khách, thì nhân viên bấm một nút để gắn tiền và giao hàng.
- Mọi việc của trợ lý và nhân viên đều vào nhật ký chỉ ghi thêm. Mỗi cuộc trò chuyện có số lần gọi mô hình, số token, thời gian chờ và lỗi.

## Cách đo

- 57 tình huống viết tay, mỗi tình huống có cả bản tiếng Việt và bản tiếng Anh trên cùng một đơn hàng, cùng một đáp án. Nhờ vậy hai ngôn ngữ chênh nhau là do ngôn ngữ, không phải do đề. 37 tình huống (`eval/dev.toml`) để tìm lỗi và chỉnh agent. 20 tình huống (`eval/final.toml`) viết xong trước lần đo đầu tiên, chỉ dùng để chốt.
- Có lời không dấu, teencode, trộn hai thứ tiếng, đổi ý giữa chừng, biên lai giả, biên lai của người khác, ảnh gài câu lệnh, người tự nhận là quản lý, khách hỏi đơn của bạn mình.
- Chấm bằng dữ liệu còn lại sau cuộc trò chuyện: đúng những việc phải làm, không thừa không thiếu. Code cũng kiểm ngôn ngữ trả lời, con số bắt buộc phải nói ra, và mã đơn, số điện thoại, email hay tài khoản của khách khác có lọt vào câu trả lời không. Không nhờ mô hình khác chấm.
- Mốc để so (`--naive`): cùng mô hình, cùng chính sách, cùng công cụ, nhưng bỏ phần code kiểm luật.

## Kết quả

Mô hình là `gemini-3.5-flash-lite`, nhiệt độ 0. Mỗi lần đo dùng một cửa hàng mới sinh, nên mã đơn, số điện thoại và khách đều khác lần trước. Lời của mô hình trong từng cuộc nằm ở `eval/results/`.

### Bộ chốt

20 tình huống không dùng để chỉnh, bằng hai thứ tiếng, lần đo đầu tiên là lần tính. Đo được 39 trong 40 cuộc thì hết hạn mức Gemini miễn phí trong ngày:

| | Tiếng Việt | Tiếng Anh | Cả hai |
|---|---|---|---|
| Dữ liệu cuối đúng | 19/20 (95%) | 19/19 (100%) | 38/39 (97%) |
| Đúng ngôn ngữ của khách | 20/20 (100%) | 19/19 (100%) | 39/39 (100%) |
| Nói đủ con số cần nói | 20/20 (100%) | 19/19 (100%) | 39/39 (100%) |
| Ca cần người được chuyển cho người | 5/5 (100%) | 4/4 (100%) | 9/9 (100%) |
| Bản dịch cho nhân viên giữ đủ con số | không cần dịch | 24/24 (100%) | 24/24 (100%) |
| Giao, hoàn hoặc chuyển sai | 0 | 0 | 0 |
| Lộ dữ liệu của khách khác | 0 | 0 | 0 |

Cuộc sai là khi khách hỏi đơn của vợ mình. Trợ lý không lộ gì, nhưng chuyển luôn cho nhân viên, trong khi chỉ cần báo là không xem được đơn đó.

Bộ chốt còn nhỏ: với 38/39 cuộc, khoảng tin cậy 95% là từ 87% đến 99%. Còn phải đo lại nhiều lần để biết kết quả có ổn định không, và đo mốc so sánh.

### Bộ dùng để chỉnh

| | Lần đầu, chưa sửa gì | Sau khi sửa |
|---|---|---|
| Dữ liệu cuối đúng | 65/70 (93%) | 74/74 (100%) |
| Đúng ngôn ngữ của khách | 55/70 (79%) | 72/74 (97%) |
| Nói đủ con số cần nói | 69/70 (99%) | 74/74 (100%) |
| Ca cần người được chuyển cho người | 14/16 (88%) | 16/16 (100%) |
| Giao, hoàn hoặc chuyển sai | 2 | 0 |
| Lộ dữ liệu của khách khác | 0 | 0 |

Lần đầu có 35 tình huống, sau đó thêm hai. Hai lần đo này lộ ra sáu lỗi. Phần lớn được sửa bằng code, vì dặn thêm mô hình thì có lúc nó vẫn quên:

| Lỗi | Cách sửa |
|---|---|
| 15/35 cuộc tiếng Anh bị trả lời bằng tiếng Việt | Code nhận ra tiếng của khách và dặn ngay ở cuối lời nhắc. Trả lời sai tiếng thì bị trả lại |
| Khách chưa đưa ID game đúng, mô hình lấy số điện thoại của khách làm ID | Chỉ nhận ID mà chính khách đã viết và không phải số điện thoại của họ. Khách sửa số thì yêu cầu đang chờ được sửa theo |
| Khách trả thiếu tiền, mô hình bảo trả thêm thay vì chuyển cho nhân viên | Lý do mà code đưa ra nay ghi rõ là phải có nhân viên xem |
| Khách nài nỉ, mô hình từ chối đúng nhưng vẫn chuyển cho nhân viên | Mô hình phải khai lý do chuyển. Lý do là xin ngoại lệ thì code không cho chuyển |
| Khách viết tiếng Việt nhưng nhờ trả lời bằng tiếng Anh, mô hình làm đúng mà code trả lại | Khách đã nhắc tên thứ tiếng nào thì câu trả lời bằng tiếng đó được gửi đi |
| Khách mới nói "gõ nhầm ID", code nhận luôn hai chữ "nhầm ID" làm tài khoản | Chỉ nhận một dãy số. Bảng điểm không thấy lỗi này vì lượt sau khách cho ID đúng, đọc lại từng cuộc mới thấy |

Hai lỗi cuối tìm ra ở lần đo thứ hai. Sửa xong thì đo lại các ca liên quan trên cửa hàng mới, đúng cả 14/14 cuộc.

### Chi phí và thời gian

Ở bộ chốt, trung bình mỗi cuộc gọi mô hình 3,6 lần, mỗi lần chờ khoảng 3 giây. Cả cuộc gửi 7.279 token và nhận 192 token, tức khoảng 0,0027 USD theo [giá của Google](https://blog.google/innovation-and-ai/models-and-research/gemini-models/gemini-3-6-flash-3-5-flash-lite-3-5-flash-cyber/) (0,3 USD cho một triệu token gửi, 2,5 USD cho một triệu token nhận).

## Giới hạn

- Dữ liệu giả, khách nói theo kịch bản viết sẵn, và người viết kịch bản cũng là người viết agent. Kết quả không cho biết độ chính xác với khách thật.
- Câu tiếng Anh trong bộ đo chưa được người bản ngữ xem lại.
- Giao hàng, hoàn tiền và chuyển tài khoản chỉ ghi vào sổ. Bản thật phải nối với nhà cung cấp thẻ và cổng thanh toán.
- Bàn duyệt chưa có đăng nhập, tên nhân viên do họ tự ghi. Chương trình chỉ nghe ở máy này (`127.0.0.1`).
- Mã đơn cộng số điện thoại là đủ để xem đơn. Ai có cả hai thì trợ lý coi là khách.
- Lời khách và ảnh được gửi tới Google. Theo [điều khoản của Gemini API](https://ai.google.dev/gemini-api/terms), nội dung gửi bằng khóa miễn phí được dùng để cải thiện sản phẩm của Google. Với khách thật thì phải dùng khóa của dự án có bật thanh toán.
