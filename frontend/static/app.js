// AI Ops Copilot — frontend logic
const API = '';
let currentEventSource = null;
let statsTokens = 0, statsCalls = 0, statsErrors = 0, statsTasks = 0;

// ── Init ──────────────────────────────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', () => {
  loadHealth();
  loadTasks();
  loadMemory();
  setInterval(loadTasks, 10000);
  setInterval(loadMemory, 15000);
});

async function loadHealth() {
  try {
    const r = await fetch(`${API}/api/health`);
    const d = await r.json();
    document.getElementById('model-badge').textContent = d.model || 'unknown';
    document.getElementById('tools-count').textContent = `${d.tools_loaded} tools loaded`;
    loadTools();
  } catch (e) {
    document.getElementById('model-badge').textContent = 'offline';
  }
}

async function loadTools() {
  try {
    const r = await fetch(`${API}/api/tools`);
    const d = await r.json();
    const el = document.getElementById('tools-list');
    el.innerHTML = d.tools.map(t => `<span class="tool-tag">${t}</span>`).join('');
  } catch (e) {}
}

// ── Task submission ───────────────────────────────────────────────────────────
async function submitTask() {
  const task = document.getElementById('task-input').value.trim();
  if (!task) return;
  const permission = document.getElementById('permission-select').value;

  document.getElementById('status-dot').classList.add('busy');

  try {
    const r = await fetch(`${API}/api/task`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ task, permission }),
    });
    const d = await r.json();
    appendEvent({ type: 'start', task_id: d.task_id, task });
    streamTask(d.task_id, d.stream_url);
    statsTasks++;
    updateStats();
  } catch (e) {
    appendEvent({ type: 'error', message: String(e) });
    document.getElementById('status-dot').classList.remove('busy');
  }
}

function streamTask(taskId, streamUrl) {
  if (currentEventSource) currentEventSource.close();

  currentEventSource = new EventSource(`${API}${streamUrl}`);

  currentEventSource.onmessage = (e) => {
    const event = JSON.parse(e.data);
    appendEvent(event);

    if (event.type === 'tool_call') { statsCalls++; updateStats(); }
    if (event.type === 'tool_error') { statsErrors++; updateStats(); }
    if (event.type === 'done') {
      const t = event.summary?.total_tokens || 0;
      statsTokens += t;
      updateStats();
    }
    if (['done', 'error', 'loop_stop'].includes(event.type)) {
      currentEventSource.close();
      document.getElementById('status-dot').classList.remove('busy');
      loadTasks();
      loadMemory();
    }
  };

  currentEventSource.onerror = () => {
    document.getElementById('status-dot').classList.remove('busy');
    currentEventSource.close();
  };
}

// ── Event rendering ────────────────────────────────────────────────────────────
function appendEvent(event) {
  const stream = document.getElementById('stream');
  const div = document.createElement('div');
  div.className = `event ${event.type}`;

  const typeLabel = event.type.replace(/_/g, ' ').toUpperCase();
  let body = '';

  switch (event.type) {
    case 'start':
      body = `<strong>${esc(event.task)}</strong> <span style="color:var(--muted);font-size:11px">${event.task_id}</span>`;
      break;
    case 'reasoning':
      body = `<span style="color:var(--muted)">Step ${event.step}</span><br><pre>${esc(event.content)}</pre>`;
      break;
    case 'tool_call':
      body = `<strong style="color:var(--yellow)">${esc(event.tool)}</strong><br><pre>${esc(JSON.stringify(event.arguments, null, 2))}</pre>`;
      break;
    case 'tool_result':
      const res = Array.isArray(event.result) ? event.result.join('\n') : JSON.stringify(event.result);
      body = `<strong style="color:var(--green)">${esc(event.tool)}</strong> <span style="color:var(--muted)">${event.latency_ms}ms</span><br><pre>${esc(res.slice(0, 600))}${res.length > 600 ? '\n…' : ''}</pre>`;
      break;
    case 'tool_error':
      body = `<strong style="color:var(--red)">${esc(event.tool)}</strong><br><pre>${esc(event.error)}</pre>`;
      break;
    case 'blocked':
      body = `<strong style="color:var(--red)">${esc(event.tool)}</strong> — ${esc(event.reason)}`;
      break;
    case 'final':
      body = `<pre style="color:var(--green)">${esc(event.content)}</pre>`;
      break;
    case 'done':
      const s = event.summary || {};
      body = `Task complete · <span style="color:var(--accent)">${s.total_tokens||0} tokens</span> · ${s.tool_calls||0} tool calls · ${s.failures||0} failures`;
      break;
    case 'loop_stop':
      body = `<span style="color:var(--yellow)">${esc(event.reason)}</span>`;
      break;
    case 'error':
      body = `<pre style="color:var(--red)">${esc(event.message || JSON.stringify(event))}</pre>`;
      break;
    case 'duplicate_skipped':
      body = `<span style="color:var(--muted)">${esc(event.tool)} — ${esc(event.message)}</span>`;
      break;
    default:
      body = `<pre>${esc(JSON.stringify(event, null, 2))}</pre>`;
  }

  div.innerHTML = `<div class="event-type">${typeLabel}</div>${body}`;
  stream.appendChild(div);
  div.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}

function clearStream() {
  document.getElementById('stream').innerHTML = '';
}

// ── Sidebar loaders ───────────────────────────────────────────────────────────
async function loadTasks() {
  try {
    const r = await fetch(`${API}/api/tasks?limit=10`);
    const tasks = await r.json();
    const el = document.getElementById('tasks-list');
    if (!tasks.length) { el.innerHTML = '<span style="color:var(--muted)">No tasks yet</span>'; return; }
    el.innerHTML = tasks.map(t => `
      <div class="task-item">
        <div class="desc">${esc(t.description)}</div>
        <div class="meta">
          <span class="pill ${t.status}">${t.status}</span>
          ${t.iterations ? `${t.iterations} steps` : ''}
          ${t.token_count ? `· ${t.token_count} tokens` : ''}
        </div>
      </div>
    `).join('');
    statsTasks = tasks.length;
    updateStats();
  } catch (e) {}
}

async function loadMemory() {
  try {
    const r = await fetch(`${API}/api/memory?limit=20`);
    const items = await r.json();
    const el = document.getElementById('memory-list');
    if (!items.length) { el.innerHTML = '<span style="color:var(--muted)">Empty</span>'; return; }
    el.innerHTML = items.map(m => `
      <div class="memory-item">
        <div class="key">${esc(m.key)}</div>
        <div class="val">${esc(typeof m.value === 'string' ? m.value : JSON.stringify(m.value)).slice(0, 80)}</div>
      </div>
    `).join('');
  } catch (e) {}
}

function updateStats() {
  document.getElementById('stat-tasks').textContent = statsTasks;
  document.getElementById('stat-tokens').textContent = statsTokens > 1000 ? (statsTokens/1000).toFixed(1)+'k' : statsTokens;
  document.getElementById('stat-calls').textContent = statsCalls;
  document.getElementById('stat-errors').textContent = statsErrors;
}

function esc(s) {
  if (s == null) return '';
  return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

// Submit on Ctrl+Enter
document.addEventListener('keydown', (e) => {
  if (e.ctrlKey && e.key === 'Enter') submitTask();
});
