// Хранитель — пульт во всплывающем окне (клик по значку расширения).
//
// Решение владельца (вопрос 9): кнопки управления живут ЗДЕСЬ.
// В расширении НЕТ апелляций, отпуска и разборов ИИ — только краткий
// пульт; полный интерфейс — в Web UI (ссылка внизу).
//
// Popup — страница расширения: её fetch несёт Origin
// chrome-extension://…, который сервер UI принимает.

// UI-сервер Хранителя (127.0.0.1:8788): статус — GET /api/ext/state,
// команды — POST /api/pulse/action.
const UI = "http://127.0.0.1:8788";

// Последний ответ /api/ext/state; null — сервер не отвечает.
let st = null;
let awayPending = false;   // v1.11.0: запрос тумблера в полёте — не затирать чекбокс опросом

// Доступ к элементу popup.html по id.
const $ = (id) => document.getElementById(id);

// v1.13.0 (P1 взломщика Р3): класс окна — внешний ввод (X11, любой
// процесс называет своё окно как хочет); без экранирования вставленный
// в innerHTML HTML-фрагмент исполнялся бы в контексте расширения.
const esc = (s) => String(s ?? "").replace(/[&<>"']/g,
  (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;",
            '"': "&quot;", "'": "&#39;" }[c]));

// Секунды → человекочитаемо: «1 ч 05 мин», «3 мин 02 с», «45 с».
function hms(sec) {
  sec = Math.max(0, Math.round(sec || 0));
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = sec % 60;
  if (h > 0) return `${h} ч ${String(m).padStart(2, "0")} мин`;
  if (m > 0) return `${m} мин ${String(s).padStart(2, "0")} с`;
  return `${s} с`;
}

// GET-запрос; ответ всегда разбирается как JSON.
async function apiGet(url) {
  const r = await fetch(url, { method: "GET" });
  return r.json();
}

// POST с JSON-телом (команды Пульса, ответы на плашки).
async function apiPost(url, body) {
  const r = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {})
  });
  return r.json();
}

// Перерисовка пульта по st: доступность сервера, капча, плашка
// приложения, строки статуса, видимость кнопок и тумблер «не у компьютера».
function render() {
  if (!st || !st.ok) {
    $("status").innerHTML = "Хранитель недоступен (служба UI не отвечает).";
    // v1.11.0-ревью (P3): гасим и чекбоксы, не только кнопки — иначе
    // тумблер «работа не у компьютера» оставался кликабельным с
    // устаревшим состоянием при лежащем сервере
    document.querySelectorAll("button, input").forEach(
      (b) => b.disabled = true);
    return;
  }
  document.querySelectorAll("button, input").forEach(
    (b) => b.disabled = false);

  const cycle = [];
  if (st.cycle) cycle.push(st.cycle);
  if (st.year_day) {
    cycle.push(`год: день ${st.year_day} из ${st.year_total || 365}`);
  }
  $("cycle").textContent = cycle.join(" · ");

  const cap = st.captcha || {};
  if (cap.pending) {
    const left = Math.max(0, cap.deadline_in || 0);
    $("cap").style.display = "";
    $("cap").innerHTML =
      `<b>${cap.kind === "sudden" ? "ВНЕЗАПНАЯ ПРОВЕРКА" : "Проверка присутствия"}</b><br>` +
      `Осталось ${hms(left)}. Подтверди, что ты за столом!`;
  } else {
    $("cap").style.display = "none";
  }

  // v1.12.0: плашка «Это полезное приложение?» — запасная точка ответа
  // (плашка yad могла потеряться среди окон; ответ здесь = ответ там)
  const apps = st.apps || {};
  const pend = apps.pending;
  if (pend && pend.cls) {
    const box = $("appgate");
    box.style.display = "";
    const leftTxt = pend.timeout_s != null ? ` Осталось ${hms(pend.timeout_s)}.` : "";
    const exeTxt = pend.exe ? ` (${esc(pend.exe)})` : "";
    box.innerHTML =
      `<b>Это полезное приложение?</b><br>` +
      `«${esc(pend.cls)}»${exeTxt} ждёт ответа.${leftTxt}` +
      `<div class="btns">` +
      `<button class="yes" id="app-yes">Да — полезное</button>` +
      `<button class="no" id="app-no">Нет</button></div>`;
    // Ответ уносит и cls, и exe — Пульс свяжет его с висящей плашкой окна.
    $("app-yes").onclick = () => appAnswer(pend.cls, true, pend.exe || "");
    $("app-no").onclick = () => appAnswer(pend.cls, false, pend.exe || "");
  } else {
    $("appgate").style.display = "none";
  }

  const state = st.state;
  const un = st.unuseful_s || 0;
  let main;
  if (state === "work") {
    main = `<div class="row"><span class="k">Смена идёт, чистыми:</span>` +
           `<b class="ok">${hms(st.clean_work_s ?? st.work_s)}</b></div>`;
  } else if (state === "break") {
    main = `<div class="row"><span class="k">Перерыв:</span>` +
           `<b class="warn">${hms(st.break_s)}</b></div>`;
  } else if (state === "closed") {
    main = `<div class="row"><span class="k">Смена закрыта — вердикт</span>` +
           `<b>уйдёт вечером</b></div>`;
  } else {
    main = `<div class="row"><span class="k">Смена не начата</span>` +
           `<b class="err">—</b></div>`;
  }
  const rows = [
    main,
    state === "work"
      ? `<div class="row"><span class="k">норма:</span><span>${hms(st.norm_s)}</span></div>`
      : "",
    // v1.12.0: фокус на приложении — видно, почему проверки отключены
    (apps.focus && apps.focus.cls)
      ? `<div class="row"><span class="k">фокус:</span>` +
        `<span class="${apps.focus.ok === true ? "focus-app" : "err"}">` +
        `${esc(apps.focus.cls)}${apps.focus.exe ? ` (${esc(apps.focus.exe)})` : ""}${apps.focus.ok === true ? " (работа)" : ""}</span></div>`
      : "",
    un >= 60
      ? `<div class="row"><span class="k">списано (сайты/приложения):</span>` +
        `<span class="err">${hms(un)}</span></div>` : "",
    `<div class="row"><span class="k">XP нормы / пропусков:</span>` +
    `<span>${st.xp_norm ?? "—"} / ${st.xp_skip ?? "—"}</span></div>`,
    st.penalty_day
      ? `<div class="row"><span class="err">ШТРАФНОЙ ДЕНЬ</span></div>` : ""
  ];
  $("status").innerHTML = rows.filter(Boolean).join("");

  $("btn-start").style.display = state === "none" ? "" : "none";
  const isWork = state === "work";
  const isBreak = state === "break";
  $("btn-break").style.display = (isWork || isBreak) ? "" : "none";
  $("btn-break").textContent = isBreak ? "Вернуться к работе" : "Перерыв";
  $("btn-close").style.display = (isWork || isBreak) ? "" : "none";

  // v1.11.0: тумблер «работа не у компьютера» — только в смене.
  // Пока запрос в полёте, чекбокс не перерисовываем (иначе опрос
  // каждые 5 с вернёт его обратно до ответа сервера).
  const awayBox = $("away");
  const awayToggle = $("away-toggle");
  if (isWork || isBreak) {
    awayBox.style.display = "";
    if (!awayPending) awayToggle.checked = !!st.away_work;
    awayToggle.disabled = awayPending;
    awayBox.className = "away" + (st.away_work ? " on" : "");
    $("away-hint").textContent = st.away_work
      ? "Режим ВКЛ: ты объявил, что работаешь не за компьютером. «Я здесь» не спросим, тишина — работа. Остальное — как обычно."
      : "Включи, если работаешь рядом с компом (доска, бумаги): проверки присутствия не придут, тишина будет считаться работой. Метки сайтов, списания и вердикт — как обычно.";
  } else {
    awayBox.style.display = "none";
  }
  if (cap.pending) {
    // капча важнее пульта: прямая кнопка сверху
    const btn = document.createElement("button");
    btn.className = "start";
    btn.textContent = "Я здесь";
    btn.onclick = async () => {
      await act("captcha_ok");
    };
    $("cap").appendChild(btn);
  }
}

