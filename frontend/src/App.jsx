import { useEffect, useMemo, useState } from 'react';
import OutputBlock, { normalizeRole } from './components/OutputBlock';

function formatDate(value) {
  if (!value) return '-';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString();
}

function StatusChip({ code }) {
  const ok = code === 0;
  return (
    <span
      className={`rounded-full border px-2.5 py-1 text-xs font-semibold ${ok ? 'border-emerald-300 text-emerald-700' : 'border-rose-300 text-rose-700'}`}
    >
      {ok ? 'codex ok' : `codex rc=${code}`}
    </span>
  );
}

function roundMessages(item) {
  const judgeUserPrompt = (
    item?.judge_user_prompt
    || item?.judge_decision?.user_prompt
    || item?.judge_decision?.prompt
    || ''
  ).trim();

  if (Array.isArray(item.messages) && item.messages.length > 0) {
    const messages = [...item.messages];
    if (judgeUserPrompt && !messages.some((msg) => (msg?.role || '').toLowerCase().trim() === 'judge')) {
      messages.push({ role: 'judge', content: judgeUserPrompt });
    }
    return messages;
  }

  const codexContent = item.codex_final_message || item.codex_stderr_tail || '[empty]';
  const messages = [
    { role: 'user', content: item.task || '' },
    { role: 'main agent', content: codexContent },
    { role: 'main agent', content: JSON.stringify(item.judge_decision ?? {}, null, 2) },
  ];
  if (judgeUserPrompt) {
    messages.push({ role: 'judge', content: judgeUserPrompt });
  }
  return messages;
}

function filterRoundMessagesByLoop(item, loopMode) {
  const messages = roundMessages(item);
  if (loopMode === 'subagent') {
    const filtered = messages.filter((msg) => normalizeRole(msg.role) !== 'mainagent');
    return filtered.length > 0 ? filtered : messages;
  }
  if (loopMode === 'mainagent') {
    const filtered = messages.filter((msg) => normalizeRole(msg.role) !== 'subagent');
    return filtered.length > 0 ? filtered : messages;
  }
  return messages;
}

function roundsFromSessionEntries(entries) {
  if (!Array.isArray(entries)) return [];
  const rounds = [];
  let fallbackRound = 1;
  for (const entry of entries) {
    if (!entry || entry.role !== 'subagent') continue;
    const state = entry.system_state;
    if (!state || state.phase !== 'subagent_message') continue;
    const round = Number.isInteger(state.round) ? state.round : fallbackRound;
    const nested = Array.isArray(entry.nested_dialogues) ? entry.nested_dialogues : [];
    const messages = nested
      .filter((msg) => msg && typeof msg.role === 'string' && typeof msg.content === 'string')
      .map((msg) => ({
        role: msg.role,
        content: msg.content,
        ...(typeof msg.timestamp === 'string' && msg.timestamp.trim() ? { timestamp: msg.timestamp } : {}),
      }));
    rounds.push({
      round,
      codex_returncode: Number.isInteger(state.codex_returncode) ? state.codex_returncode : null,
      messages,
      task: messages[0]?.content || '',
      judge_decision: {},
      judge_user_prompt: '',
      codex_final_message: entry.content || '',
      codex_stderr_tail: typeof state.stderr_tail === 'string' ? state.stderr_tail : '',
    });
    fallbackRound = round + 1;
  }
  return rounds;
}

