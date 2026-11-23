import { defineStore } from 'pinia'

export interface Chapter {
  key: string
  volume: number
  index: number
  title: string
  url: string
}

export interface DownloadHistoryItem {
  title: string
  folder: string
  chapters: number
  pages: number
  updated: number
}

const API = '/api'

async function request<T = any>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(`${API}${path}`, {
    headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
    ...options,
  })
  const data = await response.json().catch(() => ({}))
  if (!response.ok) throw new Error(data.detail || `Ошибка API: ${response.status}`)
  return data as T
}

export const useMangaStore = defineStore('manga', {
  state: () => ({
    url: '',
    chapters: [] as Chapter[],
    selected: new Set<string>(),
    search: '',
    sortOrder: 'asc' as 'asc' | 'desc',
    volumeFilter: '' as number | '',
    rangeStart: 1,
    rangeEnd: 1,
    status: { status: 'idle', message: 'Вставь ссылку на MintManga.', logs: [], chapters_found: 0 } as any,
    history: [] as DownloadHistoryItem[],
    busy: { connect: false, scan: false, download: false },
    error: '',
  }),
  getters: {
    filteredChapters(state): Chapter[] {
      const q = state.search.trim().toLocaleLowerCase()
      return state.chapters
        .filter(ch => (!q || `${ch.index} ${ch.title} ${ch.volume}`.toLocaleLowerCase().includes(q))
          && (!state.volumeFilter || ch.volume === state.volumeFilter))
        .sort((a, b) => {
          const order = a.volume - b.volume || a.index - b.index
          return state.sortOrder === 'asc' ? order : -order
        })
    },
    selectedCount: state => state.selected.size,
    allSelected: state => state.chapters.length > 0 && state.selected.size === state.chapters.length,
    progressPercent: state => state.status.total_chapters
      ? Math.min(100, Math.round((Number(state.status.chapters_done || 0) / state.status.total_chapters) * 100)) : 0,
    isWorking: state => ['connecting', 'downloading'].includes(state.status.status),
  },
  actions: {
    async refreshStatus() {
      try { this.status = await request('/status') }
      catch { this.status = { ...this.status, backend_offline: true } }
    },
    async refreshHistory() {
      try { this.history = (await request<{items: DownloadHistoryItem[]}>('/history')).items }
      catch { /* status banner reports the API connection */ }
    },
    async scanChapters() {
      this.error = ''
      this.busy.scan = true
      try {
        if (!this.status.browser_connected) {
          this.status = await request('/browser/open', { method: 'POST', body: JSON.stringify({ url: this.url }) })
          this.error = 'Войдите в MintManga в отдельном окне Яндекса, дождитесь загрузки и нажмите «Найти главы» ещё раз.'
          return
        }
        const data: any = await request('/scan', { method: 'POST', body: JSON.stringify({ url: this.url }) })
        this.chapters = data.chapters || []
        this.selected = new Set(this.chapters.map(ch => ch.key))
        this.rangeStart = 1
        this.rangeEnd = this.chapters.length
        this.status = data
      } catch (e: any) { this.error = e.message }
      finally { this.busy.scan = false }
    },
    toggleOne(key: string) {
      const next = new Set(this.selected)
      next.has(key) ? next.delete(key) : next.add(key)
      this.selected = next
    },
    toggleAll() {
      this.selected = this.allSelected ? new Set() : new Set(this.chapters.map(ch => ch.key))
    },
    selectRange() {
      const start = Math.max(1, Math.min(this.chapters.length, Number(this.rangeStart) || 1))
      const end = Math.max(start, Math.min(this.chapters.length, Number(this.rangeEnd) || start))
      this.selected = new Set(this.chapters.slice(start - 1, end).map(ch => ch.key))
    },
    async startDownload() {
      this.error = ''
      this.busy.download = true
      try { this.status = await request('/download/start', { method: 'POST', body: JSON.stringify({ chapter_keys: [...this.selected] }) }) }
      catch (e: any) { this.error = e.message }
      finally { this.busy.download = false }
    },
    async retryFailed() {
      this.error = ''
      try { this.status = await request('/download/retry', { method: 'POST' }) }
      catch (e: any) { this.error = e.message }
    },
  },
})
