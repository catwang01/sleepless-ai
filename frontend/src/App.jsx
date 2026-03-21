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

function App() {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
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

  return (
    <div className="page">
      <header className="top">
        <h1>Codex Loop Conversation Viewer</h1>
        <p>
          {error
            ? error
            : `Repo: ${data?.repo_path ?? '-'} | Created: ${formatDate(data?.created_at)} | Status: ${
                data?.status ?? '-'
              }`}
        </p>
      </header>

      <main className="container">
        <section className="card">
          <h2>Goal</h2>
          <pre>{data?.goal ?? '-'}</pre>
        </section>

        {rounds.map((item) => {
          const codexContent = item.codex_final_message || item.codex_stderr_tail || '[empty]';
          return (
            <article className="card" key={item.round}>
              <div className="row">
                <h2>Round {item.round}</h2>
                <StatusChip code={item.codex_returncode} />
              </div>

              <h3>Task</h3>
              <pre>{item.task}</pre>

              <h3>Codex Output</h3>
              <pre>{codexContent}</pre>

              <details>
                <summary>Judge Decision</summary>
                <pre>{JSON.stringify(item.judge_decision ?? {}, null, 2)}</pre>
              </details>
            </article>
          );
        })}

        <footer>Total rounds: {rounds.length}</footer>
      </main>
    </div>
  );
}

export default App;
