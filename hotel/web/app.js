const $ = (id) => document.getElementById(id);
const search = $("search-form");
const book = $("book-form");
const lookup = $("lookup-form");
const dialog = document.querySelector("dialog");
const money = new Intl.NumberFormat("ru-RU", {
  style: "currency", currency: "RUB", maximumFractionDigits: 0,
});
const dateFormat = new Intl.DateTimeFormat("ru-RU", { timeZone: "UTC" });
const plurals = new Intl.PluralRules("ru-RU");
const nights = (s) => (Date.parse(s.departure) - Date.parse(s.arrival)) / 86400000;
const dateLabel = (iso) => dateFormat.format(new Date(iso));
const countLabel = (n, labels) => n + " " + (labels[plurals.select(n)] ?? labels.many);

let stay;
let room;
let booking;
let revision = 0;
let mutating = false;

function el(tag, value, className) {
  const node = document.createElement(tag);
  node.textContent = value;
  if (className) node.className = className;
  return node;
}

function showError(message = "") {
  $("error").textContent = message;
  $("error").hidden = !message;
}

function show(page) {
  revision++;
  showError();
  for (const section of document.querySelectorAll("main > section")) {
    section.hidden = section.id !== page;
  }
  const tab = ["search", "confirm"].includes(page) ? "nav-search" : "nav-lookup";
  for (const button of document.querySelectorAll("nav button")) {
    if (button.id === tab) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  }
  $(page).querySelector("h1").focus();
}

async function request(path, options) {
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new Error("Нет связи с сервером. Проверьте подключение.");
  }
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail :
      "Не удалось выполнить запрос. Проверьте данные и доступность сервера.");
  }
  return response.json();
}

async function run(button, task, mutation = false) {
  if (mutating || button.disabled) return;
  const token = ++revision;
  showError();
  const controls = mutation ? [...document.querySelectorAll("button")] : [button];
  for (const control of controls) control.disabled = true;
  if (mutation) mutating = true;
  try {
    await task(() => token === revision);
  } catch (error) {
    if (token === revision) showError(error.message);
  } finally {
    for (const control of controls) control.disabled = false;
    if (mutation) mutating = false;
  }
}

function rows(id, values) {
  $(id).replaceChildren(...values.map(([key, value]) => {
    const row = document.createElement("div");
    row.append(el("dt", key), el("dd", value));
    return row;
  }));
}

function stayRows(s) {
  return [["Заезд", dateLabel(s.arrival)], ["Выезд", dateLabel(s.departure)], ["Гостей", s.guests]];
}

function selectRoom(selected) {
  room = selected;
  rows("stay-data", [["Номер", room.number], ...stayRows(stay)]);
  const length = nights(stay);
  const duration = countLabel(length, { one: "ночь", few: "ночи", many: "ночей" });
  $("calculation").textContent = duration + " × " + money.format(room.nightly_rate);
  $("price").textContent = money.format(room.nightly_rate * length);
  show("confirm");
}

function metric(title, value) {
  const item = document.createElement("div");
  item.append(el("span", title), el("strong", value));
  return item;
}

function renderRooms(rooms) {
  const results = $("results");
  results.replaceChildren();
  if (!rooms.length) {
    results.append(el("h2", "Свободных номеров нет"), el("p", "Попробуйте другие даты или измените число гостей."));
    return;
  }
  results.append(el("h2", "Свободные номера · " + rooms.length));
  for (const item of rooms) {
    const card = document.createElement("article");
    card.className = "panel room";
    const name = document.createElement("div");
    name.append(el("strong", "Номер " + item.number), el("span", "Мест: " + item.capacity));
    const select = el("button", "Выбрать номер");
    select.onclick = () => selectRoom(item);
    card.append(name, metric("За ночь", money.format(item.nightly_rate)),
      metric("За всё проживание", money.format(item.nightly_rate * nights(stay))), select);
    results.append(card);
  }
}

function details(result, title) {
  booking = result;
  $("detail-title").textContent = title;
  $("booking-number").textContent = "Бронь № " + booking.id;
  $("status").textContent = booking.cancelled ? "Отменена" : "Подтверждена";
  $("status").classList.toggle("cancelled", booking.cancelled);
  lookup.elements.booking_id.value = booking.id;
  $("cancel-open").hidden = booking.cancelled;
  rows("booking-data", [["Номер", booking.room_number], ["ID гостя", booking.guest_id],
    ...stayRows(booking), ["Стоимость проживания", money.format(booking.total_price)]]);
  show("details");
}

$("nav-search").onclick = () => show("search");
$("nav-lookup").onclick = () => show("lookup");
$("back").onclick = () => show("search");
search.oninput = () => {
  revision++;
  showError();
  $("results").replaceChildren();
  search.elements.departure.setCustomValidity("");
};
search.onsubmit = (event) => {
  event.preventDefault();
  const query = new URLSearchParams(new FormData(search));
  if (query.get("departure") <= query.get("arrival")) {
    search.elements.departure.setCustomValidity("Выезд должен быть позже заезда.");
    search.elements.departure.reportValidity();
    return;
  }
  $("results").replaceChildren();
  run(event.submitter, async (current) => {
    const rooms = await request("/rooms/available?" + query);
    if (!current()) return;
    stay = { ...Object.fromEntries(query), guests: Number(query.get("guests")) };
    renderRooms(rooms);
  });
};

book.onsubmit = (event) => {
  event.preventDefault();
  run(event.submitter, async () => {
    const result = await request("/bookings", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...stay, room_number: room.number, guest_id: Number(book.elements.guest_id.value) }),
    });
    $("results").replaceChildren();
    book.reset();
    details(result, "Бронь подтверждена");
  }, true);
};

lookup.oninput = () => { revision++; showError(); };
lookup.onsubmit = (event) => {
  event.preventDefault();
  run(event.submitter, async (current) => {
    const result = await request("/bookings/" + lookup.elements.booking_id.value);
    if (current()) details(result, "Карточка брони");
  });
};

$("cancel-open").onclick = () => {
  $("cancel-question").textContent = "Номер " + booking.room_number + " станет доступен для бронирования с " +
    dateLabel(booking.arrival) + " по " + dateLabel(booking.departure) + ".";
  dialog.showModal();
};
$("keep").onclick = () => dialog.close();
$("cancel-confirm").onclick = () => {
  dialog.close();
  run($("cancel-open"), async () => {
    const result = await request("/bookings/" + booking.id + "/cancel", { method: "POST" });
    $("results").replaceChildren();
    details(result, "Бронь отменена");
  }, true);
};

function localDate(offset) {
  const date = new Date();
  date.setDate(date.getDate() + offset);
  return [date.getFullYear(), String(date.getMonth() + 1).padStart(2, "0"),
    String(date.getDate()).padStart(2, "0")].join("-");
}
search.elements.arrival.value = localDate(0);
search.elements.departure.value = localDate(1);
