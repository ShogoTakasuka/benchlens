"""Server terminal account recovery. The Unix socket is private to the server UID."""

import argparse
import asyncio
from contextlib import ExitStack, contextmanager
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
import sys

from fastapi import HTTPException

import auth_router as auth
from database import DATABASE_PATH

IPC_ERROR = (
    "Account recovery could not reach the server. Use the server's OS user and retry.\n"
    "アカウントの復旧でサーバーに接続できませんでした。サーバーと同じ OS 利用者でやり直してください。"
)


@contextmanager
def recovery_socket(database_path):
    # Keep the socket pathname short, even when the database is in a worktree.
    database_path = Path(database_path).resolve()
    key = sha256(os.fsencode(database_path)).hexdigest()[:24]
    directory = Path("/tmp") / f"benchlens-{os.getuid()}-{key}"
    directory.mkdir(mode=0o700, exist_ok=True)
    info = directory.lstat()
    if info.st_uid != os.getuid() or not stat.S_ISDIR(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o700:
        raise PermissionError("Unsafe account recovery directory")
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with database_path.with_suffix(database_path.suffix + ".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield directory / "reset.sock", False
        else:
            yield directory / "reset.sock", True


async def _reset(username):
    try:
        result = await auth.reset_password(username=username)
        return {"passphrase": result.passphrase}
    except HTTPException as exc:
        return {"error": exc.detail}


async def _handle_recovery(reader, writer):
    try:
        username = json.loads(await asyncio.wait_for(reader.readline(), timeout=5))
        if not isinstance(username, str) or len(username) > 255:
            return
        result = await _reset(username)
        writer.write(json.dumps(result).encode() + b"\n")
        await writer.drain()
    except (ValueError, OSError, TimeoutError):
        pass
    finally:
        writer.close()


class RecoveryListener:
    @classmethod
    async def start(cls, database_path):
        listener = cls()
        listener.connections = set()
        listener.lock = ExitStack()
        with ExitStack() as cleanup:
            cleanup.callback(listener.lock.close)
            listener.path, owns_lock = listener.lock.enter_context(recovery_socket(database_path))
            if not owns_lock:
                raise RuntimeError("Account recovery lock is in use")
            listener.path.unlink(missing_ok=True)
            listener.server = await asyncio.start_unix_server(listener.accept, listener.path, limit=4096)
            cleanup.pop_all()
        return listener

    def accept(self, reader, writer):
        task = asyncio.create_task(_handle_recovery(reader, writer))
        self.connections.add(task)
        task.add_done_callback(self.connections.discard)

    async def stop_accepting(self):
        self.server.close()
        await self.server.wait_closed()
        await asyncio.gather(*self.connections)
        self.path.unlink(missing_ok=True)

    def release(self):
        self.lock.close()


async def reset_admin(username, database_path=DATABASE_PATH):
    with recovery_socket(database_path) as (path, owns_lock):
        if owns_lock:
            # Load the usual deployment configuration only for offline recovery.
            from main import db_manager

            try:
                return await _reset(username)
            finally:
                await db_manager.close()

        reader, writer = await asyncio.open_unix_connection(path)
        try:
            writer.write(json.dumps(username).encode() + b"\n")
            await writer.drain()
            return json.loads(await reader.readline())
        finally:
            writer.close()
            await writer.wait_closed()


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    reset = commands.add_parser("reset-admin")
    reset.add_argument("username")
    args = parser.parse_args()
    if len(args.username) > 255:
        en, ja = auth.ACCOUNT_MESSAGES["missing_user"]
        print(en, ja, sep="\n", file=sys.stderr)
        return 1
    try:
        result = asyncio.run(reset_admin(args.username))
    except (OSError, ValueError):
        print(IPC_ERROR, file=sys.stderr)
        return 1
    if "error" in result:
        print(result["error"]["en"], result["error"]["ja"], sep="\n", file=sys.stderr)
        return 1
    print(result["passphrase"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
