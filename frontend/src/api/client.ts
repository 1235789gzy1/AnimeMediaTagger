let _onUnauthorized: ((msg: string) => void) | null = null

export function setUnauthorizedHandler(fn: (msg: string) => void) {
  _onUnauthorized = fn
}

async function req<T = any>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    credentials: 'include',
    headers: init?.body instanceof FormData ? undefined : { 'Content-Type': 'application/json' },
    ...init,
  })
  if (!res.ok) {
    let msg = `HTTP ${res.status}`
    try {
      const data = await res.json()
      if (data?.detail) msg = String(data.detail)
    } catch {
      const text = await res.text()
      if (text) msg = text
    }
    if (res.status === 401 && _onUnauthorized && !url.startsWith('/api/auth/')) {
      _onUnauthorized(msg)
    }
    throw new Error(msg)
  }
  return res.json()
}

export const api = {
  // Auth & Windows Hello (WebAuthn)
  getAuthStatus() {
    return req('/api/auth/status')
  },
  loginPassword(username: string, password: string) {
    return req('/api/auth/login', { method: 'POST', body: JSON.stringify({ username, password }) })
  },
  logout() {
    return req('/api/auth/logout', { method: 'POST' })
  },
  webauthnRegisterOptions() {
    return req('/api/auth/webauthn/register/options', { method: 'POST' })
  },
  webauthnRegisterVerify(payload: { challenge_id: string; device_name: string; credential: any }) {
    return req('/api/auth/webauthn/register/verify', { method: 'POST', body: JSON.stringify(payload) })
  },
  webauthnLoginOptions() {
    return req('/api/auth/webauthn/login/options', { method: 'POST' })
  },
  webauthnLoginVerify(payload: { challenge_id: string; credential: any }) {
    return req('/api/auth/webauthn/login/verify', { method: 'POST', body: JSON.stringify(payload) })
  },
  deleteWebauthnCred(id: number) {
    return req(`/api/auth/webauthn/${id}`, { method: 'DELETE' })
  },
  // Gallery
  searchGallery(params: Record<string, any>) {
    const sp = new URLSearchParams()
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') sp.set(k, String(v))
    })
    return req(`/api/gallery/search?${sp.toString()}`)
  },
  autocompleteTags(q: string, mode: 'search' | 'manual' = 'search') {
    return req(`/api/gallery/autocomplete?q=${encodeURIComponent(q)}&mode=${mode}`)
  },
  getMediaDetail(locationId: number) {
    return req(`/api/gallery/item/${locationId}`)
  },
  updateManualTags(payload: {
    content_hashes: string[]
    add_tags?: { tag_name: string; category: string; alias_zh?: string }[]
    remove_tags?: string[]
  }) {
    return req('/api/gallery/tags/manual', { method: 'POST', body: JSON.stringify(payload) })
  },
  renameItem(locationId: number, newFilename: string) {
    return req(`/api/gallery/item/${locationId}/rename`, {
      method: 'POST',
      body: JSON.stringify({ new_filename: newFilename }),
    })
  },
  moveItem(locationId: number, targetDir: string) {
    return req(`/api/gallery/item/${locationId}/move`, {
      method: 'POST',
      body: JSON.stringify({ target_dir: targetDir }),
    })
  },
  deleteItem(locationId: number, forceProtected = false) {
    return req(`/api/gallery/item/${locationId}?force_protected=${forceProtected}`, {
      method: 'DELETE',
    })
  },
  batchTagByFolder(payload: {
    base_dir: string
    exclude_dirs?: string[]
    mode: 'fixed_tag' | 'subfolder_as_tag'
    tag_name?: string
    alias_zh?: string
    tag_prefix?: string
    subfolder_level?: number
    category?: string
    dry_run: boolean
  }) {
    return req('/api/gallery/tags/batch-by-folder', {
      method: 'POST',
      body: JSON.stringify(payload),
    })
  },

  // Dedup
  queryDedupGroups(payload: any) {
    return req('/api/dedup/groups', { method: 'POST', body: JSON.stringify(payload) })
  },
  runSelectionAssistant(payload: any) {
    return req('/api/dedup/selection-assistant', { method: 'POST', body: JSON.stringify(payload) })
  },
  deleteDuplicates(payload: { location_ids: number[]; delete_from_disk: boolean; force_protected?: boolean }) {
    return req('/api/dedup/delete', { method: 'POST', body: JSON.stringify(payload) })
  },
  rebuildEmbeddings(modelId = '', dirPrefix = '') {
    const sp = new URLSearchParams()
    if (modelId) sp.set('model_id', modelId)
    if (dirPrefix) sp.set('dir_prefix', dirPrefix)
    const qs = sp.toString() ? `?${sp.toString()}` : ''
    return req(`/api/dedup/rebuild-embeddings${qs}`, { method: 'POST' })
  },
  swapFilenames(locA: number, locB: number, keepOwnExt = true) {
    return req('/api/dedup/swap-names', {
      method: 'POST',
      body: JSON.stringify({ loc_a: locA, loc_b: locB, keep_own_ext: keepOwnExt }),
    })
  },

  // Organize (NSFW / AI Leak / Real Photo)
  filterOrganize(payload: any, preset = '') {
    const qs = preset ? `?preset=${encodeURIComponent(preset)}` : ''
    return req(`/api/organize/filter${qs}`, { method: 'POST', body: JSON.stringify(payload) })
  },
  previewMirrorPaths(payload: any) {
    return req('/api/organize/preview-paths', { method: 'POST', body: JSON.stringify(payload) })
  },
  executeTransfer(payload: any) {
    return req('/api/organize/transfer', { method: 'POST', body: JSON.stringify(payload) })
  },
  getTransferHistory() {
    return req('/api/organize/history')
  },
  undoTransfer(batchId: string) {
    return req(`/api/organize/undo/${encodeURIComponent(batchId)}`, { method: 'POST' })
  },

  // Reverse image search
  reverseSearchImage(file: File, topK = 80, minScore = 0.25, cropMode = false) {
    const fd = new FormData()
    fd.append('file', file)
    return req(`/api/search-image?top_k=${topK}&min_score=${minScore}&crop_mode=${cropMode}`, {
      method: 'POST',
      body: fd,
    })
  },

  // Scan roots & devices
  listScanRoots(libraryType = 'anime') {
    return req(`/api/scan/roots?library_type=${encodeURIComponent(libraryType)}`)
  },
  createScanRoot(payload: any) {
    return req('/api/scan/roots', { method: 'POST', body: JSON.stringify(payload) })
  },
  updateScanRoot(id: number, payload: any) {
    return req(`/api/scan/roots/${id}`, { method: 'PATCH', body: JSON.stringify(payload) })
  },
  deleteScanRoot(id: number) {
    return req(`/api/scan/roots/${id}`, { method: 'DELETE' })
  },
  removeOfflineVolume(volumeId: number, purgeImmediately = false) {
    return req(`/api/scan/volumes/${volumeId}?purge_immediately=${purgeImmediately}`, { method: 'DELETE' })
  },
  startScan(payload: any = {}) {
    return req('/api/scan/start', { method: 'POST', body: JSON.stringify(payload) })
  },
  getScanStatus() {
    return req('/api/scan/status')
  },
  browseDir(path = '') {
    return req(`/api/scan/browse?path=${encodeURIComponent(path)}`)
  },
  listDevices() {
    return req('/api/scan/devices')
  },
  mountDevice(payload: { device_path: string; mount_name?: string; read_only?: boolean }) {
    return req('/api/scan/devices/mount', { method: 'POST', body: JSON.stringify(payload) })
  },
  unmountDevice(mountPoint: string) {
    return req('/api/scan/devices/unmount', { method: 'POST', body: JSON.stringify({ mount_point: mountPoint }) })
  },
  getOcrStatus() {
    return req('/api/scan/ocr-status')
  },
  runOcrBackfill(dirPrefix = '', forceRescan = false) {
    const sp = new URLSearchParams({ force_rescan: String(forceRescan) })
    if (dirPrefix) sp.set('dir_prefix', dirPrefix)
    return req(`/api/scan/run-ocr?${sp.toString()}`, { method: 'POST' })
  },

  // Tasks, Workers, Models
  getTaskStats() {
    return req('/api/tasks/stats')
  },
  pauseQueue() {
    return req('/api/tasks/pause', { method: 'POST' })
  },
  resumeQueue() {
    return req('/api/tasks/resume', { method: 'POST' })
  },
  retryFailed() {
    return req('/api/tasks/retry-failed', { method: 'POST' })
  },
  enqueuePending() {
    return req('/api/tasks/enqueue-pending', { method: 'POST' })
  },
  triggerOrphanGc(forceAll = false) {
    return req(`/api/tasks/gc-orphans?force_all=${forceAll}`, { method: 'POST' })
  },
  listWorkers() {
    return req('/api/workers')
  },
  updateWorkerControl(workerId: string, payload: any) {
    return req(`/api/workers/${encodeURIComponent(workerId)}/control`, { method: 'PATCH', body: JSON.stringify(payload) })
  },
  listModels() {
    return req('/api/models')
  },
  createModel(payload: any) {
    return req('/api/models', { method: 'POST', body: JSON.stringify(payload) })
  },
  downloadModel(modelId: string) {
    return req(`/api/models/${encodeURIComponent(modelId)}/download`, { method: 'POST' })
  },
  setDefaultModel(modelId: string) {
    return req(`/api/models/${encodeURIComponent(modelId)}/set-default`, { method: 'POST' })
  },
  triggerRetag(payload: any) {
    return req('/api/models/retag', { method: 'POST', body: JSON.stringify(payload) })
  },
  runAiDetect(onlyUnscored = true, modelId = '', dirPrefix = '') {
    const sp = new URLSearchParams({ only_unscored: String(onlyUnscored) })
    if (modelId) sp.set('model_id', modelId)
    if (dirPrefix) sp.set('dir_prefix', dirPrefix)
    return req(`/api/models/run-ai-detect?${sp.toString()}`, { method: 'POST' })
  },
  getAiDetectStatus() {
    return req('/api/models/ai-detect-status')
  },
  listCustomOc() {
    return req('/api/custom-oc')
  },
  trainCustomOc(payload: { tag_name: string; alias_zh?: string; category?: string; threshold?: number; include_ai_positives?: boolean }) {
    return req('/api/custom-oc/train', { method: 'POST', body: JSON.stringify(payload) })
  },
  scanLibraryWithOc(id: number) {
    return req(`/api/custom-oc/${id}/scan-library`, { method: 'POST' })
  },
  updateCustomOc(id: number, payload: { enabled?: boolean; threshold?: number; alias_zh?: string }) {
    return req(`/api/custom-oc/${id}`, { method: 'PATCH', body: JSON.stringify(payload) })
  },
  deleteCustomOc(id: number, removePredictedTags = true) {
    return req(`/api/custom-oc/${id}?remove_predicted_tags=${removePredictedTags}`, { method: 'DELETE' })
  },

  // Settings & Tag dictionary
  getSettings() {
    return req('/api/settings')
  },
  saveSettings(values: Record<string, any>) {
    return req('/api/settings', { method: 'PUT', body: JSON.stringify({ values }) })
  },
  listTagAliases(q = '') {
    return req(`/api/settings/tag-aliases?q=${encodeURIComponent(q)}`)
  },
  addTagAlias(payload: { tag_en: string; alias_zh: string; category: string }) {
    return req('/api/settings/tag-aliases', { method: 'POST', body: JSON.stringify(payload) })
  },
  deleteTagAlias(id: number) {
    return req(`/api/settings/tag-aliases/${id}`, { method: 'DELETE' })
  },
  getStorageStats() {
    return req('/api/settings/storage-stats')
  },
  restartBackend() {
    return req('/api/settings/restart-backend', { method: 'POST' })
  },
}
