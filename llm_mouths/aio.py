"""A thin asynchronous adapter for synchronous mouths."""
import asyncio
from concurrent.futures import Future
import threading
import time

from .base import Cancel, Chunk
from . import codes
from .login_manager import LoginManagerError, Retirement, _DEFAULT_CLOSED_CODE

JOIN_TIMEOUT = 5.0


def _consume_exception(done):
    if not done.cancelled():
        done.exception()


async def _shield(call):
    task = asyncio.ensure_future(call)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        task.add_done_callback(_consume_exception)
        raise


async def _bounded(call, timeout):
    try:
        return await asyncio.wait_for(call, timeout)
    except TimeoutError:
        raise LoginManagerError(codes.LOGIN_TIMEOUT) from None


class AsyncLoginManager:
    """Async entry points sharing all login and retirement state with manager."""

    def __init__(self, manager):
        self.manager = manager

    async def work(self, user, mouth_id, operation, *, verify_user=None,
                   cancel=None, closed_code=_DEFAULT_CLOSED_CODE):
        if user is None:
            return await operation()
        counted = self.manager.work(user, mouth_id, closed_code=closed_code)
        counted.__enter__()

        async def run():
            try:
                if verify_user is not None:
                    await verify_user(user)
                return await operation()
            finally:
                await asyncio.to_thread(counted.__exit__, None, None, None)

        try:
            return await _shield(run())
        except asyncio.CancelledError:
            if cancel is not None:
                cancel.set()
            raise

    async def state(self, user, mouth_id, *, verify_user=None, http_timeout=None):
        return await _bounded(self.work(user, mouth_id, lambda: asyncio.to_thread(
            self.manager.state, user, mouth_id), verify_user=verify_user), http_timeout)

    async def start(self, user, mouth_id, *, verify_user=None, http_timeout=None):
        marker = self.manager.begin_start(user, mouth_id)

        async def run():
            try:
                if verify_user is not None:
                    await verify_user(user)
            except BaseException:
                await asyncio.to_thread(self.manager.abort_start, marker)
                raise
            return await asyncio.to_thread(self.manager.run_start, marker)

        task = asyncio.create_task(run())
        try:
            return await _bounded(asyncio.shield(task), http_timeout)
        except (Exception, asyncio.CancelledError):
            def discard_start(done):
                try:
                    result = done.result()
                except (Exception, asyncio.CancelledError):
                    return
                asyncio.create_task(asyncio.to_thread(self._discard_start, user, result['handle']))
            task.add_done_callback(discard_start)
            raise

    def _discard_start(self, user, token):
        try:
            self.manager.cancel(user, token)
        except LoginManagerError as exc:
            if exc.code != codes.LOGIN_HANDLE_CLOSED:
                raise

    async def poll(self, user, token, *, http_timeout=None):
        result = self.manager.poll_begin(user, token)
        if not isinstance(result, Future):
            return result
        await _bounded(asyncio.shield(asyncio.wrap_future(result)), http_timeout)
        return self.manager.poll_result(user, token)

    async def finish(self, user, token, code):
        return self.manager.finish(user, token, code)

    async def cancel(self, user, token, *, http_timeout=None):
        mouth_id = self.manager._cancel_mouth(user, token)
        return await _bounded(self.work(user, mouth_id, lambda: asyncio.to_thread(
            self.manager.cancel, user, token), closed_code=codes.LOGIN_HANDLE_CLOSED), http_timeout)

    async def cancel_all(self):
        return await asyncio.to_thread(self.manager.cancel_all)

    async def adrain(self, user, retirement, *, timeout=None):
        return await _shield(asyncio.to_thread(self.manager.drain, user, retirement, timeout=timeout))

    async def aremove_home(self, user, retirement, *, logout=True):
        return await _shield(asyncio.to_thread(self.manager.remove_home, user, retirement, logout=logout))

    async def aretry_removal(self, user, *, logout=False):
        return await _shield(asyncio.to_thread(self.manager.retry_removal, user, logout=logout))

    def failed_removals(self):
        return self.manager.failed_removals()

    async def adetach_mouth(self, user, mouth_id, *, timeout=None, logout=True):
        return await _shield(asyncio.to_thread(
            self.manager.detach_mouth, user, mouth_id, timeout=timeout, logout=logout))

    async def aretry_logout(self, user, mouth_id):
        return await _shield(asyncio.to_thread(self.manager.retry_logout, user, mouth_id))

    async def apurge(self, user, retirement):
        """Purge with the caller's own Retirement. A missing token is refused before anything runs: a request that is
        cancelled while a token-less purge creates its own retirement would lose the token and leave the mark behind."""
        if not isinstance(retirement, Retirement):
            raise LoginManagerError(codes.RETIREMENT_MISMATCH)
        return await _shield(asyncio.to_thread(self.manager.purge, user, retirement))

    async def release(self, user, retirement, *, deleted):
        return await _shield(asyncio.to_thread(self.manager.release, user, retirement, deleted=deleted))

    def retire(self, user):
        return self.manager.retire(user)

    def cancel_user(self, user):
        return self.manager.cancel_user(user)


# The most chunks astream holds for a consumer that has not asked for them yet.
ASTREAM_BUFFER_CHUNKS = 64
# The longest a producer waits for a reader that takes nothing, when the backend gives no request timeout (seconds).
ASTREAM_CONSUMER_WAIT = 900.0


async def astream(backend, req, cancel=None, user=None):
    cancel = cancel if cancel is not None else Cancel()
    loop = asyncio.get_running_loop()
    queue = asyncio.Queue()
    # The worker waits when this many chunks are waiting for the consumer, so a reader that is slow (or stopped)
    # cannot make the queue grow without bound; the worker still ends when the request is cancelled.
    free = threading.Semaphore(ASTREAM_BUFFER_CHUNKS)

    def send(kind, value=None):
        try:
            loop.call_soon_threadsafe(queue.put_nowait, (kind, value))
        except RuntimeError:  # loop closed after a bounded shutdown
            pass

    try:
        wait_limit = float(backend.request_timeout(req))
    except Exception:
        wait_limit = ASTREAM_CONSUMER_WAIT
    deadline = time.monotonic() + wait_limit

    def run():
        try:
            stream = backend.stream(req, cancel) if user is None else backend.stream(req, cancel, user=user)
            for chunk in stream:
                if cancel.is_set():
                    break
                if not free.acquire(blocking=False):
                    # The reader has not taken a chunk. Wait for it until the one deadline of this request (fixed when it
                    # started: the start plus the request timeout), then close the request (its child process or
                    # connection) instead of holding it for a reader that is gone.
                    while not free.acquire(timeout=0.05):
                        if cancel.is_set():
                            return
                        if time.monotonic() >= deadline:
                            cancel.set()
                            send("last", Chunk("error", code=codes.TIMEOUT, meta={"args": {}}))
                            return
                send("chunk", chunk)
        except BaseException as exc:
            send("error", exc)
        finally:
            send("end")

    thread = threading.Thread(target=run, name="llm-mouths-stream", daemon=True)
    thread.start()
    try:
        while True:
            kind, value = await queue.get()
            if kind == "end":
                break
            if kind == "error":
                raise value
            if kind == "chunk":
                free.release()
            yield value
    finally:
        cancel.set()
        deadline = loop.time() + JOIN_TIMEOUT
        interrupted = False
        while thread.is_alive() and loop.time() < deadline:
            try:
                await asyncio.sleep(0.01)
            except asyncio.CancelledError:
                interrupted = True
        if interrupted:
            raise asyncio.CancelledError
