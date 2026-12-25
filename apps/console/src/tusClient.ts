/**
 * TUS v1.0.0 chunked resumable upload client for STOWPOST Console (P28).
 * Persists only cursor metadata (never auth tokens/API keys) in localStorage,
 * keyed per user + bucket + file fingerprint, and clears cleanly on logout.
 */

const TUS_PREFIX = 'stowpost:tus:';
const TUS_VERSION = '1.0.0';
const DEFAULT_CHUNK_BYTES = 256 * 1024;

export interface TusSavedCursor {
  key: string;
  uploadUrl: string;
  bucketId: string;
  filename: string;
  size: number;
  lastModified: number;
  offset: number;
  objectId?: string;
}

export interface TusProgress {
  status: 'uploading' | 'paused' | 'completed' | 'error' | 'cancelled';
  uploadUrl?: string;
  confirmedBytes: number;
  totalBytes: number;
  objectId?: string;
  error?: string;
}

function encodeBase64Utf8(value: string): string {
  const bytes = new TextEncoder().encode(value);
  let bin = '';
  for (let i = 0; i < bytes.length; i += 1) {
    bin += String.fromCharCode(bytes[i]);
  }
  return btoa(bin);
}

export function tusCursorKey(userEmail: string, bucketId: string, file: File): string {
  return `${TUS_PREFIX}${userEmail}:${bucketId}:${file.name}:${file.size}:${file.lastModified}`;
}

export function loadTusCursor(key: string): TusSavedCursor | null {
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as TusSavedCursor;
    return parsed && typeof parsed.uploadUrl === 'string' ? parsed : null;
  } catch {
    return null;
  }
}

export function saveTusCursor(cursor: TusSavedCursor): void {
  try {
    localStorage.setItem(cursor.key, JSON.stringify(cursor));
  } catch {
    // ignore storage quota errors cleanly
  }
}

export function removeTusCursor(key: string): void {
  try {
    localStorage.removeItem(key);
  } catch {
    // ignore
  }
}

export function clearTusCursors(): void {
  try {
    const toRemove: string[] = [];
    for (let i = 0; i < localStorage.length; i += 1) {
      const k = localStorage.key(i);
      if (k && k.startsWith(TUS_PREFIX)) toRemove.push(k);
    }
    for (const k of toRemove) localStorage.removeItem(k);
  } catch {
    // ignore
  }
}

export async function abortTusUpload(uploadUrl: string, cursorKey?: string): Promise<void> {
  await fetch(uploadUrl, {
    method: 'DELETE',
    credentials: 'include',
    headers: { 'Tus-Resumable': TUS_VERSION },
  });
  if (cursorKey) removeTusCursor(cursorKey);
}

