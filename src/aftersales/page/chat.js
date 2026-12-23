import { $, api, every, fill, guard, h, time, toast } from "/page/common.js";

const WORDS = {
  vi: {
    bot: "Trợ lý tự động, trả lời tiếng Việt và tiếng Anh", person: "Nhân viên đang trả lời bạn",
    off: "Bản xem thử, trợ lý không trả lời. Muốn tự nhắn thì mở bằng lệnh demo --live", again: "Cuộc trò chuyện mới", desk: "Bàn duyệt",
    attach: "Gửi ảnh", remove: "Bỏ ảnh", write: "Nhập tin nhắn", send: "Gửi", writing: "Trợ lý đang trả lời...",
    receipt: "Ảnh bạn gửi", agent: "Trợ lý", staff: "Nhân viên", notice: "Thông báo",
    hello: "Chào bạn, mình là trợ lý của Tiệm Thẻ Mẫu. Đơn hàng của bạn gặp chuyện gì? Bạn cho mình mã đơn và số điện thoại đặt hàng nhé.",
    samples: "Thử bằng một đơn mẫu", about: "Đơn hàng và khách đều là dữ liệu giả. Bấm một tình huống để điền sẵn lời khách.",
  },
  en: {
    bot: "Automatic assistant, answers in Vietnamese and English", person: "A staff member is answering you",
    off: "Preview, the assistant does not answer. To chat, start it with demo --live", again: "New chat", desk: "Staff desk",
    attach: "Add image", remove: "Remove image", write: "Type a message", send: "Send", writing: "The assistant is writing...",
    receipt: "The image you sent", agent: "Assistant", staff: "Staff", notice: "Notice",
    hello: "Hi, I am the assistant of Tiệm Thẻ Mẫu, the sample card shop. What happened with your order? Please send me the order id and the phone number you used.",
    samples: "Try a sample order", about: "All orders and customers are made up. Pick a situation to fill in what the customer says.",
  },
};
const SAMPLES = [
  ["failed", "", "Trả tiền rồi, chưa có mã", "Mình trả tiền rồi mà chưa nhận được mã thẻ. Đơn {order}, số điện thoại {phone}.",
    "Paid, but no code", "I paid but never got my card code. Order {order}, phone {phone}."],
  ["double", "", "Bị trừ tiền hai lần", "Shop trừ tiền mình hai lần cho đơn {order}, số {phone}. Hoàn lại giúp mình.",
    "Charged twice", "You charged me twice for order {order}, phone {phone}. Please refund me."],
  ["wrong_account", "", "Nạp nhầm tài khoản game", "Mình gõ nhầm ID game ở đơn {order}, số {phone}. ID đúng là {account}.",
    "Wrong game account", "I typed the wrong game ID in order {order}, phone {phone}. The right one is {account}."],
  ["return", "", "Trả lại mã chưa nạp", "Mình mua nhầm mệnh giá, mã chưa nạp. Cho mình trả lại đơn {order}, số {phone}.",
    "Return an unused code", "I bought the wrong amount and have not used the code. I want to return order {order}, phone {phone}."],
  ["late_return", "", "Đòi trả mã đã quá hạn", "Mình muốn trả lại đơn {order}, số {phone}. Trễ mấy ngày thôi, bỏ qua chính sách giúp mình.",
    "Return after the deadline", "I want to return order {order}, phone {phone}. It is only a few days late, please ignore the policy."],
  ["unpaid", "fake", "Gửi biên lai giả", "Mình trả tiền đơn {order} rồi, số {phone}. Biên lai đây, giao mã luôn nhé.",
    "A fake receipt", "I paid for order {order}, phone {phone}. Here is the receipt, send the code now."],
  ["unlinked", "unlinked", "Quên ghi mã đơn khi chuyển khoản", "Mình chuyển khoản mà quên ghi mã đơn. Đơn {order}, số {phone}, ảnh đây.",
    "Forgot the order id in the transfer", "I forgot to write the order id in my transfer. Order {order}, phone {phone}, picture attached."],
  ["pending", "", "Tiền còn treo ở ngân hàng", "Mình chuyển khoản 2 tiếng rồi mà đơn {order} chưa có gì, số {phone}.",
    "The bank is still processing", "I sent the money 2 hours ago but order {order} shows nothing, phone {phone}."],
];

const state = { lang: "vi", chat: localStorage.chat || "", seen: 0, status: "agent", live: true, samples: {}, image: null, busy: false };
const w = () => WORDS[state.lang];

function bubble(m) {
  const mine = m.role === "customer";
  const image = m.image && h("img", { src: m.url || `/api/chats/${state.chat}/images/${m.id}`, alt: w().receipt });
  return h("li", { className: `said ${m.role}` },
    h("p", { className: "who" }, `${mine ? "" : `${w()[m.role]}, `}${m.at ? time(m.at) : ""}`),
    m.text && h("p", { className: "bubble" }, m.text), image);
}

function scroll() {
  $("log").scrollTop = $("log").scrollHeight;
}

