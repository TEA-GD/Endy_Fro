// Keep the link usable as ordinary pagination if scripts are disabled.
const panel = document.getElementById("log-scroll");
const rows = document.getElementById("log-rows");
const more = document.getElementById("log-more");
const statusLine = document.getElementById("log-count");
let busy = false;
let paused = false;

async function appendBatch() {
  if (busy || !more.isConnected) return;
  busy = true;
  more.textContent = "Загрузка…";
  try {
    const response = await fetch(more.href, {redirect: "error"});
    if (!response.ok) throw Error();
    const page = new DOMParser().parseFromString(await response.text(), "text/html");
    const batch = page.querySelectorAll("#log-rows tr[data-event]");
    if (!batch.length) throw Error();
    rows.append(...batch);
    const next = page.getElementById("log-more");
    if (next) more.href = next.href;
    else more.remove();
    statusLine.textContent = "Загружено записей: " + rows.rows.length + (next ? "" : " · Конец журнала");
    paused = false;
  } catch {
    paused = true;
    statusLine.textContent = "Не удалось загрузить записи. Повторите попытку.";
  } finally {
    busy = false;
    more.textContent = "Показать ещё";
  }
}

panel.addEventListener("scroll", () => {
  if (!paused && panel.scrollHeight - panel.scrollTop - panel.clientHeight < 600) appendBatch();
});
more.addEventListener("click", event => {
  event.preventDefault();
  appendBatch();
});
