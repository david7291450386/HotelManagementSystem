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
let selectedGuest;
let choosingGuest = false;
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
  const parent = { confirm: "search", details: "lookup", "guest-card": "guests" };
  const tab = "nav-" + (parent[page] ?? page);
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
  updateGuestLabel();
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

$("nav-search").onclick = () => {
  selectedGuest = null;
  show("search");
};

function updateGuestLabel() {
  $("selected-guest").textContent = selectedGuest
    ? selectedGuest.name + " · № " + selectedGuest.id : "Гость пока не выбран";
}

function openGuestCard(card) {
  $("guest-title").textContent = card.name;
  $("guest-number").textContent = "Карточка № " + card.id;
  const history = $("guest-history");
  history.replaceChildren();
  if (!card.bookings.length) history.append(el("p", "Бронирований пока нет."));
  for (const item of card.bookings) {
    const status = item.cancelled ? "Отменена" : "Подтверждена";
    history.append(el("p", "Бронь № " + item.id + " · Номер " + item.room_number +
      " · " + dateLabel(item.arrival) + " — " + dateLabel(item.departure) + " · " + status));
  }
  $("guest-book").onclick = () => {
    selectedGuest = card;
    show("search");
  };
  show("guest-card");
}

function chooseGuest(guest) {
  selectedGuest = guest;
  updateGuestLabel();
  show("confirm");
}

const guestSearch = $("guest-search");
function loadGuests() {
  const list = $("guest-list");
  const token = ++revision;
  list.textContent = "Загружаем карточки…";
  showError();
  request("/guests?" + new URLSearchParams(new FormData(guestSearch))).then(guests => {
    if (token !== revision) return;
    list.replaceChildren();
    if (!guests.length) list.append(el("p", "Гости не найдены."));
    for (const guest of guests) {
      const line = el("div", "", "panel row");
      const action = el("button", choosingGuest ? "Выбрать" : "Открыть карточку", "secondary");
      action.onclick = () => {
        if (choosingGuest) chooseGuest(guest);
        else run(action, async current => {
          const card = await request("/guests/" + guest.id);
          if (current()) openGuestCard(card);
        });
      };
      line.append(el("strong", guest.name + " · № " + guest.id), action);
      list.append(line);
    }
  }).catch(error => {
    if (token !== revision) return;
    list.replaceChildren();
    showError(error.message);
  });
}

function openGuests(choosing) {
  choosingGuest = choosing;
  $("guest-heading").textContent = choosing ? "Выбор гостя для брони" : "Гости";
  $("guest-back").hidden = !choosing;
  guestSearch.reset();
  $("guest-create").reset();
  show("guests");
  loadGuests();
}
$("nav-guests").onclick = () => openGuests(false);
$("choose-guest").onclick = () => openGuests(true);
$("guest-back").onclick = () => show("confirm");
guestSearch.onsubmit = event => {
  event.preventDefault();
  loadGuests();
};
$("guest-create").onsubmit = event => {
  event.preventDefault();
  const name = event.target.elements.name.value.trim();
  if (!name) return showError("Введите имя гостя.");
  run(event.submitter, async () => {
    const guest = await request("/guests", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    });
    if (choosingGuest) chooseGuest(guest);
    else openGuestCard({ ...guest, bookings: [] });
  }, true);
};
$("nav-lookup").onclick = () => show("lookup");
const calendarStart = $("calendar-start");
const calendarGrid = $("calendar-grid");
const calendarMessage = $("calendar-message");
const nightFormat = new Intl.DateTimeFormat("ru-RU", {
  weekday: "short", day: "numeric", month: "short", timeZone: "UTC",
});

function renderCalendar({ dates, rooms }) {
  const numbers = Object.keys(rooms).sort((a, b) => a.localeCompare(b, "ru", { numeric: true }));
  if (!numbers.length) {
    calendarMessage.textContent = "В базе гостиницы пока нет номеров.";
    return;
  }
  calendarMessage.textContent = "";
  const table = document.createElement("table");
  table.createCaption().textContent = "Ночи с " + dateLabel(dates[0]) + " по " + dateLabel(dates.at(-1));
  const header = table.createTHead().insertRow();
  for (const label of ["Номер", ...dates.map(day => nightFormat.format(new Date(day)))]) {
    const column = el("th", label);
    column.scope = "col";
    header.append(column);
  }
  const body = table.createTBody();
  for (const number of numbers) {
    const row = body.insertRow();
    const name = el("th", number);
    name.scope = "row";
    row.append(name);
    for (const day of dates) {
      const busy = rooms[number].includes(day);
      row.append(el("td", busy ? "Занят" : "Свободен", busy ? "busy" : "free"));
    }
  }
  calendarGrid.replaceChildren(table);
}

async function loadCalendar() {
  const token = ++revision;
  calendarGrid.replaceChildren();
  showError();
  calendarMessage.textContent = "Загружаем календарь…";
  try {
    const week = await request("/rooms/occupancy?" + new URLSearchParams({ start: calendarStart.value }));
    if (token === revision) renderCalendar(week);
  } catch (error) {
    if (token !== revision) return;
    calendarMessage.textContent = "";
    showError(error.message);
  }
}

$("nav-calendar").onclick = () => {
  show("calendar");
  if (!calendarStart.validity.valid) calendarStart.value = localDate(0);
  loadCalendar();
};
calendarStart.value = localDate(0);
calendarStart.oninput = () => {
  revision++;
  calendarGrid.replaceChildren();
  calendarMessage.textContent = "";
  showError();
};
$("calendar-form").onsubmit = (event) => {
  event.preventDefault();
  loadCalendar();
};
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
  if (!selectedGuest) {
    openGuests(true);
    return;
  }
  run(event.submitter, async () => {
    const result = await request("/bookings", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...stay, room_number: room.number, guest_id: selectedGuest.id }),
    });
    $("results").replaceChildren();
    book.reset();
    selectedGuest = null;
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
