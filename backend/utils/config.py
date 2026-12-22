"""
Configuration management
Loads settings from environment variables and config files
"""
import os
import sys
from pathlib import Path
from typing import Optional

from pydantic_settings import BaseSettings, SettingsConfigDict

APP_FOLDER = "Congenial Doodle"


def is_packaged() -> bool:
    """
    Whether this is the installed Windows program rather than the source code
    """
    return bool(getattr(sys, "frozen", False))


def get_user_dir() -> Path:
    """
    The folder where the installed program keeps the person's data
    """
    base = os.environ.get("LOCALAPPDATA")
    return (Path(base) if base else Path.home() / "AppData" / "Local") / APP_FOLDER


def settings_file() -> Path:
    """Where the person can add settings that the app has no field for."""
    folder = get_user_dir() if is_packaged() else Path(__file__).resolve().parent.parent
    return folder / ".env"


class Settings(BaseSettings):
    """
    Application settings
    Loads from environment variables and .env file
    """
    model_config = SettingsConfigDict(
        env_file=settings_file(),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )
    
    # Application
    APP_NAME: str = "Congenial Doodle"
    VERSION: str = "0.4.0"
    DEBUG: bool = False
    
    # Server
    HOST: str = "127.0.0.1"
    PORT: int = 8000
    
    # Paths (portable mode)
    DATA_DIR: str = "./data"
    MODELS_DIR: str = "./data/models"
    VECTOR_STORE_DIR: str = "./data/vector_store"
    DATABASE_DIR: str = "./data/database"
    UPLOADS_DIR: str = "./data/uploads"
    
    # Database
    DATABASE_NAME: str = "ai_studio.db"
    
    # Models
    DEFAULT_MODEL: Optional[str] = None
    DEFAULT_EMBEDDING_MODEL: str = "sentence-transformers/all-MiniLM-L6-v2"
    
    # Hardware
    DEFAULT_GPU_LAYERS: int = 0  # 0 = CPU only
    DEFAULT_THREADS: int = 4
    
    # Context
    DEFAULT_CONTEXT_LENGTH: int = 4096
    MAX_CONTEXT_LENGTH: int = 32768
    
    # RAG
    DEFAULT_CHUNK_SIZE: int = 512
    DEFAULT_CHUNK_OVERLAP: int = 50
    DEFAULT_MAX_CHUNKS: int = 5
    DEFAULT_MIN_RELEVANCE: float = 0.5
    
    # API Keys (encrypted in database)
    OPENAI_API_KEY: Optional[str] = None
    ANTHROPIC_API_KEY: Optional[str] = None
    GOOGLE_API_KEY: Optional[str] = None
    GITHUB_TOKEN: Optional[str] = None  # Raises GitHub's rate limit. Automated tests use it
    HF_TOKEN: Optional[str] = None  # Only for models that need a Hugging Face login
    
    # Security
    ENCRYPTION_KEY: Optional[str] = None  # For encrypting API keys
    
    # Logging
    LOG_LEVEL: str = "INFO"


# Global settings instance
settings = Settings()


def get_settings() -> Settings:
    """
    Dependency to get settings instance
    """
    return settings

