"""
Database Connection and Utilities

This module provides database connection management and
cryptographic utilities for secure API key storage.
"""

from sqlalchemy import create_engine, delete, inspect, literal, or_, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker
from contextlib import asynccontextmanager
import bcrypt
from hashlib import sha256
import secrets
import unicodedata
from cryptography.fernet import Fernet, MultiFernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
import base64
import asyncio
import os
from pathlib import Path
from weakref import WeakValueDictionary

from models import Base, LLMLoginHistory, LLMModelChoice, LoginDevice, LoginFailure, User
from request_limits import DatabaseSessionLimit

# Database file path
DATABASE_PATH = Path(__file__).parent / "data" / "mobile_app.db"
DATABASE_URL = f"sqlite+aiosqlite:///{DATABASE_PATH}"

# Random KDF salt, generated on first run. The salt is not secret but must
# stay stable across restarts, so it lives next to the database on the
# persistent data volume.
SALT_PATH = DATABASE_PATH.parent / "encryption_salt.bin"


def normalize_username(username):
    return unicodedata.normalize("NFKC", username).casefold()


async def find_user(db, username, *, exact_only=False):
    exact = User.username == username
    if exact_only:
        return await db.scalar(select(User).where(exact))
    # Exact names win for legacy collisions. Other spellings use a stable match.
    return await db.scalar(select(User).where(
        or_(exact, User.username_normalized == normalize_username(username)),
    ).order_by(exact.desc(), User.id).limit(1))


def _record_llm_login(public_id, mouth_id):
    # Inserting from the account row also guards against a concurrent deletion.
    return insert(LLMLoginHistory).from_select(
        ["public_id", "mouth_id"],
        select(User.public_id, literal(mouth_id)).where(User.public_id == public_id),
    ).on_conflict_do_nothing(index_elements=["public_id", "mouth_id"])


