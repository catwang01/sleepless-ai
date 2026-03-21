import { useEffect, useMemo, useState } from 'react';

function formatDate(value) {
  if (!value) return '-';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString();
}

function StatusChip({ code }) {
  const ok = code === 0;
  return <span className={`chip ${ok ? 'ok' : 'err'}`}>{ok ? 'codex ok' : `codex rc=${code}`}</span>;
}

function classifyRole(role) {
  const value = (role || '').toLowerCase().trim();
  if (value === 'user') return 'user';
  if (value === 'agent' || value === 'main agent' || value === 'mainagent' || value === 'main') return 'main';
  if (value === 'subagent' || value === 'codex' || value === 'assistant') return 'codex';
  return 'other';
}

function roleLabel(roleKey, fallbackRole) {
  if (roleKey === 'user') return 'USER';
  if (roleKey === 'main') return 'MAIN';
  if (roleKey === 'codex') return 'CODEX';
  return (fallbackRole || 'UNKNOWN').toUpperCase();
}

function formatTime(value) {
  if (!value) return '';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleTimeString();
}

function roundMessages(item) {
  if (Array.isArray(item.messages) && item.messages.length > 0) {
    return item.messages;
  }
  const codexContent = item.codex_final_message || item.codex_stderr_tail || '[empty]';
  return [
    { role: 'user', content: item.task || '' },
    { role: 'main agent', content: codexContent },
    { role: 'main agent', content: JSON.stringify(item.judge_decision ?? {}, null, 2) },
  ];
}

function normalizeRole(role) {
  const value = classifyRole(role);
  if (value === 'main') return 'mainagent';
  if (value === 'codex') return 'subagent';
  if (value === 'user') return 'user';
  return '';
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

function App() {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [loopMode, setLoopMode] = useState('mainagent');
  const rounds = useMemo(() => data?.rounds ?? [], [data]);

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
  const statusText = error ? error : data?.status ?? '-';

  function MessageBlock({ msg }) {
    const roleType = classifyRole(msg.role);
    const timestamp = formatTime(msg.timestamp || msg.time || msg.created_at);
    return (
      <section className={`message-block role-${roleType}`}>
        <header className="message-head">
          <span className="role-tag">{roleLabel(roleType, msg.role)}</span>
          {timestamp ? <time className="message-time">{timestamp}</time> : null}
        </header>
        <div className="message-content">
          <pre>{msg.content || '[empty]'}</pre>
        </div>
      </section>
    );
  }

  return (
    <div className="page">
      <header className="top">
        <div className="top-inner">
          <div className="top-title-row">
            <h1>Codex Loop Conversation Viewer</h1>
          </div>
          <div className="meta-grid">
            <p>
              <span>Repo</span>
              {data?.repo_path ?? '-'}
            </p>
            <p>
              <span>Created</span>
              {formatDate(data?.created_at)}
            </p>
            <p>
              <span>Status</span>
              {statusText}
            </p>
          </div>
          <div className="toolbar">
            <p className="loop-indicator">Current: {loopLabel}</p>
            <button type="button" className="toggle-loop" onClick={toggleLoopMode}>
              Switch Loop
            </button>
          </div>
          <p className="hint">Press Ctrl to switch subagent/mainagent loop.</p>
        </div>
      </header>

      <main className="container">
        <section className="card">
          <h2>Goal</h2>
          <pre>{data?.goal ?? '-'}</pre>
        </section>

        {rounds.map((item) => (
          <article className="card" key={item.round}>
            <div className="row">
              <h2>Round {item.round}</h2>
              <StatusChip code={item.codex_returncode} />
            </div>

            {filterRoundMessagesByLoop(item, loopMode).map((msg, idx) => (
              <MessageBlock msg={msg} key={`${item.round}-${idx}`} />
            ))}
          </article>
        ))}

        <footer>Total rounds: {rounds.length}</footer>
      </main>
    </div>
  );
}

export default App;
