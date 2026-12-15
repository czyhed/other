import {useState} from 'react';
import {fields, kinds, type Change, type Field, type Kind, type Policy, type TestResult} from '../api/gatewayGovernance';
import {V3PanelHead} from '../features/AdminV3';
import './gateway-masking-settings.css';

const fieldNames = {message:'消息正文', system:'系统指令', tool:'工具参数'};
const fieldHints = {message:'messages[].content', system:'system / instructions', tool:'tool_calls[].function.arguments'};
const rules: Record<Kind, [string, string]> = {
  email:['邮箱地址', 'ASCII 邮箱，域名含点号'], phone:['手机号码', '中国大陆连续 11 位手机号'],
  identity:['身份证号', '17 位数字加数字或 X、x'], bank_card:['银行卡号', '连续 13–19 位数字'],
  secret:['API 密钥和令牌', '常见密钥和令牌格式'], ipv4:['IPv4 地址', '四段十进制数，每段 0–255'],
};
export const outcomes = {saved:'已保存', passed:'已通过', masked:'已脱敏', blocked:'已拦截'};
export type Dialog = '测试脱敏与拦截' | '上传术语表' | '替换术语表' | '移除术语表';
export type Operation = Change | {file: File; enabled: boolean} | {field: Field; text: string};
type Props = {policy: Policy; busy: boolean; submit: (operation: Operation) => void};

export function Redaction({policy, busy, submit, open}: Props & {open: (dialog: Dialog) => void}) {
  const {redaction: saved, glossary} = policy;
  const [dirty, setDirty] = useState(false);
  const upload = glossary ? '替换术语表' : '上传术语表';
  return <section className="mp-settings mp-governance" aria-label="数据脱敏">
    <section className="mp-card" aria-labelledby="redaction-title">
      <header className="mp-line mp-heading">
        <h3 id="redaction-title">脱敏规则</h3>
        <span className="mp-governance-note" role="status">{dirty ? '有未保存的更改' : saved.enabled ? '已启用' : '已停用'}</span>
      </header>
      <form className="mp-governance-form" onChange={() => setDirty(true)} onReset={() => setDirty(false)} onSubmit={event => {
        event.preventDefault();
        const data = new FormData(event.currentTarget);
        submit({redaction:{enabled:data.has('enabled'), replacement:String(data.get('replacement')),
          fields:data.getAll('fields') as Field[], kinds:data.getAll('kinds') as Kind[]}});
      }}>
        <label className="mp-governance-checkbox"><input type="checkbox" name="enabled" defaultChecked={saved.enabled} disabled={busy} />启用数据脱敏</label>
        <fieldset className="mp-governance-group" disabled={busy}><legend>检查字段</legend><div className="mp-governance-choices">
          {fields.map(field => <label className="mp-governance-checkbox" key={field}>
            <input type="checkbox" name="fields" value={field} defaultChecked={saved.fields.includes(field)} />
            <span>{fieldNames[field]}<small>{fieldHints[field]}</small></span>
          </label>)}
        </div></fieldset>
        <fieldset className="mp-governance-group" disabled={busy}><legend>脱敏类型</legend><div className="mp-governance-choices">
          {kinds.map(kind => <label className="mp-governance-checkbox" key={kind}>
            <input type="checkbox" name="kinds" value={kind} defaultChecked={saved.kinds.includes(kind)} />
            <span>{rules[kind][0]}<small>{rules[kind][1]}</small></span>
          </label>)}
        </div></fieldset>
        <div className="mp-line mp-governance-save">
          <label className="mp-line">遮盖文本<input name="replacement" defaultValue={saved.replacement} required pattern=".*\S.*" maxLength={80} disabled={busy} /></label>
          <div className="mp-line">{dirty && <button type="reset" disabled={busy}>撤销更改</button>}
            <button className="mp-primary" disabled={busy}>保存脱敏规则</button></div>
        </div>
      </form>
    </section>
    <section className="mp-card" aria-labelledby="glossary-title">
      <header className="mp-line mp-heading">
        <h3 id="glossary-title">术语表拦截</h3>
        <button type="button" disabled={busy || dirty} onClick={() => open(upload)}>{upload}</button>
      </header>
      <p className="mp-governance-note">上传公司内部术语。在选定字段中命中启用的术语时，网关会拦截请求，即使数据脱敏已关闭。</p>
      {dirty && <p className="mp-governance-note">请先保存或撤销脱敏规则的更改，再管理术语表。</p>}
      {glossary ? <div className="mp-line mp-rule mp-glossary-row" role="group" aria-label="当前术语表">
        <div>{glossary.name}<small>{glossary.count} 条术语 · {glossary.enabled ? '已启用' : '已停用'}</small></div>
        <button type="button" disabled={busy || dirty} onClick={() => submit({action:glossary.enabled ? 'disable' : 'enable'})}>{glossary.enabled ? '停用' : '启用'}</button>
        <button type="button" disabled={busy || dirty} onClick={() => open('移除术语表')}>移除</button>
      </div> : <p className="mp-governance-note">暂无术语表</p>}
    </section>
  </section>;
}

