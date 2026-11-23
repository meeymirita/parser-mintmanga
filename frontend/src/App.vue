<script setup lang="ts">
import { onMounted, onUnmounted } from 'vue'
import { storeToRefs } from 'pinia'
import { useMangaStore } from './stores/manga'

const API = '/api'
const store = useMangaStore()
const { url, chapters, selected, search, rangeStart, rangeEnd, status, busy, error,
  filteredChapters, selectedCount, allSelected, progressPercent, isWorking, history } = storeToRefs(store)
const { scanChapters, toggleOne, toggleAll, selectRange, startDownload, retryFailed, refreshStatus, refreshHistory } = store
let poller: number

function downloadArchive() { window.location.href = `${API}/archive` }

onMounted(() => {
  refreshStatus()
  refreshHistory()
  poller = window.setInterval(() => { refreshStatus(); refreshHistory() }, 1500)
})
onUnmounted(() => window.clearInterval(poller))
</script>

<template>
  <div class="app-shell">
    <header class="topbar">
      <div class="brand-lockup">
        <div class="brand-mark">M</div>
        <div>
          <div class="brand-name">Manga<span>Desk</span></div>
          <div class="brand-caption">Локальный менеджер загрузки</div>
        </div>
      </div>
      <div class="topbar-meta">
        <span class="secure-dot"></span>
        <span>Работает на этом Mac</span>
        <span class="top-divider"></span>
        <span class="browser-chip"><span class="browser-orb">Я</span> Яндекс Браузер</span>
      </div>
    </header>

    <main class="main-content">
      <div v-if="status.backend_offline" class="error-banner backend-offline"><span>!</span>Локальный backend не отвечает на 127.0.0.1:8765. Проверьте сообщения npm run dev и перезапустите его.</div>
      <section class="hero-row">
        <div>
          <div class="eyebrow"><span class="eyebrow-line"></span> MINTMANGA CONNECTOR</div>
          <h1>Твоя библиотека.<br /><em>Всё по главам.</em></h1>
          <p class="hero-copy">Подключи свой браузер, найди главы, выбери нужные и собери локальный архив.</p>
          <div class="hero-highlights"><span>✦ MintManga</span><span>▣ ZIP и CBZ</span><span>⌂ Только локально</span></div>
        </div>
        <div class="hero-art" aria-hidden="true">
          <div class="art-page page-back"></div>
          <div class="art-page page-front"><div class="art-sun"></div><div class="art-horizon"></div><div class="art-lines"></div></div>
          <div class="art-spark spark-one">✳</div><div class="art-spark spark-two">✦</div>
        </div>
      </section>

      <section class="panel source-panel">
        <div class="panel-heading">
          <div class="step-number">01</div>
          <div>
            <h2>Источник манги</h2>
            <p>Вставь ссылку на произведение или главу MintManga</p>
          </div>
          <span class="site-tag"><span class="site-tag-dot"></span> MintManga only</span>
        </div>
        <div class="url-row">
          <div class="url-input-wrap">
            <span class="link-icon">↗</span>
            <input v-model="url" spellcheck="false" placeholder="https://1.mintmanga.com/..." :disabled="isWorking" />
          </div>
        </div>
        <div class="helper-row">
          <span class="helper-icon">ⓘ</span>
          <span>Откроется отдельный профиль браузера. Войди в свой аккаунт MintManga — cookies останутся только на твоём компьютере.</span>
        </div>
      </section>

      <section class="connection-strip" :class="{ connected: status.browser_connected }">
        <div class="connection-icon"><span v-if="status.browser_connected">✓</span><span v-else>◌</span></div>
        <div class="connection-text">
          <strong>{{ status.browser_connected ? 'Яндекс Браузер подключён' : 'Ожидаем подключения браузера' }}</strong>
          <span>{{ status.browser_connected ? 'Вставь ссылку MintManga и найди каталог глав.' : 'Нажми «Найти главы», затем авторизуйся в отдельном окне Яндекса.' }}</span>
        </div>
        <button class="button button-outline" :disabled="busy.scan || isWorking || !url" @click="scanChapters">
          <span v-if="busy.scan" class="spinner dark"></span>
          <span v-else>{{ status.browser_connected ? 'Найти главы' : 'Подключить Яндекс и найти главы' }} <b>→</b></span>
        </button>
      </section>

      <div v-if="error" class="error-banner"><span>!</span>{{ error }}</div>

      <div class="workspace-columns">
      <div class="primary-column">
      <section v-if="chapters.length" class="panel chapters-panel">
        <div class="chapters-head">
          <div class="panel-heading compact-heading">
            <div class="step-number">02</div>
            <div>
              <h2>Список глав <span class="count-pill">{{ chapters.length }}</span></h2>
              <p>Отметь главы, которые нужно добавить в архив</p>
            </div>
          </div>
          <div class="chapter-tools">
            <label class="search-box"><span>⌕</span><input v-model="search" placeholder="Найти главу…" /></label>
            <select v-model="store.volumeFilter" class="filter-select"><option value="">Все тома</option><option v-for="volume in [...new Set(chapters.map(ch => ch.volume))]" :key="volume" :value="volume">Том {{ volume }}</option></select>
            <button class="text-button" @click="store.sortOrder = store.sortOrder === 'asc' ? 'desc' : 'asc'">{{ store.sortOrder === 'asc' ? 'Сначала ранние' : 'Сначала поздние' }}</button>
            <button class="text-button" @click="toggleAll">{{ allSelected ? 'Снять всё' : 'Выбрать всё' }}</button>
          </div>
        </div>
        <div class="range-tools">
          <span>Диапазон по списку</span>
          <label>с <input v-model.number="rangeStart" type="number" min="1" :max="chapters.length" /></label>
          <label>по <input v-model.number="rangeEnd" type="number" min="1" :max="chapters.length" /></label>
          <button class="text-button" @click="selectRange">Выбрать диапазон</button>
        </div>
        <div class="selection-summary">
          <span><b>{{ selectedCount }}</b> из {{ chapters.length }} выбрано</span>
          <span class="sort-note">{{ store.sortOrder === 'asc' ? 'Сначала ранние' : 'Сначала поздние' }} <span>↓</span></span>
        </div>
        <div class="chapter-list">
          <label v-for="chapter in filteredChapters" :key="chapter.key" class="chapter-row" :class="{ checked: selected.has(chapter.key) }">
            <input type="checkbox" :checked="selected.has(chapter.key)" @change="toggleOne(chapter.key)" />
            <span class="custom-check">✓</span>
            <span class="chapter-index">{{ String(chapter.index).padStart(2, '0') }}</span>
            <span class="chapter-main">
              <strong>{{ chapter.title }}</strong>
              <small>Том {{ chapter.volume }} · Глава {{ chapter.index }}</small>
            </span>
            <span class="chapter-state" :class="status.status === 'downloading' && status.current_key === chapter.key ? 'state-active' : ''">
              <i></i>{{ status.status === 'downloading' && status.current_key === chapter.key ? 'Загружается' : 'Ожидает' }}
            </span>
          </label>
          <div v-if="!filteredChapters.length" class="empty-search">Ничего не найдено по этому запросу.</div>
        </div>
        <div class="download-footer">
          <div class="download-note"><span class="archive-icon">▤</span><span>Оригинальные изображения · ZIP без перекодирования</span></div>
          <button class="button button-download" :disabled="!selectedCount || isWorking || busy.download" @click="startDownload">
            <span v-if="busy.download" class="spinner"></span>
            <span v-else>Скачать выбранное <b>↓</b></span>
            <small>{{ selectedCount }} глав</small>
          </button>
        </div>
      </section>

      <section v-if="['downloading', 'completed', 'completed_with_errors'].includes(status.status)" class="panel progress-panel">
        <div class="progress-title-row">
          <div class="panel-heading compact-heading">
            <div class="step-number">03</div>
            <div><h2>Загрузка</h2><p>{{ status.message }}</p></div>
          </div>
          <strong class="progress-percent">{{ progressPercent }}%</strong>
        </div>
        <div class="progress-track"><div class="progress-fill" :style="{ width: `${progressPercent}%` }"></div></div>
        <div class="progress-stats">
          <span><b>{{ status.chapters_done || 0 }}</b> / {{ status.total_chapters || 0 }} глав</span>
          <span><b>{{ status.images_saved || 0 }}</b> изображений сохранено</span>
          <span v-if="status.images_expected"><b>{{ status.images_saved || 0 }}</b> / {{ status.images_expected }} страниц</span>
          <span v-if="status.images_skipped"><b>{{ status.images_skipped }}</b> пропущено ранее скачанных</span>
          <span v-if="status.images_failed"><b class="danger-text">{{ status.images_failed }}</b> ошибок</span>
        </div>
        <div class="current-task" v-if="status.current_title && status.status === 'downloading'">
          <span class="pulse-dot"></span>{{ status.current_title }}
        </div>
        <div class="log-box" v-if="status.logs?.length">
          <div v-for="(line, i) in status.logs.slice(-5)" :key="i">{{ line }}</div>
        </div>
        <div v-if="status.archive_ready" class="diagnostic-links">
          <a href="/api/report/download-log.txt" target="_blank">Открыть журнал ошибок</a>
          <a href="/api/report/download-summary.csv" target="_blank">Скачать отчёт CSV</a>
        </div>
        <div v-if="status.archive_ready" class="archive-ready">
          <div><span class="archive-ready-icon">✓</span><div><strong>Архивы собраны</strong><small>{{ status.output_folder }} · общий ZIP и отдельные ZIP/CBZ глав</small></div></div>
          <button class="button button-primary" @click="downloadArchive">Скачать ZIP <b>↓</b></button>
        </div>
        <div v-if="status.failed_chapter_keys?.length" class="retry-row">
          <span>Глав с ошибками: {{ status.failed_chapter_keys.length }}</span>
          <button class="button button-outline" :disabled="isWorking" @click="retryFailed">Повторить ошибки</button>
        </div>
        <div v-if="status.chapter_archives?.length" class="chapter-archives">
          <strong>Архивы глав</strong>
          <span v-for="archive in status.chapter_archives" :key="archive.key">
            {{ archive.title }} · <a :href="archive.zip">ZIP</a> / <a :href="archive.cbz">CBZ</a>
          </span>
        </div>
      </section>
      </div>

      <aside class="side-column">
        <section class="side-card collection-card">
          <div class="side-card-kicker">ТВОЯ БИБЛИОТЕКА</div>
          <h2>Всё под рукой</h2>
          <p>Локальная коллекция, которая остаётся на твоём компьютере.</p>
          <div class="collection-stats">
            <div><strong>{{ chapters.length }}</strong><span>глав в каталоге</span></div>
            <div><strong>{{ status.images_saved || 0 }}</strong><span>страниц сохранено</span></div>
            <div><strong>{{ history.length }}</strong><span>загрузок в истории</span></div>
          </div>
          <div class="side-card-flower" aria-hidden="true">✿</div>
        </section>
        <section class="side-card workflow-card">
          <div class="side-card-kicker">ТРИ ПРОСТЫХ ШАГА</div>
          <div class="workflow-step"><span>01</span><div><strong>Добавь ссылку</strong><small>На мангу или главу</small></div></div>
          <div class="workflow-step"><span>02</span><div><strong>Выбери главы</strong><small>По одной или весь том</small></div></div>
          <div class="workflow-step"><span>03</span><div><strong>Сохрани архив</strong><small>ZIP или CBZ на Mac</small></div></div>
        </section>
      <section class="panel history-panel">
        <div class="panel-heading compact-heading">
          <div class="step-number">04</div>
          <div><h2>История загрузок</h2><p>Локальные результаты на этом компьютере</p></div>
        </div>
        <div v-if="history.length" class="history-list">
          <div v-for="item in history" :key="item.folder" class="history-item">
            <strong>{{ item.title }}</strong>
            <span>{{ item.chapters }} глав · {{ item.pages }} страниц</span>
            <small>{{ item.folder }}</small>
          </div>
        </div>
        <p v-else class="history-empty">Завершённые загрузки появятся здесь.</p>
      </section>

      <section class="privacy-note">
        <div class="privacy-symbol">⌑</div>
        <div><strong>Локальная работа и приватность</strong><p>Авторизация хранится в отдельном профиле Яндекс Браузера на твоём Mac. Приложение слушает только localhost и не отправляет cookies на сторонние серверы.</p></div>
      </section>
      </aside>
      </div>

      <footer class="footer-line"><span>MANGADESK <b>LOCAL</b></span><span>Создано для личного архива · Только MintManga</span></footer>
    </main>
  </div>
</template>
