// Живой тик таймеров между опросами снимка.
//
// Раньше секундный тик жил в App: state elapsedSec обновлялся каждую
// секунду и ПЕРЕРИСОВЫВАЛ ВЕСЬ интерфейс — включая тяжёлые экраны
// «Настройки и правила», «Журнал» и модальную инструкцию. На слабом
// железе это давало лаги скролла и ввода (баг-лист №4, v1.14.6).
//
// Теперь тик локальный: его получает только компонент, которому нужны
// живые секунды (шапка, таймер пульта, капча, звук в сайдбаре). Остальное
// дерево перерисовывается лишь при опросе снимка (по умолчанию раз в 5 с).
//
// enabled=false — тик не нужен (например, сайдбару без активного
// выключения звука): хук возвращает серверный статус как есть.
import { useEffect, useMemo, useState } from "react";
import type { LiveStatus } from "../types/hranitel.ts";
import { applyLiveTick } from "./formatters.ts";

export function useLiveStatus(status: LiveStatus, enabled?: boolean): LiveStatus {
  // По умолчанию тик нужен, когда что-то «живое»: работа, перерыв,
  // висящая капча или активная санкция звука.
  const shouldTick = enabled ?? Boolean(
    status.state === "work" ||
      status.state === "break" ||
      status.captcha?.pending ||
      status.sound_active,
  );
  const [elapsedSec, setElapsedSec] = useState(0);

  // Снимок приходит раз в 5 с и уже содержит «живой» хвост до момента
  // опроса: сбрасываем локальные секунды и снова начинаем с нуля.
  useEffect(() => {
    setElapsedSec(0);
    if (!shouldTick) return;
    const timer = window.setInterval(() => {
      setElapsedSec((prev) => prev + 1);
    }, 1000);
    return () => window.clearInterval(timer);
  }, [status, shouldTick]);

  return useMemo(
    () => (elapsedSec > 0 ? applyLiveTick(status, elapsedSec) : status),
    [status, elapsedSec],
  );
}
