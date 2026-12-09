from __future__ import annotations

import asyncio
import csv
import html as html_lib
import re
import shutil
import socket
import subprocess
import time
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, List, Tuple
from urllib.parse import parse_qs, urlencode, urljoin, urlparse, urlunparse

from playwright.async_api import async_playwright, Error as PlaywrightError

BASE_HOSTS = {"mintmanga.com", "mintmanga.one"}
DEFAULT_URL = ""
CDP_PORT = 9229

IMAGE_RE = re.compile(
    r"\[\s*['\"](https?://[^'\"]+)['\"]\s*,\s*['\"]\s*['\"]\s*,\s*['\"]([^'\"]+)['\"]\s*,\s*(\d+)\s*,\s*(\d+)",
    re.I,
)
READER_RE = re.compile(r"rm_h\.readerInit\(chapterInfo,\s*(\[\[.*?\]\])\s*,\s*(?:true|false)", re.S)
NEXT_RE = re.compile(r"var\s+nextChapterLink\s*=\s*['\"]([^'\"]+)['\"]\s*;", re.I)
NEXT_BOOL_RE = re.compile(r"var\s+nextLink\s*=\s*(true|false)\s*;", re.I)
CHAPTER_NUM_RE = re.compile(r"/vol(\d+)/(\d+)(?:[/?#]|$)", re.I)
URL_RE = re.compile(r"https?://[^\s<>\]\)\"']+", re.I)


@dataclass
class Chapter:
    vol: int
    index: int
    title: str
    url: str

    @property
    def key(self) -> str:
        return f"{self.vol}:{self.index}"


def is_mintmanga_host(host: Optional[str]) -> bool:
    host = (host or "").lower().rstrip(".")
    return any(host == root or host.endswith("." + root) for root in BASE_HOSTS)


def normalize_url(raw: str) -> str:
    raw = html_lib.unescape((raw or "").strip())
    markdown_target = re.search(r"\]\s*\(\s*(https?://[^)\s]+)", raw, re.I)
    if markdown_target:
        candidate = markdown_target.group(1)
    else:
        matches = URL_RE.findall(raw)
        if not matches:
            raise ValueError("Вставь обычную ссылку https://…")
        candidate = matches[-1]
    candidate = candidate.strip(" \t\r\n`'\"<>[](){}.,;!")
    parsed = urlparse(candidate)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in {"http", "https"} or not is_mintmanga_host(host) or parsed.username or parsed.password:
        raise ValueError("Поддерживается только MintManga (mintmanga.com / mintmanga.one).")
    path_parts = [p for p in parsed.path.split("/") if p]
    if not path_parts:
        raise ValueError("В ссылке отсутствует путь произведения.")
    return urlunparse((parsed.scheme, parsed.netloc, parsed.path, "", parsed.query, ""))


def parse_chapter_number(url: str) -> Optional[Tuple[int, int]]:
    match = CHAPTER_NUM_RE.search(urlparse(url).path)
    return (int(match.group(1)), int(match.group(2))) if match else None


def parse_images(source_html: str) -> List[Tuple[str, int, int]]:
    reader = READER_RE.search(source_html)
    if not reader:
        return []
    images = []
    for base, path, width, height in IMAGE_RE.findall(reader.group(1)):
        full_url = urljoin(base, path)
        if full_url.lower().startswith(("https://", "http://")):
            images.append((full_url, int(width), int(height)))
    return images