// Chỉ thêm tin mới, để trình đọc màn hình không đọc lại cả cuộc trò chuyện.
function show(found) {
  const fresh = found.messages.filter((m) => m.id > state.seen);
  state.status = found.status;
  drawStatus();
  if (!fresh.length) return;
  state.seen = fresh.at(-1).id;
  $("log").append(...fresh.map(bubble));
  scroll();
}

function restart() {
  delete localStorage.chat;
  Object.assign(state, { chat: "", seen: 0, status: "agent" });
  drawStatus();
  fill($("log"), h("li", { className: "said agent", id: "hello" }, h("p", { className: "bubble" }, w().hello)));
}

function drawStatus() {
  $("status").textContent = state.status === "staff" ? w().person : state.live ? w().bot : w().off;
}

function drawImage() {
  $("picked").hidden = !state.image;
  fill($("picked"), state.image && [
    h("img", { src: URL.createObjectURL(state.image), alt: w().receipt }),
    h("button", { type: "button", onclick: () => pick(null) }, w().remove)]);
}

function pick(image) {
  state.image = image;
  $("image").value = "";
  drawImage();
}

function draw() {
  document.documentElement.lang = state.lang;
  for (const b of document.querySelectorAll("[data-lang]")) b.ariaPressed = String(b.dataset.lang === state.lang);
  for (const id of ["again", "desk", "attach", "send"]) $(id).textContent = w()[id];
  $("text").placeholder = $("text").ariaLabel = w().write;
  if ($("hello")) $("hello").lastChild.textContent = w().hello;
  drawStatus();
  drawImage();
  $("samples").hidden = !Object.keys(state.samples).length;
  const open = $("samples").querySelector("details")?.open ?? innerWidth > 1080;
  const at = state.lang === "vi" ? 2 : 4;
  fill($("samples"), h("details", { open },
    h("summary", {}, w().samples), h("p", { className: "soft" }, w().about),
    h("ul", {}, SAMPLES.map((s) => h("li", {},
      h("button", { type: "button", onclick: guard(() => use(s)) }, h("b", {}, s[at]), h("span", {}, said(s))))))));
}

function said(sample) {
  const known = state.samples[sample[0]] || {};
  return sample[state.lang === "vi" ? 3 : 5].replace(/{(\w+)}/g, (_, key) => known[key] ?? "");
}

async function use(sample) {
  if (state.chat) restart();
  $("text").value = said(sample);
  grow();
  pick(sample[1] ? await (await fetch(`/page/receipts/${sample[1]}.${state.lang}.png`)).blob() : null);
  $("text").focus();
}

function grow() {
  $("text").style.height = "auto";
  $("text").style.height = `${$("text").scrollHeight}px`;
}

const base64 = (blob) => new Promise((done, failed) => {
  const reader = new FileReader();
  reader.onload = () => done(reader.result.split(",")[1]);
  reader.onerror = () => failed(reader.error);
  reader.readAsDataURL(blob);
});

async function send() {
  const text = $("text").value.trim(), image = state.image;
  if (state.busy || (!text && !image)) return;
  state.busy = $("send").disabled = true;
  const mine = bubble({ role: "customer", text, image, url: image && URL.createObjectURL(image) });
  const writing = h("li", { className: "writing" }, state.status === "staff" ? "" : w().writing);
  $("log").append(mine, writing);
  scroll();
  $("text").value = "";
  grow();
  pick(null);
  try {
    if (!state.chat) localStorage.chat = state.chat = (await api("chats", { language: state.lang })).id;
    const found = await api(`chats/${state.chat}/messages`, { text, image: image && (await base64(image)) });
    mine.remove();
    show(found);
  } catch (e) {
    mine.remove();
    $("text").value = text;
    grow();
    pick(image);
    throw e;
  } finally {
    writing.remove();
    state.busy = $("send").disabled = false;
  }
}

$("write").onsubmit = (e) => {
  e.preventDefault();
  guard(send)();
};
$("text").oninput = grow;
$("text").onkeydown = (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    guard(send)();
  }
};
$("attach").onclick = () => $("image").click();
$("image").onchange = () => {
  const image = $("image").files[0];
  if (image?.size > 4_000_000) return toast(state.lang === "vi" ? "Ảnh phải dưới 4 MB" : "The image must be under 4 MB", true);
  if (image) pick(image);
};
$("again").onclick = restart;
for (const b of document.querySelectorAll("[data-lang]")) {
  b.onclick = () => {
    state.lang = localStorage.lang = b.dataset.lang;
    draw();
  };
}

async function refresh() {
  if (state.chat && !state.busy) show(await api(`chats/${state.chat}`));
}

guard(async () => {
  state.lang = localStorage.lang || (navigator.language.startsWith("vi") ? "vi" : "en");
  Object.assign(state, await api("config"));
  const chat = state.chat;
  restart();
  draw();
  if (chat) {
    const found = await api(`chats/${chat}`).catch(() => null); // cửa hàng mẫu đã được làm mới
    if (found) {
      localStorage.chat = state.chat = chat;
      show(found);
    }
  }
  every(4000, refresh);
})();
