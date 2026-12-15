import {useLayoutEffect, useRef, useState, type ReactNode} from 'react';
import {AdminError} from '../api/adminHttp';
import {getMaskingSettings, saveMaskingSettings, type MaskingChange, type MaskingRule, type MaskingSettings} from '../api/gatewayMaskingSettings';
import {DataState, LoadingHint} from '../components/DataState';
import {useTelemetryReading} from '../features/TelemetryReading';
import type {FeaturePageProps} from '../shell/page';
import './gateway-masking-settings.css';

export function GatewayMaskingSettings(props: FeaturePageProps) {
  const {result, refresh} = useTelemetryReading(getMaskingSettings, props);
  const [failure, setFailure] = useState<number>();
  if (result.kind === 'loading') return <LoadingHint />;
  if (result.kind === 'forbidden' || failure === 403) return <DataState kind="forbidden" />;
  if (result.kind !== 'ready' || failure === 503) return <div className="v3-card v3-panel-content">
    <p role="alert">{failure === 503 ? '脱敏设置保存结果尚未确认，请重新读取后核对。' : '脱敏设置暂不可用'}</p>
    <button className="v3-btn" onClick={() => { setFailure(undefined); refresh(); }}>重新读取脱敏设置</button>
  </div>;
  return <SettingsEditor {...props} initial={result.data} failure={failure} report={status => {
    setFailure(status);
    if (status === 409) refresh();
  }} />;
}

type Save = (change: MaskingChange) => Promise<boolean>;
function SettingsEditor({initial, csrf, signal, expire, failure, report}: FeaturePageProps & {
  initial: MaskingSettings; failure?: number; report: (status?: number) => void;
}) {
  const [settings, setSettings] = useState(initial);
  const [busy, setBusy] = useState(false);
  const pending = useRef<AbortController | null>(null);
  useLayoutEffect(() => () => pending.current?.abort(), []);
  const save: Save = async change => {
    if (pending.current || signal.aborted) return false;
    pending.current = new AbortController();
    const request = AbortSignal.any([signal, pending.current.signal]);
    setBusy(true);
    report();
    try {
      const next = await saveMaskingSettings(settings.revision, change, csrf, request);
      if (request.aborted) return false;
      setSettings(next);
      return true;
    } catch (error) {
      if (request.aborted) return false;
      const status = error instanceof AdminError ? error.status : 0;
      if (status === 401) expire();
      else report([403, 409, 422].includes(status) ? status : 503);
      return false;
    } finally {
      pending.current = null;
      if (!request.aborted) setBusy(false);
    }
  };
  const {words, any_case, whole, enabled} = settings;
  return <fieldset className="mp-settings" aria-label="Magpie 脱敏设置" disabled={busy} aria-busy={busy}>
    {failure === 409 && <div role="alert">脱敏设置已变更，本次操作未执行。请核对最新设置后再试。</div>}
    {failure === 422 && <div role="alert">脱敏设置未保存，请核对词条、前缀长度或正则表达式后重试。</div>}
    <div className="mp-card">
      <Switch label="脱敏密钥" value={enabled} change={value => save({enabled:value})}>
        开启后，Magpie 对密钥和自定义脱敏规则生效。脱敏词独立生效。
      </Switch>
      <Switch label="脱敏词不区分大小写" value={any_case} change={value => save({words, any_case:value, whole})} />
      <Switch label="仅完整单词匹配" value={whole} change={value => save({words, any_case, whole:value})} />
    </div>
    <Words words={words} save={next => save({words:next, any_case, whole})} />
    <Rules rules={settings.rules} save={next => save({rules:next})} />
  </fieldset>;
}

function Switch({label, value, change, children}: {
  label: string; value: boolean; change: (value: boolean) => void; children?: ReactNode;
}) {
  return <div className="mp-line mp-switch">
    <div>{label}{children && <small>{children}</small>}</div>
    <div className="mp-options" role="group" aria-label={label}>
      {[false, true].map(on => <button key={String(on)} aria-pressed={value === on}
        onClick={() => value !== on && change(on)}>{on ? '开启' : '关闭'}</button>)}
    </div>
  </div>;
}

function Copy({text}: {text: string}) {
  const [status, setStatus] = useState('');
  async function copy() {
    try { await navigator.clipboard.writeText(text); setStatus('已复制'); }
    catch { setStatus('复制失败'); }
  }
  return <button disabled={!text} onClick={copy} onBlur={() => setStatus('')} aria-live="polite">{status || '复制'}</button>;
}

