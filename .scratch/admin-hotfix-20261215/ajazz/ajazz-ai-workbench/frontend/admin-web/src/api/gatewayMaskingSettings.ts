import {adminRequest} from './adminHttp';

export type MaskingRule = {kind: string; prefix?: string; regex?: string};
export type MaskingSettings = {
  revision: string;
  words: string[];
  any_case: boolean;
  whole: boolean;
  enabled: boolean;
  rules: MaskingRule[];
};

export type MaskingChange = Pick<MaskingSettings, 'words' | 'any_case' | 'whole'>
  | Pick<MaskingSettings, 'enabled'> | Pick<MaskingSettings, 'rules'>;

const path = 'gateway/masking/settings';
const nonempty = (value: unknown) => typeof value === 'string' && !!value.trim();

// A partial readback must never become the basis for replacing an entire list.
async function readSettings(response: Response): Promise<MaskingSettings> {
  const data: MaskingSettings = await response.json();
  if (!nonempty(data?.revision) || !Array.isArray(data.words) || !data.words.every(nonempty) ||
      ![data.any_case, data.whole, data.enabled].every(flag => typeof flag === 'boolean') ||
      !Array.isArray(data.rules) || !data.rules.every(rule => nonempty(rule?.kind) &&
        ((nonempty(rule.prefix) && rule.regex === undefined) || (nonempty(rule.regex) && rule.prefix === undefined)))) {
    throw new Error('Invalid masking settings');
  }
  const {revision, words, any_case, whole, enabled} = data;
  const rules = data.rules.map(({kind, prefix, regex}) => prefix ? {kind, prefix} : {kind, regex});
  return {revision, words, any_case, whole, enabled, rules};
}

export function saveMaskingSettings(revision: string, change: MaskingChange, csrf: string, signal: AbortSignal) {
  return adminRequest(path, {method:'PUT', csrf, signal, body:{expected_revision:revision, ...change}}).then(readSettings);
}

export function getMaskingSettings(signal: AbortSignal) {
  return adminRequest(path, {signal}).then(readSettings);
}
