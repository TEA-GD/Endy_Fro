const storage = messenger.storage.local;
const clean = value => (value || "").replace(/[\x00-\x1f]/g, " ").trim();

// Diagnostics contain no addresses, filenames, subjects or message IDs.
const trace = text => console.info("[Endy] " + text);
const warn = text => console.warn("[Endy] " + text);

async function senderAddress(author) {
  try {
    const authors = await messenger.messengerUtilities.parseMailboxString(author);
    return authors.length === 1 && authors[0].email || "Unknown sender";
  } catch {
    warn("Address parser unavailable. Using simple From parsing.");
    const matches = clean(author).match(/[^\s<>,@"()]+@[^\s<>,@"()]+/g);
    return matches?.length === 1 ? matches[0] : "Unknown sender";
  }
}

async function report(message) {
  const sender = await senderAddress(message.author);
  const recipients = [...(message.recipients || []), ...(message.ccList || [])].map(clean).join(", ");
  let attachments;
  try {
    attachments = await messenger.messages.listAttachments(message.id);
  } catch {
    warn("Attachment lookup failed. Retrying in 2 seconds.");
    await new Promise(resolve => setTimeout(resolve, 2000));
    attachments = await messenger.messages.listAttachments(message.id);
  }
  return {
    id: crypto.randomUUID(), sender: clean(sender), recipients: recipients || "Undisclosed",
    files: attachments.map(file => ({
      name: clean(file.name) || "Unnamed", mime: clean(file.contentType) || "application/octet-stream",
      bytes: file.size
    }))
  };
}

async function flush() {
  const account = await messenger.accounts.getDefault(false);
  if (!account?.id) return;
  const key = "pending:" + account.id;
  const pending = (await storage.get(key))[key] || [];
  while (pending.length) {
    if ((await messenger.accounts.getDefault(false))?.id !== account.id) return;
    try {
      const response = await fetch("http://10.10.10.10:8290/api/mail", {
        method:"POST", redirect:"error", credentials:"omit", signal:AbortSignal.timeout(15000),
        headers:{"Content-Type":"application/json"},
        body:JSON.stringify(pending[0])
      });
      trace("POST /api/mail HTTP " + response.status);
      if ([400,413].includes(response.status)) {
        warn("Server rejected a report for format or size.");
      } else if (response.status !== 204) throw Error();
    } catch (error) {
      warn("Upload paused (" + error.name + "). Report queued for retry.");
      return;
    }
    pending.shift();
    await storage.set({[key]:pending});
  }
}

async function receive(folder, page) {
  const account = await messenger.accounts.getDefault(false);
  if (!account?.id) return warn("Skipped mail: no default account.");
  if (!folder?.accountId) return warn("Skipped mail: folder has no account ID.");
  if (account.id !== folder.accountId) return warn("Skipped mail: folder belongs to a different account.");
  trace("New mail on default account.");
  const key = "pending:" + account.id;
  while (page) {
    for (const message of page.messages) {
      let stage = "Reading message metadata";
      try {
        const item = await report(message);
        stage = "Saving report";
        const pending = (await storage.get(key))[key] || [];
        pending.push(item);
        await storage.set({[key]:pending});
      } catch (error) {
        warn(stage + " failed (" + error.name + ").");
      }
    }
    page = page.id ? await messenger.messages.continueList(page.id) : null;
  }
  await flush();
}

// Serialize changes so a retry cannot overwrite a newly queued message.
// Preserve fixed-server v1.1 retries under their original account only.
let tail = storage.get(null).then(async state => {
  const {config, pending} = state;
  if (config?.account && !config.origin && !config.token && pending?.length) {
    const key = "pending:" + config.account;
    if (!state[key]) await storage.set({[key]:pending});
  }
  await storage.remove(["config", "pending", "legacyPending", "error"]);
});
function schedule(task) {
  const result = tail.then(task);
  tail = result.catch(error => warn("Account, storage or message list failure (" + error.name + ")."));
  return result;
}
messenger.messages.onNewMailReceived.addListener((folder, page) => {
  trace("Thunderbird delivered a new-mail event.");
  return schedule(() => receive(folder, page));
});
messenger.alarms.onAlarm.addListener(() => schedule(flush));
messenger.alarms.create("retry", {periodInMinutes:5});
trace("1.3.1 listening for new mail.");