export function Protection({policy: {protection}, busy, submit}: Props) {
  return <section className="v3-card v3-narrow-panel" aria-labelledby="limits-title">
    <V3PanelHead id="limits-title" title="请求保护" icon="activity" steel />
    <form className="v3-panel-content v3-form" onSubmit={event => {
      event.preventDefault();
      const data = new FormData(event.currentTarget);
      submit({protection:{requests_per_minute:Number(data.get('requests_per_minute')) || null,
        timeout_seconds:Number(data.get('timeout_seconds')) || null, connect_retries:Number(data.get('connect_retries'))}});
    }}>
      <div className="v3-form-fields"><label>每员工每分钟请求上限<input type="number" name="requests_per_minute" className="v3-field" min={1} max={600}
        placeholder="1–600，留空关闭" defaultValue={protection.requests_per_minute ?? ''} disabled={busy} /></label>
        <label>上游操作超时（秒）<input type="number" name="timeout_seconds" className="v3-field" min={1} max={120}
          placeholder="1–120，留空沿用现值" defaultValue={protection.timeout_seconds ?? ''} disabled={busy} /></label></div>
      <p className="v3-terms">同一员工的两条调用链共享从首次请求起的 60 秒窗口。超时限制单次操作的等待时间，流式总时限仍有效。</p>
      <label>连接失败时额外重试次数（0–2）<input type="number" className="v3-field" name="connect_retries" min={0} max={2} required
        defaultValue={protection.connect_retries} disabled={busy} /></label>
      <p className="v3-terms">仅在确认连接尚未建立时重试同一固定入口。HTTP 错误、读写失败和已开始的流式响应不重试。</p>
      <div className="v3-dialog-actions"><button className="v3-btn v3-btn-primary" disabled={busy}>保存请求保护</button></div>
    </form>
  </section>;
}

export function PolicyDialogBody({policy, busy, submit, dialog, result, clear}: Props & {
  dialog: Dialog; result?: TestResult; clear: () => void;
}) {
  if (dialog === '移除术语表') return <div className="v3-form">
    <p style={{overflowWrap:'anywhere'}}>移除「{policy.glossary?.name}」后将不再拦截其中的术语。要恢复拦截，需要重新上传。</p>
    <div className="v3-dialog-actions"><button type="button" className="v3-btn v3-btn-primary" disabled={busy} onClick={() => submit({action:'remove'})}>确认移除</button></div>
  </div>;
  if (dialog !== '测试脱敏与拦截') return <form className="v3-form" onChange={clear} onSubmit={event => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    submit({file:data.get('file') as File, enabled:data.has('enabled')});
  }}>
    <label>术语表文件<input name="file" type="file" className="v3-field" accept=".csv,.txt" required disabled={busy} /></label>
    <p className="v3-terms">UTF-8 单列 CSV（可含「术语」表头）或每行一个术语的 TXT。文件不超过 64 KiB，去重后最多 500 条，每条最多 80 个字符。</p>
    <p className="v3-terms">上传后仅保存解析出的词条和术语表信息，原始文件不会另存。请保留原文件，方便日后替换。</p>
    {policy.glossary && <p style={{overflowWrap:'anywhere'}}>确认后将替换「{policy.glossary.name}」。</p>}
    <label className="v3-check-line"><input name="enabled" type="checkbox" defaultChecked={policy.glossary?.enabled} disabled={busy} />上传后立即启用拦截</label>
    <div className="v3-dialog-actions"><button className="v3-btn v3-btn-primary" disabled={busy}>{policy.glossary ? '确认替换' : '确认上传'}</button></div>
  </form>;
  return <form className="v3-form" onInput={clear} onChange={clear} onSubmit={event => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    submit({field:data.get('field') as Field, text:String(data.get('text'))});
  }}>
    <p className="v3-terms">仅使用已保存的修订 {policy.revision}，不含未保存的更改。请使用合成文本，测试不调用上游，也不扣减额度。</p>
    <label>测试字段<select className="v3-field" name="field" disabled={busy}>{fields.map(field => <option key={field} value={field}>{fieldNames[field]}</option>)}</select></label>
    <label>测试文本<textarea rows={4} name="text" className="v3-field" placeholder="输入一段模拟文本，最多 8,000 个字符" required maxLength={8000} disabled={busy} /></label>
    <div className="v3-unit">{[['填入脱敏示例', '联系 demo@example.test'], ['填入拦截示例', '合成词']].map(([label, sample]) =>
      <button key={label} type="button" className="v3-btn" disabled={busy} onClick={event => {
        event.currentTarget.form!.querySelector('textarea')!.value = sample;
        clear();
      }}>{label}</button>)}
      <button className="v3-btn v3-btn-primary" disabled={busy}>运行测试</button></div>
    <p className="v3-terms">拦截示例仅在启用的术语表包含对应词条、且所选字段参与检查时命中。</p>
    {result && <div role="status"><strong>{outcomes[result.disposition]} · 命中 {result.hit_count} · 修订 {result.revision}</strong>
      {result.disposition !== 'blocked' && result.preview != null && <p style={{whiteSpace:'pre-wrap', overflowWrap:'anywhere'}}>{result.preview}</p>}
    </div>}
  </form>;
}
