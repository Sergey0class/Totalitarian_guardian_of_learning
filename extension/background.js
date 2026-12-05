// Хранитель — фон расширения (service worker, MV3, Яндекс Браузер).
// v1.8.0 — расширение стало ПУЛЬТОМ (ТЗ, разделы 2–5):
//
//   1) Ловит загрузки страниц и внутренние переходы (SPA), просит у
//      content script текст и отправляет локальному приёмнику
//      127.0.0.1:8787 (как раньше).
//   2) МЕТКИ САЙТОВ: при заходе на новый домен/раздел спрашивает у
//      приёмника GET /site_mark. Сайт не размечен → просит content
//      script показать контекстную капчу «Это полезный сайт?».
//      Ответ уходит POST /site_mark. Размеченный «не полезным» сайт
//      получает красную плашку, а время на нём списывается из зачёта.
//   3) БИТЫ НЕПОЛЕЗНОГО ВРЕМЕНИ: пока активная видимая вкладка —
//      «неполезный» сайт и смена идёт, шлёт приёмнику POST
//      /unuseful_beat раз в site_beat_s секунд (по умолчанию 15 — v1.14.5:
//      минутные биты делали списание «рывками», короткие заходы
//      на неполезный сайт не считались вовсе).
//      Биты считает Пульс: вердикт сравнивает с нормой ЧИСТУЮ работу.
//   4) СТАТУС на значке (будильник 30 с): капча «!», смена не начата
//      «—», работа «OK», перерыв «||».
//   5) Роутер сообщений: content script не ходит в сеть сам
//      (fetch из content несёт Origin сайта — приёмник его отвергёт),
//      его сеть — здесь, от имени расширения. Popup — исключение
//      (v1.11.0): сам ходит в UI-сервер (127.0.0.1:8788), тот
//      принимает Origin расширений (v1.11.0-ревью: комментарий
//      приведён в соответствие с реальностью).
//
// П2 «видео = присутствие» (v1.7.0) упразднён (решение владельца):
// биты видео и список учебных доменов удалены; наследник списка —
// useful_domains (белый список полезных сайтов в «Правилах года»).
//
// v1.2.2 (по ревью Критика, унаследовано):
//   - дедуп-ключ учитывает query-параметры (разные уроки курса —
//     разные записи);
//   - метка дедупа ставится ТОЛЬКО ПОСЛЕ успешной отправки.

// Приёмник страниц (127.0.0.1:8787): логи посещений, метки сайтов,
// биты неполезного времени, присутствие.
const RECEIVER = "http://127.0.0.1:8787";
// UI-сервер (127.0.0.1:8788): статус смены (/api/ext/state) и команды Пульса.
const UI = "http://127.0.0.1:8788";
// Окно дедупа: ту же страницу повторно не записываем 10 минут.
const DEDUP_MS = 10 * 60 * 1000;
const lastSeen = {};          // dedupKey -> timestamp
const SKEY = "hranitel_ext";  // ключ session storage

// ---------------------------------------------------------------- служебное

// Чтение своего значения из session storage воркера (переживает сон
// service worker'а, но не перезапуск браузера).
async function storageGet(def) {
  try {
    const o = await chrome.storage.session.get(SKEY);
    return o && o[SKEY] !== undefined ? o[SKEY] : def;
  } catch (e) {
    return def;
  }
}

// Запись значения под ключом SKEY; недоступность storage не критична.
async function storageSet(v) {
  try {
    const o = {};
    o[SKEY] = v;
    await chrome.storage.session.set(o);
  } catch (e) { /* session storage недоступен — переживём */ }
}

function hostSection(url) {
  // ГРАНУЛЯРНОСТЬ МЕТОК (решение владельца, вопрос 3): хост + первый
  // уровень пути. Тот же алгоритм, что в core/rules.py host_section()
  // (паритет проверяется тестом test_extension.py).
  try {
    const u = new URL(url);
    let host = u.hostname.toLowerCase();
    if (host.startsWith("www.")) host = host.slice(4);
    const parts = u.pathname.split("/").filter(Boolean);
    const section = parts.length ? parts[0].toLowerCase() : "";
    return { host: host.slice(0, 100), section: section.slice(0, 60) };
  } catch (e) {
    return { host: "", section: "" };
  }
}

// GET с JSON-ответом; любая ошибка сети → null (воркер не роняем).
async function apiGet(url) {
  try {
    const r = await fetch(url, { method: "GET" });
    return await r.json();
  } catch (e) {
    return null;
  }
}

// POST JSON; ошибка сети → {ok:false,error}, без исключения.
async function apiPost(url, body) {
  try {
    const r = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {})
    });
    return await r.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

