// Хранитель — content script v1.8.0: пульс дня ПРЯМО НА СТРАНИЦЕ.
//
// Всё рисуется в Shadow DOM (стили сайта не ломают наши элементы,
// наши стили не ломают сайт). Сеть — только через фон (fetch из
// content нёс бы Origin сайта — приёмник и UI его отвергают).
//
// Раскладка (решение владельца, вопрос 9):
//   верх страницы    — жёлтый баннер «СМЕНА НЕ НАЧАТА» (только в
//                      рабочие дни) и красная плашка «нахождение тут
//                      вредит норме выработки» на неполезных сайтах;
//                      ВАЖНЫЕ уведомления (severity=error) — сверху;
//   правый край      — стек уведомлений средней важности, столбиком,
//                      без автоскрытия: крестик у каждой, «Закрыть
//                      всё» когда их две и больше;
//   ЦЕНТР страницы   — КАПЧИ, крупные, как баннеры:
//                      «Ты здесь?» с обратным отсчётом (таймер сам
//                      закроет, если просрочили) и «Это полезный
//                      сайт?» (закрыть можно только ответом — таймера
//                      нет). Две капчи вместе показываются РЯДОМ.
//
// Опрос статуса — раз в 5 секунд, пока вкладка видима (фон долбит
// приёмник только по навигации и будильнику).

