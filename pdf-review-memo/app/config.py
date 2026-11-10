from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', extra='ignore', case_sensitive=False)
    app_host: str = '127.0.0.1'
    app_port: int = 8765
    app_password: str = ''
    cookie_secure: bool = False
    data_dir: Path = Path('data')
    llm_server: str = 'http://192.168.136.220:4000'
    llm_model: str = 'deepseek-v4.1-flash'
    llm_backend: Literal['auto', 'ollama', 'openai'] = 'auto'
    llm_api_key: str = ''
    llm_think: str = 'off'
    llm_timeout: int = Field(300, ge=1, le=3600)
    llm_max_tokens: int = Field(0, ge=0, le=65536)
    llm_retries: int = Field(1, ge=0, le=3)
    keep_medium: bool = False
    chunk_lines: int = Field(60, ge=10, le=100)
    converter: Literal['libreoffice', 'command'] = 'libreoffice'
    converter_command: str = ''
    converter_timeout: int = Field(180, ge=5, le=1800)
    soffice_binary: str = 'soffice'
    max_upload_mb: int = Field(100, ge=1, le=500)
    max_zip_mb: int = Field(256, ge=1, le=2048)
    max_pages: int = Field(300, ge=1, le=1000)
    max_findings: int = Field(1000, ge=1, le=5000)
    max_queue: int = Field(50, ge=1, le=1000)
    job_concurrency: int = Field(1, ge=1, le=4)
    retention_hours: int = Field(168, ge=1, le=8760)
    job_timeout: int = Field(21600, ge=30, le=86400)
    review_font: str = ''
    testing: bool = False

    def public(self):
        return {k: getattr(self, k) for k in (
            'llm_server', 'llm_model', 'llm_backend', 'llm_think', 'keep_medium',
            'chunk_lines', 'max_upload_mb', 'max_pages', 'retention_hours',
        )} | {'password_required': bool(self.app_password)}


class ReviewOptions(BaseSettings):
    model_config = SettingsConfigDict(extra='forbid')
    model: str = Field(min_length=1, max_length=200)
    backend: Literal['auto', 'ollama', 'openai'] = 'auto'
    think: Literal['off', 'on', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'] = 'off'
    keep_medium: bool = False
    chunk_lines: int = Field(60, ge=10, le=100)
