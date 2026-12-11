import {useState} from 'react';
import {Icon} from '@ajazz/ui';
import {getGateway} from '../api/telemetry';
import {ReadingBody, useTelemetryReading} from '../features/TelemetryReading';
import {V3Dialog, V3PanelHead, V3Table, V3Tabs} from '../features/AdminV3';
import type {FeaturePageProps} from '../shell/page';

const tabs = [['redaction', '数据脱敏'], ['routes', '上游路由'], ['limits', '限流与重试'], ['log', '治理记录']] as const;
const checkFields = [['消息正文', 'messages[].content'], ['系统提示', 'system / instructions'], ['工具参数', 'tool_calls[].function.arguments']] as const;
const redactKinds = ['邮箱地址', '手机号码', '身份证号', '银行卡号', 'API 密钥和令牌', 'IPv4 地址'];
const unavailable = '此功能尚未连接管理 API，暂不可用。';

export function GatewayPage(props: FeaturePageProps) {
  const [tab, setTab] = useState<typeof tabs[number][0]>('redaction');
  const [dialog, setDialog] = useState<string>();
  return <div className="admin-v3 v3-view">
    <div className="v3-toolbar"><V3Tabs label="网关治理视图" items={tabs} value={tab} onChange={setTab} />
      <button type="button" className="v3-btn" onClick={() => setDialog('测试脱敏与拦截')}><Icon name="activity" size={14} />测试脱敏与拦截</button>
    </div>
    {tab === 'redaction' && <section className="v3-view" aria-label="数据脱敏">
      <div className="v3-governance-grid">
        <section className="v3-card" aria-labelledby="redaction-title">
          <V3PanelHead id="redaction-title" title="脱敏规则" icon="shield" action={<span className="v3-status">未接入</span>} />
          <div className="v3-panel-content v3-form">
            <label className="v3-check-line"><input type="checkbox" disabled />启用脱敏与术语拦截</label>
            <fieldset disabled><legend>检查字段</legend><div className="v3-choices">
              {checkFields.map(([label, hint]) => <label className="v3-choice" key={label}><input type="checkbox" /><span>{label}<small className="v3-secondary">{hint}</small></span></label>)}
            </div></fieldset>
            <fieldset disabled><legend>脱敏类型</legend><div className="v3-choices">
              {redactKinds.map(label => <label className="v3-choice" key={label}><input type="checkbox" />{label}</label>)}
            </div></fieldset>
            <label>遮盖文本<input className="v3-field" placeholder="[已脱敏]" disabled /></label>
            <div className="v3-dialog-actions"><button className="v3-btn v3-btn-primary" disabled>保存脱敏规则</button></div>
          </div>
        </section>
        <section className="v3-card" aria-labelledby="glossary-title">
          <V3PanelHead id="glossary-title" title="术语表拦截" icon="file" steel action={<button type="button" className="v3-btn v3-btn-primary"
            onClick={() => setDialog('上传术语表')}><Icon name="plus" size={14} />上传术语表</button>} />
          <p className="v3-panel-content v3-terms">选定字段命中启用术语时，拦截请求。支持单列 CSV 或每行一个术语的 TXT。</p>
          <V3Table label="术语表" columns={['术语表', ['术语数', 'numeric'], '状态', ['操作', 'actions']]} empty="术语表接口未接入" />
        </section>
      </div>
      <p className="v3-terms">治理配置尚未接入；此页面未读取或修改服务端脱敏规则。</p>
    </section>}
    {tab === 'routes' && <GatewayRoutes {...props} onDetails={setDialog} />}
    {tab === 'limits' && <section className="v3-card v3-narrow-panel" aria-labelledby="limits-title">
      <V3PanelHead id="limits-title" title="请求保护" icon="activity" steel action={<span className="v3-status">未接入</span>} />
      <div className="v3-panel-content v3-form">
        <label className="v3-check-line"><input type="checkbox" disabled />启用每个 API Key 的请求频率限制</label>
        <div className="v3-form-fields"><label>每分钟请求上限<input type="number" className="v3-field" disabled /></label>
          <label>单次上游超时（秒）<input type="number" className="v3-field" disabled /></label></div>
        <label>最多重试次数<input type="number" className="v3-field" disabled /></label>
        <label className="v3-check-line"><input type="checkbox" disabled />上游超时或 5xx 时尝试备用渠道</label>
        <p className="v3-terms">流式响应开始输出后停止换渠道重试。{unavailable}</p>
        <div className="v3-dialog-actions"><button className="v3-btn v3-btn-primary" disabled>保存请求保护</button></div>
      </div>
    </section>}
    {tab === 'log' && <div className="v3-view"><section className="v3-card" aria-labelledby="governance-log-title">
      <V3PanelHead id="governance-log-title" title="治理记录" icon="file" steel note="配置变更和测试" />
      <V3Table label="治理记录列表" columns={['时间', '操作', '对象', '结果']} empty="治理记录接口未接入" />
    </section><p className="v3-terms">只记录处理结果和命中数量，不在列表中展示请求正文。</p></div>}
    {dialog && <V3Dialog title={dialog} onClose={() => setDialog(undefined)}>
      <div className="v3-form">
        {dialog === '测试脱敏与拦截' ? <>
          <label>测试字段<select className="v3-field" disabled>{checkFields.map(([label]) => <option key={label}>{label}</option>)}</select></label>
          <label>测试文本<textarea rows={4} className="v3-field" placeholder="输入一段模拟文本" disabled /></label>
          <div className="v3-unit"><button className="v3-btn" disabled>填入脱敏示例</button><button className="v3-btn" disabled>填入拦截示例</button>
            <button className="v3-btn v3-btn-primary" disabled>运行测试</button></div>
        </> : dialog === '上传术语表' ? <>
          <label>术语表文件<input type="file" className="v3-field" accept=".csv,.txt" disabled /></label>
          <p className="v3-terms">使用 UTF-8 编码，CSV 可包含「术语」表头，TXT 每行一个术语。</p>
          <label className="v3-check-line"><input type="checkbox" disabled />上传后立即启用拦截</label>
          <div className="v3-dialog-actions"><button className="v3-btn v3-btn-primary" disabled>确认上传</button></div>
        </> : <>
          <label>优先级<input type="number" className="v3-field" disabled /></label>
          <label className="v3-check-line"><input type="checkbox" disabled />启用这个渠道</label>
          <div className="v3-dialog-actions"><button className="v3-btn v3-btn-primary" disabled>保存渠道</button></div>
        </>}
        <p className="v3-terms">{unavailable}</p>
      </div>
    </V3Dialog>}
  </div>;
}

