import { $, api, every, fill, guard, h, time, toast } from "/page/common.js";

const money = (n) => `${n.toLocaleString("vi-VN")} đ`;
const REASONS = {
  duplicate_charge: "Khách bị trừ nhiều hơn giá của đơn",
  not_delivered: "Đã trả tiền, chưa nhận hàng và muốn lấy lại tiền",
  unused_code: "Khách trả lại mã chưa nạp",
  wrong_account: "Khách gõ nhầm tài khoản game",
  change_account: "Khách muốn đổi tài khoản trước khi giao",
  customer_request: "Khách muốn gặp người",
  payment_problem: "Khoản tiền cần người kiểm tra",
  cannot_verify: "Không xác minh được khách",
  other: "Trợ lý không xử lý được",
};
const LANGUAGES = { vi: "tiếng Việt", en: "tiếng Anh" };
const PAID = { settled: ["đã về", "ok"], pending: ["đang treo", "wait"], failed: ["trả hỏng", "fail"] };
const SENT = { delivered: ["đã giao", "ok"], failed: ["giao hỏng", "fail"], cancelled: ["đã hủy mã", "wait"] };
const METHODS = { bank_transfer: "chuyển khoản", e_wallet: "ví điện tử", card: "thẻ ngân hàng" };
const ROLES = { customer: "Khách", agent: "Trợ lý", staff: "Nhân viên", notice: "Thông báo tự động" };
const DONE = { approved: "Đã duyệt", rejected: "Đã từ chối" };
const state = { live: false, id: 0, drawn: 0, case: "", messages: "", queue: "" };

const titleOf = (c) =>
  c.kind === "refund" ? `Hoàn ${money(c.amount)}` : c.kind === "recovery" ? "Chuyển tài khoản game" : "Khách cần người";
const whyOf = (c) => (c.kind === "handoff" ? "Trợ lý chuyển cho nhân viên" : `${REASONS[c.reason]}, yêu cầu`);

// Từng bước agent đã làm, kể cả bước bị chặn.
const STEPS = {
  verify_customer: (e) => `Xác minh khách bằng đơn ${e.ref}`,
  wrong_check: (e) => `Mã đơn ${e.ref} và số điện thoại không khớp`,
  open_order: (e) => `Mở đơn ${e.ref}`,
  redeliver: (e) => (e.detail.why === "same_code" ? `Gửi lại mã cũ của đơn ${e.ref}` : `Giao lại đơn ${e.ref}`),
  refund: (e) => `Xin hoàn ${money(e.detail.amount)} cho đơn ${e.ref}`,
  recovery: (e) => `Xin chuyển tài khoản cho đơn ${e.ref}`,
  fix_account: (e) => `Khách sửa tài khoản đúng thành ${e.detail.account}`,
  handoff: () => "Chuyển cho nhân viên",
  find_payment: (e) => `Tra giao dịch ${e.ref}: ${lookup(e.detail)}`,
  approved: (e) => `${e.actor} duyệt`,
  rejected: (e) => `${e.actor} từ chối`,
  link_payment: (e) => `${e.actor} gắn khoản ${e.detail.reference} vào đơn ${e.ref} và giao hàng`,
  staff_reply: (e) => `${e.actor} trả lời khách`,
};

function lookup({ told, for_staff }) {
  if (told.order_id) return `có trong sổ, của đơn ${told.order_id}`;
  if (told.amount) return `tiền đã về (${money(told.amount)}) nhưng chưa gắn với đơn nào`;
  return for_staff ? `không báo cho khách, vì ${for_staff}` : "không có trong sổ của cửa hàng";
}

async function load() {
  const { cases, live } = await api("desk/cases");
  state.live = live;
  const text = JSON.stringify(cases);
  if (text !== state.queue) {
    state.queue = text;
    drawQueue(cases);
  }
  return cases;
}

function drawQueue(cases) {
  const open = cases.filter((c) => c.status === "open"), closed = cases.filter((c) => c.status !== "open");
  $("status").textContent = open.length ? `${open.length} việc đang chờ` : "Không còn việc nào chờ";
  const row = (c) =>
    h("button", { type: "button", ariaCurrent: String(c.id === state.id), onclick: guard(() => openCase(c.id)) },
      h("b", {}, titleOf(c), c.language !== "vi" && h("i", { className: "tag", title: `Khách dùng ${LANGUAGES[c.language]}` }, c.language.toUpperCase())),
      h("span", {}, c.status === "open" ? REASONS[c.reason] : `${DONE[c.status]}, ${c.actor}`),
      h("span", {}, c.last_words ? `“${c.last_words}”` : ""));
  fill($("queue"),
    h("h2", {}, "Đang chờ"), open.map(row), !open.length && h("p", { className: "empty" }, "Chưa có khách nào cần nhân viên."),
    closed.length > 0 && [h("h2", {}, "Đã xử lý"), closed.map(row)].flat());
}

const status = ([text, kind]) => h("span", { className: kind }, text);