def load_or_create_salt(path: Path = SALT_PATH) -> bytes:
    """
    Load the random KDF salt, creating it on first run.

    Args:
        path: Location of the salt file (defaults to the data directory)

    Returns:
        16-byte random salt
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        return path.read_bytes()
    salt = secrets.token_bytes(16)
    path.write_bytes(salt)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return salt


def get_encryption_key(secret: str, salt: bytes) -> bytes:
    """
    Derive a Fernet-compatible encryption key from a secret string.

    Uses PBKDF2-HMAC-SHA256 with a random salt (see load_or_create_salt).

    Args:
        secret: The secret string (e.g., JWT_SECRET from environment)
        salt: Random salt bytes

    Returns:
        32-byte Fernet-compatible key
    """
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=100000,
    )
    key = base64.urlsafe_b64encode(kdf.derive(secret.encode()))
    return key


def get_legacy_encryption_key(secret: str) -> bytes:
    """
    Derive the key used before the random salt was introduced.

    The pre-release scheme derived the salt deterministically from the secret
    itself. Kept only so that values encrypted by older deployments can still
    be decrypted after upgrading; new values are always encrypted with the
    random-salt key.

    Args:
        secret: The secret string (e.g., JWT_SECRET from environment)

    Returns:
        32-byte Fernet-compatible key
    """
    salt = secret[:16].encode() if len(secret) >= 16 else (secret + "0" * 16)[:16].encode()
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=100000,
    )
    key = base64.urlsafe_b64encode(kdf.derive(secret.encode()))
    return key


class CryptoUtils:
    """
    Cryptographic utilities for password hashing and API key encryption.
    """
    
    def __init__(self, encryption_key: bytes, legacy_key: bytes = None):
        """
        Initialize with encryption key derived from application secret.

        Args:
            encryption_key: Fernet-compatible encryption key (used for encryption)
            legacy_key: Optional pre-release key accepted for decryption only,
                so that values stored by older deployments keep working
        """
        self.fernet = Fernet(encryption_key)
        fernets = [self.fernet]
        if legacy_key is not None:
            fernets.append(Fernet(legacy_key))
        self._multi_fernet = MultiFernet(fernets)
    
    @staticmethod
    def hash_password(password: str) -> str:
        """
        Hash a password using bcrypt.
        
        Args:
            password: Plain text password
            
        Returns:
            Bcrypt hash string
        """
        salt = bcrypt.gensalt(rounds=12)
        return bcrypt.hashpw(password.encode(), salt).decode()
    
    @staticmethod
    def verify_password(password: str, password_hash: str) -> bool:
        """
        Verify a password against its hash.
        
        Args:
            password: Plain text password to verify
            password_hash: Stored bcrypt hash
            
        Returns:
            True if password matches, False otherwise
        """
        try:
            return bcrypt.checkpw(password.encode()[:72], password_hash.encode())
        except Exception:
            return False
    
    def encrypt_api_key(self, api_key: str) -> str:
        """
        Encrypt an API key with Fernet (AES-128-CBC + HMAC-SHA256).
        
        Args:
            api_key: Plain text API key
            
        Returns:
            Base64-encoded encrypted string
        """
        return self.fernet.encrypt(api_key.encode()).decode()
    
    def decrypt_api_key(self, encrypted_key: str) -> str:
        """
        Decrypt an API key.
        
        Args:
            encrypted_key: Base64-encoded encrypted string
            
        Returns:
            Plain text API key
        """
        return self._multi_fernet.decrypt(encrypted_key.encode()).decode()
    
    @staticmethod
    def generate_session_token() -> str:
        """
        Generate a cryptographically secure session token.
        
        Returns:
            64-character hex string
        """
        return secrets.token_hex(32)

    @staticmethod
    def hash_session_token(token: str) -> bytes:
        return sha256(token.encode()).digest()


class DatabaseManager:
    """
    Async database connection manager.
    """
    
    def __init__(self, database_url: str = DATABASE_URL):
        """
        Initialize database manager.
        
        Args:
            database_url: SQLAlchemy async database URL
        """
        self.database_url = database_url
        self.engine = None
        self.async_session = None
        self._session_limits = WeakValueDictionary()
    
    async def init_db(self):
        """
        Initialize database connection and create tables if needed.
        """
        # Ensure data directory exists
        DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
        
        self.engine = create_async_engine(
            self.database_url,
            hide_parameters=True,
        )

        # SQLite leaves foreign keys unenforced unless each connection asks
        # for them. With them on, a session or profile row can never point
        # at a user that no longer exists (so a login racing an account
        # deletion cannot leave a session behind for whoever gets that user
        # id next), and ON DELETE SET NULL on sessions.active_profile_id
        # actually fires when a profile is deleted.
        if self.engine.dialect.name == "sqlite":
            from sqlalchemy import event

            @event.listens_for(self.engine.sync_engine, "connect")
            def _enable_foreign_keys(dbapi_connection, _record):
                cursor = dbapi_connection.cursor()
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.close()

        self.async_session = sessionmaker(
            self.engine,
            class_=AsyncSession,
            expire_on_commit=False
        )
        
        # Create all tables
        async with self.engine.begin() as conn:
            await conn.exec_driver_sql("BEGIN IMMEDIATE")
            await conn.run_sync(self._drop_obsolete_login_tables)
            await conn.run_sync(Base.metadata.create_all)
            await conn.run_sync(self._apply_migrations)

    @staticmethod
    def _drop_obsolete_login_tables(sync_conn):
        inspector = inspect(sync_conn)
        tables = (LoginDevice.__table__, LoginFailure.__table__)
        if any(
            inspector.has_table(table.name)
            and {column["name"] for column in inspector.get_columns(table.name)} != set(table.columns.keys())
            for table in tables
        ):
            for table in tables:
                table.drop(sync_conn, checkfirst=True)

    @staticmethod
    def _apply_migrations(sync_conn):
        """
        Add columns introduced after the initial schema.

        create_all() does not alter existing tables, so deployments created
        before a column existed need it added here. Each step is idempotent.
        """
        from sqlalchemy import text

        inspector = inspect(sync_conn)
        session_cols = {c["name"] for c in inspector.get_columns("sessions")}
        if "active_profile_id" not in session_cols:
            sync_conn.execute(text(
                "ALTER TABLE sessions ADD COLUMN active_profile_id INTEGER "
                "REFERENCES profiles(id) ON DELETE SET NULL"
            ))

        # Legacy cookies are SQLite TEXT. Digests are BLOBs even in an
        # upgraded table, so a restart never hashes an existing digest.
        legacy_sessions = sync_conn.execute(text(
            "SELECT id, token FROM sessions WHERE typeof(token) = 'text'"
        )).all()
        if legacy_sessions:
            sync_conn.execute(text("PRAGMA secure_delete=ON"))
            sync_conn.execute(text("UPDATE sessions SET token = :digest WHERE id = :id"), [
                {"id": session_id, "digest": CryptoUtils.hash_session_token(token)}
                for session_id, token in legacy_sessions
            ])

        user_cols = {c["name"] for c in inspector.get_columns("users")}
        if "public_id" not in user_cols:
            sync_conn.execute(text("ALTER TABLE users ADD COLUMN public_id VARCHAR(32)"))
        if "llm_choice" not in user_cols:
            sync_conn.execute(text("ALTER TABLE users ADD COLUMN llm_choice VARCHAR(64)"))
        if "role" not in user_cols:
            sync_conn.execute(text("ALTER TABLE users ADD COLUMN role VARCHAR(16) NOT NULL DEFAULT 'user'"))
            sync_conn.execute(text(
                "UPDATE users SET role = 'admin' WHERE id = (SELECT MIN(id) FROM users) "
                "AND NOT EXISTS (SELECT 1 FROM users WHERE role = 'admin')"
            ))
        if "status" not in user_cols:
            sync_conn.execute(text("ALTER TABLE users ADD COLUMN status VARCHAR(16) NOT NULL DEFAULT 'active'"))
        if "passphrase_hash" not in user_cols:
            sync_conn.execute(text("ALTER TABLE users ADD COLUMN passphrase_hash VARCHAR(255)"))
        if "passphrase_expires_at" not in user_cols:
            sync_conn.execute(text("ALTER TABLE users ADD COLUMN passphrase_expires_at DATETIME"))
        if "password_reset_pending" not in user_cols:
            sync_conn.execute(text("ALTER TABLE users ADD COLUMN password_reset_pending BOOLEAN NOT NULL DEFAULT 0"))
        if "username_normalized" not in user_cols:
            sync_conn.execute(text("ALTER TABLE users ADD COLUMN username_normalized TEXT"))
        changed = []
        for user_id, username, previous in sync_conn.execute(text("SELECT id, username, username_normalized FROM users")):
            normalized = normalize_username(username)
            if normalized != previous:
                changed.append({"id": user_id, "name": normalized})
        if changed:
            sync_conn.execute(text("UPDATE users SET username_normalized = :name WHERE id = :id"), changed)
        sync_conn.execute(text("CREATE INDEX IF NOT EXISTS ix_users_username_normalized ON users (username_normalized)"))
        # The LLM foreign keys need the unique parent key before backfill.
        sync_conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_public_id ON users (public_id)"))
        empty_ids = sync_conn.execute(text(
            "SELECT id FROM users WHERE public_id IS NULL OR public_id = ''"
        )).scalars().all()
        for user_id in empty_ids:
            sync_conn.execute(text(
                "UPDATE users SET public_id = :public_id WHERE id = :id "
                "AND (public_id IS NULL OR public_id = '')"
            ), {"id": user_id, "public_id": secrets.token_hex(16)})
    
    async def llm_models_selected(self, public_id):
        async with self.get_session() as db:
            rows = await db.execute(
                select(LLMModelChoice.mouth_id, LLMModelChoice.model)
                .where(LLMModelChoice.public_id == public_id)
            )
            return {mouth_id: model for mouth_id, model in rows}

    async def set_llm_model(self, public_id, mouth_id, model):
        async with self.get_session() as db:
            if model is None:
                await db.execute(delete(LLMModelChoice).where(
                    LLMModelChoice.public_id == public_id, LLMModelChoice.mouth_id == mouth_id,
                ))
                return await db.scalar(select(User.public_id).where(User.public_id == public_id)) is not None
            # As with login history, the insert requires an account that still exists.
            statement = insert(LLMModelChoice).from_select(
                ["public_id", "mouth_id", "model"],
                select(User.public_id, literal(mouth_id), literal(model)).where(User.public_id == public_id),
            ).on_conflict_do_update(
                index_elements=["public_id", "mouth_id"], set_={"model": model},
            )
            result = await db.execute(statement)
            return result.rowcount == 1

    async def llm_login_history(self, public_id, mouth_id, *, logged_in):
        async with self.get_session() as db:
            if logged_in:
                await db.execute(_record_llm_login(public_id, mouth_id))
            return await db.get(LLMLoginHistory, (public_id, mouth_id)) is not None

    def record_llm_login_from_worker(self, public_id, mouth_id):
        """Record completion using a connection owned by the login worker."""
        url = make_url(self.database_url).set(drivername="sqlite")
        engine = create_engine(url)
        try:
            with engine.begin() as connection:
                connection.execute(_record_llm_login(public_id, mouth_id))
        finally:
            engine.dispose()

    async def close(self):
        """Close database connection."""
        if self.engine:
            await self.engine.dispose()
    
    @asynccontextmanager
    async def get_session(self, *, write=False, continuation=False):
        """
        Get an async database session. A continuation completes a request
        that already changed state and must be allowed to wait for a slot.
        
        Yields:
            AsyncSession instance
        """
        if not self.async_session:
            await self.init_db()
        
        # Active and waiting callers keep the per-loop limiter alive. Once
        # they all leave, the weak value lets the limiter and loop be collected.
        loop = asyncio.get_running_loop()
        limit = self._session_limits.get(loop)
        if limit is None:
            limit = self._session_limits[loop] = DatabaseSessionLimit()
        async with limit.slot(continuation=continuation):
            async with self.async_session() as session:
                try:
                    if write:
                        # Serialize account checks and writes across SQLite connections.
                        connection = await session.connection()
                        await connection.exec_driver_sql("BEGIN IMMEDIATE")
                    yield session
                    await session.commit()
                except Exception:
                    await session.rollback()
                    raise
