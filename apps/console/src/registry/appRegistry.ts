import type { ConsoleAppId } from '../api';

export type LauncherCategory =
  | 'STORAGE'
  | 'HOSTING'
  | 'MEDIA'
  | 'DEVELOPMENT'
  | 'SYSTEM'
  | 'ADMINISTRATION';

export interface ConsoleAppDescriptor {
  id: ConsoleAppId;
  title: string;
  category: LauncherCategory;
  description: string;
  allowMultiple: boolean;
  defaultSize: { width: number; height: number };
  keywords: string;
}

export const CONSOLE_APP_REGISTRY: ConsoleAppDescriptor[] = [
  {
    id: 'explorer',
    title: 'STOWPOST Explorer',
    category: 'STORAGE',
    description: 'Dual-pane virtualized file & bucket explorer with cross-provider operations.',
    allowMultiple: true,
    defaultSize: { width: 920, height: 600 },
    keywords: 'files buckets folders trash temporary versions shared explorer',
  },
  {
    id: 'storage-pools',
    title: 'Storage Pools',
    category: 'STORAGE',
    description: 'Policy-driven placement, replication members & decision logs.',
    allowMultiple: false,
    defaultSize: { width: 880, height: 560 },
    keywords: 'pools placement replication durability storage class',
  },
  {
    id: 'providers',
    title: 'Connected Providers',
    category: 'STORAGE',
    description: 'Local disk, S3/R2, WebDAV, SeaweedFS, Ceph, and Telegram adapters.',
    allowMultiple: false,
    defaultSize: { width: 860, height: 560 },
    keywords: 'providers local s3 r2 telegram webdav health connect',
  },
  {
    id: 'dam-search',
    title: 'DAM & Operator Search',
    category: 'STORAGE',
    description: 'FTS5 search operators, collections, tags, saved searches & duplicates.',
    allowMultiple: true,
    defaultSize: { width: 880, height: 580 },
    keywords: 'search operators tags collections duplicates batch',
  },
  {
    id: 'sync-manager',
    title: 'Folder Synchronization',
    category: 'STORAGE',
    description: '3-tree snapshot mappings, conflict resolution & deletion guard.',
    allowMultiple: false,
    defaultSize: { width: 840, height: 520 },
    keywords: 'sync conflicts snapshots folders',
  },
  {
    id: 'sites-manager',
    title: 'Websites & Domains Control',
    category: 'HOSTING',
    description: 'Static site releases, deployment compare, rollback & DNS domains.',
    allowMultiple: false,
    defaultSize: { width: 900, height: 580 },
    keywords: 'sites websites deployments compare rollback domains tls',
  },
  {
    id: 'process-manager',
    title: 'Process & Job Manager',
    category: 'HOSTING',
    description: 'Inspect, retry, or cancel worker jobs, transcodes, GC & verifications.',
    allowMultiple: false,
    defaultSize: { width: 860, height: 520 },
    keywords: 'jobs workers queue processes retry cancel',
  },
  {
    id: 'media-player',
    title: 'Media Preview & HLS Player',
    category: 'MEDIA',
    description: 'Responsive WebP/AVIF inspector and HLS.js / Range video player.',
    allowMultiple: true,
    defaultSize: { width: 820, height: 560 },
    keywords: 'media image video hls player preview poster streaming',
  },
  {
    id: 'terminal',
    title: 'STOWPOST Terminal',
    category: 'DEVELOPMENT',
    description: 'xterm.js CLI command environment backed by authorized server commands.',
    allowMultiple: true,
    defaultSize: { width: 820, height: 500 },
    keywords: 'terminal cli console shell stowpost doctor commands',
  },
  {
    id: 'code-editor',
    title: 'Configuration & Code Editor',
    category: 'DEVELOPMENT',
    description: 'Monaco editor for HTML/CSS/JS/YAML configs with conflict comparison.',
    allowMultiple: true,
    defaultSize: { width: 900, height: 600 },
    keywords: 'editor monaco code html yaml json config site deploy',
  },
  {
    id: 'workflows-plugins',
    title: 'Workflows, Plugins & MCP',
    category: 'DEVELOPMENT',
    description: 'Declarative event rules, sandboxed plugins & MCP tool registry.',
    allowMultiple: false,
    defaultSize: { width: 880, height: 560 },
    keywords: 'workflows automation webhooks plugins mcp tools',
  },
  {
    id: 'resource-monitor',
    title: 'Resource Monitor',
    category: 'SYSTEM',
    description: 'Real CPU, RAM, local disk, cache hit ratio & uPlot time-series metrics.',
    allowMultiple: false,
    defaultSize: { width: 880, height: 560 },
    keywords: 'monitor cpu memory disk network prometheus uplot metrics',
  },
  {
    id: 'transfers',
    title: 'Transfer Manager (TUS)',
    category: 'SYSTEM',
    description: 'Track, pause, resume, retry or abort chunked TUS resumable uploads.',
    allowMultiple: false,
    defaultSize: { width: 820, height: 500 },
    keywords: 'transfers tus uppy uploads resume progress queue',
  },
  {
    id: 'backups-recovery',
    title: 'Backups & Recovery Centre',
    category: 'SYSTEM',
    description: 'Tar/gzip snapshots, isolated restore verification, portability export & GC.',
    allowMultiple: false,
    defaultSize: { width: 880, height: 560 },
    keywords: 'backups restore portability export import gc diagnostics',
  },
  {
    id: 'audit-notifications',
    title: 'Event Stream & Audit Logs',
    category: 'SYSTEM',
    description: 'Real-time SSE workspace events, alerts & immutable audit trail.',
    allowMultiple: false,
    defaultSize: { width: 840, height: 520 },
    keywords: 'events notifications sse logs audit activity',
  },
  {
    id: 'api-keys',
    title: 'Users, Workspaces & API Keys',
    category: 'ADMINISTRATION',
    description: 'Scoped API keys, multi-workspace switching & identity controls.',
    allowMultiple: false,
    defaultSize: { width: 860, height: 540 },
    keywords: 'keys tokens permissions workspaces users roles security',
  },
  {
    id: 'settings',
    title: 'Workspace Settings & Shortcuts',
    category: 'ADMINISTRATION',
    description: 'Density, theme tokens, keyboard shortcuts & saved workspace reset.',
    allowMultiple: false,
    defaultSize: { width: 780, height: 520 },
    keywords: 'settings preferences theme density shortcuts layout reset',
  },
];

export const APP_BY_ID: Record<ConsoleAppId, ConsoleAppDescriptor> = CONSOLE_APP_REGISTRY.reduce(
  (acc, item) => {
    acc[item.id] = item;
    return acc;
  },
  {} as Record<ConsoleAppId, ConsoleAppDescriptor>
);
