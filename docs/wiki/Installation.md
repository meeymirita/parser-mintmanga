# Установка и запуск на macOS

## Требования

- macOS на Apple Silicon или Intel;
- Node.js 18 или новее;
- Python 3.9 или новее;
- Яндекс Браузер.

## Первоначальная установка

Открой Terminal и перейди в папку проекта. Пример пути:

```sh
cd ~/Documents/projects/parser-mintmanga
```

Создай Python-окружение, установи backend-зависимости и пакеты frontend:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt
npm install --prefix frontend
```

Виртуальное окружение и зависимости устанавливаются один раз. После обновления проекта может потребоваться повторить установку npm-зависимостей.

## Обычный запуск

Из корневой папки проекта выполни:

```sh
npm run dev
```

Команда запускает FastAPI и Vite. Сайт открывается по адресу [http://localhost:5173](http://localhost:5173), backend слушает только `127.0.0.1:8765`. Оставь окно Terminal открытым. Для остановки нажми `Ctrl+C`.

При следующем использовании установка не нужна: достаточно снова выполнить `npm run dev`.

## Профиль Яндекс Браузера

При первом поиске глав MangaDesk открывает выделенный профиль Яндекс Браузера. Если MintManga просит войти, авторизуйся в этом профиле и вернись на вкладку MangaDesk. Профиль хранится в:

```text
~/Library/Application Support/MintMangaVueManager/YandexProfile
```

Cookies и токены остаются в локальном профиле браузера.
