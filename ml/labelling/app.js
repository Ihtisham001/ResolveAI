// ResolveAI gold-set labelling page (P5-T3). Local only: started by `gold label`, it saves to a
// file on this computer through 127.0.0.1; opened as a file, it saves only inside the browser.
// It shows only the ticket text: never the stratum, flow, split or conversation id.
"use strict";

(function () {
  const params = new URLSearchParams(window.location.search);
  const PASS = params.get("pass") === "2" ? 2 : 1;
  const SERVED = window.location.protocol === "http:";
  const CATEGORY_NAMES = {
    payment_issues: "Payment Issues",
    delivery_issues: "Delivery Issues",
    refund_requests: "Refund Requests",
    account_access: "Account Access",
    subscription_issues: "Subscription Issues",
    general_enquiries: "General Enquiries",
    technical_problems: "Technical Problems",
    product_complaints: "Product Complaints",
    unclear: "Unclear",
  };
  const SENTIMENT_KEYS = { q: "negative", w: "neutral", e: "positive" };
  const $ = (id) => document.getElementById(id);

  function setStatus(message, isError) {
    $("status").textContent = message;
    $("status").classList.toggle("error", Boolean(isError));
  }

  function setSaved(message, isError) {
    $("saved").textContent = message;
    $("saved").classList.toggle("error", Boolean(isError));
    $("saved").classList.toggle("ok", !isError);
  }

  function start(batch) {
    if (!batch || batch.pass !== PASS || !Array.isArray(batch.items)) {
      $("missing").hidden = false;
      return;
    }
    const storageKey = "resolveai-gold-" + batch.batch_id;
    const items = batch.items;
    const keys = new Set(items.map((item) => item.key));
    const categoryKeys = {};
    batch.categories.forEach((category, i) => {
      categoryKeys[String(i + 1)] = category;
    });
    categoryKeys.u = "unclear";

    let state = { index: 0, labels: {} };
    try {
      const saved = JSON.parse(window.localStorage.getItem(storageKey) || "null");
      if (saved && typeof saved.labels === "object") state = saved;
    } catch (error) {
      setStatus("Saved browser progress could not be read; load a backup copy.", true);
    }

    const current = () => items[state.index];
    const isComplete = (label) => Boolean(label && label.category && label.sentiment);
    const labelledCount = () => items.filter((item) => isComplete(state.labels[item.key])).length;

    function payload() {
      const done = labelledCount();
      return {
        batch_id: batch.batch_id,
        pass: PASS,
        exported_at: new Date().toISOString(),
        complete: done === items.length,
        items: items
          .filter((item) => state.labels[item.key])
          .map((item) => ({ key: item.key, ...state.labels[item.key] })),
      };
    }

    // Adds labels from a backup or from disk; a label replaces this page's only if it is newer.
    function merge(entries) {
      let added = 0;
      for (const entry of entries) {
        if (!entry || !keys.has(entry.key)) continue;
        const mine = state.labels[entry.key];
        if (!mine || String(entry.labelled_at) > String(mine.labelled_at)) {
          state.labels[entry.key] = {
            category: entry.category, sentiment: entry.sentiment,
            note: entry.note || "", labelled_at: entry.labelled_at,
          };
          added++;
        }
      }
      return added;
    }

    // --- saving: browser storage at once, the file on disk shortly after -------------------
    let diskTimer = null;
    function sendToDisk(keepalive) {
      window.clearTimeout(diskTimer);
      diskTimer = null;
      return fetch("progress?pass=" + PASS, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload()),
        keepalive: Boolean(keepalive),
      })
        .then((response) => {
          if (!response.ok) throw new Error("status " + response.status);
          return response.json();
        })
        .then((result) => {
          const time = new Date().toLocaleTimeString();
          setSaved("✓ Saved to disk at " + time + " (" + labelledCount() + " of " +
            items.length + " labelled).");
          return result;
        })
        .catch(() => {
          setSaved("✗ Not saved to disk: is the terminal window still running " +
            "`gold label`? Your labels are still kept in this browser; start the command " +
            "again and reload this page, and nothing is lost.", true);
        });
    }
    function save() {
      window.localStorage.setItem(storageKey, JSON.stringify(state));
      if (!SERVED) {
        setSaved("Saved in this browser only (" + labelledCount() + " of " + items.length +
          " labelled).", true);
        return;
      }
      if (diskTimer === null) diskTimer = window.setTimeout(() => sendToDisk(false), 300);
    }

    function button(container, value, key, text, onClick) {
      const element = document.createElement("button");
      element.type = "button";
      element.dataset.value = value;
      const kbd = document.createElement("kbd");
      kbd.textContent = key;
      element.append(kbd, document.createTextNode(text));
      element.addEventListener("click", onClick);
      container.append(element);
    }
    Object.entries(categoryKeys).forEach(([key, category]) =>
      button($("categories"), category, key.toUpperCase(), CATEGORY_NAMES[category] || category,
        () => setLabel("category", category)),
    );
    Object.entries(SENTIMENT_KEYS).forEach(([key, sentiment]) =>
      button($("sentiments"), sentiment, key.toUpperCase(),
        sentiment[0].toUpperCase() + sentiment.slice(1), () => setLabel("sentiment", sentiment)),
    );

    function render() {
      const item = current();
      const label = state.labels[item.key] || {};
      const done = labelledCount();
      $("pass-name").textContent = "· pass " + PASS;
      $("position").textContent = "Ticket " + (state.index + 1) + " of " + items.length +
        (isComplete(label) ? " · labelled" : "");
      $("ticket-text").textContent = item.text;
      $("progress").max = items.length;
      $("progress").value = done;
      $("progress-text").textContent = done + " / " + items.length + " labelled";
      for (const [field, container] of [["category", "categories"], ["sentiment", "sentiments"]]) {
        for (const element of $(container).children) {
          element.setAttribute("aria-pressed", String(element.dataset.value === label[field]));
        }
      }
      if (document.activeElement !== $("note")) $("note").value = label.note || "";
      $("prev").disabled = state.index === 0;
      $("next").disabled = state.index === items.length - 1;
    }

    function move(index) {
      state.index = Math.max(0, Math.min(items.length - 1, index));
      save();
      render();
    }

    function finished() {
      setStatus("All " + items.length + " tickets are labelled. " + (SERVED
        ? "They are saved to disk: close this tab and press Ctrl+C in the terminal."
        : "Download a backup copy now."));
    }

    function setLabel(field, value) {
      const item = current();
      const label = state.labels[item.key] || {};
      const wasComplete = isComplete(label);
      state.labels[item.key] = { ...label, [field]: value, labelled_at: new Date().toISOString() };
      save();
      render();
      if (labelledCount() === items.length) return finished();
      if (!wasComplete && isComplete(state.labels[item.key]) && state.index < items.length - 1) {
        window.setTimeout(() => move(state.index + 1), 150);
      }
    }

    function nextUnlabelled() {
      for (let step = 1; step <= items.length; step++) {
        const index = (state.index + step) % items.length;
        if (!isComplete(state.labels[items[index].key])) return move(index);
      }
      finished();
    }

    function exportLabels() {
      const data = payload();
      const done = labelledCount();
      const blob = new Blob([JSON.stringify(data, null, 1)], { type: "application/json" });
      const link = document.createElement("a");
      link.href = URL.createObjectURL(blob);
      link.download = "gold-pass" + PASS + "-" + data.exported_at.slice(0, 10) + "-" + done +
        "of" + items.length + ".json";
      document.body.append(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(link.href), 1000);
      setStatus("Backup of " + done + " labels sent to the browser as " + link.download +
        ". Check it appears in your Downloads folder; if the browser marks it as blocked, " +
        "choose Keep.");
    }

    function restore(file) {
      const reader = new FileReader();
      reader.onload = () => {
        let data;
        try {
          data = JSON.parse(String(reader.result));
        } catch (error) {
          return setStatus("That file is not a backup copy.", true);
        }
        if (!data || data.batch_id !== batch.batch_id || !Array.isArray(data.items)) {
          return setStatus("That backup belongs to a different batch or pass; nothing loaded.", true);
        }
        const added = merge(data.items);
        save();
        render();
        setStatus("Loaded " + added + " labels from the backup (newer labels on this page were kept).");
      };
      reader.readAsText(file);
    }

    $("note").addEventListener("input", () => {
      const item = current();
      state.labels[item.key] = { ...(state.labels[item.key] || {}), note: $("note").value };
      save();
    });
    $("prev").addEventListener("click", () => move(state.index - 1));
    $("next").addEventListener("click", () => move(state.index + 1));
    $("next-unlabelled").addEventListener("click", nextUnlabelled);
    $("export").addEventListener("click", exportLabels);
    $("toggle-guide").addEventListener("click", () => ($("guide").hidden = !$("guide").hidden));
    $("restore").addEventListener("change", (event) => {
      if (event.target.files[0]) restore(event.target.files[0]);
      event.target.value = "";
    });
    window.addEventListener("pagehide", () => {
      if (SERVED && diskTimer !== null) sendToDisk(true);
    });

    document.addEventListener("keydown", (event) => {
      if (event.target === $("note")) {
        if (event.key === "Escape") $("note").blur();
        return;
      }
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      const key = event.key.toLowerCase();
      if (key in categoryKeys) setLabel("category", categoryKeys[key]);
      else if (key in SENTIMENT_KEYS) setLabel("sentiment", SENTIMENT_KEYS[key]);
      else if (key === "n") $("note").focus();
      else if (key === "g") $("guide").hidden = !$("guide").hidden;
      else if (key === "?") $("help").open = !$("help").open;
      else if (event.key === "ArrowLeft") move(state.index - 1);
      else if (event.key === "ArrowRight") move(state.index + 1);
      else return;
      event.preventDefault();
    });

    function show(fromDisk) {
      $("guide-text").textContent = batch.guide;
      $("workspace").hidden = false;
      $("file-mode").hidden = SERVED;
      $("help").open = labelledCount() === 0;
      state.index = Math.max(0, Math.min(items.length - 1, Number(state.index) || 0));
      render();
      const done = labelledCount();
      if (done === items.length) finished();
      else if (done) setStatus("Welcome back: " + done + " labelled so far" +
        (fromDisk ? " (" + fromDisk + " restored from disk)" : "") + ". Carry on below.");
      if (SERVED) sendToDisk(false);  // checks the connection and saves browser-only labels
      else save();
    }

    if (!SERVED) return show(0);
    fetch("progress?pass=" + PASS)
      .then((response) => (response.ok ? response.json() : Promise.reject(response.status)))
      .then((saved) => show(merge(saved.items || [])))
      .catch(() => show(0));
  }

  const script = document.createElement("script");
  script.src = "batch-pass" + PASS + ".js";
  script.onload = () => start(window.GOLD_BATCH);
  script.onerror = () => start(null);
  document.head.append(script);
})();
