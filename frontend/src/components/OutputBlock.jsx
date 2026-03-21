function classifyRole(role) {
  const value = (role || '').toLowerCase().trim();
  if (value === 'user') return 'user';
  if (value === 'agent' || value === 'main agent' || value === 'mainagent' || value === 'main') return 'main';
  if (value === 'judge') return 'judge';
  if (value === 'subagent' || value === 'codex' || value === 'assistant') return 'codex';
  return 'other';
}

function roleLabel(roleKey, fallbackRole) {
  if (roleKey === 'user') return 'USER';
  if (roleKey === 'main') return 'MAIN';
  if (roleKey === 'judge') return 'JUDGE';
  if (roleKey === 'codex') return 'CODEX';
  return (fallbackRole || 'UNKNOWN').toUpperCase();
}

function formatTime(value) {
  if (!value) return '';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleTimeString();
}

const ROLE_CLASSES = {
  user: {
    wrapper: 'border-role-user/60 bg-role-user-soft',
    tag: 'border-role-user/70 text-role-user',
  },
  main: {
    wrapper: 'border-role-main/60 bg-role-main-soft',
    tag: 'border-role-main/70 text-role-main',
  },
  codex: {
    wrapper: 'border-role-codex/60 bg-role-codex-soft',
    tag: 'border-role-codex/70 text-role-codex',
  },
  judge: {
    wrapper: 'border-amber-400/60 bg-amber-50',
    tag: 'border-amber-500/70 text-amber-800',
  },
  other: {
    wrapper: 'border-slate-500/50 bg-slate-50',
    tag: 'border-slate-500/60 text-slate-700',
  },
};

export function normalizeRole(role) {
  const value = classifyRole(role);
  if (value === 'main') return 'mainagent';
  if (value === 'codex') return 'subagent';
  if (value === 'user') return 'user';
  return '';
}

export default function OutputBlock({ message }) {
  const roleType = classifyRole(message.role);
  const roleStyle = ROLE_CLASSES[roleType];
  const timestamp = formatTime(message.timestamp || message.time || message.created_at);

  return (
    <section className={`rounded-xl border border-l-4 p-3 ${roleStyle.wrapper}`}>
      <header className="mb-2 flex items-center justify-between gap-2">
        <span
          className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-[11px] font-semibold tracking-wide ${roleStyle.tag}`}
        >
          {roleLabel(roleType, message.role)}
        </span>
        {timestamp ? (
          <time className="shrink-0 text-xs text-slate-500">{timestamp}</time>
        ) : null}
      </header>
      <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-slate-200 bg-slate-50 p-2.5 text-sm leading-6 text-slate-800">
        {message.content || '[empty]'}
      </pre>
    </section>
  );
}