function App() {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [loopMode, setLoopMode] = useState('mainagent');
  const rounds = useMemo(() => roundsFromSessionEntries(data?.session?.entries ?? []), [data]);

  useEffect(() => {
    let canceled = false;
    async function load() {
      try {
        const resp = await fetch('/api/conversation');
        if (!resp.ok) {
          throw new Error(`Failed to load conversation: ${resp.status}`);
        }
        const payload = await resp.json();
        if (!canceled) {
          setData(payload);
        }
      } catch (err) {
        if (!canceled) {
          setError(err instanceof Error ? err.message : String(err));
        }
      }
    }
    load();
    return () => {
      canceled = true;
    };
  }, []);

  function toggleLoopMode() {
    setLoopMode((prev) => (prev === 'subagent' ? 'mainagent' : 'subagent'));
  }

  useEffect(() => {
    function onKeyDown(event) {
      if (event.key !== 'Control') return;
      toggleLoopMode();
    }
    window.addEventListener('keydown', onKeyDown);
    return () => {
      window.removeEventListener('keydown', onKeyDown);
    };
  }, []);

  const loopLabel = loopMode === 'subagent' ? 'subagent loop' : 'mainagent loop';
  const repoPath = data?.repo_path ?? '-';
  const createdAt = data?.created_at;
  const goal = data?.goal ?? '-';
  const statusText = error ? error : data?.status ?? '-';
  const codexSessionId = data?.codex_session_id ?? data?.session?.session_id ?? data?.session?.id ?? '-';
  const slaSessionId = data?.sla_session_id ?? '-';

  return (
    <div className="min-h-dvh bg-shell-bg text-slate-900">
      <header className="sticky top-0 z-10 border-b border-shell-line/70 bg-shell-panel/95 px-4 py-3 backdrop-blur-sm">
        <div className="mx-auto max-w-5xl">
          <div className="flex items-start justify-between gap-3">
            <h1 className="text-xl font-semibold sm:text-2xl">Codex Loop Conversation Viewer</h1>
          </div>
          <div className="mt-3 grid gap-2 sm:grid-cols-5">
            <p className="rounded-lg border border-shell-line bg-shell-panel px-3 py-2 text-sm">
              <span className="block text-xs uppercase tracking-wide text-slate-500">Repo</span>
              {repoPath}
            </p>
            <p className="rounded-lg border border-shell-line bg-shell-panel px-3 py-2 text-sm">
              <span className="block text-xs uppercase tracking-wide text-slate-500">Created</span>
              {formatDate(createdAt)}
            </p>
            <p className="rounded-lg border border-shell-line bg-shell-panel px-3 py-2 text-sm">
              <span className="block text-xs uppercase tracking-wide text-slate-500">Status</span>
              {statusText}
            </p>
            <p className="rounded-lg border border-shell-line bg-shell-panel px-3 py-2 text-sm">
              <span className="block text-xs uppercase tracking-wide text-slate-500">Codex Session</span>
              <span className="break-all font-mono text-xs">{codexSessionId || '-'}</span>
            </p>
            <p className="rounded-lg border border-shell-line bg-shell-panel px-3 py-2 text-sm">
              <span className="block text-xs uppercase tracking-wide text-slate-500">SLA Session</span>
              <span className="break-all font-mono text-xs">{slaSessionId || '-'}</span>
            </p>
          </div>
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <p className="text-sm font-semibold text-slate-700">Current: {loopLabel}</p>
            <button
              type="button"
              className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm font-semibold text-slate-800 transition-colors hover:bg-amber-100"
              onClick={toggleLoopMode}
            >
              Switch Loop
            </button>
          </div>
          <p className="mt-2 text-sm text-slate-500">Press Ctrl to switch subagent/mainagent loop.</p>
        </div>
      </header>

      <main className="mx-auto max-w-5xl px-3 py-4 sm:px-4">
        <section className="mb-3 rounded-xl border border-shell-line bg-shell-panel p-4 shadow-sm">
          <h2 className="mb-2 text-lg font-semibold">Goal</h2>
          <pre className="whitespace-pre-wrap break-words rounded-lg border border-shell-line bg-shell-pre p-2.5 text-sm leading-6">
            {goal}
          </pre>
        </section>

        {rounds.map((item) => (
          <article
            className="mb-3 rounded-xl border border-shell-line bg-shell-panel p-4 shadow-sm"
            key={item.round}
          >
            <div className="mb-2 flex flex-wrap items-start justify-between gap-2">
              <h2 className="text-lg font-semibold">Round {item.round}</h2>
              <StatusChip code={item.codex_returncode} />
            </div>
            <div className="grid gap-3">
              {filterRoundMessagesByLoop(item, loopMode).map((msg, idx) => (
                <OutputBlock message={msg} key={`${item.round}-${idx}`} />
              ))}
            </div>
          </article>
        ))}

        <footer className="pt-2 text-center text-xs text-slate-500">Total rounds: {rounds.length}</footer>
      </main>
    </div>
  );
}

export default App;
