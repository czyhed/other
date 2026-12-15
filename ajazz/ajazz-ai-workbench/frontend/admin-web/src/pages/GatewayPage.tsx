import {useCallback, useLayoutEffect, useRef, useState, type ReactNode} from 'react';
import {Icon} from '@ajazz/ui';
import {AdminError} from '../api/adminHttp';
import {eventPageSize, getEvents, getPolicy, savePolicy, testPolicy, type Change, type GovernanceEvent, type TestResult} from '../api/gatewayGovernance';
import {getGateway} from '../api/telemetry';
import {DataState, LoadingHint} from '../components/DataState';
import {modelName} from '../features/modelName';
import {ReadingBody, useTelemetryReading, utcTime} from '../features/TelemetryReading';
import {V3Dialog, V3PanelHead, V3Table, V3Tabs} from '../features/AdminV3';
import type {FeaturePageProps} from '../shell/page';
import {outcomes, PolicyDialogBody, Protection, Redaction, type Dialog, type Operation} from './GatewayForms';
import {GatewayMasking} from './GatewayMasking';
import {GatewayMaskingSettings} from './GatewayMaskingSettings';

const tabs = [['observation', '脱敏观测'], ['redaction', '数据脱敏'], ['routes', '上游路由'],
  ['limits', '限流与重试'], ['log', '治理记录']] as const;

export function GatewayPage(props: FeaturePageProps) {
  const [tab, setTab] = useState<typeof tabs[number][0]>('observation');
  const navigation = <V3Tabs label="网关治理视图" items={tabs} value={tab} onChange={setTab} />;
  return <div className="admin-v3 v3-view">
    {tab === 'redaction' || tab === 'limits' ? <Settings key={tab} {...props} tab={tab} navigation={navigation} /> : <>
      <div className="v3-toolbar">{navigation}</div>
      {tab === 'observation' && <GatewayMasking {...props} />}
      {tab === 'routes' && <GatewayRoutes {...props} />}
      {tab === 'log' && <Events {...props} />}
    </>}
    {tab === 'redaction' && props.isSuperadmin && <GatewayMaskingSettings {...props} />}
  </div>;
}

async function replacement(file: File, enabled: boolean): Promise<Change | undefined> {
  const format = file.name.split('.').pop()?.toLowerCase();
  if (!file.name.includes('.') || (format !== 'csv' && format !== 'txt') || !file.size || file.size > 65536) return;
  try {
    const content = new TextDecoder('utf-8', {fatal:true}).decode(await file.arrayBuffer());
    return {action:'replace', name:file.name, format, content, enabled};
  } catch { return; }
}

function Settings(props: FeaturePageProps & {tab: 'redaction' | 'limits'; navigation: ReactNode}) {
  const {result, refresh} = useTelemetryReading(getPolicy, props);
  const [dialog, setDialog] = useState<Dialog>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [forbidden, setForbidden] = useState(false);
  const [receipt, setReceipt] = useState<number>();
  const [test, setTest] = useState<TestResult>();
  const pending = useRef<AbortController | null>(null);
  useLayoutEffect(() => () => pending.current?.abort(), []);

  function clear() { setError(''); setTest(undefined); setReceipt(undefined); }
  function open(next?: Dialog) { clear(); setDialog(next); }
  async function submit(operation: Operation) {
    if (result.kind !== 'ready' || pending.current || props.signal.aborted || forbidden) return;
    const revision = result.data.revision;
    pending.current = new AbortController();
    const signal = AbortSignal.any([props.signal, pending.current.signal]);
    setBusy(true);
    clear();
    try {
      if ('field' in operation) {
        const data = await testPolicy(revision, operation.field, operation.text, props.csrf, signal);
        if (!signal.aborted) setTest(data);
        return;
      }
      const change = 'file' in operation ? await replacement(operation.file, operation.enabled) : operation;
      if (signal.aborted) return;
      if (!change) { setError('请选择不超过 64 KiB 的非空 UTF-8 CSV 或 TXT 文件。'); return; }
      const saved = await savePolicy(revision, change, props.csrf, signal);
      if (signal.aborted) return;
      setDialog(undefined);
      setReceipt(saved.revision);
      refresh();
    } catch (failure) {
      if (signal.aborted) return;
      const status = failure instanceof AdminError ? failure.status : 0;
      if (status === 401) { props.expire(); return; }
      if (status === 403) { setDialog(undefined); setForbidden(true); return; }
      if (status === 409) {
        setDialog(undefined);
        setError('策略已变更，本次操作未执行。请重新核对最新修订后再操作。');
        refresh();
      } else if (status === 422 || status === 400 || status === 413) {
        setError('file' in operation ? '术语表未保存，请核对文件名、列数、词条数量和长度。' : '提交内容无效，请核对输入后重试。');
      } else if ('field' in operation) {
        setError('未取得有效测试结果，请重新读取策略后再试。');
      } else {
        setDialog(undefined);
        setError('保存结果尚未确认，请核对回读的策略后再操作。');
        refresh();
      }
    } finally {
      pending.current = null;
      if (!signal.aborted) setBusy(false);
    }
  }

  if (forbidden || result.kind !== 'ready') return <>
    <div className="v3-toolbar">{props.navigation}</div>
    {forbidden || result.kind === 'forbidden' ? <DataState kind="forbidden" /> : result.kind === 'loading' ? <LoadingHint /> :
      <DataState kind="unavailable" title="网关策略暂不可用" retry={refresh}
        message={receipt != null || error ? '未能回读策略，请重试后核对实际修订。' : undefined} />}
  </>;
  const policy = result.data;
  const form = {policy, busy, submit};
  return <>
    <div className="v3-toolbar">{props.navigation}
      <div className="v3-unit"><small>当前修订 {policy.revision}{policy.revision === 0 && '（部署默认）'}</small>
        <button type="button" className="v3-btn" disabled={busy} onClick={() => open('测试脱敏与拦截')}><Icon name="activity" size={14} />测试脱敏与拦截</button>
      </div>
    </div>
    {error && !dialog && <p role="alert">{error}</p>}
    {receipt != null && (receipt === policy.revision ? <p role="status" className="v3-notice">已保存并回读修订 {receipt}。</p> :
      <p role="alert">回读修订与提交结果不一致，请核对当前策略。</p>)}
    {props.tab === 'redaction' ? <Redaction {...form} open={open} /> : <Protection {...form} />}
    {dialog && <V3Dialog title={dialog} onClose={() => open()} busy={busy} scrollBody>
      <PolicyDialogBody {...form} dialog={dialog} result={test} clear={clear} />
      {error && <p role="alert">{error}</p>}
    </V3Dialog>}
  </>;
}

