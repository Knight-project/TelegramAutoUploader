"""
watcher.py — watchdog-based folder monitor.
Fires on_new_file(filepath, folder_path) for each new file created in a watched folder.
"""
import os
import threading
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler


class _Handler(FileSystemEventHandler):
    def __init__(self, folder_path: str, callback):
        self._folder = folder_path
        self._callback = callback

    def on_created(self, event):
        if not event.is_directory:
            self._callback(event.src_path, self._folder)

    def on_moved(self, event):
        # treat a file moved INTO the folder as new
        if not event.is_directory:
            self._callback(event.dest_path, self._folder)


class FolderWatcher:
    def __init__(self, on_new_file):
        """
        on_new_file(filepath: str, folder_path: str) is called from a background thread.
        """
        self._callback = on_new_file
        self._observer = Observer()
        self._watches: dict[str, object] = {}   # path -> watch handle
        self._lock = threading.Lock()
        self._running = False

    def start(self):
        self._observer.start()
        self._running = True

    def stop(self):
        self._running = False
        try:
            self._observer.stop()
            self._observer.join(timeout=3)
        except Exception:
            pass

    def add_folder(self, folder_path: str, recursive: bool = False) -> bool:
        with self._lock:
            if folder_path in self._watches:
                return True
            if not os.path.isdir(folder_path):
                return False
            handler = _Handler(folder_path, self._callback)
            watch = self._observer.schedule(handler, folder_path, recursive=recursive)
            self._watches[folder_path] = watch
            return True

    def update_folder(self, folder_path: str, recursive: bool) -> bool:
        self.remove_folder(folder_path)
        return self.add_folder(folder_path, recursive=recursive)

    def remove_folder(self, folder_path: str):
        with self._lock:
            watch = self._watches.pop(folder_path, None)
            if watch:
                self._observer.unschedule(watch)

    @property
    def watched_paths(self) -> list[str]:
        with self._lock:
            return list(self._watches.keys())