export async function uploadFileResumable(opts: {
  file: File;
  bucketId: string;
  userEmail: string;
  onProgress: (p: TusProgress) => void;
  signal: AbortSignal;
  chunkBytes?: number;
}): Promise<{ objectId?: string; uploadUrl: string; confirmedBytes: number }> {
  const { file, bucketId, userEmail, onProgress, signal } = opts;
  const chunkBytes = Math.max(4096, opts.chunkBytes ?? DEFAULT_CHUNK_BYTES);
  const key = tusCursorKey(userEmail, bucketId, file);

  let saved = loadTusCursor(key);
  let uploadUrl = saved?.uploadUrl ?? '';
  let offset = 0;

  if (uploadUrl) {
    const headRes = await fetch(uploadUrl, {
      method: 'HEAD',
      credentials: 'include',
      headers: { 'Tus-Resumable': TUS_VERSION },
      signal,
    });
    if (headRes.ok) {
      const hdrOffset = Number(headRes.headers.get('upload-offset') ?? '0');
      offset = Number.isFinite(hdrOffset) ? hdrOffset : 0;
      const doneId = headRes.headers.get('x-stowpost-object-id') ?? undefined;
      if (headRes.headers.get('x-stowpost-upload-status') === 'completed' || (file.size > 0 && offset >= file.size)) {
        removeTusCursor(key);
        onProgress({ status: 'completed', uploadUrl, confirmedBytes: file.size, totalBytes: file.size, objectId: doneId });
        return { objectId: doneId, uploadUrl, confirmedBytes: file.size };
      }
    } else {
      uploadUrl = '';
      removeTusCursor(key);
    }
  }

  if (!uploadUrl) {
    const metadataPairs = [
      `bucket_id ${encodeBase64Utf8(bucketId)}`,
      `object_key ${encodeBase64Utf8(file.name)}`,
      `mime_type ${encodeBase64Utf8(file.type || 'application/octet-stream')}`,
    ].join(',');

    const createRes = await fetch('/v1/tus', {
      method: 'POST',
      credentials: 'include',
      headers: {
        'Tus-Resumable': TUS_VERSION,
        'Upload-Length': String(file.size),
        'Upload-Metadata': metadataPairs,
      },
      signal,
    });
    if (!createRes.ok) {
      const txt = await createRes.text().catch(() => createRes.statusText);
      throw new Error(txt || `TUS create failed (${createRes.status})`);
    }
    uploadUrl = createRes.headers.get('location') || '';
    if (!uploadUrl) throw new Error('Server omitted Location header on POST /v1/tus');

    const immediateId = createRes.headers.get('x-stowpost-object-id') ?? undefined;
    if (file.size === 0 && immediateId) {
      onProgress({ status: 'completed', uploadUrl, confirmedBytes: 0, totalBytes: 0, objectId: immediateId });
      return { objectId: immediateId, uploadUrl, confirmedBytes: 0 };
    }
    saveTusCursor({
      key,
      uploadUrl,
      bucketId,
      filename: file.name,
      size: file.size,
      lastModified: file.lastModified,
      offset: 0,
    });
  }

  onProgress({ status: 'uploading', uploadUrl, confirmedBytes: offset, totalBytes: file.size });

  let objectId: string | undefined;
  while (offset < file.size) {
    if (signal.aborted) {
      onProgress({ status: 'paused', uploadUrl, confirmedBytes: offset, totalBytes: file.size });
      throw new DOMException('Paused', 'AbortError');
    }
    const end = Math.min(file.size, offset + chunkBytes);
    const slice = file.slice(offset, end);
    const patchRes = await fetch(uploadUrl, {
      method: 'PATCH',
      credentials: 'include',
      headers: {
        'Tus-Resumable': TUS_VERSION,
        'Upload-Offset': String(offset),
        'Content-Type': 'application/offset+octet-stream',
      },
      body: slice,
      signal,
    });

    if (patchRes.status === 409) {
      const srvOffset = Number(patchRes.headers.get('upload-offset') ?? '0');
      if (Number.isFinite(srvOffset) && srvOffset >= 0 && srvOffset <= file.size) {
        offset = srvOffset;
        saveTusCursor({
          key,
          uploadUrl,
          bucketId,
          filename: file.name,
          size: file.size,
          lastModified: file.lastModified,
          offset,
        });
        onProgress({ status: 'uploading', uploadUrl, confirmedBytes: offset, totalBytes: file.size });
        continue;
      }
    }

    if (!patchRes.ok) {
      const txt = await patchRes.text().catch(() => patchRes.statusText);
      throw new Error(txt || `TUS chunk failed (${patchRes.status})`);
    }

    const nextOffset = Number(patchRes.headers.get('upload-offset') ?? String(end));
    offset = Number.isFinite(nextOffset) ? nextOffset : end;
    objectId = patchRes.headers.get('x-stowpost-object-id') ?? objectId;

    saveTusCursor({
      key,
      uploadUrl,
      bucketId,
      filename: file.name,
      size: file.size,
      lastModified: file.lastModified,
      offset,
      objectId,
    });
    onProgress({ status: 'uploading', uploadUrl, confirmedBytes: offset, totalBytes: file.size, objectId });
  }

  removeTusCursor(key);
  onProgress({ status: 'completed', uploadUrl, confirmedBytes: file.size, totalBytes: file.size, objectId });
  return { objectId, uploadUrl, confirmedBytes: file.size };
}