const actions: Record<GovernanceEvent['action'], string> = {
  redaction:'脱敏规则', protection:'请求保护', test:'测试脱敏与拦截', glossary_replace:'上传或替换术语表',
  glossary_enable:'启用术语表', glossary_disable:'停用术语表', glossary_remove:'移除术语表',
};
function Events(props: FeaturePageProps) {
  const [offset, setOffset] = useState(0);
  const read = useCallback((signal: AbortSignal) => getEvents(offset, signal), [offset]);
  const {result, refresh} = useTelemetryReading(read, props);
  return <section className="v3-card" aria-labelledby="governance-log-title">
    <V3PanelHead id="governance-log-title" title="治理记录" icon="file" steel note="仅显示操作与测试结果，不记录正文"
      action={<button type="button" className="v3-btn" onClick={() => offset ? setOffset(0) : refresh()}>刷新</button>} />
    {result.kind === 'ready' ? <>
      <V3Table label="治理记录列表" columns={['时间', '操作', '操作者', ['修订', 'numeric'], '结果', ['命中数', 'numeric']]}
        empty={!result.data.length ? offset ? '没有更早的记录' : '暂无治理记录' : undefined}>
        {result.data.map((event, index) => <tr key={index}>
          <td><time dateTime={event.occurred_at}>{utcTime(event.occurred_at)}</time></td><td>{actions[event.action]}</td>
          <td>{event.actor}</td><td className="v3-numeric">{event.revision}</td><td>{outcomes[event.outcome]}</td>
          <td className="v3-numeric">{event.hit_count ?? '—'}</td>
        </tr>)}
      </V3Table>
      {(offset > 0 || result.data.length === eventPageSize) && <div className="v3-panel-content v3-dialog-actions" role="group" aria-label="治理记录分页">
        <button type="button" className="v3-btn" disabled={!offset} onClick={() => setOffset(offset - eventPageSize)}>上一页</button>
        <span>第 {offset / eventPageSize + 1} 页</span>
        <button type="button" className="v3-btn" disabled={result.data.length < eventPageSize} onClick={() => setOffset(offset + eventPageSize)}>下一页</button>
      </div>}
    </> : result.kind === 'loading' ? <LoadingHint /> : result.kind === 'forbidden' ? <DataState kind="forbidden" /> :
      <DataState kind="unavailable" title="治理记录暂不可用" retry={refresh} />}
  </section>;
}

function GatewayRoutes(props: FeaturePageProps) {
  const {result, refresh} = useTelemetryReading(getGateway, props);
  return <div className="v3-view"><section className="v3-card" aria-label="固定渠道清单">
    <V3PanelHead id="routes-title" title="上游渠道" icon="network" steel note="固定渠道与模型映射"
      action={<button type="button" className="v3-btn" onClick={refresh}>刷新</button>} />
    <div className="v3-reading"><ReadingBody result={result} subject="固定渠道清单">
      {data => <V3Table label="上游渠道列表" columns={['渠道', '模型名称']}
        empty={!data.channels.length ? '暂无固定渠道' : undefined}>
        {data.channels.map(channel => <tr key={channel.id}><th scope="row">{channel.id}</th>
          <td>{channel.models.map(modelName).join('、') || '未列出模型'}</td>
        </tr>)}
      </V3Table>}
    </ReadingBody></div>
  </section><p className="v3-terms">此页显示网关固定渠道中的模型。工作台可用范围见「模型目录」。</p></div>;
}
