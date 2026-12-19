"""
Database Models for Mobile App Authentication

This module defines SQLAlchemy models for user authentication,
profile management, and session handling.
"""

from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, LargeBinary, Text, Boolean
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import relationship
from datetime import datetime

Base = declarative_base()


class User(Base):
    """
    User account model.
    
    Stores user credentials with bcrypt-hashed passwords.
    Each user can have multiple eLabFTW profiles.
    """
    __tablename__ = 'users'
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    public_id = Column(String(32), unique=True, index=True, nullable=True)
    llm_choice = Column(String(64), nullable=True)
    username = Column(String(255), unique=True, nullable=False, index=True)
    username_normalized = Column(Text, index=True)
    password_reset_pending = Column(Boolean, nullable=False, default=False, server_default="0")
    password_hash = Column(String(255), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    role = Column(String(16), nullable=False, default="user", server_default="user")
    status = Column(String(16), nullable=False, default="active", server_default="active")
    passphrase_hash = Column(String(255), nullable=True)
    passphrase_expires_at = Column(DateTime, nullable=True)
    
    # Relationships
    profiles = relationship("Profile", back_populates="user", cascade="all, delete-orphan")
    sessions = relationship("Session", back_populates="user", cascade="all, delete-orphan")
    
    def __repr__(self):
        return f"<User(id={self.id}, username='{self.username}')>"


class LoginDevice(Base):
    __tablename__ = "login_devices"

    token_hash = Column(LargeBinary(32), primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    expires_at = Column(DateTime, nullable=False, index=True)


class LoginFailure(Base):
    __tablename__ = "login_failures"

    key = Column(LargeBinary(32), primary_key=True)
    count = Column(Integer, nullable=False)
    expires_at = Column(DateTime, nullable=False, index=True)


class LLMLoginHistory(Base):
    """A confirmed sign-in for one account and LLM."""

    __tablename__ = 'llm_login_history'

    public_id = Column(String(32), ForeignKey('users.public_id', ondelete='CASCADE'), primary_key=True)
    mouth_id = Column(String(64), primary_key=True)


class LLMModelChoice(Base):
    """An account's model selection for one LLM."""

    __tablename__ = 'llm_model_choices'

    public_id = Column(String(32), ForeignKey('users.public_id', ondelete='CASCADE'), primary_key=True)
    mouth_id = Column(String(64), primary_key=True)
    model = Column(Text, nullable=False)


class Profile(Base):
    """
    eLabFTW connection profile model.
    
    Stores server URLs and Fernet-encrypted API keys for each
    eLabFTW instance the user connects to.
    """
    __tablename__ = 'profiles'
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey('users.id'), nullable=False)
    name = Column(String(255), nullable=False)
    server_url = Column(String(512), nullable=False)
    api_key_encrypted = Column(Text, nullable=False)  # Fernet token (AES-128-CBC + HMAC-SHA256)
    display_order = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.utcnow)
    
    # Relationships
    user = relationship("User", back_populates="profiles")
    
    def __repr__(self):
        return f"<Profile(id={self.id}, name='{self.name}', url='{self.server_url}')>"


class Session(Base):
    """
    User session model.
    
    Manages login sessions with secure tokens and expiry times.
    Sessions are invalidated after SESSION_EXPIRY_HOURS or on logout.

    active_profile_id records which eLabFTW profile the session is currently
    connected to. The backend resolves the profile's encrypted API key on the
    server for every proxied request, so the key never reaches the browser.
    """
    __tablename__ = 'sessions'

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey('users.id'), nullable=False)
    token_hash = Column("token", LargeBinary(32), unique=True, nullable=False, index=True)
    expires_at = Column(DateTime, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    active_profile_id = Column(Integer, ForeignKey('profiles.id', ondelete='SET NULL'), nullable=True)
    
    # Relationships
    user = relationship("User", back_populates="sessions")
    
    def is_expired(self) -> bool:
        """Check if the session has expired."""
        return datetime.utcnow() > self.expires_at
    
    def __repr__(self):
        return f"<Session(id={self.id}, user_id={self.user_id}, expires_at='{self.expires_at}')>"
