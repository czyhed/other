import {useCallback, useLayoutEffect, useMemo, useRef, useState} from 'react';
import {getMaskingContent, getMaskingRecord, type MaskingContent, type MaskingRecord} from '../api/gatewayMasking';
import {DataState, LoadingHint} from '../components/DataState';
import {metricValue, useTelemetryReading} from '../features/TelemetryReading';
import type {FeaturePageProps} from '../shell/page';

const kinds: Record<string, string> = {
  API_KEY:'API 密钥', PRIVATE_KEY:'私钥', TOKEN:'Token', PASSWORD:'密码', SECRET:'机密',
  EMAIL:'邮箱', PHONE:'手机号', ID_CARD:'身份证号', BANK_CARD:'银行卡号', PERSON:'姓名', ADDRESS:'地址', ACCOUNT:'账号',
  SSN:'社会安全号', PASSPORT:'护照号', IBAN:'IBAN', BIRTHDAY:'生日', MAC:'MAC 地址', SERIAL:'序列号',
  USERNAME:'用户名', HOSTNAME:'电脑名', IP:'IP 地址', BUCKET:'存储桶', TERM:'脱敏词',
};
const sources: Record<string, string> = {rule:'规则', word:'脱敏词', known:'之前见过', yours:'自定义规则', model:'本地模型'};
export function kindName(value: string) { return Object.hasOwn(kinds, value) ? kinds[value] : value || '未分类'; }
export function sourceName(value: string) { return Object.hasOwn(sources, value) ? sources[value] : value || '未知'; }
export function dayLabel(stamp: string) {
  const day = new Date(stamp), now = new Date();
  if (day.toDateString() === now.toDateString()) return '今天';
  now.setDate(now.getDate() - 1);
  if (day.toDateString() === now.toDateString()) return '昨天';
  return day.toLocaleDateString('zh-CN', {year:'numeric', month:'long', day:'numeric'});
}
export function clock(stamp: string, seconds = false) {
  return new Date(stamp).toLocaleTimeString('zh-CN', {hour:'2-digit', minute:'2-digit', second:seconds ? '2-digit' : undefined, hourCycle:'h23'});
}

export function RouteName({row}: {row: MaskingRecord}) {
  return <span className="mask-who"><span>{row.agent || '未标记客户端'}</span><b aria-hidden="true">→</b>
    <span>{row.provider || '未标记提供商'}</span>{row.model && <small>{row.model}</small>}</span>;
}

type Props = FeaturePageProps & {row: MaskingRecord; previous?: MaskingRecord; next?: MaskingRecord;
  select: (key: string) => void; close: () => void};
export function MaskingRequest(props: Props) {
  const {row, previous, next, select, close} = props;
  const read = useCallback((signal: AbortSignal) => getMaskingRecord(row.key, signal), [row.key]);
  const {result, refresh} = useTelemetryReading(read, props);
  const back = useRef<HTMLButtonElement>(null);
  useLayoutEffect(() => {
    back.current?.focus({preventScroll:true});
    window.scrollTo(0, 0);
    back.current?.closest('main')?.scrollTo(0, 0);
  }, [row.key]);
  return <section className="mask-detail" aria-label="脱敏请求详情" onKeyDown={e => {if (e.key === 'Escape') close();}}>
    <nav aria-label="请求导航"><button type="button" ref={back} onClick={close}><span aria-hidden="true">‹</span> 脱敏</button>
      <span>/</span><time dateTime={row.t}>{dayLabel(row.t)} {clock(row.t, true)}</time>
      <button type="button" aria-label="上一条请求" title="上一条请求" disabled={!previous} onClick={() => previous && select(previous.key)}>⌃</button>
      <button type="button" aria-label="下一条请求" title="下一条请求" disabled={!next} onClick={() => next && select(next.key)}>⌄</button>
    </nav>
    {result.kind === 'loading' ? <LoadingHint /> : result.kind === 'forbidden' ?
      <DataState kind="forbidden" message="当前账号无法读取脱敏请求详情。" /> : result.kind !== 'ready' ?
      <DataState kind="unavailable" title="脱敏请求详情暂不可用" retry={refresh} /> : !result.data ?
      <DataState kind="empty" title="未找到脱敏请求" /> : props.isSuperadmin && !result.data.blocked ?
      <PrivilegedContent {...props} data={result.data} /> : <Trace data={result.data} />}
  </section>;
}