// Сообщение content script'у вкладки; null — если его там нет
// (служебные страницы, сайты до инъекции). lastError читаем, иначе
// Chrome сыпал бы ошибкой в консоль.
function sendTab(tabId, msg) {
  return new Promise((resolve) => {
    try {
      chrome.tabs.sendMessage(tabId, msg, (r) => {
        void chrome.runtime.lastError;   // вкладка без content script
        resolve(r || null);
      });
    } catch (e) {
      resolve(null);
    }
  });
}

// ---------------------------------------------------------------- страницы

// Ключ дедупа посещения: origin + путь + query (hash не важен).
function dedupKey(url) {
  try {
    const u = new URL(url);
    // query В ключе (разные уроки — разные записи), hash НЕ в ключе
    return u.origin + u.pathname + u.search;
  } catch (e) {
    return url;
  }
}

// Запись посещённой страницы приёмнику: заголовок/текст просит у
// content script, дедуп-метку ставит ТОЛЬКО после успешного POST /log.
async function grabPage(tabId, url) {
  if (!url || !/^https?:/i.test(url)) return;
  const key = dedupKey(url);
  const now = Date.now();
  if (lastSeen[key] && now - lastSeen[key] < DEDUP_MS) return;

  let payload = { url: url, title: "", text: "", ts: new Date().toISOString() };
  try {
    const answers = await sendTab(tabId, { cmd: "grab" });
    if (answers && answers.title !== undefined) {
      payload.title = String(answers.title).slice(0, 300);
      payload.text = String(answers.text || "").slice(0, 1500);
    }
  } catch (e) { /* служебная страница — запишем хотя бы url */ }
  try {
    const tab = await chrome.tabs.get(tabId).catch(() => null);
    payload.incognito = !!(tab && tab.incognito);
    const r = await fetch(RECEIVER + "/log", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    if (r.ok) lastSeen[key] = now;   // метка дедупа — после УСПЕХА
  } catch (e) { /* приёмник не запущен — повтор при следующей навигации */ }
  const keys = Object.keys(lastSeen);
  if (keys.length > 2000) {
    keys.sort((a, b) => lastSeen[a] - lastSeen[b]);
    for (let i = 0; i < keys.length - 1000; i++) delete lastSeen[keys[i]];
  }
}

// ---------------------------------------------------------------- метки

async function checkSiteMark(tabId, url) {
  // Спросить приёмник о метке и сказать вкладке: показать капчу или плашку
  if (!url || !/^https?:/i.test(url)) return;
  // v1.8.2 (жалоба №3): вопрос «Это полезный сайт?» и красная плашка —
  // ТОЛЬКО в идущей смене. До старта года/смены и в выходной баннер
  // бессмыслен (биты и так считаются только в работе). extState —
  // кэш 2 с, не долбит.
  let active = false;
  try {
    const es = await extState();
    active = !!(es && es.ok && es.state === "work");
  } catch (e) { active = false; }
  const st = await apiGet(RECEIVER + "/site_mark?url=" + encodeURIComponent(url));
  if (!st || !st.ok) {
    // приёмник недоступен — не мучаем вкладку вопросами
    sendTab(tabId, { cmd: "mark", reachable: false, active });
    return;
  }
  const { host, section } = hostSection(url);
  sendTab(tabId, {
    cmd: "mark",
    reachable: true,
    active,
    known: !!st.known,
    useful: st.useful === true,
    source: st.source || null,
    host: st.host || host,
    section: st.section !== undefined ? st.section : section
  });
}

async function onSiteAnswer(url, useful, tabId) {
  // Ответ контекстной капчи из content script
  const r = await apiPost(RECEIVER + "/site_mark", {
    url, useful: !!useful, source: "captcha", ts: new Date().toISOString()
  });
  // v1.9.0: метка «не полезен» включит фоновый звук СРАЗУ — решение
  // владельца («звук включается сразу, как пометил сайт капчой»)
  if (r && r.ok) reportPresence();
  if (tabId && r && r.ok) {
    const { host, section } = hostSection(url);
    // v1.8.2: после ответа плашка — по той же логике «только в смену»
    let active = true;
    try {
      const es = await extState();
      active = !!(es && es.ok && es.state === "work");
    } catch (e) { active = true; }
    sendTab(tabId, {
      cmd: "mark",
      reachable: true,
      active,
      known: true,
      useful: !!useful,
      source: "captcha",
      host: r.host || host,
      section: r.section !== undefined ? r.section : section
    });
  }
  return r;
}

// ---------------------------------------------------------------- биты

async function reportPresence() {
  // v1.9.0 («Часть 5», решение владельца): посещение сайта, помеченного
  // «не полезным», в ЛЮБОМ режиме сопровождается неприятным фоновым
  // звуком — пока не ушёл с сайта. Звук играет демон Пульса (не браузер:
  // он не пробьётся через беззвучное наказание ОС); наша задача —
  // сообщать, ГДЕ сейчас активная вкладка. Отчёты: навигация активной
  // вкладки, переключение вкладок, ответ капчи метки, бит 30 с.
  // Пустой URL (chrome://, без вкладок) = «ушёл» — луп гасится.
  let url = "";
  try {
    const tabs = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
    const tab = tabs && tabs[0];
    if (tab && /^https?:/i.test(tab.url || "")) url = tab.url;
  } catch (e) { return; }
  await apiPost(RECEIVER + "/presence", { url });
}

async function reportPresenceIfActive(tabId) {
  // Навигация фоновой вкладки присутствие не меняет — только активной
  try {
    const tab = await chrome.tabs.get(tabId).catch(() => null);
    if (tab && tab.active) await reportPresence();
  } catch (e) { /* вкладка уже закрыта — следующий тик всё выровняет */ }
}

// v1.14.4 (баг-репорт №1 и №5): метка активной вкладки освежается
// не только по навигации — вкладка, открытая ДО старта смены, не
// перезагружалась, и плашка/вопрос «Это полезный сайт?» на ней не
// появлялись, биты неполезного времени не шли. Теперь будильник раз
// в 30 с переспрашивает приёмник о метке АКТИВНОЙ вкладки, а смена
// состояния none→work дёргает обновление сразу (сообщение mark_refresh
// из content.js).
let _lastMarkRefresh = 0;

async function refreshActiveMark(force = false) {
  // перечитать метку активной вкладки: не чаще раза в 10 с
  const now = Date.now();
  if (!force && now - _lastMarkRefresh < 10000) return;
  _lastMarkRefresh = now;
  let tab = null;
  try {
    const tabs = await chrome.tabs.query({ active: true,
                                           lastFocusedWindow: true });
    tab = tabs && tabs[0];
  } catch (e) { return; }
  if (!tab || !tab.id || !/^https?:/i.test(tab.url || "")) return;
  checkSiteMark(tab.id, tab.url);
}

async function beatTick() {
  // Бит неполезного времени: активная вкладка видима + метка «не
  // полезен» + смена идёт. Один источник битов — фон (два окна рядом
  // не удваивают списание).
  // v1.9.0: присутствие — в любом режиме (до гейта state=work)
  await reportPresence();
  // v1.14.4 (баг-репорт №1): освежить метку активной вкладки — вкладка,
  // открытая до смены, без навигации не узнавала о старте смены
  await refreshActiveMark();
  let st;
  try {
    st = await extState();
  } catch (e) {
    return;
  }
  if (!st || !st.ok || st.state !== "work") return;
  let tab = null;
  try {
    const tabs = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
    tab = tabs && tabs[0];
  } catch (e) { return; }
  if (!tab || !tab.id || !/^https?:/i.test(tab.url || "")) return;
  const reply = await sendTab(tab.id, { cmd: "beat_status" });
  if (!reply || !reply.unuseful || !reply.visible) return;
  // Период бита из правил года: site_beat_s (v1.14.5: заводское 15 с).
  const beatS = Math.max(15, st.site_beat_s || 15);
  const now = Date.now();
  const sess = await storageGet({ lastBeatAt: 0 });
  if (!sess.lastBeatAt) {
    // v1.8.0-ревью: первый бит после запуска ничего не списывает —
    // раньше он начислял полный интервал за 1 секунду на сайте.
    sess.lastBeatAt = now;
    await storageSet(sess);
    return;
  }
  const elapsed = (now - sess.lastBeatAt) / 1000;
  if (elapsed < beatS) return;
  // v1.8.0-ревью: списываем не больше одного интервала с запасом —
  // прежде min(elapsed,300) относил на неполезный сайт время,
  // проведённое ВНЕ его (другие вкладки, свёрнутый браузер).
  const s = Math.max(5, Math.min(beatS + 15, Math.round(elapsed)));
  sess.lastBeatAt = now;
  await storageSet(sess);
  await apiPost(RECEIVER + "/unuseful_beat", { url: reply.url, s });
}

// ---------------------------------------------------------------- статус

let _extStateCache = { at: 0, value: null };

async function extState() {
  // Лёгкий /api/ext/state; кэш 2 с — popup, значок и биты не долбят
  const now = Date.now();
  if (_extStateCache.value && now - _extStateCache.at < 2000) {
    return _extStateCache.value;
  }
  const v = await apiGet(UI + "/api/ext/state");
  if (v && v.ok) {
    _extStateCache = { at: now, value: v };
  }
  return v;
}

async function badgeTick() {
  // v1.8.1-r8: заодно — пульс приёмнику (127.0.0.1:8787/ping):
  // живость расширения видна ДАЖЕ когда страницы не открывали
  // (жалоба «враки в панели полноты» 2026-12-02). Ошибка глушится:
  // приёмник недоступен — значок скажет «?».
  try { await fetch(RECEIVER + "/ping", { method: "GET" }); } catch (e) {}
  const st = await extState();
  if (!st || !st.ok) {
    chrome.action.setBadgeText({ text: "?" });
    chrome.action.setBadgeBackgroundColor({ color: "#9ca3af" });
    return;
  }
  const cap = st.captcha || {};
  if (cap.pending) {
    chrome.action.setBadgeText({ text: "!" });
    chrome.action.setBadgeBackgroundColor({ color: "#dc2626" });
  } else if (st.state === "work") {
    chrome.action.setBadgeText({ text: "OK" });
    chrome.action.setBadgeBackgroundColor({ color: "#059669" });
  } else if (st.state === "break") {
    chrome.action.setBadgeText({ text: "||" });
    chrome.action.setBadgeBackgroundColor({ color: "#d97706" });
  } else if (st.shift_not_started) {
    chrome.action.setBadgeText({ text: "—" });
    chrome.action.setBadgeBackgroundColor({ color: "#d97706" });
  } else {
    chrome.action.setBadgeText({ text: "" });
  }
}

// Команда Пульсу через UI-сервер (start_day, captcha_ok, ...).
async function pulseAction(action) {
  return apiPost(UI + "/api/pulse/action", { cmd: action });
}

// ---------------------------------------------------------------- события

// Полная загрузка страницы (только верхний фрейм): запись в журнал,
// проверка метки сайта, отчёт присутствия.
chrome.webNavigation.onCompleted.addListener((details) => {
  if (details.frameId !== 0) return;
  grabPage(details.tabId, details.url);
  checkSiteMark(details.tabId, details.url);
  reportPresenceIfActive(details.tabId);
});

// SPA-переход без перезагрузки (history.pushState) — та же обработка.
chrome.webNavigation.onHistoryStateUpdated.addListener((details) => {
  if (details.frameId !== 0) return;
  grabPage(details.tabId, details.url);
  checkSiteMark(details.tabId, details.url);
  reportPresenceIfActive(details.tabId);
});

// v1.9.0: переключил вкладку — присутствие изменилось, сообщаем сразу
chrome.tabs.onActivated.addListener(() => { reportPresence(); });

// сообщения от content script и popup: вся сеть — здесь
chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  (async () => {
    if (!msg || !msg.cmd) return sendResponse({ ok: false });
    switch (msg.cmd) {
      case "state":
        sendResponse(await extState());
        break;
      case "pulse_action":
        sendResponse(await pulseAction(msg.action));
        break;
      case "captcha_ok":
        sendResponse(await pulseAction("captcha_ok"));
        break;
      case "notif_read": {
        const r = await apiPost(UI + "/api/notifications/read",
                                { ids: msg.ids || [] });
        sendResponse(r);
        break;
      }
      case "site_answer": {
        const r = await onSiteAnswer(msg.url, msg.useful,
                                     sender && sender.tab ? sender.tab.id : null);
        sendResponse(r);
        break;
      }
      case "beat_now":                    // тестовое нажатие из e2e
        sendResponse(await beatTick());
        break;
      case "mark_refresh":
        // v1.14.4 (баг-репорт №1): вкладка просит перечитать свою метку
        // (например, смена только началась, а страница была открыта
        // раньше — без перезагрузки плашка не появлялась)
        if (sender && sender.tab && sender.tab.id) {
          checkSiteMark(sender.tab.id, sender.tab.url || "");
          sendResponse({ ok: true });
        } else {
          sendResponse({ ok: false });
        }
        break;
      default:
        sendResponse({ ok: false, error: "неизвестная команда" });
    }
  })();
  return true;   // асинхронный ответ
});

// Кадровка фона — редкая: активная видимая вкладка сама опрашивает
// статус каждые 5 с (content.js), а спящего воркера будят будильники.
// chrome.alarms, а не setInterval: MV3-воркер засыпает между событиями.
// будильники: биты (30 с — проверка «пора ли») и значок (30 с)
// v1.14.5: будильник битов каждые 15 с (0.25 мин) — под заводской
// site_beat_s=15: минутный будильник резал биты по минуте («рывки»)
chrome.alarms.create("hranitel-beat", { periodInMinutes: 0.25 });
chrome.alarms.create("hranitel-badge", { periodInMinutes: 0.5 });
chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === "hranitel-beat") beatTick();
  else if (alarm.name === "hranitel-badge") badgeTick();
});

// старт воркера: сразу обновить значок
badgeTick();