(() => {
  if (window.__hranitelContent) return;   // двойная инъекция — выходим
  window.__hranitelContent = true;

  // v1.8.0-ревью: на страницах самого Хранителя (Web UI на 8788,
  // приёмник на 8787) оверлей не рисуем — там свои элементы
  // управления, дублировать баннер и пульт не нужно.
  if ((location.hostname === "127.0.0.1" || location.hostname === "localhost")
      && (location.port === "8787" || location.port === "8788")) {
    return;
  }

  const POLL_MS = 5000;

  // ------------------------------------------------------------- состояние
  let ext = null;                 // последний /api/ext/state
  let mark = null;                // метка текущего сайта
  let question = null;            // {url, host, section} — висящий вопрос
  let plateDismissed = false;     // плашка закрыта крестиком (до ухода)
  let captchaDeadline = 0;        // epoch ms дедлайна капчи присутствия
  let tickTimer = null;
  // v1.8.0-ревью: кэш последней отрисовки — перерисовка раз в 5 секунд
  // съедала клики (кнопка заменялась между mousedown и mouseup).
  let lastRendered = { top: "", stack: "", center: "" };
  let lastCaptchaId = null;   // v1.8.0-ревью: ресинхронизация дедлайна

  // Сообщение фону (вся сеть оверлея — там); null при ошибке/отсутствии.
  const sendBg = (msg) => new Promise((resolve) => {
    try {
      chrome.runtime.sendMessage(msg, (r) => {
        void chrome.runtime.lastError;
        resolve(r || null);
      });
    } catch (e) {
      resolve(null);
    }
  });

  // ------------------------------------------------------------- контейнер
  const hostEl = document.createElement("div");
  hostEl.id = "hranitel-overlay-host";
  (document.documentElement || document.body).appendChild(hostEl);
  // Shadow DOM: стили страницы не ломают оверлей, а стили оверлея
  // (ниже, с :host { all: initial }) не протекают на страницу.
  const shadow = hostEl.attachShadow({ mode: "open" });

  const CSS = `
    :host { all: initial; }
    * { box-sizing: border-box; margin: 0; padding: 0;
        font-family: "Segoe UI", system-ui, -apple-system, sans-serif; }
    .root { position: fixed; inset: 0; z-index: 2147483646;
            pointer-events: none; }
    .root > * { pointer-events: auto; }

    /* --- верх: баннер смены, плашка, важные уведомления --- */
    .top { position: fixed; top: 0; left: 50%; transform: translateX(-50%);
           display: flex; flex-direction: column; gap: 8px;
           align-items: center; max-width: min(92vw, 900px);
           z-index: 2147483646; }
    .banner { background: #f59e0b; color: #1c1917; font-weight: 700;
              font-size: 17px; padding: 12px 22px; border-radius: 12px;
              box-shadow: 0 6px 24px rgba(0,0,0,.35);
              border: 1px solid #451a03;
              display: flex; gap: 16px; align-items: center; }
    .banner button { background: #1c1917; color: #fbbf24; border: none;
                     border-radius: 8px; padding: 8px 18px; font-size: 16px;
                     font-weight: 700; cursor: pointer; }
    .banner button:hover { background: #44403c; }
    .plate { background: #b91c1c; color: #fff; font-weight: 700;
             font-size: 16px; padding: 10px 20px; border-radius: 10px;
             box-shadow: 0 6px 24px rgba(0,0,0,.35);
             border: 1px solid #fecaca;
             display: flex; gap: 14px; align-items: center; }
    .hi { background: #7f1d1d; color: #fff; font-size: 15px;
          padding: 10px 18px; border-radius: 10px; max-width: min(90vw, 720px);
          box-shadow: 0 6px 24px rgba(0,0,0,.4);
          border: 1px solid #fca5a5;
          display: flex; gap: 12px; align-items: flex-start; }
    .hi .t { font-weight: 700; }
    .hi button { background: transparent; border: none; color: #fecaca;
                 font-size: 18px; cursor: pointer; line-height: 1; }

    /* --- правый стек уведомлений --- */
    .stack { position: fixed; top: 76px; right: 16px; width: 340px;
             max-width: calc(100vw - 32px);
             display: flex; flex-direction: column; gap: 10px;
             z-index: 2147483646; }
    .note { background: rgba(17, 24, 39, .96); color: #f3f4f6;
            border-radius: 12px; padding: 12px 14px; font-size: 14px;
            box-shadow: 0 8px 28px rgba(0,0,0,.45);
            border: 1px solid #6b7280; border-left: 4px solid #6b7280; }
    .note.warn  { border-color: #f59e0b; border-left-color: #f59e0b; }
    .note.success { border-color: #10b981; border-left-color: #10b981; }
    .note .head { display: flex; align-items: flex-start; gap: 10px; }
    .note .t { font-weight: 700; flex: 1; }
    .note .x, .hi .x { background: transparent; border: none; color: #9ca3af;
                       font-size: 18px; cursor: pointer; line-height: 1;
                       padding: 0 2px; }
    .note .x:hover, .hi .x:hover { color: #fff; }
    .note .m { margin-top: 4px; color: #d1d5db; }
    .close-all { background: rgba(17, 24, 39, .96); color: #e5e7eb;
                 border: 1px solid #4b5563; border-radius: 10px;
                 padding: 9px 12px; font-size: 14px; font-weight: 600;
                 cursor: pointer; }
    .close-all:hover { background: #1f2937; }

    /* --- центр: КАПЧИ, крупные, как баннеры --- */
    .center { position: fixed; top: 50%; left: 50%;
              transform: translate(-50%, -50%);
              display: flex; gap: 24px; align-items: stretch;
              z-index: 2147483647; flex-wrap: wrap; justify-content: center;
              max-width: 94vw; }
    .dim { position: fixed; inset: 0; background: rgba(0,0,0,.45);
           z-index: 2147483646; pointer-events: none; }
    .cap { background: #ffffff; color: #111827; border-radius: 16px;
           padding: 34px 38px; min-width: 420px; max-width: min(92vw, 560px);
           box-shadow: 0 24px 80px rgba(0,0,0,.55);
           border: 2px solid #dc2626; border-top: 8px solid #dc2626;
           text-align: center; }
    .cap.site { border-color: #2563eb; border-top-color: #2563eb; }
    .cap h2 { font-size: 30px; line-height: 1.2; margin-bottom: 10px; }
    .cap .sub { font-size: 17px; color: #4b5563; margin-bottom: 22px;
                overflow-wrap: anywhere; }
    .cap .clock { font-size: 44px; font-weight: 800; color: #b91c1c;
                  font-variant-numeric: tabular-nums; margin-bottom: 18px; }
    .cap .row { display: flex; gap: 14px; justify-content: center;
                flex-wrap: wrap; }
    .cap button { border: none; border-radius: 10px; padding: 16px 30px;
                  font-size: 21px; font-weight: 700; cursor: pointer; }
    .cap .go { background: #059669; color: #fff; }
    .cap .go:hover { background: #047857; }
    .cap .no { background: #e5e7eb; color: #111827; }
    .cap .no:hover { background: #d1d5db; }
    .cap .yes { background: #2563eb; color: #fff; }
    .cap .yes:hover { background: #1d4ed8; }
    .cap .bad { background: #b91c1c; color: #fff; }
    .cap .bad:hover { background: #991b1b; }
  `;

  const styleEl = document.createElement("style");
  styleEl.textContent = CSS;
  shadow.appendChild(styleEl);

  const root = document.createElement("div");
  root.className = "root";
  shadow.appendChild(root);
  root.innerHTML = `
    <div class="top"></div>
    <div class="stack"></div>
    <div class="center"></div>
  `;
  const topBox = root.querySelector(".top");
  const stackBox = root.querySelector(".stack");
  const centerBox = root.querySelector(".center");

  // ------------------------------------------------------------- утилиты
  // Секунды → «м:сс» (обратный отсчёт капчи присутствия).
  function hms(sec) {
    sec = Math.max(0, Math.round(sec));
    const m = Math.floor(sec / 60);
    const s = sec % 60;
    return `${m}:${String(s).padStart(2, "0")}`;
  }

  // Экранирование HTML: в шаблоны попадают заголовки/сообщения с сервера.
  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  // ------------------------------------------------------------- рендер
  // Перерисовка трёх зон (верх/стек/центр). DOM меняем только при отличии
  // HTML от последней отрисовки — иначе клики съедаются (lastRendered);
  // затемнение .dim — отдельным элементом поверх страницы.
  function render() {
    // --- верх ---
    let topHtml = "";
    if (ext && ext.shift_not_started && ext.state === "none") {
      topHtml += `
        <div class="banner">
          <span>СМЕНА НЕ НАЧАТА — запустите смену</span>
          <button data-act="start">Начать смену</button>
        </div>`;
    }
    if (mark && mark.active !== false && mark.reachable !== false
        && mark.known && mark.useful === false
        && !plateDismissed) {
      topHtml += `
        <div class="plate">
          <span>Нахождение тут вредит норме выработки</span>
          <button class="x" data-act="dismiss-plate" title="Скрыть до ухода с сайта">×</button>
        </div>`;
    }
    const hiNotes = (ext && ext.notifications ? ext.notifications : [])
      .filter((n) => (n.severity === "error" || n.severity === "critical"));
    for (const n of hiNotes) {
      topHtml += `
        <div class="hi" data-nid="${esc(n.id)}">
          <span class="t">${esc(n.title)}</span>
          <span>${esc(n.message)}</span>
          <button class="x" data-act="close-note" data-id="${esc(n.id)}">×</button>
        </div>`;
    }
    // v1.8.0-ревью: обновляем DOM только при изменении — иначе
    // перерисовка каждые 5 с съедает клики по кнопкам.
    if (topHtml !== lastRendered.top) {
      topBox.innerHTML = topHtml;
      lastRendered.top = topHtml;
    }

    // --- правый стек (средней важности) ---
    const midNotes = (ext && ext.notifications ? ext.notifications : [])
      .filter((n) => n.severity !== "error" && n.severity !== "critical");
    let stackHtml = "";
    for (const n of midNotes) {
      stackHtml += `
        <div class="note ${esc(n.severity || "")}">
          <div class="head">
            <span class="t">${esc(n.title)}</span>
            <button class="x" data-act="close-note" data-id="${esc(n.id)}">×</button>
          </div>
          <div class="m">${esc(n.message)}</div>
        </div>`;
    }
    if (midNotes.length >= 2) {
      stackHtml += `<button class="close-all" data-act="close-all">Закрыть всё</button>`;
    }
    if (stackHtml !== lastRendered.stack) {
      stackBox.innerHTML = stackHtml;
      lastRendered.stack = stackHtml;
    }

    // --- центр: капчи (крупно, рядом) ---
    let centerHtml = "";
    const cap = ext && ext.captcha ? ext.captcha : null;
    // −15 с после дедлайна: сервер мог ещё не узнать об ответе из другого
    // окна — капчу не гасим мгновенно, чтобы не мигала.
    const capVisible = cap && cap.pending
      && (captchaDeadline - Date.now()) > -15000;
    if (capVisible) {
      const left = Math.max(0, (captchaDeadline - Date.now()) / 1000);
      const kindTxt = cap.kind === "sudden"
        ? "ВНЕЗАПНАЯ ПРОВЕРКА" : "Ты здесь?";
      centerHtml += `
        <div class="cap">
          <h2>${kindTxt}</h2>
          <div class="sub">Подтверди, что ты за столом. Кнопка прощает
            тишину: чтение и размышление — работа.</div>
          <div class="clock" id="hr-cap-clock">${hms(left)}</div>
          <div class="row">
            <button class="go" data-act="captcha-ok">Я здесь</button>
          </div>
        </div>`;
    }
    if (question) {
      centerHtml += `
        <div class="cap site">
          <h2>Это полезный сайт?</h2>
          <div class="sub">${esc(question.host)}${question.section
            ? " — раздел «" + esc(question.section) + "»" : ""}<br>
            <small>Ответ сохранится и больше не спросит. Закрыть можно
            только ответом.</small></div>
          <div class="row">
            <button class="yes" data-act="site-yes">Полезный</button>
            <button class="bad" data-act="site-no">Не полезный</button>
          </div>
        </div>`;
    }
    if (centerHtml !== lastRendered.center) {
      centerBox.innerHTML = centerHtml;
      lastRendered.center = centerHtml;
    }

    // затемнение — только когда капча присутствия активна (страница
    // остаётся кликабельной: капча ничего не блокирует, решение
    // владельца, вопрос 4)
    let dim = shadow.querySelector(".dim");
    if (capVisible && !dim) {
      dim = document.createElement("div");
      dim.className = "dim";
      root.appendChild(dim);
    } else if (!capVisible && dim) {
      dim.remove();
    }
  }

  // ------------------------------------------------------------- действия
  // Делегированный обработчик кнопок оверлея (data-act): старт смены,
  // «Я здесь», скрытие плашки, закрытие уведомлений, ответ о сайте.
  root.addEventListener("click", async (ev) => {
    const btn = ev.target.closest("button");
    if (!btn) return;
    const act = btn.getAttribute("data-act");
    if (act === "start") {
      await sendBg({ cmd: "pulse_action", action: "start_day" });
      await poll();
    } else if (act === "captcha-ok") {
      await sendBg({ cmd: "captcha_ok" });
      await poll();
    } else if (act === "dismiss-plate") {
      plateDismissed = true;
      render();
    } else if (act === "close-note") {
      const id = btn.getAttribute("data-id");
      await sendBg({ cmd: "notif_read", ids: [id] });
      await poll();
    } else if (act === "close-all") {
      const ids = (ext && ext.notifications ? ext.notifications : [])
        .filter((n) => n.severity !== "error" && n.severity !== "critical")
        .map((n) => n.id);
      await sendBg({ cmd: "notif_read", ids });
      await poll();
    } else if (act === "site-yes" || act === "site-no") {
      if (question) {
        const q = question;
        // v1.8.0-ревью: гасим вопрос ТОЛЬКО после подтверждения
        // приёмника — при сбое сети ответ не теряется (закрыть капчу
        // можно лишь ответив, и ответ обязан дойти).
        const r = await sendBg({ cmd: "site_answer", url: q.url,
                                useful: act === "site-yes" });
        if (r && r.ok !== false) {
          question = null;
        }
        render();
        await poll();
      }
    }
  });

  // ------------------------------------------------------------- опрос
  // Опрос статуса через фон; здесь же ресинхрон дедлайна капчи по
  // серверному deadline_in (новая капча или продление окна агентом).
  // v1.14.4 (баг-репорт №1): смена состояния (смена не начата →
  // работа и т.п.) просит фон перечитать метку ЭТОЙ вкладки — вкладка,
  // открытая до старта смены, без перезагрузки не получала ни плашку,
  // ни вопрос «Это полезный сайт?», и биты неполезного не шли.
  let lastState = null;
  async function poll() {
    const st = await sendBg({ cmd: "state" });
    if (st && st.ok) {
      ext = st;
      if (lastState !== null && st.state !== lastState) {
        sendBg({ cmd: "mark_refresh" });
      }
      lastState = st.state;
      const cap = ext.captcha;
      if (cap && cap.pending) {
        const serverDeadline = Date.now()
          + Math.max(0, (cap.deadline_in || 0)) * 1000;
        // v1.8.0-ревью: новая проверка (другой id) или продление окна
        // сервером (agent_holds) — берём дедлайн сервера; иначе локальный
        // мог «просрочиться» раньше времени и капча мигала.
        if (lastCaptchaId !== cap.id || serverDeadline > captchaDeadline) {
          captchaDeadline = serverDeadline;
          lastCaptchaId = cap.id;
        }
      } else {
        captchaDeadline = 0;
        lastCaptchaId = null;
      }
    }
    render();
    return st;
  }

  // секундный тикер: отсчёт капчи (таймер сам закроет просроченную)
  function startTicker() {
    if (tickTimer) return;
    tickTimer = setInterval(() => {
      const clock = shadow.getElementById("hr-cap-clock");
      if (clock && captchaDeadline) {
        clock.textContent = hms((captchaDeadline - Date.now()) / 1000);
      }
      if (captchaDeadline && Date.now() - captchaDeadline > 15000) {
        captchaDeadline = 0;   // просрочена давно — гасим локально
        render();
      }
    }, 1000);
  }

  // ------------------------------------------------------------- сообщения
  // Запросы фона: grab (текст страницы для журнала), mark (метка сайта),
  // beat_status (видимость вкладки + неполезность для бита).
  chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    if (!msg) return;
    if (msg.cmd === "grab") {
      let text = "";
      try {
        const r = document.querySelector("article")
          || document.querySelector("main")
          || document.body;
        if (r) {
          text = (r.innerText || "").replace(/\s+\n/g, "\n")
            .replace(/\n{3,}/g, "\n\n").trim();
        }
      } catch (e) { text = ""; }
      sendResponse({ title: document.title || "", text: text.slice(0, 1500) });
    } else if (msg.cmd === "mark") {
      // фон сообщил метку текущего сайта (навигация или ответ капчи).
      // v1.8.2 (жалоба №3): active=false — смена не идёт (год не начат,
      // выходной, перерыв) — ни вопроса, ни плашки: до смены они
      // бессмысленны, биты всё равно не считаются.
      mark = msg;
      plateDismissed = false;
      const live = mark.active !== false;
      if (live && mark.reachable !== false && !mark.known && mark.host) {
        if (!question || question.host !== mark.host
            || question.section !== (mark.section || "")) {
          question = { url: location.href, host: mark.host,
                       section: mark.section || "" };
        }
      } else if (live && mark.reachable !== false) {
        // v1.8.0-ревью: приёмник недоступен (reachable:false) вопрос
        // НЕ гасим — он переживает сбой и ждёт ответа.
        question = null;
      }
      render();
      sendResponse({ ok: true });
    } else if (msg.cmd === "beat_status") {
      // фон спросил (будильник): текущая вкладка видима и сайт неполезен?
      sendResponse({
        visible: document.visibilityState === "visible",
        unuseful: !!(mark && mark.known && mark.useful === false),
        url: location.href
      });
    }
    return true;
  });

  // ------------------------------------------------------------- запуск
  // Вернулись на вкладку — опрос сразу, не ждём 5-секундный тик.
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") poll();
  });
  // опрос статуса раз в 5 секунд, пока вкладка видима: капча, баннер
  // смены и уведомления появляются «сами», без перезагрузки страницы
  setInterval(() => {
    if (document.visibilityState === "visible") poll();
  }, POLL_MS);
  poll();
  startTicker();
})();
