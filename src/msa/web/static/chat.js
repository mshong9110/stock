"use strict";
// Claude 비서 채팅 탭 (조회 전용). app.js 의 공용 함수($, api, esc, showView)를 씁니다.
// 화면과 연동 설정 카드를 이 파일이 직접 붙이므로 index.html 은 스크립트·스타일 한 줄씩만 가집니다.
(() => {
  const C = { status: null, cid: null, busy: false, abort: null };
  const SUGGEST = [
    "내 자산 현황을 요약해줘",
    "미국주식 비중이 얼마야? 환율 영향도 알려줘",
    "목표 비중 대비 리밸런싱이 필요해?",
    "오늘 매매 신호와 시장 브리핑을 정리해줘",
    "올해 해외주식 양도세는 얼마나 나올까?",
    "순자산이 최근 1년 동안 어떻게 변했어?",
  ];

  // ---- 화면 붙이기 ------------------------------------------------------------
  const VIEW = `
<main id="view-chat" class="chatview" hidden>
  <section class="card chat-card">
    <div class="card-head chat-head">
      <h2>Claude 비서</h2>
      <span class="badge" id="ch-model">-</span>
      <span class="muted">내 자산·시장 데이터를 읽고 답합니다 · 조회 전용, 주문 불가</span>
      <button type="button" id="ch-new" class="push">새 대화</button>
    </div>
    <div id="ch-setup" class="ch-setup" hidden>
      <p><b>Claude API 키가 필요합니다.</b> 연동 설정 탭의 'Claude API' 칸에 키를 넣으면 이 탭에서 바로 대화할 수 있어요.</p>
      <p class="muted">API 사용료는 claude.ai 구독(Pro·Max)과 별개로 Anthropic Console 계정에 청구됩니다.</p>
      <button type="button" class="primary" id="ch-goto-settings">연동 설정으로 가기</button>
    </div>
    <div id="ch-log" class="ch-log" aria-live="polite"></div>
    <div id="ch-suggest" class="ch-suggest"></div>
    <form id="ch-form" class="ch-form" autocomplete="off">
      <textarea name="q" rows="1" maxlength="8000" placeholder="무엇이든 물어보세요 (Enter 보내기, Shift+Enter 줄바꿈)"></textarea>
      <button type="submit" class="primary" id="ch-send">보내기</button>
      <button type="button" id="ch-stop" hidden>멈추기</button>
    </form>
    <p class="muted ch-foot">답변은 앱에 있는 데이터를 바탕으로 한 참고 정보이며 투자 권유가 아닙니다. 대화 내용은 Anthropic 으로 전송되고, 이 PC 에는 프로그램을 끄면 사라지는 메모리에만 남습니다.</p>
  </section>
</main>`;

  const SETTINGS = `
<section class="card" id="claude-settings">
  <div class="card-head"><h2>Claude API (AI 비서 채팅)</h2><span class="conn" id="conn-claude"></span></div>
  <ol class="guide">
    <li>Anthropic Console(console.anthropic.com) 에 로그인 → <b>API Keys</b> 에서 키를 만듭니다. <b>Billing</b> 에서 크레딧을 먼저 충전해야 합니다.</li>
    <li>아래에 붙여넣고 저장한 뒤 연결 테스트를 누릅니다 (테스트는 모델 정보만 조회해 비용이 들지 않습니다).</li>
  </ol>
  <div class="warn ch-bill">API 사용료는 <b>claude.ai 구독(Pro·Max)과 별도</b>로 Anthropic Console 계정에 청구됩니다. 대략적인 추정으로 Opus 5.5 는 질문 한 번에 수십~수백 원, Sonnet 5.5 는 그 절반, Haiku 5.5 는 훨씬 적게 듭니다. Console 의 Limits 에서 월 사용 한도를 걸어 두는 것을 권합니다.</div>
  <form class="mform" id="claude-form" autocomplete="off">
    <label class="grow">API 키<input name="anthropic_api_key" type="password" placeholder="sk-ant-..."></label>
    <label>모델<select name="anthropic_model"></select></label>
    <div class="mbtns">
      <button type="submit" class="primary">저장</button>
      <button type="button" id="claude-test">연결 테스트</button>
      <button type="button" class="link danger" id="claude-clear">키 지우기</button>
    </div>
  </form>
  <ul class="steps" id="steps-claude"></ul>
</section>`;

  function mount() {
    const anchor = $("#view-settings") || $("main:last-of-type");
    anchor.insertAdjacentHTML("beforebegin", VIEW);
    const foot = $("#storage-path");
    if (foot) foot.insertAdjacentHTML("beforebegin", SETTINGS);
    else $("#view-settings")?.insertAdjacentHTML("beforeend", SETTINGS);

    // 탭: '연동 설정' 바로 앞에 둡니다 (다른 모듈이 나중에 탭을 넣어도 자리를 지킴)
    const nav = $(".tabs"), btn = document.createElement("button");
    btn.type = "button"; btn.dataset.view = "chat"; btn.className = "tab-claude";
    btn.innerHTML = `<span aria-hidden="true">✦</span> Claude 비서`;
    btn.addEventListener("click", () => showView("chat"));
    const place = () => {
      const s = nav.querySelector('[data-view="settings"]');
      if (s && btn.nextElementSibling !== s) nav.insertBefore(btn, s);
      else if (!s && btn.parentNode !== nav) nav.appendChild(btn);
    };
    place();
    new MutationObserver(place).observe(nav, { childList: true });
  }

  // ---- 마크다운 (간단·안전: 먼저 이스케이프한 뒤 일부 문법만 변환) --------------------
  const inline = (s) => esc(s)
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>")
    .replace(/(^|[^*])\*([^*\s][^*]*)\*/g, "$1<i>$2</i>");
  const cells = (line) => line.trim().replace(/^\||\|$/g, "").split("|").map((x) => x.trim());
  const numLike = (s) => /^[-+]?[\d,.]+\s*(%|원|만|억|만원|억원)?$/.test(s.replace(/\*/g, ""));

  function md(src) {
    const lines = src.replace(/\r/g, "").split("\n");
    const out = [];
    let i = 0;
    while (i < lines.length) {
      const l = lines[i];
      if (/^```/.test(l)) {
        const buf = [];
        i++;
        while (i < lines.length && !/^```/.test(lines[i])) buf.push(lines[i++]);
        i++;
        out.push(`<pre><code>${esc(buf.join("\n"))}</code></pre>`);
      } else if (/^\s*\|.*\|\s*$/.test(l) && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1])) {
        const head = cells(l);
        i += 2;
        const rows = [];
        while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) rows.push(cells(lines[i++]));
        out.push(`<div class="table-wrap"><table class="plain"><thead><tr>${head.map((h) => `<th>${inline(h)}</th>`).join("")}</tr></thead><tbody>${
          rows.map((r) => `<tr>${r.map((c) => `<td class="${numLike(c) ? "num" : ""}">${inline(c)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`);
      } else if (/^#{1,4}\s/.test(l)) {
        out.push(`<h4>${inline(l.replace(/^#+\s/, ""))}</h4>`);
        i++;
      } else if (/^\s*([-*•]|\d+\.)\s+/.test(l)) {
        const ordered = /^\s*\d+\./.test(l);
        const items = [];
        while (i < lines.length && /^\s*([-*•]|\d+\.)\s+/.test(lines[i])) items.push(lines[i++].replace(/^\s*([-*•]|\d+\.)\s+/, ""));
        out.push(`<${ordered ? "ol" : "ul"}>${items.map((x) => `<li>${inline(x)}</li>`).join("")}</${ordered ? "ol" : "ul"}>`);
      } else if (/^\s*(---|\*\*\*)\s*$/.test(l)) {
        out.push("<hr>"); i++;
      } else if (!l.trim()) {
        i++;
      } else {
        const buf = [];
        while (i < lines.length && lines[i].trim() && !/^(```|#{1,4}\s|\s*([-*•]|\d+\.)\s+|\s*\|)/.test(lines[i])) buf.push(lines[i++]);
        if (!buf.length) buf.push(lines[i++]);
        out.push(`<p>${buf.map(inline).join("<br>")}</p>`);
      }
    }
    return out.join("");
  }

  // ---- 대화 화면 --------------------------------------------------------------
  const log = () => $("#ch-log");
  const scroll = () => { const el = log(); el.scrollTop = el.scrollHeight; };

  function addUser(text) {
    log().insertAdjacentHTML("beforeend", `<div class="ch-msg user"><div class="ch-bubble">${esc(text).replace(/\n/g, "<br>")}</div></div>`);
    scroll();
  }

  function addAssistant() {
    const el = document.createElement("div");
    el.className = "ch-msg bot";
    el.innerHTML = `<div class="ch-avatar" aria-hidden="true">✦</div><div class="ch-body">
      <div class="ch-tools"></div>
      <details class="ch-think" hidden><summary>생각 과정</summary><div class="ch-think-text"></div></details>
      <div class="ch-text"><span class="ch-dots"><i></i><i></i><i></i></span></div>
      <div class="ch-meta muted"></div></div>`;
    log().appendChild(el);
    scroll();
    let text = "", think = "", raf = 0;
    const paint = () => {
      raf = 0;
      el.querySelector(".ch-text").innerHTML = md(text) + (C.busy ? `<span class="ch-caret"></span>` : "");
      el.querySelector(".ch-think-text").textContent = think;
      scroll();
    };
    const later = () => { if (!raf) raf = requestAnimationFrame(paint); };
    return {
      text(t) { text += t; later(); },
      thinking(t) { el.querySelector(".ch-think").hidden = false; if (t) { think += t; later(); } },
      tool(ev) {
        const box = el.querySelector(".ch-tools");
        let chip = box.querySelector(`[data-id="${CSS.escape(ev.id)}"]`);
        if (!chip) {
          chip = document.createElement("span");
          chip.className = "ch-chip"; chip.dataset.id = ev.id;
          box.appendChild(chip);
        }
        chip.className = "ch-chip " + ev.status;
        if (ev.label) chip.dataset.label = ev.label;
        const CLS = { STOCK_KR: "국내주식", STOCK_US: "미국주식", CRYPTO: "코인", REAL_ESTATE: "부동산", CASH: "현금", OTHER: "기타" };
        const vals = ev.input ? Object.values(ev.input).flat().filter((x) => typeof x !== "boolean").map((x) => CLS[x] || x) : [];
        const arg = vals.length ? " · " + vals.join(", ") : "";
        chip.textContent = (chip.dataset.label || ev.name) + arg.slice(0, 40);
        chip.title = ev.status === "error" ? "조회 실패 (Claude 에게 오류를 알렸습니다)" : ev.name;
        scroll();
      },
      error(msg, needKey) {
        const b = el.querySelector(".ch-body");
        b.insertAdjacentHTML("beforeend", `<div class="error ch-err">${esc(msg)}${needKey ? ` <button type="button" class="link" data-goto-settings>연동 설정 열기</button>` : ""}</div>`);
        b.querySelector("[data-goto-settings]")?.addEventListener("click", () => showView("settings"));
      },
      done(meta) {
        C.busy = false;
        paint();
        if (!text) el.querySelector(".ch-text").innerHTML = "";
        if (meta) el.querySelector(".ch-meta").textContent = meta;
      },
    };
  }

  function setBusy(on) {
    C.busy = on;
    $("#ch-send").hidden = on;
    $("#ch-stop").hidden = !on;
    $("#ch-form textarea").disabled = false;
  }

  function renderSuggest() {
    const box = $("#ch-suggest");
    const empty = !log().children.length && C.status?.enabled;
    box.hidden = !empty;
    box.innerHTML = empty ? SUGGEST.map((s) => `<button type="button">${esc(s)}</button>`).join("") : "";
    box.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => send(b.textContent)));
  }

  async function send(text) {
    text = text.trim();
    if (!text || C.busy) return;
    addUser(text);
    renderSuggest();
    const ui = addAssistant();
    setBusy(true);
    const ctrl = (C.abort = new AbortController());
    let meta = "";
    try {
      const r = await fetch("/api/chat", {
        method: "POST", signal: ctrl.signal,
        headers: { "Content-Type": "application/json", "X-MSA": "1" },
        body: JSON.stringify({ conversation_id: C.cid, message: text }),
      });
      if (!r.ok) {
        let m = r.status + " " + r.statusText;
        try { const d = await r.json(); if (d.detail) m = typeof d.detail === "string" ? d.detail : "입력을 확인하세요"; } catch (_) {}
        throw new Error(m);
      }
      const reader = r.body.getReader(), dec = new TextDecoder();
      let buf = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let k;
        while ((k = buf.indexOf("\n\n")) >= 0) {
          const chunk = buf.slice(0, k); buf = buf.slice(k + 2);
          const line = chunk.split("\n").find((x) => x.startsWith("data: "));
          if (!line) continue;
          const ev = JSON.parse(line.slice(6));
          if (ev.type === "conversation") C.cid = ev.id;
          else if (ev.type === "text") ui.text(ev.text);
          else if (ev.type === "thinking") ui.thinking(ev.text);
          else if (ev.type === "tool") ui.tool(ev);
          else if (ev.type === "error") ui.error(ev.message, ev.need_key);
          else if (ev.type === "done") {
            const u = ev.usage || {};
            meta = `${ev.model || ""} · 입력 ${(u.input_tokens || 0).toLocaleString("ko-KR")} (캐시 ${(u.cache_read_input_tokens || 0).toLocaleString("ko-KR")}) · 출력 ${(u.output_tokens || 0).toLocaleString("ko-KR")} 토큰`;
            if (ev.truncated) ui.error("답변이 길어 중간에 끊겼습니다.");
          }
        }
      }
    } catch (e) {
      if (e.name === "AbortError") ui.error("멈췄습니다. 이번 질문은 대화 기록에서 뺐어요.");
      else ui.error(e.message);
    } finally {
      ui.done(meta);
      setBusy(false);
      C.abort = null;
      $("#ch-form textarea").focus();
    }
  }

  async function newChat() {
    if (C.busy) C.abort?.abort();
    if (C.cid) api("/api/chat/reset", { method: "POST", body: JSON.stringify({ conversation_id: C.cid }) }).catch(() => {});
    C.cid = null;
    log().innerHTML = "";
    renderSuggest();
    $("#ch-form textarea").focus();
  }

  async function loadStatus() {
    C.status = await api("/api/chat/status");
    const label = (C.status.models.find((m) => m.id === C.status.model) || {}).label || C.status.model;
    $("#ch-model").textContent = C.status.enabled ? label.replace(/\s*\(.*\)$/, "") + (C.status.mock ? " · 모의 데이터" : "") : "키 없음";
    $("#ch-model").className = "badge" + (C.status.enabled ? "" : " warn");
    $("#ch-setup").hidden = C.status.enabled;
    $("#ch-form").hidden = !C.status.enabled;
    renderSuggest();
  }

  function bindChat() {
    const ta = $("#ch-form textarea");
    const grow = () => { ta.style.height = "auto"; ta.style.height = Math.min(ta.scrollHeight, 200) + "px"; };
    ta.addEventListener("input", grow);
    ta.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" && !ev.shiftKey && !ev.isComposing) { ev.preventDefault(); $("#ch-form").requestSubmit(); }
    });
    $("#ch-form").addEventListener("submit", (ev) => {
      ev.preventDefault();
      const v = ta.value;
      if (!v.trim() || C.busy) return;
      ta.value = ""; grow();
      send(v);
    });
    $("#ch-stop").addEventListener("click", () => C.abort?.abort());
    $("#ch-new").addEventListener("click", newChat);
    $("#ch-goto-settings").addEventListener("click", () => showView("settings"));
  }

  // ---- 연동 설정 카드 ------------------------------------------------------------
  function cmsg(text, bad) {
    $("#steps-claude").innerHTML = `<li class="${bad ? "bad" : "ok"}">${esc(text)}</li>`;
  }

  async function loadSettingsCard() {
    const [s, st] = await Promise.all([api("/api/settings"), api("/api/chat/status")]);
    C.status = st;
    const k = s.anthropic_api_key || {};
    const conn = $("#conn-claude");
    conn.textContent = k.set ? "● 키 저장됨" + (k.source === "env" ? " (.env)" : "") : "키 없음";
    conn.className = "conn" + (k.set ? " on" : "");
    const f = $("#claude-form");
    f.anthropic_api_key.value = "";
    f.anthropic_api_key.placeholder = k.set ? `저장됨 ${k.value} (바꿀 때만 입력)` : "sk-ant-...";
    const cur = (s.anthropic_model || {}).value || st.model;
    const opts = st.models.some((m) => m.id === cur) ? st.models : [...st.models, { id: cur, label: cur }];
    f.anthropic_model.innerHTML = opts.map((m) => `<option value="${esc(m.id)}" ${m.id === cur ? "selected" : ""}>${esc(m.label)}</option>`).join("");
  }

  async function saveClaude(body, okText) {
    try {
      await api("/api/settings", { method: "PUT", body: JSON.stringify(body) });
      await Promise.all([loadSettingsCard(), loadStatus()]);
      cmsg(okText);
    } catch (e) { cmsg(e.message, true); }
  }

  function bindSettings() {
    const f = $("#claude-form");
    f.addEventListener("submit", (ev) => {
      ev.preventDefault();
      const body = { anthropic_model: f.anthropic_model.value };
      const key = f.anthropic_api_key.value.trim();
      if (key) body.anthropic_api_key = key;
      saveClaude(body, key ? "키와 모델을 저장했습니다. 연결 테스트로 확인해 보세요." : "모델을 저장했습니다.");
    });
    $("#claude-clear").addEventListener("click", () => {
      if (window.confirm("Claude API 키를 지울까요?")) saveClaude({ anthropic_api_key: "" }, "키를 지웠습니다.");
    });
    $("#claude-test").addEventListener("click", async (ev) => {
      const b = ev.currentTarget, ul = $("#steps-claude");
      b.disabled = true; ul.innerHTML = `<li class="muted">테스트 중…</li>`;
      try {
        const r = await api("/api/chat/test", { method: "POST" });
        ul.innerHTML = r.steps.map((s) => `<li class="${s.ok ? "ok" : "bad"}"><b>${esc(s.step)}</b> · ${esc(s.detail)}</li>`).join("");
      } catch (e) { ul.innerHTML = `<li class="bad">${esc(e.message)}</li>`; }
      finally { b.disabled = false; }
    });
  }

  // ---- 시작 -------------------------------------------------------------------
  mount();
  bindChat();
  bindSettings();
  document.addEventListener("msa:view", (ev) => {
    if (ev.detail === "chat") loadStatus().then(() => $("#ch-form textarea").focus()).catch((e) => showError(e));
    if (ev.detail === "settings") loadSettingsCard().catch(() => {});
  });
  loadStatus().catch(() => {});
  if (location.hash === "#chat") showView("chat");
  else if (location.hash === "#settings") loadSettingsCard().catch(() => {});
})();
