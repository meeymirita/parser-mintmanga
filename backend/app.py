from __future__ import annotations

import asyncio
import csv
import re
import unicodedata
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .engine import (
    DEFAULT_URL, Chapter, attach_yandex, fetch_html, image_filename, is_mintmanga_host,
    latest_mint_page, normalize_url, parse_chapter_number,
    parse_chapters_from_html, parse_images, download_image, NEXT_RE,
    NEXT_BOOL_RE, urljoin,
)

app = FastAPI(title="MangaDesk Local API", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)

state: Dict[str, Any] = {
    "browser": None,
    "context": None,
    "playwright": None,
    "yandex_process": None,
    "page": None,
    "start_url": DEFAULT_URL,
    "reader_url": None,
    "initial_html": None,
    "chapters": [],
    "failed_chapter_keys": [],
    "task": None,
    "progress": {
        "status": "idle", "message": "Вставь ссылку и подключи Яндекс Браузер.",
        "total_chapters": 0, "current_index": 0, "current_key": "", "current_title": "",
        "images_expected": 0, "images_saved": 0, "images_skipped": 0, "images_failed": 0,
        "chapters_done": 0, "logs": [], "archive_ready": False,
    },
}


def title_slug() -> str:
    parsed = urlparse(state.get("start_url") or "")
    parts = [part for part in parsed.path.split("/") if part]
    raw = parts[0] if parts else "MintManga"
    raw = unicodedata.normalize("NFKC", raw).lower()
    safe = re.sub(r"[^\w-]+", "-", raw, flags=re.UNICODE).strip("-")
    return safe[:80] or "mintmanga"


def output_root() -> Path:
    root = Path.home() / "Downloads" / "MangaDesk" / title_slug()
    root.mkdir(parents=True, exist_ok=True)
    return root


def zip_path() -> Path:
    return output_root().parent / f"{title_slug()}.zip"


def add_log(message: str):
    logs = state["progress"].setdefault("logs", [])
    logs.append(message)
    state["progress"]["logs"] = logs[-100:]


def status_payload():
    p = dict(state["progress"])
    p["browser_connected"] = bool(state.get("browser") and state["browser"].is_connected())
    p["chapters_found"] = len(state.get("chapters") or [])
    p["default_url"] = state.get("start_url")
    p["output_folder"] = str(output_root())
    p["failed_chapter_keys"] = list(state.get("failed_chapter_keys") or [])
    p["chapter_archives"] = [
        {"key": ch.key, "title": f"Том {ch.vol}, глава {ch.index}",
         "zip": f"/api/archive/chapter/{ch.key}?format=zip",
         "cbz": f"/api/archive/chapter/{ch.key}?format=cbz"}
        for ch in (state.get("chapters") or [])
        if (output_root() / f"Volume-{ch.vol:02d}-Chapter-{ch.index:03d}.cbz").is_file()
    ]
    return p


class UrlRequest(BaseModel):
    url: str = DEFAULT_URL


class DownloadRequest(BaseModel):
    chapter_keys: List[str]


@app.get("/api/health")
async def health():
    return {"ok": True, "service": "MintManga Local Manager", "version": "1.0.0"}


@app.get("/api/status")
async def get_status():
    return status_payload()