function ImportBox({label, placeholder, text, setText, count, close, submit, children, options}: {
  label: string; placeholder: string; text: string; setText: (value: string) => void;
  count: number; close: () => void; submit: () => void; children?: ReactNode; options?: ReactNode;
}) {
  return <div className="mp-import">
    <textarea autoFocus rows={5} aria-label={`要导入的${label}`} placeholder={placeholder} value={text} spellCheck={false}
      onChange={event => setText(event.target.value)} onKeyDown={event => {
        if (event.nativeEvent.isComposing) return;
        if (event.key === 'Escape') close();
        if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
          event.preventDefault(); if (count) submit();
        }
      }} />
    {children}
    <div className="mp-line mp-import-bar">
      {options}
      <span aria-live="polite">{text.trim() && `新${label}：${count}${label === '规则' ? ' 条' : ''}`}</span>
      <button onClick={close}>取消</button><button className="mp-primary" disabled={!count} onClick={submit}>导入</button>
    </div>
  </div>;
}

const splitWords = (value: string) => value.split(/[,，\n]/).map(word => word.trim()).filter(Boolean);
function Words({words, save}: {words: string[]; save: (words: string[]) => Promise<boolean>}) {
  const [shown, setShown] = useState(false);
  const [batch, setBatch] = useState<string>();
  const [draft, setDraft] = useState('');
  const existing = new Set(words);
  const fresh = (text: string) => [...new Set(splitWords(text))].filter(word => !existing.has(word));
  const additions = fresh(batch ?? '');
  async function add() {
    const next = fresh(draft);
    if (next.length && await save([...words, ...next])) setDraft('');
  }
  return <section className={`mp-card mp-words${shown ? '' : ' mp-hidden'}`} aria-label="脱敏词">
    <div className="mp-line mp-heading"><h3>脱敏词</h3>
      <button aria-expanded={batch !== undefined} onClick={() => setBatch(batch === undefined ? '' : undefined)}>导入…</button>
      <Copy text={words.join('\n')} />
      <button aria-pressed={shown} onClick={() => setShown(!shown)}>{shown ? '隐藏' : '显示'}</button>
    </div>
    {words.map((word, i) => <div key={`${i}:${word}`} className="mp-line">
      <input aria-label={`脱敏词 ${i + 1}`} defaultValue={word} spellCheck={false} autoComplete="off"
        onKeyDown={event => {
          if (event.nativeEvent.isComposing) return;
          if (event.key === 'Escape') event.currentTarget.value = word;
          if (event.key === 'Enter' || event.key === 'Escape') event.currentTarget.blur();
        }} onBlur={event => {
          const value = event.currentTarget.value.trim();
          event.currentTarget.value = word;
          if (value !== word) void save([...words.slice(0, i), ...splitWords(value), ...words.slice(i + 1)]);
        }} />
      <button className="mp-remove" aria-label={`移除脱敏词 ${i + 1}`} onMouseDown={event => event.preventDefault()}
        onClick={() => save(words.filter((_, index) => index !== i))}>×</button>
    </div>)}
    <div className="mp-line">
      <input aria-label="添加脱敏词" placeholder="人名、代号、主机名" value={draft} autoComplete="off" spellCheck={false}
        onChange={event => setDraft(event.target.value)} onKeyDown={event => {
          if (event.nativeEvent.isComposing) return;
          if (event.key === 'Enter') void add();
          if (event.key === 'Escape') setDraft('');
        }} />
      <button onClick={add}>添加</button>
    </div>
    {batch !== undefined && <ImportBox label="词" placeholder="粘贴词，每行一个，或用逗号隔开" text={batch}
      setText={setBatch} count={additions.length} close={() => setBatch(undefined)}
      submit={async () => { if (await save([...words, ...additions])) setBatch(undefined); }} />}
  </section>;
}

type Mode = 'prefix' | 'regex';
function ModePicker({mode, change, label}: {mode: Mode; change: (mode: Mode) => void; label: string}) {
  return <div className="mp-options" role="group" aria-label={label}>
    <button aria-pressed={mode === 'prefix'} onClick={() => change('prefix')}>前缀</button>
    <button aria-pressed={mode === 'regex'} onClick={() => change('regex')}>正则</button>
  </div>;
}

