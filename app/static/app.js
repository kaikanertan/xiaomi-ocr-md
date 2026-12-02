const state = {
  files: [],
  task: "document",
  jobs: [],          // {id, filename, status, progress, ...}
  results: {},       // id -> job detail
  currentId: null,
  timer: null,
};

const $ = (id) => document.getElementById(id);

/* ---------------- 轻量 Markdown 渲染（无外部依赖，可离线） ---------------- */

const ESCAPE = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
const escapeHtml = (s) => s.replace(/[&<>"']/g, (c) => ESCAPE[c]);

function inline(text) {
  return text
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/\*([^*]+)\*/g, "<em>$1</em>");
}

function renderMarkdown(markdown) {
  const tables = [];
  const codes = [];

  // 模型输出的 HTML 表格需要保留为真实表格，先抽出来占位
  let source = markdown.replace(/<table[\s\S]*?<\/table>/gi, (m) => {
    tables.push(m);
    return `\u0000T${tables.length - 1}\u0000`;
  });
  source = source.replace(/```[a-zA-Z0-9]*\n([\s\S]*?)```/g, (m, code) => {
    codes.push(`<pre><code>${escapeHtml(code)}</code></pre>`);
    return `\u0000C${codes.length - 1}\u0000`;
  });

  source = escapeHtml(source.replace(/\r\n/g, "\n")).split("\n");
  const out = [];
  let listType = null;
  let paragraph = [];

  const flushParagraph = () => {
    if (paragraph.length) {
      out.push(`<p>${inline(paragraph.join("<br />"))}</p>`);
      paragraph = [];
    }
  };
  const closeList = () => {
    if (listType) {
      out.push(`</${listType}>`);
      listType = null;
    }
  };

  for (const rawLine of source) {
    const line = rawLine.replace(/\s+$/, "");
    const trimmed = line.trim();

    if (!trimmed) { flushParagraph(); closeList(); continue; }

    const heading = trimmed.match(/^(#{1,6})\s+(.*)$/);
    if (heading) {
      flushParagraph(); closeList();
      const level = Math.min(heading[1].length, 6);
      out.push(`<h${level}>${inline(heading[2])}</h${level}>`);
      continue;
    }
    if (/^\u0000[TC]\d+\u0000$/.test(trimmed)) {
      flushParagraph(); closeList();
      out.push(trimmed);
      continue;
    }
    if (/^(-{3,}|_{3,}|\*{3,})$/.test(trimmed)) {
      flushParagraph(); closeList();
      out.push("<hr />");
      continue;
    }
    if (/^&gt;\s?/.test(trimmed)) {
      flushParagraph(); closeList();
      out.push(`<blockquote>${inline(trimmed.replace(/^&gt;\s?/, ""))}</blockquote>`);
      continue;
    }
    const ul = trimmed.match(/^[-*+]\s+(.*)$/);
    const ol = trimmed.match(/^\d+\.\s+(.*)$/);
    if (ul || ol) {
      flushParagraph();
      const want = ul ? "ul" : "ol";
      if (listType && listType !== want) closeList();
      if (!listType) { out.push(`<${want}>`); listType = want; }
      out.push(`<li>${inline((ul || ol)[1])}</li>`);
      continue;
    }
    paragraph.push(trimmed);
  }
  flushParagraph(); closeList();

  let html = out.join("\n");
  html = html.replace(/\u0000C(\d+)\u0000/g, (m, i) => codes[Number(i)]);
  html = html.replace(/\u0000T(\d+)\u0000/g, (m, i) => tables[Number(i)]);
  return html;
}

/* ---------------- 文件选择 ---------------- */

const dropzone = $("dropzone");
const fileInput = $("fileInput");

function addFiles(files) {
  for (const file of files) {
    if (file.size > Number($("maxUpload").textContent || 80) * 1024 * 1024) {
      alert(`「${file.name}」超过大小限制`);
      continue;
    }
    const duplicate = state.files.some((f) => f.name === file.name && f.size === file.size);
    if (!duplicate) state.files.push(file);
  }
  renderFileList();
}

function humanSize(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

function renderFileList() {
  const list = $("fileList");
  list.innerHTML = "";
  state.files.forEach((file, index) => {
    const item = document.createElement("li");
    item.className = "file-item";
    item.innerHTML = `<span class="fname">${escapeHtml(file.name)}</span>
      <span class="fsize">${humanSize(file.size)}</span>
      <button class="rm" title="移除">×</button>`;
    item.querySelector(".rm").onclick = (event) => {
      event.stopPropagation();
      state.files.splice(index, 1);
      renderFileList();
    };
    list.appendChild(item);
  });
  const busy = state.timer !== null;
  $("submitBtn").disabled = state.files.length === 0 || busy;
  $("submitBtn").textContent = state.files.length > 1
    ? `开始解析（${state.files.length} 个文件）` : "开始解析";
}

dropzone.addEventListener("click", () => fileInput.click());
dropzone.addEventListener("keydown", (event) => {
  if (event.key === "Enter" || event.key === " ") fileInput.click();
});
fileInput.addEventListener("change", () => {
  addFiles([...fileInput.files]);
  fileInput.value = "";
});
["dragenter", "dragover"].forEach((name) => {
  dropzone.addEventListener(name, (event) => {
    event.preventDefault();
    dropzone.classList.add("over");
  });
});
["dragleave", "drop"].forEach((name) => {
  dropzone.addEventListener(name, (event) => {
    event.preventDefault();
    dropzone.classList.remove("over");
  });
});
dropzone.addEventListener("drop", (event) => addFiles([...event.dataTransfer.files]));
window.addEventListener("paste", (event) => {
  const items = [...(event.clipboardData?.items || [])];
  const files = items.filter((i) => i.kind === "file").map((i) => i.getAsFile()).filter(Boolean);
  if (files.length) addFiles(files);
});

/* ---------------- 任务类型 ---------------- */

document.querySelectorAll("#taskSwitch button").forEach((button) => {
  button.addEventListener("click", () => {
    document.querySelectorAll("#taskSwitch button").forEach((b) => b.classList.remove("active"));
    button.classList.add("active");
    state.task = button.dataset.task;
    $("fieldsBlock").hidden = state.task !== "kie";
    $("questionBlock").hidden = state.task !== "vqa";
    $("taskTip").textContent = {
      document: "输出 Markdown，表格自动转 HTML，公式保留 LaTeX。",
      kie: "按字段输出 JSON，适合发票、票据、卡证、表单。",
      vqa: "针对文档图片提问，回答简短；跨页问题请先整篇解析。",
    }[state.task];
  });
});

/* ---------------- 提交与轮询 ---------------- */

const statusLabel = { queued: "排队中", running: "解析中", done: "完成", error: "失败" };

async function submit() {
  if (!state.files.length) return;
  const form = new FormData();
  state.files.forEach((file) => form.append("files", file));
  form.append("task", state.task);
  form.append("fields", $("fieldsInput").value || "");
  form.append("question", $("questionInput").value || "");
  form.append("max_tokens", $("optTokens").value || "0");
  form.append("dpi", $("optDpi").value || "0");
  form.append("max_pages", $("optPages").value || "0");

  $("progressWrap").hidden = false;
  $("progressBar").style.width = "8%";
  $("progressText").textContent = "提交中…";

  try {
    const response = await fetch("/api/tasks", { method: "POST", body: form });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new Error(body.detail || `HTTP ${response.status}`);
    }
    const data = await response.json();
    state.jobs = data.tasks.map((t) => ({ ...t, status: "queued", progress: "" }));
    state.files = [];
    renderFileList();
    startPolling();
  } catch (error) {
    $("progressText").textContent = `提交失败：${error.message}`;
    $("progressBar").style.width = "0";
  }
}

$("submitBtn").addEventListener("click", submit);

function startPolling() {
  if (state.timer) clearInterval(state.timer);
  state.timer = setInterval(poll, 1500);
  $("submitBtn").disabled = true;
  poll();
}

async function poll() {
  if (!state.jobs.length) return stopPolling();
  let terminal = 0;

  await Promise.all(state.jobs.map(async (job) => {
    if (job.status === "done" || job.status === "error") { terminal += 1; return; }
    try {
      const response = await fetch(`/api/tasks/${job.id}`);
      if (!response.ok) return;
      const detail = await response.json();
      job.status = detail.status;
      job.progress = detail.progress;
      if (detail.status === "done" || detail.status === "error") {
        terminal += 1;
        state.results[job.id] = detail;
        if (detail.status === "done" && (!state.currentId || state.results[state.currentId]?.status !== "done")) {
          showJob(detail);
        }
      }
    } catch (error) { /* 网络抖动，下一轮再试 */ }
  }));

  const finished = state.jobs.filter((j) => j.status === "done" || j.status === "error").length;
  const total = state.jobs.length;
  const active = state.jobs.find((j) => j.status === "running") || state.jobs.find((j) => j.status === "queued");
  const percent = Math.max(8, Math.round((finished / total) * 100));
  $("progressBar").style.width = `${percent}%`;
  $("progressText").textContent = active
    ? `${finished}/${total} 完成 · ${active.filename} ${statusLabel[active.status] || ""} ${active.progress || ""}`
    : `${finished}/${total} 完成`;

  renderTabs();
  if (finished >= total) {
    setTimeout(() => { $("progressWrap").hidden = true; }, 1200);
    stopPolling();
  }
}

function stopPolling() {
  if (state.timer) clearInterval(state.timer);
  state.timer = null;
  $("submitBtn").disabled = state.files.length === 0;
}

/* ---------------- 结果展示 ---------------- */

function ensureTabs() {
  let tabs = $("resultTabs");
  if (!tabs) {
    tabs = document.createElement("div");
    tabs.id = "resultTabs";
    tabs.className = "result-tabs";
    $("resultMeta").parentNode.insertBefore(tabs, $("resultMeta"));
  }
  return tabs;
}

function renderTabs() {
  const done = state.jobs.filter((j) => state.results[j.id]);
  if (!done.length) return;
  const tabs = ensureTabs();
  tabs.innerHTML = "";
  done.forEach((job) => {
    const chip = document.createElement("button");
    chip.className = "tab-chip" + (job.id === state.currentId ? " active" : "");
    const detail = state.results[job.id];
    chip.textContent = `${job.filename}${detail.status === "error" ? "（失败）" : ""}`;
    chip.onclick = () => showJob(state.results[job.id]);
    tabs.appendChild(chip);
  });
}

function showJob(job) {
  state.currentId = job.id;
  renderTabs();

  const meta = $("resultMeta");
  const body = $("resultBody");
  const warn = $("warnBox");
  meta.hidden = false;
  meta.innerHTML = [
    `<span class="chip">${escapeHtml(job.filename)}</span>`,
    job.status === "done" ? `<span class="chip">${((job.elapsed_ms || 0) / 1000).toFixed(1)} 秒</span>` : "",
    job.status === "done" ? `<span class="chip">${job.chars} 字</span>` : "",
    job.status === "done" && job.pages > 1 ? `<span class="chip">${job.pages} 页</span>` : "",
    job.status === "done" ? `<span class="chip">${job.kind === "json" ? "JSON" : job.kind === "answer" ? "问答" : "Markdown"}</span>` : "",
  ].filter(Boolean).join("");

  const warnings = job.warnings || [];
  warn.hidden = warnings.length === 0;
  warn.innerHTML = warnings.map((w) => `· ${escapeHtml(w)}`).join("<br />");

  if (job.status === "error") {
    body.className = "result-body";
    body.innerHTML = `<div class="empty-state"><p class="empty-title">解析失败</p>
      <p class="empty-sub">${escapeHtml(job.error || "未知错误")}</p></div>`;
  } else if (job.kind === "json") {
    body.className = "result-body";
    body.innerHTML = `<pre><code>${escapeHtml(job.content)}</code></pre>`;
  } else if (job.kind === "answer") {
    body.className = "result-body md";
    body.innerHTML = `<p class="answer">${escapeHtml(job.content)}</p>`;
  } else {
    body.className = "result-body md";
    body.innerHTML = renderMarkdown(job.content || "");
  }

  const enabled = job.status === "done";
  $("copyBtn").disabled = !enabled;
  $("downloadMdBtn").disabled = !enabled;
  $("downloadJsonBtn").disabled = !enabled || job.kind !== "json";
  body.scrollTop = 0;
}

$("copyBtn").addEventListener("click", async () => {
  const job = state.results[state.currentId];
  if (!job) return;
  try {
    await navigator.clipboard.writeText(job.content);
    $("copyBtn").textContent = "已复制";
    setTimeout(() => { $("copyBtn").textContent = "复制"; }, 1600);
  } catch (error) {
    alert("浏览器阻止了剪贴板访问，可手动选中内容复制。");
  }
});

function download(format) {
  if (!state.currentId) return;
  window.location.href = `/api/tasks/${state.currentId}/download?fmt=${format}`;
}
$("downloadMdBtn").addEventListener("click", () => download("md"));
$("downloadJsonBtn").addEventListener("click", () => download("json"));

/* ---------------- 历史记录 ---------------- */

async function loadHistory() {
  const box = $("historyList");
  try {
    const response = await fetch("/api/history?limit=15");
    if (!response.ok) return;
    const rows = await response.json();
    if (!rows.length) { box.innerHTML = `<p class="muted">暂无记录</p>`; return; }
    box.innerHTML = "";
    rows.forEach((row) => {
      const item = document.createElement("div");
      item.className = "history-item";
      const when = (row.created_at || "").replace("T", " ").slice(5, 16);
      item.innerHTML = `<span class="badge ${row.status}">${statusLabel[row.status] || row.status}</span>
        <span class="hname">${escapeHtml(row.filename)}</span>
        <span class="hmeta">${row.task === "kie" ? "字段抽取" : row.task === "vqa" ? "问答" : "解析"} · ${row.chars} 字 · ${when}</span>`;
      item.onclick = async () => {
        const detail = await fetch(`/api/tasks/${row.id}`).then((r) => r.json()).catch(() => null);
        if (!detail) return;
        state.results[row.id] = detail;
        if (!state.jobs.some((j) => j.id === row.id)) state.jobs.push({ id: row.id, filename: row.filename });
        showJob(detail);
      };
      box.appendChild(item);
    });
  } catch (error) { /* 忽略 */ }
}

$("clearHistoryBtn").addEventListener("click", async () => {
  if (!confirm("清空全部历史记录？结果文件也会一并删除。")) return;
  await fetch("/api/history", { method: "DELETE" });
  state.results = {};
  state.jobs = [];
  state.currentId = null;
  $("resultMeta").hidden = true;
  $("warnBox").hidden = true;
  $("resultBody").className = "result-body";
  $("resultBody").innerHTML = `<div class="empty-state"><p class="empty-title">还没有结果</p>
    <p class="empty-sub">左侧上传文件并开始解析，结果会实时出现在这里。</p></div>`;
  loadHistory();
});

/* ---------------- 服务状态与接入信息 ---------------- */

async function refreshStatus() {
  const pill = $("statusPill");
  try {
    const response = await fetch("/api/health");
    const data = await response.json().catch(() => ({}));
    if (response.ok) {
      pill.className = "pill pill-ok";
      pill.innerHTML = `<i></i><span>模型就绪 · 并发 ${data.concurrency}</span>`;
    } else if (response.status === 503) {
      pill.className = "pill pill-wait";
      pill.innerHTML = `<i></i><span>模型加载中</span>`;
    } else {
      pill.className = "pill pill-err";
      pill.innerHTML = `<i></i><span>服务异常</span>`;
    }
  } catch (error) {
    pill.className = "pill pill-err";
    pill.innerHTML = `<i></i><span>连接失败</span>`;
  }
}

async function loadInfo() {
  try {
    const data = await fetch("/api/info").then((r) => r.json());
    $("maxUpload").textContent = data.limits.max_upload_mb;
    $("mcpUrl").textContent = data.endpoints.mcp;
    $("restUrl").textContent = data.endpoints.rest_sync;
    $("infoUrl").textContent = data.endpoints.gui + "api/info";
    document.querySelectorAll(".copy-mini").forEach((button) => {
      button.onclick = async () => {
        const target = $(button.dataset.copy);
        try {
          await navigator.clipboard.writeText(target.textContent);
          button.textContent = "已复制";
          setTimeout(() => { button.textContent = "复制"; }, 1500);
        } catch (error) { alert(target.textContent); }
      };
    });
  } catch (error) { /* 忽略 */ }
}

renderFileList();
refreshStatus();
loadInfo();
loadHistory();
setInterval(refreshStatus, 10000);
