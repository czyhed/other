import {useEffect, useState} from 'react';
import {AdminError} from '../api/adminHttp';
import {loadModelAccess, type AccessKind, type ModelAccess} from '../api/modelAccess';
import type {FeaturePageProps} from '../shell/page';

export type AccessRows = ReadonlyMap<string, ModelAccess | null>;

/** The current API exposes one policy per target. Bound in-flight reads and cancel on tab changes. */
export function useModelAccessRows(kind: AccessKind, ids: string[], revision: number, {signal, expire}: FeaturePageProps): AccessRows {
  const key = JSON.stringify(ids);
  const [snapshot, setSnapshot] = useState<{key: string; revision: number; rows: AccessRows}>();
  useEffect(() => {
    const wanted: string[] = JSON.parse(key);
    if (!wanted.length) return;
    const controller = new AbortController();
    const request = AbortSignal.any([signal, controller.signal]);
    const rows = new Map<string, ModelAccess | null>();
    let index = 0;
    async function read() {
      while (index < wanted.length && !request.aborted) {
        const id = wanted[index++];
        try {
          rows.set(id, await loadModelAccess(kind, id, request));
        } catch (error) {
          if (request.aborted) return;
          if (error instanceof AdminError && error.status === 401) {
            controller.abort();
            expire();
            return;
          }
          rows.set(id, null);
        }
      }
    }
    void Promise.all(Array.from({length: Math.min(6, wanted.length)}, read)).then(() => {
      if (!request.aborted) setSnapshot({key, revision, rows});
    });
    return () => controller.abort();
  }, [key, kind, revision, signal, expire]);
  return snapshot?.key === key && snapshot.revision === revision ? snapshot.rows : EMPTY_ROWS;
}
const EMPTY_ROWS: AccessRows = new Map();
