const labels = {
  loading: '正在加载…',
  empty: '暂无数据',
  unavailable: '暂不可用',
  forbidden: '无权限访问',
};

type Props = {
  kind: keyof typeof labels;
  title?: string;
  message?: string;
  retry?: () => void;
};

export function DataState({kind, title = labels[kind], message, retry}: Props) {
  return <section className={`admin-card data-state data-state-${kind}`}>
    <div role="status"><p className="data-state-title">{title}</p>{message && <p>{message}</p>}</div>
    {retry && <button className="quiet-admin-button" type="button" onClick={retry}>重试</button>}
  </section>;
}
