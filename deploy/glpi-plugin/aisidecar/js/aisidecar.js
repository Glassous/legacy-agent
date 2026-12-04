(function () {
  "use strict";

  const PROXY_BASE = "/plugins/aisidecar/front/proxy.php";

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function getTicketIdFromUrl() {
    const params = new URLSearchParams(window.location.search);
    const id = parseInt(params.get("id") || "0", 10);
    return Number.isFinite(id) && id > 0 ? id : 0;
  }

  function isTicketDetailPage() {
    return window.location.pathname.includes("/front/ticket.form.php") && getTicketIdFromUrl() > 0;
  }

  function isTicketCreatePage() {
    const p = window.location.pathname;
    return (
      p.includes("/front/helpdesk.public.php") ||
      (p.includes("/front/ticket.form.php") && getTicketIdFromUrl() === 0)
    );
  }

  async function postProxy(action, params, body) {
    const qs = new URLSearchParams({ action, ...params }).toString();
    const resp = await fetch(`${PROXY_BASE}?${qs}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: body ? JSON.stringify(body) : "{}",
    });
    return resp.json();
  }

  function renderTicketPanel(ticketId) {
    if (document.getElementById("aisidecar-workflow-panel")) return;

    const anchor =
      document.querySelector(".itil-object") ||
      document.querySelector("#page .card") ||
      document.querySelector("main") ||
      document.body;

    const panel = document.createElement("div");
    panel.id = "aisidecar-workflow-panel";
    panel.className = "aisidecar-panel";
    panel.innerHTML = `
      <div class="aisidecar-header">
        <div class="aisidecar-title">
          <span>🤖 AI Agent 旁路工作流引擎</span>
          <span class="aisidecar-badge">LangGraph Sidecar</span>
        </div>
        <div class="aisidecar-actions">
          <button type="button" class="aisidecar-btn" data-agent="triage">🔀 语义分诊</button>
          <button type="button" class="aisidecar-btn" data-agent="diagnose">🩺 排障诊断</button>
          <button type="button" class="aisidecar-btn" data-agent="compliance">🛡️ 合规预审</button>
          <button type="button" class="aisidecar-btn" data-agent="distill">📚 知识沉淀</button>
        </div>
      </div>
      <div id="aisidecar-hitl-zone"></div>
      <div id="aisidecar-trace-zone" class="aisidecar-trace">
        <div class="aisidecar-step text-muted">正在连接 Agent 实时事件流...</div>
      </div>
    `;
    anchor.prepend(panel);

    panel.querySelectorAll("button[data-agent]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const action = btn.getAttribute("data-agent");
        btn.disabled = true;
        try {
          await postProxy(action, { ticket_id: ticketId });
        } finally {
          setTimeout(() => { btn.disabled = false; }, 1200);
        }
      });
    });

    const traceZone = document.getElementById("aisidecar-trace-zone");
    const hitlZone = document.getElementById("aisidecar-hitl-zone");
    const events = [];

    function redraw() {
      if (events.length === 0) {
        traceZone.innerHTML = '<div class="aisidecar-step text-muted">尚无自动化轨迹，可点击上方按钮触发对应工作流 Agent。</div>';
      } else {
        traceZone.innerHTML = events
          .slice(-8)
          .map((ev) => {
            const icon = ev.status === "completed" ? "✅" : ev.status === "waiting_hitl" ? "⏸️" : ev.status === "error" ? "❌" : "⚙️";
            return `<div class="aisidecar-step">${icon} <strong>[${escapeHtml(ev.graph)}]</strong> ${escapeHtml(ev.message)}</div>`;
          })
          .join("");
        traceZone.scrollTop = traceZone.scrollHeight;
      }
    }

    function renderHitl(pendingList) {
      if (!pendingList || pendingList.length === 0) {
        hitlZone.innerHTML = "";
        return;
      }
      hitlZone.innerHTML = pendingList
        .map((item) => {
          const graph = escapeHtml(item.graph);
          const tid = escapeHtml(item.thread_id);
          return `
            <div class="aisidecar-hitl-card" data-thread="${tid}" data-graph="${graph}">
              <div class="aisidecar-hitl-title">${escapeHtml(item.title || "等待人工确认 (HITL)")}</div>
              <div>${escapeHtml(item.summary || item.rationale || "")}</div>
              <div class="aisidecar-hitl-actions">
                <button type="button" class="aisidecar-btn aisidecar-btn-primary" data-decision="approve">✅ 批准执行</button>
                <button type="button" class="aisidecar-btn aisidecar-btn-danger" data-decision="reject">❌ 驳回</button>
              </div>
            </div>
          `;
        })
        .join("");

      hitlZone.querySelectorAll(".aisidecar-hitl-card button[data-decision]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const card = btn.closest(".aisidecar-hitl-card");
          const threadId = card.getAttribute("data-thread");
          const graph = card.getAttribute("data-graph");
          const decision = btn.getAttribute("data-decision");
          btn.disabled = true;
          const payload =
            graph === "compliance"
              ? { decision }
              : { approved: decision === "approve" };
          await postProxy("resume", { thread_id: threadId }, { graph, payload });
          setTimeout(() => window.location.reload(), 600);
        });
      });
    }

    const es = new EventSource(`${PROXY_BASE}?action=stream&ticket_id=${ticketId}`);
    es.addEventListener("snapshot", (e) => {
      const snap = JSON.parse(e.data);
      events.length = 0;
      (snap.events || []).forEach((ev) => events.push(ev));
      redraw();
      renderHitl(snap.pending_hitl || []);
    });
    es.addEventListener("agent_event", (e) => {
      const ev = JSON.parse(e.data);
      events.push(ev);
      redraw();
      if (ev.status === "waiting_hitl" || ev.status === "completed") {
        fetch(`${PROXY_BASE}?action=state&ticket_id=${ticketId}`)
          .then((r) => r.json())
          .then((st) => renderHitl(st.pending_hitl || []))
          .catch(() => {});
      }
    });
  }

  function renderPreflightPanel() {
    if (document.getElementById("aisidecar-preflight-panel")) return;
    const form = document.querySelector("form[name='helpdeskform'], form[action*='ticket.form.php']");
    if (!form) return;

    const panel = document.createElement("div");
    panel.id = "aisidecar-preflight-panel";
    panel.className = "aisidecar-panel";
    panel.innerHTML = `
      <div class="aisidecar-header">
        <div class="aisidecar-title">
          <span>✨ AI 自愈防重前置拦截 Agent</span>
          <span class="aisidecar-badge">Pre-Flight</span>
        </div>
        <button type="button" id="aisidecar-preflight-btn" class="aisidecar-btn aisidecar-btn-primary">先做自愈预检</button>
      </div>
      <div id="aisidecar-preflight-result" class="text-muted">填写标题或描述后点击“先做自愈预检”，可快速匹配 SOP 自愈步骤，减少等待。</div>
    `;
    form.parentNode.insertBefore(panel, form);

    document.getElementById("aisidecar-preflight-btn").addEventListener("click", async () => {
      const titleInput = form.querySelector("input[name='name']");
      const contentInput = form.querySelector("textarea[name='content']");
      const title = titleInput ? titleInput.value : "";
      const content = contentInput ? contentInput.value : "";
      const box = document.getElementById("aisidecar-preflight-result");
      box.innerHTML = "⚙️ 正在检索 SOP 与历史相似已解决工单...";

      const res = await postProxy("preflight", {}, { title, content });
      const steps = (res.self_heal_steps || [])
        .map((s) => `<li>${escapeHtml(s)}</li>`)
        .join("");
      box.innerHTML = `
        <div><strong>${escapeHtml(res.summary || "")}</strong></div>
        ${steps ? `<ol style="margin:6px 0 6px 18px;">${steps}</ol>` : ""}
      `;
    });
  }

  function renderChatEntry() {
    if (document.getElementById("aisidecar-chat-toggle")) return;

    const ticketId = isTicketDetailPage() ? getTicketIdFromUrl() : 0;

    const toggle = document.createElement("button");
    toggle.id = "aisidecar-chat-toggle";
    toggle.type = "button";
    toggle.className = "aisidecar-chat-toggle";
    toggle.textContent = "💬 AI 助手";
    document.body.appendChild(toggle);

    const panel = document.createElement("div");
    panel.id = "aisidecar-chat-panel";
    panel.className = "aisidecar-chat-panel hidden";
    panel.innerHTML = `
      <div class="aisidecar-chat-header">
        <div>
          <div class="aisidecar-chat-title">🤖 AI 助手（受权限约束）</div>
          <div id="aisidecar-chat-identity" class="aisidecar-chat-identity">正在读取身份与权限...</div>
        </div>
        <button type="button" id="aisidecar-chat-close" class="aisidecar-btn">✕</button>
      </div>
      <div id="aisidecar-chat-messages" class="aisidecar-chat-messages">
        <div class="aisidecar-chat-msg assistant">
          你好！我可以帮你查询工单、检索 SOP、解释合规策略，并在你确认后执行受权限允许的操作。
          ${ticketId ? `当前工单 #${ticketId}。` : ""}
        </div>
      </div>
      <div id="aisidecar-chat-actions"></div>
      <div class="aisidecar-chat-input-row">
        <input type="text" id="aisidecar-chat-input" class="aisidecar-chat-input" placeholder="输入问题，例如：这个工单该谁处理？" />
        <button type="button" id="aisidecar-chat-send" class="aisidecar-btn aisidecar-btn-primary">发送</button>
      </div>
    `;
    document.body.appendChild(panel);

    const msgBox = document.getElementById("aisidecar-chat-messages");
    const actionBox = document.getElementById("aisidecar-chat-actions");
    const input = document.getElementById("aisidecar-chat-input");
    const sendBtn = document.getElementById("aisidecar-chat-send");

    function appendMsg(role, text) {
      const div = document.createElement("div");
      div.className = "aisidecar-chat-msg " + role;
      div.innerHTML = escapeHtml(text).replace(/\n/g, "<br>");
      msgBox.appendChild(div);
      msgBox.scrollTop = msgBox.scrollHeight;
      return div;
    }

    function renderPendingActions(actions) {
      actionBox.innerHTML = "";
      (actions || []).forEach((action) => {
        const card = document.createElement("div");
        card.className = "aisidecar-hitl-card";
        card.innerHTML = `
          <div class="aisidecar-hitl-title">⚠️ 待你确认的操作</div>
          <div>${escapeHtml(action.summary || "")}</div>
          <div class="aisidecar-hitl-actions">
            <button type="button" class="aisidecar-btn aisidecar-btn-primary" data-act="confirm">✅ 确认执行</button>
            <button type="button" class="aisidecar-btn aisidecar-btn-danger" data-act="reject">✖ 取消</button>
          </div>
        `;
        card.querySelectorAll("button[data-act]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            const act = btn.getAttribute("data-act");
            btn.disabled = true;
            const res = await postProxy(
              act === "confirm" ? "chat_confirm" : "chat_reject",
              { action_id: action.action_id },
              {}
            );
            card.remove();
            if (res && res.detail) {
              appendMsg("assistant", "⛔ " + res.detail);
            } else if (act === "confirm") {
              appendMsg("assistant", "✅ 已执行：" + JSON.stringify(res.result || res));
            } else {
              appendMsg("assistant", "已取消该操作。");
            }
          });
        });
        actionBox.appendChild(card);
      });
    }

    async function send() {
      const message = (input.value || "").trim();
      if (!message) return;
      input.value = "";
      appendMsg("user", message);
      sendBtn.disabled = true;
      const pending = appendMsg("assistant", "⚙️ 正在思考并按你的权限检索...");
      try {
        const res = await postProxy("chat", ticketId ? { ticket_id: ticketId } : {}, {
          message,
          ticket_id: ticketId || null,
        });
        pending.remove();
        if (res && res.detail) {
          appendMsg("assistant", "⛔ " + res.detail);
        } else {
          appendMsg("assistant", (res && res.answer) || "（无回答）");
          const tools = (res && res.tool_calls) || [];
          if (tools.length) {
            appendMsg(
              "meta",
              "已调用工具：" + tools.map((t) => t.name + (t.result && t.result.denied ? "（被拒绝）" : "")).join("、")
            );
          }
          renderPendingActions((res && res.pending_actions) || []);
        }
      } catch (err) {
        pending.remove();
        appendMsg("assistant", "⚠️ 请求失败：" + err);
      } finally {
        sendBtn.disabled = false;
        input.focus();
      }
    }

    toggle.addEventListener("click", async () => {
      panel.classList.toggle("hidden");
      if (!panel.classList.contains("hidden")) {
        input.focus();
        const who = await postProxy("whoami", {}, null);
        const box = document.getElementById("aisidecar-chat-identity");
        if (who && who.detail) {
          box.textContent = "⚠️ " + who.detail;
        } else if (who) {
          box.textContent = `${who.realname || who.name} · ${who.profile} · 角色 ${who.role}`;
        }
      }
    });
    document.getElementById("aisidecar-chat-close").addEventListener("click", () => {
      panel.classList.add("hidden");
    });
    sendBtn.addEventListener("click", send);
    input.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") {
        ev.preventDefault();
        send();
      }
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    if (isTicketDetailPage()) {
      renderTicketPanel(getTicketIdFromUrl());
    } else if (isTicketCreatePage()) {
      renderPreflightPanel();
    }
    renderChatEntry();
  });
})();