function box(title, bad, ...more) {
  return h("section", { className: `box ${bad ? "bad" : ""}` }, h("h3", {}, title), ...more);
}

function flow(o) {
  return h("div", { className: "flow" },
    box(`Đơn ${o.id}`, false, h("p", { className: "big" }, money(o.amount)),
      h("p", {}, o.product), o.account && h("p", { className: "small soft" }, `Tài khoản game ${o.account}`),
      h("p", { className: "small soft" }, `Đặt lúc ${time(o.created_at)}`),
      h("p", { className: "small soft" }, `${o.customer.name}, ${o.customer.phone}`)),
    box("Tiền cửa hàng nhận", o.paid - o.refunded !== o.amount,
      h("p", { className: "big" }, money(o.paid)), o.refunded > 0 && h("p", { className: "small" }, `Đã hoàn ${money(o.refunded)}`),
      h("ul", {}, o.payments.map((p) => h("li", {}, h("b", {}, `${money(p.amount)}, `, status(PAID[p.status])),
        h("span", { className: "small soft" }, `${p.reference}, ${METHODS[p.method]}, ${time(p.at)}`)))),
      !o.payments.length && h("p", { className: "small" }, "Không có giao dịch nào")),
    box("Giao hàng", !o.deliveries.some((d) => d.status === "delivered"),
      h("ul", {}, o.deliveries.map((d) => h("li", {}, h("b", {}, status(SENT[d.status])),
        h("span", { className: "small soft" }, `${time(d.at)} tới ${d.sent_to}`),
        d.redeemed_at && h("span", { className: "small" }, `. Mã đã nạp lúc ${time(d.redeemed_at)}`)))),
      !o.deliveries.length && h("p", { className: "big" }, "Chưa giao")));
}

function verdict(c, order) {
  if (c.status !== "open") {
    return h("div", { className: "verdict person" }, h("b", {}, `${DONE[c.status]} bởi ${c.actor}`),
      h("p", {}, `${time(c.decided_at)}${c.note ? `. Ghi chú: ${c.note}` : ""}`));
  }
  if (!order?.verdict) {
    return h("div", { className: "verdict person" }, h("b", {}, "Trợ lý đã dừng trả lời"),
      h("p", {}, "Bạn trả lời khách ở khung trò chuyện, xong thì trao lại cho trợ lý."));
  }
  const { ok, why, clause, policy } = order.verdict;
  return h("div", { className: `verdict ${ok ? "" : "no"}` }, h("b", {}, ok ? "Chính sách cho phép" : "Chính sách không cho phép nữa"),
    h("p", {}, `${why[0].toUpperCase()}${why.slice(1)}.`), h("p", { className: "small soft" }, `${clause} (bản ${policy})`));
}

// Tiền đã về mà chưa gắn với đơn nào, lại vừa đủ cho đơn của khách: nhân viên gắn được ngay ở đây.
function linkButtons(c, orders, { ref, detail }) {
  if (c.status !== "open" || detail.told.order_id || !detail.told.amount) return [];
  return orders.filter((o) => o.paid + detail.told.amount === o.amount).map((o) =>
    h("button", { type: "button", onclick: guard(async () => {
      if (!askName()) return;
      show(await api(`desk/cases/${c.id}/link`, { reference: ref, order: o.id, actor: $("actor").value }));
      toast("Đã gắn tiền vào đơn, giao hàng và báo cho khách.");
    }) }, `Gắn vào đơn ${o.id} và giao hàng`));
}

function receipts(c, orders, events) {
  const found = events.filter((e) => e.event === "find_payment");
  const now = ({ ref, detail }) => {
    const order = !detail.told.order_id && orders.find((o) => o.payments.some((p) => p.reference === ref));
    return order ? `nay đã gắn vào đơn ${order.id}` : lookup(detail);
  };
  return found.length > 0 && h("section", { className: "box" }, h("h3", {}, "Giao dịch khách đưa ra"),
    h("ul", {}, found.map((e) => h("li", {}, h("b", {}, `${e.ref}, khách nói ${money(e.detail.asked_amount)}`),
      h("p", {}, `${now(e)}.`), linkButtons(c, orders, e)))));
}

