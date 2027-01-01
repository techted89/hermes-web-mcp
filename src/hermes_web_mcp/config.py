"""Configuration management for Hermes Web MCP."""

import os
from pathlib import Path
from typing import Optional
from pydantic_settings import BaseSettings
from pydantic import Field


class Settings(BaseSettings):
    """Server configuration loaded from environment variables."""

    # Server settings
    server_name: str = "hermes-web-mcp"
    server_version: str = "1.0.0"
    host: str = "0.0.0.0"
    port: int = 8765
    log_level: str = "INFO"

    # Browser settings
    browser_headless: bool = True
    browser_timeout_ms: int = 60000
    browser_viewport_width: int = 1920
    browser_viewport_height: int = 1080
    browser_user_agent: Optional[str] = None
    browser_proxy: Optional[str] = None
    browser_geoip: bool = True

    # Camoufox settings
    camoufox_humanize: bool = True
    camoufox_stealth: bool = True

    # SearXNG settings
    searxng_url: str = "http://localhost:8080"
    searxng_timeout_ms: int = 10000
    searxng_categories: str = "general"
    searxng_language: str = "en"
    searxng_safe_search: int = 1  # 0=off, 1=moderate, 2=strict

    # Extraction settings
    extract_timeout_ms: int = 30000
    extract_max_content_length: int = 1000000
    markdown_clean_links: bool = True
    markdown_keep_images: bool = True

    # Batch job settings
    batch_max_urls: int = 10000
    batch_max_concurrent: int = 10
    batch_default_timeout_ms: int = 300000

    # Session settings
    session_ttl_seconds: int = 3600
    session_max_per_user: int = 10

    # Skill creation settings
    skills_output_dir: str = "/root/.hermes/skills"
    skills_auto_create: bool = True

    # Cache settings
    cache_enabled: bool = True
    cache_ttl_seconds: int = 300
    cache_max_size_mb: int = 500

    # Memory settings
    memory_db_path: str = "~/.hermes/web-mcp/memory.db"
    memory_max_size_mb: int = 500

    # Rate limiting
    rate_limit_requests_per_minute: int = 60
    rate_limit_burst: int = 10

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        case_sensitive = False


# Global settings instance
settings = Settings()

# Ensure skills output directory exists
Path(settings.skills_output_dir).mkdir(parents=True, exist_ok=True)