"""
uploader.py -- upload queue worker with progress reporting.
"""
import threading, queue, os, time
import config as cfg_mod
from db import add_upload, set_upload_status, get_pending_uploads, get_folder_by_path


class UploadWorker:
    def __init__(self, tg_client, on_status_change=None):
        self._tg      = tg_client
        self._notify  = on_status_change or (lambda *a, **kw: None)
        self._queue   = queue.Queue()
        self._thread  = threading.Thread(target=self._loop, daemon=True)
        self._running = False
        self._active_lock = threading.Lock()
        self._queued_ids: set[int] = set()

    def start(self):
        self._running = True
        self._thread.start()

    def stop(self):
        self._running = False
        self._queue.put(None)

    def _enqueue_item(self, uid: int, channel_id: int | None, filepath: str) -> bool:
        with self._active_lock:
            if uid in self._queued_ids:
                return False
            self._queued_ids.add(uid)
        self._queue.put((uid, channel_id, filepath))
        return True

    def enqueue(self, folder_path: str, filepath: str):
        if cfg_mod.should_skip_file(filepath):
            return
        row = get_folder_by_path(folder_path)
        if not row:
            return
        uid = add_upload(row["id"], filepath)
        if uid is None:
            return          # already in DB
        if self._enqueue_item(uid, row["channel_id"], filepath):
            self._notify(uid, "pending")

    def process_pending(self):
        for row in get_pending_uploads():
            self._enqueue_item(row["id"], row["channel_id"], row["filepath"])

    def _loop(self):
        while self._running:
            item = self._queue.get()
            if item is None:
                break
            uid, channel_id, filepath = item
            try:
                self._upload(uid, channel_id, filepath)
            finally:
                with self._active_lock:
                    self._queued_ids.discard(uid)

    def _wait_for_file_ready(self, filepath: str, attempts: int = 6, delay: float = 0.5) -> bool:
        """Wait briefly for newly dropped/copied files to finish writing and unlock."""
        last_size = -1
        for _ in range(attempts):
            if not self._running:
                return False
            if not os.path.exists(filepath):
                return False
            try:
                size = os.path.getsize(filepath)
                with open(filepath, "rb"):
                    pass
                if size > 0 and size == last_size:
                    return True
                last_size = size
            except OSError:
                pass
            time.sleep(delay)
        return os.path.exists(filepath)

    def _upload(self, uid: int, channel_id: int, filepath: str):
        if not self._wait_for_file_ready(filepath):
            set_upload_status(uid, "error", "File not found")
            self._notify(uid, "error", 0.0, error="File not found")
            return
        if not channel_id:
            set_upload_status(uid, "error", "No channel linked")
            self._notify(uid, "error", 0.0, error="No channel linked")
            return

        try:
            file_size = os.path.getsize(filepath)
        except OSError as exc:
            err = f"Cannot access file: {exc}"[:400]
            set_upload_status(uid, "error", err)
            self._notify(uid, "error", 0.0, error=err)
            return

        if file_size == 0:
            err = "Cannot upload empty (0-byte) file"
            set_upload_status(uid, "error", err)
            self._notify(uid, "error", 0.0, error=err)
            return

        caption = os.path.basename(filepath)

        def _progress(sent, total):
            pct = sent / total if total else 0
            self._notify(uid, "uploading", pct)

        set_upload_status(uid, "uploading")
        self._notify(uid, "uploading", 0.0)

        try:
            msg_id = self._tg.upload_file(
                channel_id, filepath,
                caption=caption,
                progress_callback=_progress,
            )
            set_upload_status(uid, "done", tg_message_id=msg_id)
            self._notify(uid, "done", 1.0)
        except Exception as exc:
            err = (str(exc).strip() or type(exc).__name__)[:400]
            set_upload_status(uid, "error", err)
            self._notify(uid, "error", 0.0, error=err)