function drawCase({ case: c, orders, events }) {
  const [order] = c.order_id ? orders : [];
  const again = state.drawn === c.id; // vẽ lại vì số liệu đổi thì giữ chữ đang gõ và phần đang mở
  const note = h("input", { maxLength: 300, id: "note", value: (again && $("note")?.value) || "" });
  const open = again && $("case").querySelector("details").open;
  Object.assign(state, { drawn: c.id, case: JSON.stringify([c, orders, events]) });
  const act = (approve) => guard(async () => {
    if (!askName()) return;
    show(await api(`desk/cases/${c.id}/decide`, { approve, actor: $("actor").value, note: note.value, account: c.account }));
    toast(c.kind === "handoff" ? "Đã trao lại cho trợ lý." : approve ? "Đã duyệt và báo cho khách." : "Đã từ chối và báo cho khách.");
    await load();
  });
  const yes = { refund: `Duyệt hoàn ${money(c.amount)}`, recovery: `Đã chuyển sang ${c.account}`, handoff: "Xong, trao lại cho trợ lý" };
  const no = { refund: "Từ chối", recovery: "Không chuyển được" };
  fill($("case"),
    h("div", {}, h("h2", {}, c.order_id ? `${titleOf(c)} cho đơn ${c.order_id}` : REASONS[c.reason]),
      h("p", { className: "soft" }, `${whyOf(c)} lúc ${time(c.created_at)}`)),
    verdict(c, order),
    c.kind === "recovery" && h("section", { className: "box" }, h("h3", {}, "Tài khoản đúng khách đưa"), h("p", { className: "big" }, c.account)),
    receipts(c, orders, events),
    orders.map(flow),
    !orders.length && h("p", { className: "soft" }, "Khách chưa cho mã đơn và số điện thoại khớp nhau nên chưa mở đơn nào."),
    c.status === "open" && h("div", { className: "decide" },
      h("label", {}, "Ghi chú nội bộ (không bắt buộc)", note),
      h("button", { type: "button", className: "main", onclick: act(true), disabled: order?.verdict?.ok === false }, yes[c.kind]),
      no[c.kind] && h("button", { type: "button", onclick: act(false) }, no[c.kind])),
    h("details", { open }, h("summary", {}, `Nhật ký (${events.length} bước)`),
      h("ol", {}, events.map((e) => h("li", {}, h("span", { className: "soft" }, time(e.at)), STEPS[e.event](e))))),
  );
}

function drawChat({ case: c, chat, messages, spent }) {
  const foreign = chat.language !== "vi";
  state.messages = JSON.stringify(messages);
  $("side").hidden = false;
  fill($("log"), messages.map((m) => h("li", { className: `said ${m.role}` },
    h("p", { className: "who" }, `${ROLES[m.role]}, ${time(m.at)}`),
    m.text && h("p", { className: "bubble" }, m.text),
    m.vi && h("p", { className: "vi" }, `Dịch: ${m.vi}`),
    m.image_type && h("img", { src: `/api/desk/cases/${c.id}/images/${m.id}`, alt: "Ảnh khách gửi" }))));
  $("log").scrollTop = $("log").scrollHeight;
  $("spent").textContent = `Mô hình đã chạy ${spent.calls} lần, ${(spent.tokens_in + spent.tokens_out).toLocaleString("vi-VN")} token, ${spent.seconds.toLocaleString("vi-VN", { maximumFractionDigits: 1 })} giây${spent.errors ? `, lỗi ${spent.errors} lần` : ""}.`;
  $("write-label").textContent = foreign ? `Trả lời bằng tiếng Việt, khách nhận ${LANGUAGES[chat.language]}` : "Trả lời khách";
  $("as-is-label").hidden = !foreign;
}

function show(found) {
  drawCase(found);
  drawChat(found);
}

// Khách dùng tiếng khác thì dịch luôn khi mở, nhân viên không phải bấm thêm.
async function translate(found) {
  const foreign = found.chat.language !== "vi";
  if (!state.live || !foreign || !found.messages.some((m) => !m.vi && m.text && ["customer", "agent"].includes(m.role))) return;
  const done = await api(`desk/cases/${found.case.id}/translate`, {});
  if (state.id === found.case.id) drawChat(done);
}

async function openCase(id) {
  const found = await api(`desk/cases/${id}`);
  if (state.id !== id) $("text").value = "";
  state.id = id;
  state.queue = "";
  show(found);
  await load();
  $("case").scrollTop = 0;
  await translate(found);
}

function askName() {
  if ($("actor").value.trim()) return true;
  $("actor").focus();
  toast("Ghi tên nhân viên trước đã.", true);
  return false;
}

$("actor").value = localStorage.actor || "";
$("actor").onchange = () => (localStorage.actor = $("actor").value.trim());
$("write").onsubmit = (e) => {
  e.preventDefault();
  guard(async () => {
    if (!askName() || !$("text").value.trim()) return;
    $("send").disabled = true;
    try {
      const data = { actor: $("actor").value, text: $("text").value, translate: !$("as-is").checked };
      drawChat(await api(`desk/cases/${state.id}/reply`, data));
      $("text").value = "";
    } finally {
      $("send").disabled = false;
    }
  })();
};

async function refresh() {
  await load();
  if (!state.id) return;
  const found = await api(`desk/cases/${state.id}`);
  if (JSON.stringify([found.case, found.orders, found.events]) !== state.case) drawCase(found);
  if (JSON.stringify(found.messages) === state.messages) return;
  drawChat(found);
  await translate(found);
}

guard(async () => {
  const [first] = await load();
  if (first) return openCase(first.id);
  fill($("case"), h("p", { className: "empty" }, "Khi trợ lý cần nhân viên duyệt tiền hoặc trả lời khách, việc sẽ hiện ở đây."));
})();
every(5000, refresh);
