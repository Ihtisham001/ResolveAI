// ResolveAI gold-set labelling page (P5-T3). Runs from disk with no network access.
// It shows only the ticket text: never the stratum, flow, split or conversation id.
"use strict";

(function () {
  const params = new URLSearchParams(window.location.search);
  const PASS = params.get("pass") === "2" ? 2 : 1;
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
      setStatus("Saved progress could not be read; restore from your last export.", true);
    }

    const save = () => window.localStorage.setItem(storageKey, JSON.stringify(state));
    const current = () => items[state.index];
    const isComplete = (label) => Boolean(label && label.category && label.sentiment);
    const labelledCount = () => items.filter((item) => isComplete(state.labels[item.key])).length;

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
      $("position").textContent = "Ticket " + (state.index + 1) + " of " + items.length;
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

    function setLabel(field, value) {
      const item = current();
      const label = state.labels[item.key] || {};
      const wasComplete = isComplete(label);
      state.labels[item.key] = { ...label, [field]: value, labelled_at: new Date().toISOString() };
      save();
      render();
      if (!wasComplete && isComplete(state.labels[item.key]) && state.index < items.length - 1) {
        window.setTimeout(() => move(state.index + 1), 150);
      }
    }

    function nextUnlabelled() {
      for (let step = 1; step <= items.length; step++) {
        const index = (state.index + step) % items.length;
        if (!isComplete(state.labels[items[index].key])) return move(index);
      }
      setStatus("Every ticket is labelled. Export, then import the file (see GUIDE.md).");
    }

    function exportLabels() {
      const labelled = items.filter((item) => state.labels[item.key]);
      const done = labelledCount();
      const payload = {
        batch_id: batch.batch_id,
        pass: PASS,
        exported_at: new Date().toISOString(),
        complete: done === items.length,
        items: labelled.map((item) => ({ key: item.key, ...state.labels[item.key] })),
      };
      const blob = new Blob([JSON.stringify(payload, null, 1)], { type: "application/json" });
      const link = document.createElement("a");
      link.href = URL.createObjectURL(blob);
      link.download = "gold-pass" + PASS + "-" + payload.exported_at.slice(0, 10) + "-" + done +
        "of" + items.length + ".json";
      document.body.append(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(link.href), 1000);
      setStatus("Exported " + done + " of " + items.length + " as " + link.download + ".");
    }

    function restore(file) {
      const reader = new FileReader();
      reader.onload = () => {
        let data;
        try {
          data = JSON.parse(String(reader.result));
        } catch (error) {
          return setStatus("That file is not a JSON export.", true);
        }
        if (!data || data.batch_id !== batch.batch_id || !Array.isArray(data.items)) {
          return setStatus("That export belongs to a different batch or pass; nothing restored.", true);
        }
        let restored = 0;
        for (const entry of data.items) {
          if (!entry || !keys.has(entry.key)) continue;
          const mine = state.labels[entry.key];
          if (!mine || String(entry.labelled_at) > String(mine.labelled_at)) {
            state.labels[entry.key] = {
              category: entry.category, sentiment: entry.sentiment,
              note: entry.note || "", labelled_at: entry.labelled_at,
            };
            restored++;
          }
        }
        save();
        render();
        setStatus("Restored " + restored + " labels (newer labels on this page were kept).");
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
      else if (event.key === "ArrowLeft") move(state.index - 1);
      else if (event.key === "ArrowRight") move(state.index + 1);
      else return;
      event.preventDefault();
    });

    $("guide-text").textContent = batch.guide;
    $("workspace").hidden = false;
    state.index = Math.max(0, Math.min(items.length - 1, Number(state.index) || 0));
    render();
    setStatus(labelledCount() ? "Resumed from saved progress on this browser." : "");
  }

  const script = document.createElement("script");
  script.src = "batch-pass" + PASS + ".js";
  script.onload = () => start(window.GOLD_BATCH);
  script.onerror = () => start(null);
  document.head.append(script);
})();