function GatewayRoutes(props: FeaturePageProps & {onDetails: (title: string) => void}) {
  const {result, refresh} = useTelemetryReading(getGateway, props);
  return <div className="v3-view"><section className="v3-card" aria-label="固定渠道清单">
    <V3PanelHead id="routes-title" title="上游渠道" icon="network" steel note="优先级数字越小，越先尝试"
      action={<button type="button" className="v3-btn" onClick={refresh}>刷新</button>} />
    <div className="v3-reading"><ReadingBody result={result} subject="固定渠道清单">
      {data => <V3Table label="上游渠道列表" columns={['渠道', '提供商', '角色', ['优先级', 'numeric'], '健康', ['操作', 'actions']]}
        empty={!data.channels.length ? '暂无固定渠道' : undefined}>
        {data.channels.map(channel => <tr key={channel.id}><th scope="row">{channel.id}
          <small className="v3-secondary">{channel.models.join('、') || '未列出模型'}</small></th>
          <td>—</td><td>—</td><td className="v3-numeric">—</td><td><span className="v3-status">未检测</span></td>
          <td className="v3-actions"><button type="button" className="v3-btn" onClick={() => props.onDetails('编辑渠道')}>编辑</button></td>
        </tr>)}
      </V3Table>}
    </ReadingBody></div>
  </section><p className="v3-terms">渠道和模型来自网关只读清单。未返回的提供商、角色、优先级和健康状态不作推断。</p></div>;
}
