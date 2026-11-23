import { execFileSync } from 'node:child_process'
import { homedir } from 'node:os'
import { join } from 'node:path'

const port = 9229
const allowedProfiles = [
  join(homedir(), 'Library', 'Application Support', 'MintMangaVueManager', 'YandexProfile'),
  join(homedir(), 'Library', 'Application Support', 'MintMangaDownloader', 'YandexProfile'),
]

function listeners() {
  try {
    return execFileSync('lsof', ['-nP', `-iTCP:${port}`, '-sTCP:LISTEN', '-t'], { encoding: 'utf8' })
      .trim().split(/\s+/).filter(Boolean).map(Number)
  } catch {
    return []
  }
}

const pids = listeners()
if (!pids.length) {
  console.log(`Порт ${port} свободен.`)
  process.exit(0)
}

let blocked = false
for (const pid of pids) {
  let command = ''
  try { command = execFileSync('ps', ['-p', String(pid), '-o', 'command='], { encoding: 'utf8' }).trim() }
  catch { blocked = true; console.error(`Не удалось прочитать процесс ${pid}; не завершаю его.`); continue }

  const isDedicatedYandex = command.includes('/Yandex.app/Contents/MacOS/Yandex')
    && command.includes(`--remote-debugging-port=${port}`)
    && allowedProfiles.some(profile => command.includes(`--user-data-dir=${profile}`))
  if (!isDedicatedYandex) {
    blocked = true
    console.error(`Порт занят посторонним процессом ${pid}; не завершаю его: ${command}`)
    continue
  }

  try {
    process.kill(pid, 'SIGTERM')
    console.log(`Закрываю отдельный профиль Яндекса (PID ${pid}).`)
  } catch (error) {
    blocked = true
    console.error(`Не удалось закрыть PID ${pid}: ${error.message}`)
  }
}

const deadline = Date.now() + 5000
while (Date.now() < deadline && listeners().length) {
  await new Promise(resolve => setTimeout(resolve, 200))
}

const remaining = listeners()
if (remaining.length) {
  blocked = true
  console.error(`Порт ${port} всё ещё занят (PID ${remaining.join(', ')}). Закройте это окно Яндекса вручную.`)
} else if (!blocked) {
  console.log(`Порт ${port} освобождён.`)
}
if (blocked) process.exitCode = 1
