export function modelName(id: string) {
  const name = id.slice(id.lastIndexOf('/') + 1) || id;
  return /^(?:gpt-image-|gemini-nano-banana-)/.test(name) ? `${name}-生图` : name;
}

/** Historical usage keeps a retired model visible, labelled instead of hidden. */
export function usageModelName(id: string, catalog: ReadonlyMap<string, string> | null) {
  if (!catalog) return undefined;
  return catalog.get(id) ?? `${modelName(id)}（已移除）`;
}
