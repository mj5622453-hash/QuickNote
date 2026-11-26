(() => {
  "use strict";

  const sample = document.querySelector("#sample-text");
  const captureButton = document.querySelector("#capture-trigger");
  const captureStatus = document.querySelector("#capture-status");
  const captureToast = document.querySelector("#capture-toast");
  const toastMessage = captureToast.querySelector("[data-toast-message]");
  const openCaptured = document.querySelector("#open-captured");
  const search = document.querySelector("#note-search");
  const noteList = document.querySelector("#note-list");
  const detail = document.querySelector("#note-detail");
  const count = document.querySelector("#notes-count");
  const status = document.querySelector("#workspace-status");
  const filters = [...document.querySelectorAll("[data-filter]")];
  const reset = document.querySelector("#reset-demo");
  const timeFormat = new Intl.DateTimeFormat("zh-CN", {
    hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  });
  const dateFormat = new Intl.DateTimeFormat("zh-CN", {
    month: "numeric", day: "numeric",
  });

  const examples = [
    {
      id: "example-1",
      title: "给每段摘录留一个出处",
      source: "网页 · 阅读札记",
      text: "阅读时留下出处，整理时才有机会回到原来的语境，重新判断一段话是否适合引用。",
      hour: 14,
      minute: 32,
      daysAgo: 0,
      pinned: true,
    },
    {
      id: "example-2",
      title: "实验记录的最小单元",
      source: "PDF · 实验记录指南",
      text: "一条可复查的实验记录至少包含时间、操作条件、观测值和原始数据的位置。",
      hour: 11,
      minute: 18,
      daysAgo: 0,
    },
    {
      id: "example-3",
      title: "从摘录到写作线索",
      source: "Word · 写作备忘",
      text: "遇到相似的摘录时，先记下它们回答了哪个问题，再比较各自的依据。",
      hour: 9,
      minute: 46,
      daysAgo: 1,
    },
    {
      id: "example-4",
      title: "一篇论文怎么读",
      source: "网页 · 阅读札记",
      text: "先看研究问题和关键图表，用一句话记录作者的数据实际支持了什么。",
      hour: 16,
      minute: 8,
      daysAgo: 2,
    },
  ];

  function sampleNotes() {
    return examples.map(({ hour, minute, daysAgo, ...note }) => {
      const createdAt = new Date();
      createdAt.setDate(createdAt.getDate() - daysAgo);
      createdAt.setHours(hour, minute, 0, 0);
      return { ...note, createdAt };
    });
  }

  const state = {
    notes: sampleNotes(),
    filter: "all",
    selected: examples[0].id,
    captured: null,
  };
  let captureNumber = 0;

  function element(tag, className, text) {
    const node = document.createElement(tag);
    node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function announce(target, message) {
    target.textContent = message;
  }

  function noteTime(createdAt) {
    const today = createdAt.toDateString() === new Date().toDateString();
    const day = today ? "今天" : dateFormat.format(createdAt);
    return day + " " + timeFormat.format(createdAt);
  }

  function matchingNotes() {
    const query = search.value.trim().toLocaleLowerCase();
    const today = new Date().toDateString();
    return state.notes.filter((note) => {
      if (state.filter === "pinned" && !note.pinned) return false;
      if (state.filter === "today" && note.createdAt.toDateString() !== today) return false;
      const haystack = [note.title, note.source, note.text].join(" ").toLocaleLowerCase();
      return haystack.includes(query);
    }).sort((first, second) => Number(Boolean(second.pinned)) - Number(Boolean(first.pinned)));
  }

  function createRow(note) {
    const row = element("button", "note-row");
    row.type = "button";
    row.dataset.noteId = note.id;
    row.setAttribute("aria-pressed", String(note.id === state.selected));

    const title = element("span", "note-row-title", note.title);
    if (note.pinned) title.append(element("span", "note-row-pin", "置顶"));
    const excerpt = element("span", "note-row-excerpt", note.text);
    const meta = element("span", "note-row-meta", noteTime(note.createdAt) + " · " + note.source);
    row.append(title, excerpt, meta);
    return row;
  }

  function detailButton(action, label) {
    const button = element("button", "detail-button", label);
    button.type = "button";
    button.dataset.action = action;
    return button;
  }

  function renderDetail(note) {
    if (!note) {
      detail.replaceChildren(element("p", "work-empty", "选中的摘录会显示在这里。"));
      return;
    }
    const meta = element("p", "detail-meta", noteTime(note.createdAt));
    const title = element("h3", "detail-title", note.title);
    const source = element("p", "detail-source", note.source);
    const quote = element("blockquote", "detail-quote", note.text);
    const actions = element("div", "detail-actions");
    const pin = detailButton("pin", note.pinned ? "取消置顶" : "置顶");
    pin.setAttribute("aria-pressed", String(Boolean(note.pinned)));
    actions.append(detailButton("copy", "复制摘录"), pin, detailButton("download", "导出 Markdown"));
    detail.replaceChildren(meta, title, source, quote, actions);
  }

  function render() {
    const visibleNotes = matchingNotes();
    const selected = visibleNotes.find((note) => note.id === state.selected) ?? visibleNotes[0];
    state.selected = selected?.id ?? null;
    count.textContent = visibleNotes.length + " 条摘录";
    for (const filter of filters) {
      filter.setAttribute("aria-pressed", String(filter.dataset.filter === state.filter));
    }

    if (visibleNotes.length > 0) {
      noteList.replaceChildren(...visibleNotes.map(createRow));
    } else {
      const message = search.value.trim() ? "没有匹配的摘录。" : "这个视图还没有摘录。";
      noteList.replaceChildren(element("p", "work-empty", message));
    }
    renderDetail(selected);
  }

  function focusSelectedRow() {
    const selectedRow = noteList.querySelector('[aria-pressed="true"]');
    (selectedRow ?? search).focus({ preventScroll: true });
  }

  function selectedSample() {
    const selection = window.getSelection();
    if (!selection || selection.isCollapsed || selection.rangeCount !== 1) return "";
    const range = selection.getRangeAt(0);
    if (!sample.contains(range.startContainer) || !sample.contains(range.endContainer)) return "";
    return selection.toString().trim();
  }

  function saveCapture(text) {
    if (!text) return;
    const note = {
      id: "capture-" + ++captureNumber,
      title: sample.dataset.noteTitle || "刚刚摘录的片段",
      source: sample.dataset.noteSource || "网页 · 介绍页体验",
      createdAt: new Date(),
      text,
      pinned: false,
    };
    state.notes.unshift(note);
    state.captured = note.id;
    state.selected = note.id;
    state.filter = "all";
    search.value = "";
    render();

    if (toastMessage) toastMessage.textContent = "已加入演示笔记";
    captureToast.hidden = false;
    openCaptured.hidden = false;
    openCaptured.removeAttribute("aria-hidden");
    announce(captureStatus, "已加入演示笔记，可以在笔记面板中查看。");
  }

  captureButton.addEventListener("mousedown", (event) => {
    if (selectedSample()) event.preventDefault();
  });
  captureButton.addEventListener("click", () => {
    saveCapture(selectedSample() || sample.textContent.trim());
  });

  document.addEventListener("keydown", (event) => {
    if (event.repeat || event.defaultPrevented || !event.ctrlKey ||
        !event.altKey || event.shiftKey || event.metaKey || event.getModifierState("AltGraph") || event.code !== "KeyQ") return;
    const text = selectedSample();
    if (!text) return;
    event.preventDefault();
    saveCapture(text);
  });

  openCaptured.addEventListener("click", () => {
    if (!state.captured) return;
    state.filter = "all";
    state.selected = state.captured;
    search.value = "";
    render();
  });

  search.addEventListener("input", render);
  for (const filter of filters) {
    filter.addEventListener("click", () => {
      state.filter = filter.dataset.filter;
      render();
    });
  }

  noteList.addEventListener("click", (event) => {
    const row = event.target.closest("[data-note-id]");
    if (!row) return;
    state.selected = row.dataset.noteId;
    render();
    focusSelectedRow();
  });

  async function copyText(text) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      const active = document.activeElement;
      const field = document.createElement("textarea");
      field.value = text;
      field.readOnly = true;
      field.style.cssText = "position:fixed;left:-100vw;top:0";
      document.body.append(field);
      field.select();
      try {
        return document.execCommand("copy");
      } catch {
        return false;
      } finally {
        field.remove();
        active?.focus({ preventScroll: true });
      }
    }
  }

  function downloadMarkdown(note) {
    const body = [
      "## " + note.title,
      "",
      noteTime(note.createdAt) + " · " + note.source,
      "",
      note.text.split(/\r?\n/).map((line) => "> " + line).join("\n"),
      "",
    ].join("\n");
    const url = URL.createObjectURL(new Blob([body], { type: "text/markdown;charset=utf-8" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = "QuickNote-摘录演示.md";
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  detail.addEventListener("click", async (event) => {
    const action = event.target.closest("[data-action]")?.dataset.action;
    const note = state.notes.find((entry) => entry.id === state.selected);
    if (!note || !action) return;

    if (action === "copy") {
      const copied = await copyText(note.text);
      announce(status, copied ? "已复制摘录。" : "复制未完成，可选中文本手动复制。");
    } else if (action === "download") {
      downloadMarkdown(note);
      announce(status, "已生成 Markdown 文件。");
    } else if (action === "pin") {
      note.pinned = !note.pinned;
      render();
      if (state.selected === note.id) detail.querySelector('[data-action="pin"]').focus();
      else focusSelectedRow();
      announce(status, note.pinned ? "已置顶摘录。" : "已取消置顶。");
    }
  });

  reset?.addEventListener("click", () => {
    state.notes = sampleNotes();
    state.filter = "all";
    state.selected = examples[0].id;
    state.captured = null;
    search.value = "";
    captureToast.hidden = true;
    openCaptured.hidden = true;
    announce(captureStatus, "");
    render();
    announce(status, "演示笔记已重置。");
  });

  render();

  if ("IntersectionObserver" in window && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
    const observer = new IntersectionObserver((entries) => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        entry.target.classList.add("is-visible");
        observer.unobserve(entry.target);
      }
    }, { threshold: 0.08 });
    document.documentElement.classList.add("js-reveal");
    document.querySelectorAll(".reveal").forEach((section) => observer.observe(section));
  }
})();