// Match Magpie's placeholder names when previewing and comparing imports.
function ruleKind(kind: string) {
  const name = kind.trim().toUpperCase().replace(/[ .-]/g, '_').replace(/[^A-Z0-9_]/g, '').replace(/^_+|_+$/g, '');
  if (!name) return 'CUSTOM';
  return (/^\d/.test(name) ? `CUSTOM_${name}` : name).slice(0, 24).replace(/_+$/, '');
}
function ruleKey(rule: MaskingRule) {
  return JSON.stringify([ruleKind(rule.kind), rule.prefix, rule.regex]);
}
function parseRules(text: string, mode: Mode): MaskingRule[] | undefined {
  const source = text.trim();
  if (/^(?:\{|\[\s*(?:\{|\]))/.test(source)) {
    try {
      const data = JSON.parse(source);
      const items = Array.isArray(data) ? data : data.redactRules ?? data.rules ?? [data];
      if (!Array.isArray(items)) return;
      const parsed: MaskingRule[] = [];
      for (const item of items) {
        const kind = ruleKind(item.kind ?? '');
        const prefix = item.prefix?.trim(), regex = item.regex?.trim();
        if (!!prefix === !!regex) return;
        parsed.push(regex ? {kind, regex} : {kind, prefix});
      }
      return parsed;
    } catch { return; }
  }
  return text.split(/\r?\n/).map(line => line.trim()).filter(Boolean).map(line => {
    const named = /^([\p{L}\p{N}_][\p{L}\p{N}_ .-]{0,39}?)\s*[\t=:,，：]\s*(\S.*)$/u.exec(line);
    return {kind:ruleKind(named?.[1] ?? ''), [mode]:named?.[2] ?? line};
  });
}

function RuleForm({rule, submit, cancel}: {
  rule?: MaskingRule; submit: (next: MaskingRule) => Promise<boolean>; cancel?: () => void;
}) {
  const [kind, setKind] = useState(rule?.kind ?? '');
  const [mode, setMode] = useState<Mode>(rule?.regex ? 'regex' : 'prefix');
  const [pattern, setPattern] = useState(rule?.regex ?? rule?.prefix ?? '');
  async function save() {
    if (pattern.trim() && await submit({kind:ruleKind(kind), [mode]:pattern.trim()})) {
      setKind(''); setPattern('');
    }
  }
  return <div className="mp-line mp-rule-form" role="group" aria-label={rule ? '编辑规则' : '添加规则'} onKeyDown={event => {
    if (event.nativeEvent.isComposing || !(event.target instanceof HTMLInputElement)) return;
    if (event.key === 'Enter') void save();
    if (event.key === 'Escape') cancel?.();
  }}>
    <input className="mp-kind" aria-label="规则名称" placeholder="API_KEY" autoComplete="off" spellCheck={false}
      value={kind} onChange={event => setKind(event.target.value)} />
    <ModePicker mode={mode} change={setMode} label="匹配方式" />
    <input aria-label="匹配内容" placeholder={mode === 'prefix' ? 'oc_sk_' : 'oc_sk_[A-Za-z0-9]{20,}'}
      autoFocus={!!rule} autoComplete="off" spellCheck={false} value={pattern} onChange={event => setPattern(event.target.value)} />
    {cancel && <button onClick={cancel}>取消</button>}
    <button disabled={!pattern.trim()} onClick={save}>{rule ? '保存' : '添加'}</button>
  </div>;
}

function Rules({rules, save}: {rules: MaskingRule[]; save: (rules: MaskingRule[]) => Promise<boolean>}) {
  const [editing, setEditing] = useState<number>();
  const [batch, setBatch] = useState<string>();
  const [mode, setMode] = useState<Mode>('regex');
  const existing = new Set(rules.map(ruleKey));
  const parsed = parseRules(batch ?? '', mode);
  const additions = (parsed ?? []).filter(rule => {
    const key = ruleKey(rule);
    if (existing.has(key)) return false;
    existing.add(key);
    return true;
  });
  const close = () => { setBatch(undefined); setMode('regex'); };
  return <section className="mp-card mp-rules" aria-label="自定义脱敏规则">
    <div className="mp-line mp-heading"><h3>自定义脱敏规则</h3>
      <button aria-expanded={batch !== undefined} onClick={() => batch === undefined ? setBatch('') : close()}>导入…</button>
      <Copy text={rules.length ? `[\n${rules.map(rule => JSON.stringify(rule)).join(',\n')}\n]` : ''} />
    </div>
    <RuleForm submit={rule => save([...rules, rule])} />
    {batch !== undefined && <ImportBox label="规则" placeholder="粘贴规则，每行一条：名称，再写 = 和匹配内容。也可以粘贴「复制」得到的 JSON"
      text={batch} setText={setBatch} count={additions.length} close={close}
      options={<ModePicker mode={mode} change={setMode} label="导入匹配方式" />}
      submit={async () => { if (await save([...rules, ...additions])) close(); }}>
      <div className="mp-preview">
        {!parsed && <div role="alert">请检查规则 JSON，每条规则应有一个前缀或正则。</div>}
        {additions.slice(0, 8).map((rule, i) => <div key={i}><b>{rule.kind}</b> <code>{rule.regex ?? `${rule.prefix}…`}</code></div>)}
        {additions.length > 8 && <div>另有 {additions.length - 8} 条规则</div>}
      </div>
    </ImportBox>}
    {rules.map((rule, index) => editing === index ? <RuleForm key={index} rule={rule} cancel={() => setEditing(undefined)}
      submit={async next => {
        const saved = await save(rules.map((item, i) => i === index ? next : item));
        if (saved) setEditing(undefined);
        return saved;
      }} /> : <div key={index} className="mp-line mp-rule">
        <div>{rule.kind}<small>{rule.prefix ? `以 ${rule.prefix} 开头` : `匹配 ${rule.regex}`}</small></div>
        <button disabled={editing !== undefined} onClick={() => setEditing(index)}>编辑</button>
        <button disabled={editing !== undefined} onClick={() => save(rules.filter((_, i) => i !== index))}>移除</button>
      </div>)}
  </section>;
}
