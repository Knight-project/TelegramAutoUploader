"""
telegram_client.py -- Telethon wrapper.
Handles: login, session reuse, channel creation, file upload.
All async, driven from a persistent background event loop.
"""
import asyncio, pathlib, threading, sys

from telethon import TelegramClient
from telethon.errors import (
    ApiIdInvalidError,
    AuthKeyUnregisteredError,
    FloodWaitError,
    PhoneCodeExpiredError,
    PhoneCodeInvalidError,
    PhoneNumberInvalidError,
    SessionPasswordNeededError,
)
from telethon.tl.functions.channels import CreateChannelRequest

SESSION_DIR = (
    pathlib.Path(sys.executable).parent / "data"
    if getattr(sys, "frozen", False)
    else pathlib.Path(__file__).parent.parent / "data"
)


class TGClient:
    """
    Thread-safe wrapper around TelegramClient.
    Usage:
        tg = TGClient(api_id, api_hash)
        tg.start_loop()
        tg.connect(phone, code_cb, password_cb)   # blocks until authorised
        tg.upload_file(channel_id, path, caption, progress_callback)
    """

    def __init__(self, api_id: int, api_hash: str, session_name: str = "autotelegram"):
        SESSION_DIR.mkdir(parents=True, exist_ok=True)
        session_path = str(SESSION_DIR / session_name)
        self._client = TelegramClient(session_path, api_id, api_hash)
        self._loop: asyncio.AbstractEventLoop | None = None

    # ---------------------------------------------------------------- lifecycle

    def start_loop(self):
        """Spin up the background event loop once."""
        if self._loop and self._loop.is_running():
            return
        self._loop = asyncio.new_event_loop()
        threading.Thread(target=self._loop.run_forever, daemon=True,
                         name="tg-loop").start()

    def _run(self, coro, timeout: int | None = 120):
        if not self._loop or not self._loop.is_running():
            raise RuntimeError("Telegram event loop is not running")
        fut = asyncio.run_coroutine_threadsafe(coro, self._loop)
        try:
            return fut.result(timeout=timeout)
        except asyncio.TimeoutError as exc:
            fut.cancel()
            raise TimeoutError(f"Operation timed out after {timeout}s") from exc
        except TimeoutError:
            fut.cancel()
            raise

    async def _ensure_connected(self):
        if not self._client.is_connected():
            await self._client.connect()
        if not await self._client.is_user_authorized():
            raise RuntimeError("Telegram session is not authorized. Please log in via Settings.")

    # ---------------------------------------------------------------- auth

    def connect(self, phone: str, code_callback, password_callback=None) -> bool:
        """
        Authorise.  code_callback(phone) -> str (the code Telegram sent).
        password_callback() -> str only called when 2FA is required.
        Returns True when authorised.
        """
        async def _auth():
            try:
                await asyncio.wait_for(self._client.connect(), timeout=30)
            except asyncio.TimeoutError as exc:
                raise RuntimeError("Connection to Telegram timed out. Check your internet/VPN.") from exc
            if await self._client.is_user_authorized():
                return True
            try:
                await asyncio.wait_for(self._client.send_code_request(phone), timeout=30)
            except asyncio.TimeoutError as exc:
                raise RuntimeError("Timed out requesting login code from Telegram.") from exc
            except ApiIdInvalidError as exc:
                raise RuntimeError("Invalid API ID or API Hash") from exc
            except PhoneNumberInvalidError as exc:
                raise RuntimeError("Invalid phone number format (use +countrycode...)") from exc
            except FloodWaitError as exc:
                raise RuntimeError(f"Rate limited by Telegram. Try again in {exc.seconds}s") from exc

            code = code_callback(phone)
            if code is None:
                raise RuntimeError("Login cancelled")
            code = code.strip()
            if not code:
                raise RuntimeError("Login cancelled (empty code)")
            try:
                await self._client.sign_in(phone, code)
            except SessionPasswordNeededError as exc:
                pw = password_callback() if password_callback else None
                if not pw:
                    raise RuntimeError("2FA password required") from exc
                await self._client.sign_in(password=pw.strip())
            except ApiIdInvalidError as exc:
                raise RuntimeError("Invalid API ID or API Hash") from exc
            except PhoneNumberInvalidError as exc:
                raise RuntimeError("Invalid phone number format (use +countrycode...)") from exc
            except PhoneCodeInvalidError as exc:
                raise RuntimeError("Invalid verification code") from exc
            except PhoneCodeExpiredError as exc:
                raise RuntimeError("Verification code expired") from exc
            except FloodWaitError as exc:
                raise RuntimeError(f"Rate limited by Telegram. Try again in {exc.seconds}s") from exc
            except Exception as exc:
                if "password" in str(exc).lower():
                    pw = password_callback() if password_callback else None
                    if not pw:
                        raise RuntimeError("2FA password required") from exc
                    await self._client.sign_in(password=pw.strip())
                else:
                    raise
            return await self._client.is_user_authorized()

        return self._run(_auth(), timeout=180)

    def is_connected(self) -> bool:
        async def _check():
            try:
                return self._client.is_connected() and await self._client.is_user_authorized()
            except Exception:
                return False
        try:
            return self._run(_check(), timeout=10)
        except Exception:
            return False

    def disconnect(self):
        async def _dc():
            try:
                await self._client.disconnect()
            except Exception:
                pass
        try:
            self._run(_dc(), timeout=10)
        except Exception:
            pass
        finally:
            if self._loop and self._loop.is_running():
                self._loop.call_soon_threadsafe(self._loop.stop)

    # ---------------------------------------------------------------- channels

    def create_channel(self, title: str, about: str = "") -> tuple:
        """Create a private broadcast channel.  Returns (channel_id, title)."""
        async def _create():
            await self._ensure_connected()
            try:
                result = await self._client(CreateChannelRequest(
                    title=title, about=about, megagroup=False))
                ch = result.chats[0]
                return ch.id, ch.title
            except FloodWaitError as exc:
                raise RuntimeError(f"Rate limited by Telegram. Try again in {exc.seconds}s") from exc
        return self._run(_create(), timeout=60)

    def list_channels(self) -> list[tuple[int, str]]:
        """Return [(channel_id, title), ...] for channels the user can post to."""
        async def _list():
            await self._ensure_connected()
            out = []
            async for dialog in self._client.iter_dialogs():
                ent = dialog.entity
                if getattr(ent, "broadcast", False) or getattr(ent, "megagroup", False):
                    if getattr(ent, "creator", False) or getattr(ent, "admin_rights", None) or getattr(ent, "megagroup", False):
                        out.append((ent.id, dialog.title or str(ent.id)))
            out.sort(key=lambda x: x[1].lower())
            return out
        return self._run(_list(), timeout=30)

    # ---------------------------------------------------------------- uploads

    def upload_file(self, channel_id: int, filepath: str,
                    caption: str = "", progress_callback=None) -> int:
        """Upload a file. channel_id is the bare id (without -100 prefix)."""
        async def _upload():
            await self._ensure_connected()
            peer_id = int(f"-100{channel_id}")
            entity = await self._client.get_entity(peer_id)
            try:
                msg = await self._client.send_file(
                    entity, filepath,
                    caption=caption,
                    progress_callback=progress_callback,
                )
                return msg.id
            except FloodWaitError as exc:
                if exc.seconds <= 60:
                    await asyncio.sleep(exc.seconds + 1)
                    msg = await self._client.send_file(
                        entity, filepath,
                        caption=caption,
                        progress_callback=progress_callback,
                    )
                    return msg.id
                raise RuntimeError(f"Telegram rate limit: wait {exc.seconds}s") from exc
            except AuthKeyUnregisteredError as exc:
                raise RuntimeError("Telegram session expired. Re-login in Settings.") from exc
        return self._run(_upload(), timeout=3600)

    def delete_message(self, channel_id: int, message_id: int):
        """Delete a message from a channel by its message ID."""
        async def _del():
            await self._ensure_connected()
            peer_id = int(f"-100{channel_id}")
            entity = await self._client.get_entity(peer_id)
            await self._client.delete_messages(entity, [message_id], revoke=True)
        self._run(_del(), timeout=30)

