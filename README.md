# AutoTelegram Uploader

A desktop app that watches folders and uploads their files to Telegram channels automatically.

## Setup

```
pip install -r requirements.txt
```

## First run

```
python src/app.py
```

1. Click **⚙ Settings** and enter your Telegram API ID, API Hash and phone number.
   - Get your API ID and Hash at https://my.telegram.org/apps (free, takes 2 min).
2. Click **Login now**. Enter the code Telegram sends to your phone.
3. Click **+ Add** to add a folder. Give it a channel name — the app creates the channel for you.
4. Click **Start**. Files dropped in watched folders upload automatically.

## Folder structure

```
AutoTelegram Uploader/
  src/
    app.py              ← run this
    db.py               ← SQLite helpers
    config.py           ← config load/save
    telegram_client.py  ← Telethon wrapper
    watcher.py          ← watchdog folder monitor
    uploader.py         ← upload queue worker
  data/
    config.json         ← your credentials (keep private)
    uploads.db          ← upload history
    autotelegram.session← Telegram session (keep private)
  requirements.txt
  README.md
```
