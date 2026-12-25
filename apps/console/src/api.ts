export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(path, {
    credentials: 'include',
    ...init,
    headers: {
      ...(init.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }),
      ...(init.headers || {}),
    },
  });
  if (!res.ok) {
    let msg = `${res.status} ${res.statusText}`;
    const text = await res.text().catch(() => '');
    if (text) {
      try {
        const data = JSON.parse(text) as { detail?: unknown; message?: unknown };
        if (typeof data?.detail === 'string') {
          msg = data.detail;
        } else if (Array.isArray(data?.detail)) {
          msg = data.detail
            .map((item) => {
              if (typeof item === 'string') return item;
              if (item && typeof item === 'object' && 'msg' in item) {
                const loc = Array.isArray((item as { loc?: unknown[] }).loc)
                  ? (item as { loc: unknown[] }).loc.join('.')
                  : '';
                return loc ? `${loc}: ${String((item as { msg: unknown }).msg)}` : String((item as { msg: unknown }).msg);
              }
              return JSON.stringify(item);
            })
            .join('; ');
        } else if (typeof data?.message === 'string') {
          msg = data.message;
        } else {
          msg = text;
        }
      } catch {
        msg = text;
      }
    }
    throw new Error(msg);
  }
  if (res.status === 204) return undefined as T;
  const ct = res.headers.get('content-type') || '';
  if (ct.includes('application/json')) {
    return res.json() as Promise<T>;
  }
  return res.text() as unknown as Promise<T>;
}

export function getErrorMessage(err: unknown): string {
  if (err instanceof Error) return err.message;
  if (typeof err === 'string') return err;
  return 'Unexpected request failure';
}

export function asArray<T>(input: T[] | { items?: T[] } | null | undefined): T[] {
  if (!input) return [];
  if (Array.isArray(input)) return input;
  if (Array.isArray(input.items)) return input.items;
  return [];
}

export function formatBytes(bytes: number | null | undefined): string {
  if (!bytes || bytes <= 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  const idx = Math.min(units.length - 1, Math.floor(Math.log(bytes) / Math.log(1024)));
  return `${(bytes / 1024 ** idx).toFixed(idx === 0 ? 0 : 1)} ${units[idx]}`;
}

export function formatDate(iso?: string | null): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toISOString().replace('T', ' ').slice(0, 19) + 'Z';
}

export type SectionId =
  | 'overview'
  | 'files'
  | 'dam'
  | 'pools'
  | 'providers'
  | 'media'
  | 'sites'
  | 'workflows'
  | 'sync'
  | 'keys'
  | 'backups';

export type OperatingMode = 'workspace' | 'desktop' | 'focus';

export type ConsoleAppId =
  | 'explorer'
  | 'storage-pools'
  | 'providers'
  | 'dam-search'
  | 'media-player'
  | 'sites-manager'
  | 'terminal'
  | 'code-editor'
  | 'resource-monitor'
  | 'process-manager'
  | 'transfers'
  | 'workflows-plugins'
  | 'backups-recovery'
  | 'sync-manager'
  | 'api-keys'
  | 'audit-notifications'
  | 'settings';

export interface SystemMetricsResp {
  timestamp: string;
  platform: string;
  python: string;
  cpu: {
    cpu_count: number | null;
    load_avg_1m: number | null;
    process_user_sec: number;
    process_system_sec: number;
  };
  memory: {
    total_bytes: number | null;
    available_bytes: number | null;
    used_bytes: number | null;
    process_rss_bytes: number | null;
  };
  local_disk: {
    path: string;
    total_bytes: number;
    used_bytes: number;
    free_bytes: number;
  };
  application: {
    http_requests_total: number;
    active_transfers: number;
    media_cache_hits: number;
    media_cache_misses: number;
    cache_hit_ratio: number | null;
    active_tus_uploads: number;
    jobs_by_status: Record<string, number>;
    providers_by_health: Record<string, number>;
    storage_by_class: Array<{ storage_class: string; obj_count: number; total_bytes: number }>;
  };
}

export interface WorkspaceEventRecord {
  id: number;
  workspace_id: string;
  event_type: string;
  resource_type: string;
  resource_id: string;
  summary: string;
  detail: Record<string, unknown>;
  created_at: string;
}

export interface TusUploadRecord {
  id: string;
  bucket_id: string;
  object_key: string;
  mime_type: string;
  storage_class: string;
  upload_length: number;
  upload_offset: number;
  status: string;
  finalized_object_id?: string | null;
  expires_at: string;
  created_at: string;
  updated_at: string;
}

export interface MemberWorkspace {
  id: string;
  slug: string;
  name: string;
  quota_bytes: number;
  used_bytes: number;
  member_role?: string;
  created_at: string;
}

export interface ObjectVersionRecord {
  id: string;
  object_id: string;
  version_number: number;
  size_bytes: number;
  sha256: string;
  etag: string;
  mime_type: string;
  is_current: number | boolean;
  created_at: string;
}

export interface HealthResp {
  status: string;
  version: string;
  needs_setup: boolean;
  database: string;
  ffmpeg_available: boolean;
  ffprobe_available?: boolean;
}

export interface MeResp {
  user_id?: string;
  email: string;
  role: string;
  workspace_id: string;
}

export interface UsageResp {
  workspace_id?: string;
  quota_bytes: number;
  used_bytes: number;
  stored_bytes: number;
  object_count: number;
  temp_object_count: number;
  queued_jobs: number;
  site_count: number;
}

