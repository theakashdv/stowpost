import { FitAddon } from '@xterm/addon-fit';
import { Terminal } from '@xterm/xterm';
import '@xterm/xterm/css/xterm.css';
import { Plus, Trash2, X } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { apiFetch, getErrorMessage } from '../api';

interface TerminalTab {
  id: string;
  title: string;
  logLines: string[];
}

const SUGGESTIONS = [
  'help',
  'stowpost status',
  'stowpost doctor',
  'stowpost storage list',
  'stowpost provider health',
  'stowpost bucket list',
  'stowpost files list',
  'stowpost jobs list',
  'stowpost site list',
  'stowpost backup list',
];

function XtermTabInstance({
  tabId,
  onAppendLog,
}: {
  tabId: string;
  onAppendLog: (tabId: string, line: string) => void;
}) {
  const hostRef = useRef<HTMLDivElement>(null);
  const termRef = useRef<Terminal | null>(null);
  const fitRef = useRef<FitAddon | null>(null);
  const lineBufRef = useRef('');
  const historyRef = useRef<string[]>([]);
  const histIdxRef = useRef(0);

  useEffect(() => {
    const el = hostRef.current;
    if (!el) return;

    const term = new Terminal({
      cursorBlink: true,
      fontFamily: '"IBM Plex Mono", ui-monospace, Menlo, Consolas, monospace',
      fontSize: 12,
      scrollback: 1000,
      theme: {
        background: '#111315',
        foreground: '#E9EDF1',
        cursor: '#7195FF',
      },
    });
    const fit = new FitAddon();
    term.loadAddon(fit);
    term.open(el);
    fit.fit();
    termRef.current = term;
    fitRef.current = fit;

    const prompt = () => term.write('\r\n\x1b[34mstowpost>\x1b[0m ');
    term.writeln('STOWPOST Virtual Terminal — authorized application commands only.');
    term.write('\x1b[34mstowpost>\x1b[0m ');

    const runCommand = async (raw: string) => {
      const cmd = raw.trim();
      if (!cmd) {
        prompt();
        return;
      }
      if (cmd === 'clear') {
        term.clear();
        term.write('\x1b[34mstowpost>\x1b[0m ');
        return;
      }
      historyRef.current = [...historyRef.current.slice(-99), cmd];
      histIdxRef.current = historyRef.current.length;
      onAppendLog(tabId, `$ ${cmd}`);

      try {
        const res = await apiFetch<{ exit_code: number; output: string }>('/v1/terminal/execute', {
          method: 'POST',
          body: JSON.stringify({ command: cmd }),
        });
        const formatted = (res.output || '').replace(/\r?\n/g, '\r\n');
        if (formatted) {
          term.write('\r\n' + formatted);
          onAppendLog(tabId, res.output);
        }
        if (res.exit_code !== 0) {
          term.write(`\r\n\x1b[31m[exit ${res.exit_code}]\x1b[0m`);
        }
      } catch (err) {
        const msg = getErrorMessage(err);
        term.write(`\r\n\x1b[31mError: ${msg}\x1b[0m`);
        onAppendLog(tabId, `ERROR: ${msg}`);
      }
      prompt();
    };

    const disp = term.onData((data) => {
      if (data === '\r') {
        const current = lineBufRef.current;
        lineBufRef.current = '';
        void runCommand(current);
      } else if (data === '\x7f') {
        if (lineBufRef.current.length > 0) {
          lineBufRef.current = lineBufRef.current.slice(0, -1);
          term.write('\b \b');
        }
      } else if (data === '\x1b[A') {
        if (histIdxRef.current > 0) {
          histIdxRef.current -= 1;
          const prev = historyRef.current[histIdxRef.current] || '';
          while (lineBufRef.current.length > 0) {
            lineBufRef.current = lineBufRef.current.slice(0, -1);
            term.write('\b \b');
          }
          lineBufRef.current = prev;
          term.write(prev);
        }
      } else if (data === '\t') {
        const prefix = lineBufRef.current.trim();
        const match = SUGGESTIONS.find((s) => s.startsWith(prefix));
        if (match && match.length > lineBufRef.current.length) {
          const rest = match.slice(lineBufRef.current.length);
          lineBufRef.current = match;
          term.write(rest);
        }
      } else if (data >= ' ') {
        lineBufRef.current += data;
        term.write(data);
      }
    });

    const ro = new ResizeObserver(() => {
      try {
        fit.fit();
      } catch {
        // ignore layout transition size 0
      }
    });
    ro.observe(el);

    return () => {
      ro.disconnect();
      disp.dispose();
      term.dispose();
    };
  }, [tabId, onAppendLog]);

  return <div ref={hostRef} style={{ width: '100%', height: 260, borderRadius: 4, overflow: 'hidden' }} />;
}