function PrivilegedContent(props: FeaturePageProps & {data: MaskingRecord}) {
  const {data} = props;
  const read = useCallback((signal: AbortSignal) => getMaskingContent(data.key, signal), [data.key]);
  const {result, refresh} = useTelemetryReading(read, props);
  return <Trace data={data} content={result.kind === 'ready' ? result.data : undefined}
    pending={result.kind === 'loading'} retry={result.kind === 'error' ? refresh : undefined} />;
}

type Leaf = {path: string; parts: string[]; changed: boolean};
const token = /(\{\{[A-Z0-9_]{1,32}_[a-z2-7]{8}\}\})/g;
function parseBody(body: string, markers: Set<string>) {
  const rows: Leaf[] = [];
  const locations = new Map<string, string[]>();
  function walk(value: unknown, path: string, depth: number) {
    if (depth > 64 || rows.length >= 10000) throw new Error('Large body');
    if (value && typeof value === 'object') {
      for (const [name, child] of Object.entries(value)) {
        walk(child, Array.isArray(value) ? `${path}[${name}]` : (path ? `${path}.${name}` : name), depth + 1);
      }
      return;
    }
    const parts = String(value).split(token);
    let changed = false;
    for (const part of new Set(parts)) if (markers.has(part)) {
      changed = true;
      const paths = locations.get(part) ?? [];
      paths.push(path || '正文'); locations.set(part, paths);
    }
    rows.push({path:path || '正文', parts, changed});
  }
  try {walk(JSON.parse(body), '', 0);} catch {rows.length = 0; locations.clear(); walk(body, '', 0);}
  const groups: Leaf[][] = [];
  for (const row of rows) {
    const last = groups.at(-1);
    if (last && last[0].changed === row.changed) last.push(row); else groups.push([row]);
  }
  return {groups, locations};
}

