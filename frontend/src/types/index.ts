export interface TagItem {
  tag_name: string
  alias_zh?: string | null
  category: string
  confidence: number
  source_type: 'manual_add' | 'manual_remove' | 'ai_model'
  model_id: string
}

export interface MediaItem {
  location_id: number
  content_hash: string
  file_path: string
  dir_path: string
  filename: string
  ext: string
  file_size: number
  width: number
  height: number
  media_type: 'image' | 'gif' | 'video' | string
  duration_sec: number
  rating: string
  nsfw_score: number
  ai_source: string
  ai_score: number
  status: string
  volume_name: string
  volume_online: boolean
  is_protected: boolean
  mtime: number
  ctime: number
  thumb_url: string
  raw_url: string
  ocr_text?: string
  tags: TagItem[]
  similarity?: number | null
}

export interface DedupGroup {
  group_id: number
  match_type: string
  avg_similarity: number
  items: MediaItem[]
}

export interface ScanRootItem {
  id: number
  path: string
  label: string
  included: boolean
  is_protected: boolean
  scan_subdirs: boolean
  participate_dedup: boolean
  watch_enabled: boolean
  ocr_enabled?: boolean
  ignore_patterns: string
  exists: boolean
  volume_name: string
  volume_online: boolean
}

export interface VolumeItem {
  id: number
  name: string
  mount_point: string
  fs_type: string
  is_removable: boolean
  is_online: boolean
  last_seen_at: string
}

export interface WorkerNodeItem {
  worker_id: string
  name: string
  hostname: string
  device_type: string
  gpu_name: string
  status: 'online' | 'paused' | 'offline'
  paused: boolean
  max_batch_size: number
  throttle_ms: number
  max_concurrency: number
  processed_count: number
  current_speed_ips: number
  last_heartbeat_at: string
}

export interface ModelItem {
  id: string
  name: string
  role: 'tagger' | 'embedder' | 'ai_detector'
  repo_id: string
  model_filename: string
  tags_filename: string
  local_dir: string
  input_size: number
  is_default: boolean
  is_downloaded: boolean
  description: string
  dataset_cutoff?: string
  vocab_label?: string
  download_state: { state: string; message?: string }
}

export interface DownloadTemplate {
  id: string
  name: string
  pattern: string
}

export function formatBytes(bytes: number): string {
  if (!bytes) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let i = 0
  let v = bytes
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024
    i++
  }
  return `${v.toFixed(i === 0 ? 0 : 2)} ${units[i]}`
}

export function formatRatingZh(rating: string): string {
  switch (rating) {
    case 'explicit':
      return 'R18 色情'
    case 'questionable':
      return '擦边/可疑'
    case 'sensitive':
      return '轻微擦边'
    case 'general':
      return '全年龄'
    default:
      return '未分级'
  }
}

export function formatAiSourceZh(src: string): string {
  if (src?.startsWith('metadata_')) return '元数据确认'
  if (src === 'model' || src === 'model_real') return '视觉鉴图'
  return '未视觉鉴图'
}
