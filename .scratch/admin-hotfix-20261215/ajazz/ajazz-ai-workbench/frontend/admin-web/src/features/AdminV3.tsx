import {useLayoutEffect, useRef, type ReactNode} from 'react';
import {Icon, type IconName} from '@ajazz/ui';
import './admin-v3.css';

export function V3Tabs<T extends string>({label, items, value, onChange}: {
  label: string; items: readonly (readonly [T, string])[]; value: T; onChange: (value: T) => void;
}) {
  return <div className="v3-segments" role="group" aria-label={label}>
    {items.map(([id, title]) => <button key={id} type="button" aria-pressed={id === value}
      onClick={() => onChange(id)}>{title}</button>)}
  </div>;
}

export function V3PanelHead({id, title, icon, steel, note, action}: {
  id: string; title: string; icon: IconName; steel?: boolean; note?: ReactNode; action?: ReactNode;
}) {
  return <header className="v3-panel-head"><div className="v3-unit">
    <span className={`v3-symbol${steel ? ' v3-steel' : ''}`}><Icon name={icon} size={16} /></span>
    <h2 id={id}>{title}</h2>{note != null && <small>{note}</small>}
  </div>{action}</header>;
}

export function V3Table({label, columns, children, empty}: {
  label: string; columns: readonly (string | readonly [string, 'numeric' | 'actions'])[];
  children?: ReactNode; empty?: string;
}) {
  return <div className="v3-panel-body"><div className="v3-scroller" role="region" aria-label={label} tabIndex={0}>
    <table aria-label={label}><thead><tr>{columns.map(column => typeof column === 'string' ?
      <th scope="col" key={column}>{column}</th> : <th scope="col" className={`v3-${column[1]}`} key={column[0]}>{column[0]}</th>)}</tr></thead>
      <tbody>{empty ? <tr><td className="v3-empty" colSpan={columns.length}>{empty}</td></tr> : children}</tbody>
    </table>
  </div></div>;
}

export function V3Dialog({title, onClose, busy = false, scrollBody = false, children}: {
  title: string; onClose: () => void; busy?: boolean; scrollBody?: boolean; children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useLayoutEffect(() => {
    if (!busy) return;
    // Chromium can dispatch a non-cancelable cancel event on Escape.
    const dialog = ref.current!;
    dialog.setAttribute('closedby', 'none');
    return () => dialog.removeAttribute('closedby');
  }, [busy]);
  useLayoutEffect(() => {
    const dialog = ref.current!;
    const opener = document.activeElement;
    dialog.showModal();
    return () => {
      dialog.close();
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus();
    };
  }, []);
  return <dialog className={scrollBody ? 'v3-dialog v3-dialog-scroll-body' : 'v3-dialog'} ref={ref}
    aria-labelledby="v3-dialog-title" aria-busy={busy} onCancel={event => {
      event.preventDefault();
      if (!busy) onClose();
    }}><header className="v3-dialog-head"><h2 id="v3-dialog-title">{title}</h2>
      <button type="button" className="v3-btn" onClick={onClose} disabled={busy}>关闭</button></header>
    {scrollBody ? <div className="v3-dialog-body">{children}</div> : children}
  </dialog>;
}
