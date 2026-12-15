import { useEffect, useState } from 'react';

const labels = {
  loading: '正在加载…',
  empty: '暂无数据',
  unavailable: '暂不可用',
  forbidden: '无权限访问',
};

// Avoid flashing a card on fast navigation while keeping slow reads visible.
export function LoadingHint({className}: {className?: string}) {
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    const timer = window.setTimeout(() => setVisible(true), 400);
    return () => window.clearTimeout(timer);
  }, []);
  return visible ? <div className={className} role="status"><small>{labels.loading}</small></div> : null;
}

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