// Команда демону Пульса (start_day / break / back / close_day /
// captcha_ok), после ответа — немедленный refresh.
async function act(action) {
  try {
    const r = await apiPost(UI + "/api/pulse/action", { cmd: action });
    if (r && r.ok === false && r.error) {
      $("err").textContent = r.error;
      $("err").style.display = "";
    } else {
      $("err").style.display = "none";
    }
  } catch (e) {
    $("err").textContent = "Сервер UI не отвечает";
    $("err").style.display = "";
  }
  await refresh();
}

// v1.12.0 / v1.14.1 (Р4, R4-1): ответ на плашку «Это полезное приложение?» из пульта с exe
async function appAnswer(cls, ok, exe = "") {
  try {
    const r = await apiPost(UI + "/api/pulse/action",
      { cmd: "app_answer", cls, exe, ok, source: "popup" });
    if (r && r.ok === false && r.error) {
      $("err").textContent = r.error;
      $("err").style.display = "";
      return;
    }
  } catch (e) {
    $("err").textContent = "Сервер UI не отвечает";
    $("err").style.display = "";
    return;
  }
  $("err").style.display = "none";
  await refresh();
}

// Опрос состояния; при ошибке сети st = null (render покажет «недоступен»).
async function refresh() {
  try {
    st = await apiGet(UI + "/api/ext/state");
  } catch (e) {
    st = null;
  }
  render();
}

$("btn-start").onclick = () => act("start_day");
$("btn-break").onclick = () => {
  act(st && st.state === "break" ? "back" : "break");
};
$("btn-close").onclick = async () => {
  // «Закончить смену» всегда спрашивает подтверждение (допущение 9)
  if (confirm("Закончить смену?\nПосле закрытия вечерний вердикт " +
              "сформируется автоматически.")) {
    await act("close_day");
  }
};

// v1.11.0: тумблер «работа не у компьютера» — включение/выключение
// без подтверждения (сам владелец режима — ученик)
$("away-toggle").onchange = async (e) => {
  const cmd = e.target.checked ? "away_work_on" : "away_work_off";
  // Анти-дребезг: флаг и disabled не дают ни второму клику уйти, ни опросу
  // (refresh каждые 5 с) откатить чекбокс до подтверждения сервера.
  awayPending = true;
  e.target.disabled = true;
  try {
    const r = await apiPost(UI + "/api/pulse/action", { cmd });
    if (r && r.ok === false && r.error) {
      $("err").textContent = r.error;
      $("err").style.display = "";
    } else {
      $("err").style.display = "none";
    }
  } catch (err) {
    $("err").textContent = "Сервер UI не отвечает";
    $("err").style.display = "";
  }
  awayPending = false;
  await refresh();
};

// Первый опрос сразу, дальше — каждые 5 с, пока открыт пульт.
refresh();
setInterval(refresh, 5000);