def parse_chapters_from_html(source_html: str, page_url: str) -> List[Chapter]:
    from html.parser import HTMLParser

    class ChapterParser(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.in_list = False
            self.list_depth = 0
            self.row_vol = None
            self.href = None
            self.title_parts = []
            self.in_anchor = False
            self.rows = []

        def handle_starttag(self, tag, attrs):
            a = dict(attrs)
            classes = (a.get("class") or "").split()
            if tag == "div" and a.get("id") == "chapters-list":
                self.in_list = True
                self.list_depth = 1
                return
            if not self.in_list:
                return
            if tag == "div":
                self.list_depth += 1
            if tag == "tr" and "item-row" in classes:
                self.row_vol = a.get("data-vol") or "1"
            if tag == "a" and self.row_vol is not None and "chapter-link" in classes and self.href is None:
                self.href = a.get("href")
                self.title_parts = []
                self.in_anchor = True

        def handle_data(self, data):
            if self.in_list and self.in_anchor:
                self.title_parts.append(data)

        def handle_endtag(self, tag):
            if not self.in_list:
                return
            if tag == "a" and self.in_anchor:
                self.in_anchor = False
                if self.href:
                    self.rows.append((self.row_vol or "1", self.href, " ".join(" ".join(self.title_parts).split())))
                self.href = None
                self.title_parts = []
            if tag == "tr" and self.row_vol is not None:
                self.row_vol = None
            if tag == "div":
                self.list_depth -= 1
                if self.list_depth <= 0:
                    self.in_list = False

    parser = ChapterParser()
    parser.feed(source_html)
    unique = {}
    for volume_raw, href, title in parser.rows:
        absolute = urljoin(page_url, href)
        if not is_mintmanga_host(urlparse(absolute).hostname):
            continue
        parsed = parse_chapter_number(absolute)
        if not parsed:
            continue
        vol, index = parsed
        unique[(vol, index)] = Chapter(vol, index, title or f"Глава {index}", absolute)
    return sorted(unique.values(), key=lambda chapter: (chapter.vol, chapter.index))


def browser_image_url(raw_url: str) -> str:
    parsed = urlparse(raw_url)
    host = (parsed.hostname or "").lower()
    if host == "one-way.work" or host.endswith(".one-way.work"):
        return urlunparse(parsed._replace(query="", fragment=""))
    return raw_url


def image_referer(chapter_url: str) -> str:
    parsed = urlparse(chapter_url)
    return f"{parsed.scheme}://{parsed.netloc}/"


def image_filename(url: str, sequence: int) -> str:
    ext = Path(urlparse(url).path).suffix.lower()
    if ext not in {".jpg", ".jpeg", ".png", ".webp"}:
        ext = ".jpg"
    return f"{sequence:03d}{ext}"


def find_yandex_executable() -> Path:
    candidates = [
        Path("/Applications/Yandex.app/Contents/MacOS/Yandex"),
        Path.home() / "Applications/Yandex.app/Contents/MacOS/Yandex",
        Path("/opt/yandex/browser/yandex-browser"),
        Path("/usr/bin/yandex-browser"),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()

    # Linux packages usually expose the browser through PATH, often as a
    # symlink to /opt/yandex/browser/yandex-browser.
    for command in ("yandex-browser", "yandex"):
        executable = shutil.which(command)
        if executable:
            candidate = Path(executable).resolve()
            if candidate.is_file():
                return candidate

    mdfind = shutil.which("mdfind")
    if mdfind:
        try:
            result = subprocess.run([mdfind, "kMDItemFSName == 'Yandex.app'"], capture_output=True, text=True, timeout=10)
            for app_path in result.stdout.splitlines():
                app_bundle = Path(app_path).expanduser().resolve()
                candidate = app_bundle / "Contents" / "MacOS" / "Yandex"
                if candidate.is_file():
                    return candidate
        except Exception:
            pass
    raise FileNotFoundError("Не найден Яндекс Браузер в /Applications или ~/Applications.")


async def wait_cdp(port: int, process: subprocess.Popen, timeout: int = 45):
    endpoint = f"http://127.0.0.1:{port}/json/version"
    deadline = time.time() + timeout
    last_error = None
    while time.time() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"Яндекс Браузер завершился с кодом {process.returncode}.")
        try:
            with urllib.request.urlopen(endpoint, timeout=2) as response:
                if response.status == 200:
                    return
        except Exception as exc:
            last_error = exc
        await asyncio.sleep(0.4)
    raise RuntimeError(f"Яндекс не открыл локальный DevTools-порт: {last_error}")


async def latest_mint_page(context):
    pages = [page for page in context.pages if not page.is_closed()]
    matches = [page for page in pages if is_mintmanga_host(urlparse(page.url).hostname)]
    return matches[-1] if matches else None


async def attach_yandex(url: str, state: dict):
    port = CDP_PORT
    try:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", port))
    except OSError:
        # After an API reload, the dedicated browser may outlive the Python
        # worker. Reattach to that same local CDP endpoint instead of asking
        # the user to kill a browser they have already signed into.
        if state.get("browser") and state["browser"].is_connected():
            return
        endpoint = f"http://127.0.0.1:{port}"
        try:
            with urllib.request.urlopen(f"{endpoint}/json/version", timeout=3) as response:
                if response.status != 200:
                    raise RuntimeError(f"DevTools HTTP {response.status}")
            state["playwright"] = await async_playwright().start()
            state["browser"] = await state["playwright"].chromium.connect_over_cdp(endpoint, timeout=20000)
            contexts = state["browser"].contexts
            if not contexts:
                raise RuntimeError("В Яндекс Браузере не найден контекст.")
            state["context"] = contexts[0]
            state["page"] = await latest_mint_page(state["context"])
            return
        except Exception as exc:
            playwright = state.get("playwright")
            if playwright:
                try:
                    await playwright.stop()
                except Exception:
                    pass
            state["playwright"] = None
            state["browser"] = None
            state["context"] = None
            raise RuntimeError(
                f"Порт {port} занят, но подключиться к локальному Яндекс Браузеру не удалось: {exc}. "
                "Закройте только MangaDesk профиль командой `npm run kill:yandex` и нажмите «Открыть в Яндексе» снова."
            ) from exc

    executable = find_yandex_executable()
    profile = Path.home() / "Library" / "Application Support" / "MintMangaVueManager" / "YandexProfile"
    profile.mkdir(parents=True, exist_ok=True)
    process = subprocess.Popen(
        [
            str(executable), f"--remote-debugging-port={port}", f"--user-data-dir={profile}",
            "--no-first-run", "--no-default-browser-check", "--remote-allow-origins=*",
            "--remote-debugging-address=127.0.0.1", url,
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
    )
    state["yandex_process"] = process
    await wait_cdp(port, process, 60)
    state["playwright"] = await async_playwright().start()
    state["browser"] = await state["playwright"].chromium.connect_over_cdp(f"http://127.0.0.1:{port}", timeout=20000)
    contexts = state["browser"].contexts
    if not contexts:
        raise RuntimeError("Яндекс открылся, но контекст браузера не найден.")
    state["context"] = contexts[0]
    state["page"] = await latest_mint_page(state["context"])


async def fetch_html(context, url: str, referer: str, user_agent: str):
    if not is_mintmanga_host(urlparse(url).hostname):
        return None, "разрешены только страницы MintManga"
    response = await context.request.get(
        url,
        headers={
            "Referer": referer,
            "User-Agent": user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        },
        timeout=60000,
    )
    if response.status != 200:
        return None, f"HTTP {response.status}"
    ctype = (response.headers.get("content-type") or "").lower()
    if "html" not in ctype:
        return None, f"ожидался HTML, получен {ctype or 'unknown'}"
    return await response.text(), "ok"


async def download_image(context, url: str, referer: str, user_agent: str, output_path: Path):
    request_url = browser_image_url(url)
    response = await context.request.get(
        request_url,
        headers={
            "Referer": image_referer(referer),
            "User-Agent": user_agent,
            "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
        }, timeout=90000,
    )
    if response.status != 200:
        location = response.headers.get("location") or ""
        detail = f"HTTP {response.status}"
        if location:
            detail += f"; Location={location[:120]}"
        try:
            hint = (await response.text())[:160].replace("\n", " ").strip()
            if hint:
                detail += f"; ответ={hint}"
        except Exception:
            pass
        return False, detail
    ctype = (response.headers.get("content-type") or "").lower()
    if not ctype.startswith("image/"):
        return False, f"ожидалось изображение, получен {ctype or 'unknown'}"
    body = await response.body()
    if not body:
        return False, "пустой ответ"
    output_path.write_bytes(body)
    return True, len(body)
