const UPLOAD_INDEX_PREFIX = /^\d{6}__/;

export function scanFileName(preview: string | undefined): string | null {
  if (!preview || preview.startsWith("blob:") || preview.startsWith("data:")) return null;
  const segment = preview.split(/[?#]/, 1)[0].split("/").pop();
  if (!segment) return null;
  let name = segment;
  try {
    name = decodeURIComponent(segment);
  } catch {}
  return name.replace(UPLOAD_INDEX_PREFIX, "") || null;
}