@app.get("/api/history")
async def get_history():
    base = Path.home() / "Downloads" / "MangaDesk"
    items = []
    if base.is_dir():
        for folder in sorted((p for p in base.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime, reverse=True):
            report = folder / "download-summary.csv"
            rows = []
            if report.is_file():
                try:
                    with report.open(encoding="utf-8-sig", newline="") as stream:
                        rows = list(csv.DictReader(stream))
                except OSError:
                    pass
            items.append({"title": folder.name, "folder": str(folder), "chapters": len(rows),
                          "pages": sum(int(r.get("images_saved") or 0) for r in rows),
                          "updated": folder.stat().st_mtime})
    return {"items": items}


@app.post("/api/browser/open")
async def browser_open(body: UrlRequest):
    try:
        url = normalize_url(body.url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    state["start_url"] = url
    state["progress"].update({
        "status": "connecting", "message": "Открываю отдельный профиль Яндекс Браузера…",
        "archive_ready": False,
    })
    try:
        browser = state.get("browser")
        if browser is None or not browser.is_connected():
            await attach_yandex(url, state)
        context = state["context"]
        page = await latest_mint_page(context)
        if page is None:
            page = await context.new_page()
        # Keep an existing tab for this work; otherwise navigate the managed tab.
        try:
            submitted_slug = next((x for x in urlparse(url).path.split("/") if x), "")
            current_slug = next((x for x in urlparse(page.url).path.split("/") if x), "")
            if current_slug != submitted_slug:
                await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        except Exception:
            # Browser redirects/login/frame replacement can race navigation; the user can complete it manually.
            pass
        if not is_mintmanga_host(urlparse(page.url).hostname):
            raise RuntimeError("Яндекс перешёл за пределы MintManga; операция остановлена.")
        state["page"] = page
        state["progress"].update({
            "status": "browser_ready",
            "message": "Яндекс открыт. Войди в MintManga и дождись загрузки страницы произведения.",
        })
        add_log("Открыт отдельный профиль Яндекс Браузера. Авторизация остаётся локально на этом Mac.")
        return status_payload()
    except Exception as exc:
        state["progress"].update({"status": "error", "message": str(exc)})
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/scan")
async def scan_chapters(body: UrlRequest):
    try:
        submitted_url = normalize_url(body.url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not state.get("browser") or not state["browser"].is_connected():
        raise HTTPException(status_code=409, detail="Сначала нажми «Открыть в Яндексе» и войди в аккаунт.")

    try:
        context = state["context"]
        page = await latest_mint_page(context)
        if page is None:
            raise RuntimeError("Не вижу открытой вкладки MintManga. Открой произведение в отдельном окне Яндекса.")
        submitted_slug = next((x for x in urlparse(submitted_url).path.split("/") if x), "")
        current_slug = next((x for x in urlparse(page.url).path.split("/") if x), "")
        # The current tab is reused only if it belongs to the submitted work.
        if current_slug != submitted_slug:
            await page.goto(submitted_url, wait_until="domcontentloaded", timeout=60000)
        if not is_mintmanga_host(urlparse(page.url).hostname):
            raise RuntimeError("Открытая вкладка перешла за пределы MintManga; каталог не прочитан.")
        source_html = await page.content()
        chapters = parse_chapters_from_html(source_html, page.url)
        if not chapters:
            # A catalogue page may expose the chapter table; reader page exposes both it and readerInit.
            try:
                await page.goto(submitted_url, wait_until="domcontentloaded", timeout=60000)
                source_html = await page.content()
                chapters = parse_chapters_from_html(source_html, page.url)
            except Exception:
                pass
        if not chapters:
            raise RuntimeError("Не нашёл каталог глав. Убедись, что ссылка ведёт на страницу произведения или главы MintManga, дождись загрузки и повтори поиск.")

        first = chapters[0]
        current = parse_chapter_number(page.url)
        if current != (first.vol, first.index):
            first_url = preserve_d_token(first.url, page.url)
            await page.goto(first_url, wait_until="domcontentloaded", timeout=60000)
        try:
            await page.wait_for_function(
                "document.documentElement.innerHTML.includes('rm_h.readerInit')",
                timeout=10000,
            )
        except Exception:
            # Some accessible pages render without the reader; download will report that state.
            pass
        source_html = await page.content()
        if not parse_images(source_html):
            # Do not fail listing if a chapter image array is deferred; user can start download to test.
            add_log("Список глав найден. Массив изображений первой главы пока не виден в DOM.")

        state["page"] = page
        state["reader_url"] = page.url
        state["initial_html"] = source_html
        state["chapters"] = chapters
        state["start_url"] = submitted_url
        state["progress"].update({
            "status": "scanned", "message": f"Найдено глав: {len(chapters)}. Выбери главы для скачивания.",
            "total_chapters": len(chapters), "current_index": 0, "current_key": "", "current_title": "",
            "images_expected": 0, "images_saved": 0, "images_skipped": 0, "images_failed": 0,
            "chapters_done": 0, "archive_ready": False,
        })
        add_log(f"Найдено {len(chapters)} глав. Текущая страница: {page.url}")
        return {
            **status_payload(),
            "chapters": [
                {"key": ch.key, "volume": ch.vol, "index": ch.index, "title": ch.title, "url": ch.url}
                for ch in chapters
            ],
            "first_chapter_images": len(parse_images(source_html)),
        }
    except Exception as exc:
        state["progress"].update({"status": "error", "message": str(exc)})
        add_log(f"Ошибка сканирования: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


def preserve_d_token(target_url: str, current_url: str) -> str:
    current_query = parse_qs(urlparse(current_url).query)
    target = urlparse(target_url)
    target_query = parse_qs(target.query)
    if current_query.get("d") and not target_query.get("d"):
        target_query["d"] = current_query["d"]
    return urlunparse(target._replace(query=urlencode(target_query, doseq=True)))


async def run_download(selected: List[Chapter]):
    context = state["context"]
    page = state.get("page")
    if not context or not state.get("browser") or not state["browser"].is_connected():
        state["progress"].update({"status": "error", "message": "Соединение с Яндексом потеряно. Подключи браузер снова."})
        return

    root = output_root()
    sem = asyncio.Semaphore(4)
    p = state["progress"]
    p.update({
        "status": "downloading", "message": "Скачивание началось…", "total_chapters": len(selected),
        "current_index": 0, "current_key": "", "chapters_done": 0, "images_expected": 0,
        "images_saved": 0, "images_skipped": 0, "images_failed": 0, "archive_ready": False,
    })

    try:
        user_agent = await page.evaluate("navigator.userAgent") if page and not page.is_closed() else "Mozilla/5.0"
    except Exception:
        user_agent = "Mozilla/5.0"

    reader_url = state.get("reader_url") or state["start_url"]
    first_page_html = state.get("initial_html") or ""
    previous_html = ""
    current_url = reader_url
    summary_rows = []
    log_lines = [f"Source: {state['start_url']}", f"Reader: {reader_url}", f"Selected chapters: {len(selected)}"]

    for pos, chapter in enumerate(selected, 1):
        p["current_index"] = pos
        p["current_key"] = chapter.key
        p["current_title"] = f"Том {chapter.vol}, глава {chapter.index}: {chapter.title}"
        p["message"] = f"Загружаю главу {chapter.index} из выбранных…"
        add_log(f"[{pos}/{len(selected)}] Том {chapter.vol}, глава {chapter.index}: {chapter.title}")

        if pos == 1 and parse_chapter_number(current_url) == (chapter.vol, chapter.index) and first_page_html:
            chapter_html = first_page_html
            chapter_url = current_url
            if not parse_images(chapter_html):
                # The tab can still be finishing reader initialization when scan returned.
                request_url = preserve_d_token(chapter.url, current_url)
                try:
                    chapter_html, detail = await fetch_html(context, request_url, current_url, user_agent)
                except Exception as exc:
                    chapter_html, detail = None, str(exc)[:200]
                if not chapter_html:
                    log_lines.append(f"Глава {chapter.index}: не удалось повторно получить HTML: {detail} ({request_url})")
                    summary_rows.append([chapter.vol, chapter.index, chapter.title, request_url, 0, 0, 0, 1, detail])
                    p["images_failed"] += 1
                    state.setdefault("failed_chapter_keys", []).append(chapter.key)
                    p["chapters_done"] += 1
                    current_url = request_url
                    continue
                chapter_url = request_url
                current_url = request_url
        else:
            next_match = NEXT_RE.search(previous_html or "")
            next_bool = NEXT_BOOL_RE.search(previous_html or "")
            candidate = ""
            if next_match and next_bool and next_bool.group(1).lower() == "true":
                candidate = urljoin(current_url, next_match.group(1))
            if candidate and is_mintmanga_host(urlparse(candidate).hostname) and parse_chapter_number(candidate) == (chapter.vol, chapter.index):
                request_url = preserve_d_token(candidate, current_url)
            else:
                request_url = preserve_d_token(chapter.url, current_url)
            try:
                chapter_html, detail = await fetch_html(context, request_url, current_url, user_agent)
            except Exception as exc:
                chapter_html, detail = None, str(exc)[:200]
            if not chapter_html:
                log_lines.append(f"Глава {chapter.index}: не удалось открыть: {detail} ({request_url})")
                summary_rows.append([chapter.vol, chapter.index, chapter.title, request_url, 0, 0, 0, 1, detail])
                p["images_failed"] += 1
                state.setdefault("failed_chapter_keys", []).append(chapter.key)
                p["chapters_done"] += 1
                previous_html = ""
                current_url = request_url
                continue
            chapter_url = request_url
            current_url = request_url

        images = parse_images(chapter_html)
        if not images:
            log_lines.append(f"Глава {chapter.index}: массив изображений не найден ({chapter_url})")
            summary_rows.append([chapter.vol, chapter.index, chapter.title, chapter_url, 0, 0, 0, 1, "no image array"])
            p["images_failed"] += 1
            state.setdefault("failed_chapter_keys", []).append(chapter.key)
            p["chapters_done"] += 1
            previous_html = chapter_html
            continue

        chapter_dir = root / f"Volume-{chapter.vol:02d}" / f"Chapter-{chapter.index:03d}"
        chapter_dir.mkdir(parents=True, exist_ok=True)
        expected = len(images)
        p["images_expected"] += expected
        existing = [f for f in chapter_dir.iterdir() if f.is_file() and re.match(r"^\d{3}\.(jpg|jpeg|png|webp)$", f.name, re.I) and f.stat().st_size > 0]
        if len(existing) == expected:
            p["images_saved"] += len(existing)
            p["images_skipped"] += len(existing)
            p["chapters_done"] += 1
            summary_rows.append([chapter.vol, chapter.index, chapter.title, chapter_url, expected, len(existing), len(existing), 0, "already downloaded"])
            previous_html = chapter_html
            continue

        tasks = []
        for image_index, (image_url, width, height) in enumerate(images, 1):
            output = chapter_dir / image_filename(image_url, image_index)
            if not (output.exists() and output.stat().st_size > 0):
                tasks.append((image_index, image_url, output))
        p["images_saved"] += len(existing)
        p["images_skipped"] += len(existing)
        async def download_with_index(idx, image_url, out_path):
            try:
                return idx, image_url, await _limited_download(context, image_url, chapter_url, user_agent, out_path, sem)
            except Exception as exc:
                return idx, image_url, (False, str(exc)[:200])

        download_tasks = [asyncio.create_task(download_with_index(idx, image_url, out_path))
                          for idx, image_url, out_path in tasks]
        failed = 0
        for task in asyncio.as_completed(download_tasks):
            idx, image_url, result = await task
            if not result[0]:
                failed += 1
                p["images_failed"] += 1
                log_lines.append(f"Глава {chapter.index}, страница {idx}: {result[1]} ({image_url})")
            else:
                p["images_saved"] += 1
        current_files = [f for f in chapter_dir.iterdir() if f.is_file() and re.match(r"^\d{3}\.(jpg|jpeg|png|webp)$", f.name, re.I) and f.stat().st_size > 0]
        p["chapters_done"] += 1
        chapter_status = "complete" if len(current_files) == expected else "partial"
        summary_rows.append([chapter.vol, chapter.index, chapter.title, chapter_url, expected, len(current_files), len(existing), failed, chapter_status])
        if failed or len(current_files) != expected:
            state.setdefault("failed_chapter_keys", []).append(chapter.key)
        add_log(f"Глава {chapter.index}: {len(current_files)}/{expected} страниц" + (f", ошибок: {failed}" if failed else " — готово"))
        previous_html = chapter_html
        await asyncio.sleep(0.2)

    summary = root / "download-summary.csv"
    with summary.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["volume", "chapter_index", "title", "source_url", "images_expected", "images_saved", "images_skipped", "failed_in_this_run", "status"])
        writer.writerows(summary_rows)
    (root / "download-log.txt").write_text("\n".join(log_lines), encoding="utf-8")

    # Each completed chapter can be read independently in common comic readers.
    for chapter in selected:
        chapter_dir = root / f"Volume-{chapter.vol:02d}" / f"Chapter-{chapter.index:03d}"
        pages = sorted(f for f in chapter_dir.glob("*.*") if f.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"})
        if pages:
            for suffix in ("zip", "cbz"):
                chapter_archive = root / f"Volume-{chapter.vol:02d}-Chapter-{chapter.index:03d}.{suffix}"
                with zipfile.ZipFile(chapter_archive, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as zf:
                    for file in pages:
                        zf.write(file, file.name)
    archive = zip_path()
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as zf:
        for file in sorted(root.rglob("*")):
            if file.is_file() and file != archive and file.suffix.lower() not in {".zip", ".cbz"}:
                zf.write(file, file.relative_to(root.parent))

    p["status"] = "completed" if p["images_failed"] == 0 else "completed_with_errors"
    p["archive_ready"] = archive.exists()
    p["message"] = f"Завершено. Сохранено страниц: {p['images_saved']}; ошибок: {p['images_failed']}."
    add_log(f"ZIP готов: {archive}")


async def _limited_download(context, url, chapter_url, user_agent, output_path, semaphore):
    async with semaphore:
        return await download_image(context, url, chapter_url, user_agent, output_path)


@app.post("/api/download/start")
async def start_download(body: DownloadRequest):
    if state.get("task") and not state["task"].done():
        raise HTTPException(status_code=409, detail="Скачивание уже выполняется.")
    chapters: List[Chapter] = state.get("chapters") or []
    if not chapters:
        raise HTTPException(status_code=409, detail="Сначала найди список глав.")
    selected_keys = set(body.chapter_keys)
    if not selected_keys:
        raise HTTPException(status_code=400, detail="Выбери хотя бы одну главу.")
    selected = [chapter for chapter in chapters if chapter.key in selected_keys]
    if not selected:
        raise HTTPException(status_code=400, detail="Выбранные главы не найдены.")
    state["task"] = asyncio.create_task(run_download(selected))
    state["failed_chapter_keys"] = []
    state["progress"].update({"status": "downloading", "message": "Запускаю загрузку…"})
    return status_payload()


@app.post("/api/download/retry")
async def retry_failed():
    if state.get("task") and not state["task"].done():
        raise HTTPException(status_code=409, detail="Скачивание уже выполняется.")
    keys = set(state.get("failed_chapter_keys") or [])
    selected = [chapter for chapter in (state.get("chapters") or []) if chapter.key in keys]
    if not selected:
        raise HTTPException(status_code=409, detail="Нет глав с ошибками для повтора.")
    state["failed_chapter_keys"] = []
    state["task"] = asyncio.create_task(run_download(selected))
    return status_payload()


@app.get("/api/archive")
async def get_archive():
    path = zip_path()
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Архив ещё не создан.")
    return FileResponse(path, media_type="application/zip", filename=path.name)


@app.get("/api/archive/chapter/{key}")
async def get_chapter_archive(key: str, format: str = "cbz"):
    match = re.fullmatch(r"(\d+):(\d+)", key)
    if not match or format not in {"zip", "cbz"}:
        raise HTTPException(status_code=400, detail="Некорректная глава или формат архива.")
    vol, index = map(int, match.groups())
    path = output_root() / f"Volume-{vol:02d}-Chapter-{index:03d}.{format}"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Архив главы ещё не собран.")
    return FileResponse(path, media_type="application/zip", filename=path.name)


@app.get("/api/report/{name}")
async def get_report(name: str):
    if name not in {"download-log.txt", "download-summary.csv"}:
        raise HTTPException(status_code=404, detail="Файл отчёта не найден.")
    path = output_root() / name
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Отчёт ещё не создан.")
    return FileResponse(path, filename=path.name)