const views = [['original', '原文'], ['sent', '厂商看到的样子'], ['both', '对照']] as const;
type View = typeof views[number][0];
function Trace({data, content, pending, retry}: {data: MaskingRecord; content?: MaskingContent; pending?: boolean; retry?: () => void}) {
  const [view, setView] = useState<View>('sent');
  const [pick, setPick] = useState('');
  const body = content?.body;
  const markers = useMemo(() => new Set(data.values.filter(v => !v.warned && !data.blocked && v.placeholder).map(v => v.placeholder)), [data]);
  const parsed = useMemo(() => body ? parseBody(body, markers) : null, [body, markers]);
  const mapped = content?.values ?? {};
  const original = !!parsed?.locations.size && [...parsed.locations.keys()].every(p => Object.hasOwn(mapped, p));
  const replaced = data.values.filter(v => !v.warned && !data.blocked);
  const restored = replaced.length && replaced.every(v => v.back !== null) ? replaced.reduce((n, v) => n + (v.back ?? 0), 0) : null;
  const methods = [...new Set(data.values.map(v => sourceName(v.by)))].join('、');
  const steps = [
    ['收到', `来自 ${data.agent || '未标记客户端'}${body ? ` · ${metricValue(new Blob([body]).size)} B` : ''}`],
    [`发现 ${data.values.length} 个值`, [methods, data.took === null ? '' : `${metricValue(data.took)} 毫秒`].filter(Boolean).join(' · ')],
    [data.blocked ? '已拦截' : `替换 ${metricValue(data.n)} 处`, data.blocked ? '检测命中' : data.n ? '换成占位符' : '没有替换'],
    [data.blocked ? '未发送' : '发送模型', [data.provider, data.model].filter(Boolean).join(' · ')],
    [restored === null ? '回复还原' : restored ? `还原 ${metricValue(restored)} 处` : '没有要换回的',
      data.blocked ? '请求已拦截' : restored === null ? '暂无还原数据' : restored ? '已在回复中还原' : '回复里没有出现占位符'],
  ];
  const panel = useRef<HTMLDivElement>(null);
  function highlight(p: string) {
    setPick(old => old === p ? '' : p);
    const hit = panel.current?.querySelector<HTMLElement>(`[data-marker="${p}"]`);
    hit?.scrollIntoView({block:'nearest'});
  }
  function renderRow(row: Leaf, index: number) {
    const text = (raw: boolean) => <div className={raw ? 'mask-original' : 'mask-vendor'}>{row.parts.map((part, i) => markers.has(part) ?
      <mark data-marker={part} className={pick === part ? 'chosen' : ''} key={i}>{raw ? mapped[part] : part}</mark> : part)}</div>;
    if (!row.changed) return <div key={index} className="mask-unchanged"><span>{row.path}</span>{text(false)}</div>;
    const count = row.parts.filter(part => markers.has(part)).length;
    return <div key={index} className={'mask-leaf' + (view === 'both' ? ' pair' : '')}>
      <span className="mask-leaf-head"><span title={row.path}>{row.path}</span><small>{count} 个值</small></span>
      {text(view !== 'sent')}{view === 'both' && text(false)}
    </div>;
  }
  return <div className="mask-trace">
    <section className="mask-card"><RouteName row={data} />
      <ol className="mask-pipeline" aria-label="请求处理流程">{steps.map(([title, note], i) => <li key={i}>
        <i>{i + 1}</i><strong>{title}</strong><span>{note}</span></li>)}</ol>
    </section>
    <div className="mask-columns">
      <section className="mask-card mask-content">
        <header><h3>请求内容</h3>{parsed && <small>只显示有改动的部分</small>}
          {parsed && <div role="group" aria-label="请求内容视图">{views.map(([id, label]) =>
            <button key={id} type="button" aria-pressed={view === id} disabled={id !== 'sent' && !original}
              onClick={() => setView(id)}>{label}</button>)}</div>}
        </header>
        {pending ? <LoadingHint /> : parsed ? <>
          {!original && <p className="mask-note">原值映射不完整，无法还原原文。</p>}
          <div className="mask-body" ref={panel}>
            {view === 'both' && <div className="mask-pair-title"><span>这台电脑上的</span><span>厂商看到的样子</span></div>}
            {parsed.groups.map((group, i) => group[0].changed || !parsed.locations.size ?
              <div key={i}>{group.map(renderRow)}</div> : <details key={i}>
                <summary>{group.length} 段没有改动</summary>{group.map(renderRow)}</details>)}
          </div>
        </> : <>
          <p className="mask-note">{data.blocked ? '请求已拦截，未发送给厂商。' : content ? '这条请求的正文已不可用。' : retry ? '请求正文暂不可用。' : '命中值已遮盖，以下为脱敏标记。'}</p>
          {retry && <button type="button" className="v3-btn" onClick={retry}>重试</button>}
          <div className="mask-comparison">{replaced.map((value, i) => <div key={i}>
            <span>{kindName(value.kind)}　••••••</span> → <code>{value.placeholder || '暂无占位符'}</code>
          </div>)}</div>
        </>}
      </section>
      <aside className="mask-card mask-how"><header><h3>怎么遮的</h3><small>{data.values.length} 个值 · {data.n} 处</small></header>
        {data.values.map((value, i) => {
          const p = value.placeholder;
          const paths = parsed?.locations.get(p) ?? [];
          return <button type="button" className="mask-finding" key={i} onClick={() => highlight(p)}
            disabled={!paths.length} aria-pressed={!!p && pick === p}>
            <strong><i />{kindName(value.kind)}<small>×{value.n}</small></strong>
            <span>{value.warned ? '仅提醒' : data.blocked ? '检测命中' : <>•••••• → <code>{p || '暂无占位符'}</code></>}</span>
            <span>查找方式　{sourceName(value.by)}</span>
            {paths.length > 0 && <span title={paths.join('、')}>位置　　　{paths[0]}{paths.length > 1 ? ` +${paths.length - 1}` : ''}</span>}
            <span>回复里　　{data.blocked || value.warned ? '—' : value.back === null ? '未知' : value.back ? `还原 ${value.back} 次` : '没出现'}</span>
          </button>;
        })}
        {!data.values.length && <p className="mask-note">没有命中项</p>}
      </aside>
    </div>
  </div>;
}
