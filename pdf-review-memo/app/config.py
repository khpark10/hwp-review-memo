from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', extra='ignore', case_sensitive=False)
    app_host: str = '127.0.0.1'
    app_port: int = 8765
    app_password: str = ''
    # Initial password when APP_PASSWORD is blank; the Docker image sets it to 1q2w3e4r.
    app_default_password: str = ''
    cookie_secure: bool = False
    # Pre-upgrade logs contain only HH:MM:SS. Docker used UTC; select Asia/Seoul for Windows-origin logs.
    legacy_log_timezone: Literal['UTC', 'Asia/Seoul'] = 'UTC'
    data_dir: Path = Path('data')
    llm_server: str = 'http://192.168.136.220:4000'
    llm_model: str = 'deepseek-v4.1-flash'
    llm_backend: Literal['auto', 'ollama', 'openai'] = 'auto'
    llm_api_key: str = ''
    llm_think: str = 'off'
    # Seconds without an LLM response; 0 waits without an inference timeout.
    llm_timeout: int = Field(0, ge=0)
    llm_max_tokens: int = Field(0, ge=0, le=1048576)
    # Application ceiling for automatic output-budget growth, not a model's context window.
    llm_max_output_tokens: int = Field(262144, ge=1, le=1048576)
    llm_retries: int = Field(1, ge=0, le=3)
    keep_medium: bool = False
    chunk_lines: int = Field(60, ge=10, le=100)
    # fast: typos/contradictions + program-only numeric checks under a time limit; full: no limit.
    review_mode: Literal['fast', 'full'] = 'fast'
    # Minutes from job start after which a fast review sends no more LLM requests (PDF output follows).
    fast_review_minutes: int = Field(25, ge=1, le=240)
    # Independent LLM requests sent at once. Each request is the same as when sent alone.
    llm_concurrency: int = Field(4, ge=1, le=16)
    text_review_max_chars: int = Field(100000, ge=1000, le=500000)
    text_review_concurrency: int = Field(2, ge=1, le=4)
    converter: Literal['libreoffice', 'command', 'hwp-com'] = 'libreoffice'
    converter_command: str = ''
    converter_timeout: int = Field(180, ge=5, le=1800)
    soffice_binary: str = 'soffice'
    max_upload_mb: int = Field(100, ge=1, le=500)
    max_zip_mb: int = Field(256, ge=1, le=2048)
    max_pages: int = Field(300, ge=1, le=1000)
    # 0 preserves all findings; a positive value is an optional operator-selected limit.
    max_findings: int = Field(0, ge=0)
    max_queue: int = Field(50, ge=1, le=1000)
    job_concurrency: int = Field(1, ge=1, le=4)
    retention_hours: int = Field(0, ge=0, le=8760)
    # Whole worker lifetime, including conversion and PDF output; 0 disables the watchdog.
    job_timeout: int = Field(0, ge=0)
    review_font: str = ''
    testing: bool = False

    def public(self):
        return {k: getattr(self, k) for k in (
            'job_timeout', 'llm_timeout', 'max_findings',
            'llm_server', 'llm_model', 'llm_backend', 'llm_think', 'keep_medium',
            'chunk_lines', 'max_upload_mb', 'max_pages', 'retention_hours', 'review_mode', 'fast_review_minutes', 'text_review_max_chars',
        )}


def normalize_server(value: str):
    value = value.strip().rstrip('/')
    try:
        url = urlsplit(value)
        if (url.scheme not in ('http', 'https') or not url.hostname or url.username is not None
                or url.password is not None or url.query or url.fragment or url.port == 0
                or any(c.isspace() or ord(c) < 32 for c in value) or '\\' in value):
            raise ValueError()
    except ValueError:
        raise ValueError('서버 주소는 인증정보·쿼리 없이 http:// 또는 https://로 입력하세요.') from None
    return value


class LLMConnection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    server: str = Field(min_length=1, max_length=2048)
    backend: Literal['auto', 'ollama', 'openai'] = 'auto'
    api_key: SecretStr | None = Field(default=None, max_length=4096)
    clear_api_key: bool = False

    _server_url = field_validator('server')(normalize_server)


class ReviewOptions(BaseModel):
    model_config = ConfigDict(extra='forbid')
    model: str = Field(min_length=1, max_length=200)
    server: str = Field(default='', max_length=2048)
    backend: Literal['auto', 'ollama', 'openai'] = 'auto'
    think: Literal['off', 'on', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'] = 'off'
    keep_medium: bool = False
    chunk_lines: int = Field(60, ge=10, le=100)
    mode: Literal['fast', 'full'] = 'fast'

    @field_validator('server')
    @classmethod
    def server_url(cls, value):
        return normalize_server(value) if value else value


class LLMPreferences(ReviewOptions):
    server: str = Field(min_length=1, max_length=2048)
    api_key: SecretStr | None = Field(default=None, max_length=4096)
    clear_api_key: bool = False
