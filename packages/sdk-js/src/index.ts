export interface StowpostClientOptions {
  baseUrl: string;
  apiKey?: string;
}

export class StowpostClient {
  private readonly baseUrl: string;
  private readonly apiKey?: string;

  constructor(options: StowpostClientOptions) {
    this.baseUrl = options.baseUrl.replace(/\/+$/, '');
    this.apiKey = options.apiKey;
  }

  private headers(extra: Record<string, string> = {}): Record<string, string> {
    const out: Record<string, string> = { ...extra };
    if (this.apiKey) out['X-API-Key'] = this.apiKey;
    return out;
  }

  async health(): Promise<Record<string, unknown>> {
    const res = await fetch(`${this.baseUrl}/v1/health`);
    if (!res.ok) throw new Error(`Health failed: ${res.status}`);
    return res.json() as Promise<Record<string, unknown>>;
  }

  async uploadBlob(bucketId: string, objectKey: string, blob: Blob, ttlSeconds?: number): Promise<Record<string, unknown>> {
    const fd = new FormData();
    fd.append('bucket_id', bucketId);
    fd.append('object_key', objectKey);
    if (ttlSeconds !== undefined) fd.append('ttl_seconds', String(ttlSeconds));
    fd.append('file', blob, objectKey.split('/').pop() || 'file');
    const path = ttlSeconds !== undefined ? '/v1/temp' : '/v1/objects';
    const res = await fetch(`${this.baseUrl}${path}`, {
      method: 'POST',
      headers: this.headers(),
      body: fd,
    });
    if (!res.ok) throw new Error(`Upload failed: ${res.status}`);
    return res.json() as Promise<Record<string, unknown>>;
  }

  async listObjects(bucketId?: string): Promise<{ items: Array<Record<string, unknown>> }> {
    const q = bucketId ? `?bucket_id=${encodeURIComponent(bucketId)}` : '';
    const res = await fetch(`${this.baseUrl}/v1/objects${q}`, { headers: this.headers() });
    if (!res.ok) throw new Error(`List failed: ${res.status}`);
    return res.json() as Promise<{ items: Array<Record<string, unknown>> }>;
  }

  async search(query: string): Promise<{ items: Array<Record<string, unknown>> }> {
    const res = await fetch(`${this.baseUrl}/v1/search?q=${encodeURIComponent(query)}`, {
      headers: this.headers(),
    });
    if (!res.ok) throw new Error(`Search failed: ${res.status}`);
    return res.json() as Promise<{ items: Array<Record<string, unknown>> }>;
  }

  async signedUrl(objectId: string, expiresInSeconds = 900): Promise<Record<string, unknown>> {
    const res = await fetch(`${this.baseUrl}/v1/objects/${encodeURIComponent(objectId)}/signed-url`, {
      method: 'POST',
      headers: this.headers({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ expires_in_seconds: expiresInSeconds }),
    });
    if (!res.ok) throw new Error(`Signed URL failed: ${res.status}`);
    return res.json() as Promise<Record<string, unknown>>;
  }

  async deleteObject(objectId: string): Promise<void> {
    const res = await fetch(`${this.baseUrl}/v1/objects/${encodeURIComponent(objectId)}`, {
      method: 'DELETE',
      headers: this.headers(),
    });
    if (!res.ok) throw new Error(`Delete failed: ${res.status}`);
  }

  imageUrl(objectId: string, opts: { width?: number; format?: string } = {}): string {
    const params = new URLSearchParams();
    if (opts.width) params.set('w', String(opts.width));
    if (opts.format) params.set('format', opts.format);
    const qs = params.toString();
    return `${this.baseUrl}/images/${encodeURIComponent(objectId)}${qs ? `?${qs}` : ''}`;
  }

  videoUrl(objectId: string): string {
    return `${this.baseUrl}/videos/${encodeURIComponent(objectId)}`;
  }
}