export interface Project {
  id: string;
  workspace_id: string;
  name: string;
  slug: string;
  description?: string;
  created_at: string;
}

export interface Bucket {
  id: string;
  project_id: string;
  name: string;
  visibility: string;
  storage_class: string;
  default_provider_id?: string | null;
  quota_bytes?: number | null;
  created_at: string;
}

export interface StorageProvider {
  id: string;
  name: string;
  kind: string;
  storage_class_default: string;
  config: Record<string, unknown>;
  capabilities: Record<string, unknown>;
  is_enabled: boolean;
  health_status: string;
  health_detail?: string | null;
  last_checked_at?: string | null;
  created_at: string;
}

export interface TelegramDialog {
  peer_id: string;
  title: string;
  kind: string;
  username?: string | null;
}

export interface ObjectLocation {
  id: string;
  provider_id: string;
  physical_key: string;
  replica_role: string;
  status: string;
  size_bytes: number;
  sha256: string;
  verified_at?: string | null;
}

export interface ObjectTag {
  tag: string;
  color?: string;
  created_at?: string;
}

export interface StorageObject {
  id: string;
  workspace_id?: string;
  bucket_id: string;
  object_key: string;
  mime_type: string;
  size_bytes: number;
  sha256: string;
  storage_class: string;
  is_deleted?: number | boolean;
  expires_at?: string | null;
  created_at: string;
  updated_at?: string;
  metadata?: Record<string, unknown>;
  locations?: ObjectLocation[];
  tags?: Array<string | ObjectTag>;
}

export interface StoragePool {
  id: string;
  workspace_id: string;
  name: string;
  purpose: string;
  storage_class: string;
  replication_count: number;
  min_free_bytes: number;
  max_object_bytes?: number | null;
  read_preference: string;
  write_preference: string;
  retention_days?: number | null;
  created_at: string;
  updated_at: string;
}

export interface PoolMember {
  pool_id: string;
  provider_id: string;
  provider_name?: string;
  provider_kind?: string;
  priority: number;
  weight: number;
  storage_cost_per_gb: number;
  transfer_cost_per_gb: number;
  bandwidth_budget_mbps?: number | null;
  maintenance_mode: number | boolean;
  avg_latency_ms: number;
}

export interface PlacementDecision {
  id: string;
  object_id?: string | null;
  pool_id?: string | null;
  chosen_provider_id: string;
  reason: string;
  score_json?: string | Record<string, unknown>;
  scores?: Record<string, unknown>;
  created_at: string;
}

export interface CollectionRecord {
  id: string;
  name: string;
  description: string;
  color_label: string;
  is_smart: number | boolean;
  smart_query?: string | null;
  item_count?: number;
  created_at: string;
  updated_at: string;
}

export interface DuplicateGroup {
  sha256: string;
  size_bytes: number;
  object_count?: number;
  count?: number;
  reclaimable_bytes?: number;
  wasted_bytes?: number;
  objects?: StorageObject[];
  object_ids?: string[];
}

export interface WorkflowRecord {
  id: string;
  name: string;
  event_type: string;
  bucket_filter?: string | null;
  conditions_json?: string;
  conditions?: Record<string, unknown>;
  actions_json?: string;
  actions?: Array<Record<string, unknown>>;
  is_enabled: number | boolean;
  created_at: string;
  updated_at: string;
}

export interface WorkflowRunRecord {
  id: string;
  workflow_id: string;
  event_id: string;
  status: string;
  detail_json?: string;
  detail?: Record<string, unknown>;
  created_at: string;
}

export interface PluginRecord {
  id: string;
  name: string;
  version: string;
  category: string;
  manifest_json?: string;
  manifest?: Record<string, unknown>;
  config_json?: string;
  config?: Record<string, unknown>;
  is_enabled: number | boolean;
  health_status: string;
  created_at: string;
  updated_at: string;
}

export interface SiteRecord {
  id: string;
  project_id: string;
  slug: string;
  name: string;
  active_deployment_id?: string | null;
  spa_fallback: number | boolean;
  created_at: string;
}

export interface DeploymentRecord {
  id: string;
  site_id: string;
  version_number: number;
  status: string;
  file_count: number;
  total_bytes: number;
  created_at: string;
}

export interface DomainRecord {
  id: string;
  site_id: string;
  hostname: string;
  verification_token?: string;
  status?: string;
  verified_at?: string | null;
  created_at: string;
}

export interface SyncMapping {
  id: string;
  bucket_id: string;
  local_path: string;
  remote_prefix: string;
  direction: string;
  status: string;
  last_synced_at?: string | null;
}

export interface SyncConflict {
  id: string;
  mapping_id: string;
  object_key?: string;
  local_path?: string;
  reason?: string;
  resolution?: string | null;
  created_at: string;
}

export interface ProcessingJob {
  id: string;
  job_type: string;
  status: string;
  attempts: number;
  max_attempts: number;
  error_message?: string | null;
  created_at: string;
}

export interface ApiKeyRecord {
  id: string;
  name: string;
  key_prefix: string;
  scopes_json?: string;
  revoked_at?: string | null;
  created_at: string;
}

export interface BackupRecord {
  id: string;
  archive_path: string;
  object_count: number;
  size_bytes: number;
  checksum_sha256: string;
  status: string;
  created_at: string;
}

export interface AuditEvent {
  id: string;
  action: string;
  resource_type: string;
  resource_id: string;
  created_at: string;
}
