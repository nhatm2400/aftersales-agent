export const $ = (id) => document.getElementById(id);

const real = (children) => children.flat().filter((c) => c || c === 0);
export const fill = (el, ...children) => el.replaceChildren(...real(children));

// Mọi chữ trên trang đều đi qua đây dưới dạng text, vì tin nhắn do người lạ viết.
export function h(tag, props = {}, ...children) {
  const el = Object.assign(document.createElement(tag), props);
  el.append(...real(children));
  return el;
}

export async function api(path, data) {
  const options = data && {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  };
  const response = await fetch(`/api/${path}`, options);
  const found = await response.json().catch(() => ({ error: `lỗi máy chủ ${response.status}` }));
  if (!response.ok) throw Object.assign(new Error(found.error), { status: response.status });
  return found;
}

let hiding;
export function toast(text, error = false) {
  $("toast").className = error ? "error" : "";
  $("toast").textContent = text;
  $("toast").hidden = false;
  clearTimeout(hiding);
  hiding = setTimeout(() => ($("toast").hidden = true), error ? 9000 : 5000);
}

export const guard = (action) => async (...args) => {
  try {
    await action(...args);
  } catch (e) {
    toast(e.message, true);
  }
};

// Cửa hàng ở Việt Nam nên giờ luôn là giờ Việt Nam, khách ở đâu cũng vậy.
export const time = (iso) =>
  new Date(iso).toLocaleString("en-GB", { // kiểu 10/12, 10:00, đọc được ở cả hai ngôn ngữ
    timeZone: "Asia/Ho_Chi_Minh", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit",
  });

export function every(ms, action) {
  setInterval(() => document.hidden || action().catch(() => {}), ms); // lần sau hỏi lại
}