export function TerminalApp({ onStatus }: { onStatus: (msg: string, isError?: boolean) => void }) {
  const [tabs, setTabs] = useState<TerminalTab[]>([{ id: 'term-1', title: 'Session 1', logLines: [] }]);
  const [activeTabId, setActiveTabId] = useState('term-1');
  const [quickCmd, setQuickCmd] = useState('stowpost status');
  const [quickOutput, setQuickOutput] = useState('');

  const appendLog = (tabId: string, line: string) => {
    setTabs((prev) =>
      prev.map((t) =>
        t.id === tabId ? { ...t, logLines: [...t.logLines.slice(-199), line] } : t
      )
    );
  };

  const activeTab = tabs.find((t) => t.id === activeTabId) ?? tabs[0];

  const runQuick = async (cmd: string) => {
    try {
      const res = await apiFetch<{ exit_code: number; output: string }>('/v1/terminal/execute', {
        method: 'POST',
        body: JSON.stringify({ command: cmd }),
      });
      setQuickOutput(res.output || '(empty response)');
      appendLog(activeTab.id, `$ ${cmd}\n${res.output}`);
    } catch (err) {
      onStatus(getErrorMessage(err), true);
    }
  };

  return (
    <div style={{ display: 'grid', gap: 8 }}>
      <div className="tab-strip">
        {tabs.map((t) => (
          <div key={t.id} style={{ display: 'inline-flex', alignItems: 'center' }}>
            <button
              type="button"
              className={`tab-pill ${t.id === activeTab.id ? 'tab-pill-active' : ''}`}
              onClick={() => setActiveTabId(t.id)}
            >
              {t.title}
            </button>
            {tabs.length > 1 && (
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => {
                  const rest = tabs.filter((x) => x.id !== t.id);
                  setTabs(rest);
                  if (activeTabId === t.id && rest.length) setActiveTabId(rest[0].id);
                }}
                aria-label={`Close ${t.title}`}
              >
                <X size={10} />
              </button>
            )}
          </div>
        ))}
        <button
          type="button"
          className="btn btn-sm"
          onClick={() => {
            const id = `term-${Date.now().toString(36)}`;
            setTabs([...tabs, { id, title: `Session ${tabs.length + 1}`, logLines: [] }]);
            setActiveTabId(id);
          }}
        >
          <Plus size={11} /> Tab
        </button>
        <button
          type="button"
          className="btn btn-sm"
          style={{ marginLeft: 'auto' }}
          onClick={() => setTabs((prev) => prev.map((t) => (t.id === activeTab.id ? { ...t, logLines: [] } : t)))}
        >
          <Trash2 size={11} /> Clear Log
        </button>
      </div>

      <XtermTabInstance key={activeTab.id} tabId={activeTab.id} onAppendLog={appendLog} />

      <form
        onSubmit={(e) => {
          e.preventDefault();
          void runQuick(quickCmd);
        }}
        style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}
      >
        <input
          className="input mono"
          style={{ flex: 1 }}
          value={quickCmd}
          onChange={(e) => setQuickCmd(e.target.value)}
          placeholder="Run command (e.g. stowpost doctor)"
          aria-label="Command runner input"
        />
        <button type="submit" className="btn btn-primary btn-sm">Execute</button>
        <button type="button" className="btn btn-sm" onClick={() => void runQuick('stowpost doctor')}>Doctor</button>
        <button type="button" className="btn btn-sm" onClick={() => void runQuick('stowpost usage')}>Usage</button>
      </form>

      {quickOutput && (
        <pre className="panel mono" style={{ marginBottom: 0, maxHeight: 160, overflow: 'auto', fontSize: 11 }}>
          {quickOutput}
        </pre>
      )}
    </div>
  );
}
