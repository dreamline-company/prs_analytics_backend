from typing import Literal
from urllib.parse import quote_plus
from zoneinfo import ZoneInfo

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from shared.constants.ngdu import AbaiNGDUIDsEnum

ENV_TYPE = Literal["dev", "prod", "local"]
LOG_LEVEL_TYPE = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class CoreSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
    )

    # APP ENV
    ENV: ENV_TYPE
    LOG_LEVEL: LOG_LEVEL_TYPE = "ERROR"


class Settings(CoreSettings):
    # APP ENV
    APP_NAME: str = "prs-analytics"

    # Time
    TZ_NAME: str = "Asia/Atyrau"

    @property
    def ZONE_INFO(self) -> ZoneInfo:  # noqa: N802
        return ZoneInfo(self.TZ_NAME)

    # app database
    APP_ASYNC_DATABASE_URL: SecretStr
    APP_SYNC_DATABASE_URL: SecretStr
    ALEMBIC_VERSION_TABLE_NAME: str = "prs_alembic_versions"

    # External Databases
    # ABAI VIEWS
    ABAI_ASYNC_DATABASE_URL: str
    # CM DB
    CM_ASYNC_DATABASE_URL: str
    # SDMO DB (MySQL) — у каждого НГДУ своя база с одинаковой схемой, ключ —
    # AbaiNGDUIDsEnum. Незаданный URL = НГДУ ещё не подключён, загрузчик и
    # beat его пропускают.
    SDMO_KMG_ASYNC_DATABASE_URL: str | None = None
    SDMO_DMG_ASYNC_DATABASE_URL: str | None = None
    SDMO_ZHMG_ASYNC_DATABASE_URL: str | None = None
    SDMO_ZHLMG_ASYNC_DATABASE_URL: str | None = None

    def sdmo_database_urls(self) -> dict[AbaiNGDUIDsEnum, str]:
        """URL SDMO-баз по НГДУ — только настроенные."""
        urls = {
            AbaiNGDUIDsEnum.KMG: self.SDMO_KMG_ASYNC_DATABASE_URL,
            AbaiNGDUIDsEnum.DMG: self.SDMO_DMG_ASYNC_DATABASE_URL,
            AbaiNGDUIDsEnum.ZHMG: self.SDMO_ZHMG_ASYNC_DATABASE_URL,
            AbaiNGDUIDsEnum.ZHlMG: self.SDMO_ZHLMG_ASYNC_DATABASE_URL,
        }
        return {ngdu: url for ngdu, url in urls.items() if url}

    # CM media
    CM_MEDIA_URL_HEADER: str = "http://188.127.32.80:8000/media"
    # Откуда сервер сам забирает скриншоты нарушений (отдаёт их фронту через API).
    # Порт 8000 принимает только https, сертификат внутренний — как у остальных
    # внутренних источников, проверку не делаем.
    CM_MEDIA_FETCH_URL: str = "https://188.127.32.80:8000/media"
    CM_MEDIA_VERIFY_SSL: bool = False

    # WINCC
    ODBC_DRIVER: str = "ODBC Driver 18 for SQL Server"

    KAINAR_HOST: str
    KAINAR_PORT: int
    KAINAR_DATABASE: str
    KAINAR_USER: str
    KAINAR_PASSWORD: str

    DMG_HOST: str
    DMG_PORT: int
    DMG_DATABASE: str
    DMG_USER: str
    DMG_PASSWORD: str

    ZHMG_HOST: str
    ZHMG_PORT: int
    ZHMG_DATABASE: str
    ZHMG_USER: str
    ZHMG_PASSWORD: str

    ZHYLMG_HOST: str
    ZHYLMG_PORT: int
    ZHYLMG_DATABASE: str
    ZHYLMG_USER: str
    ZHYLMG_PASSWORD: str

    @classmethod
    def _get_odbc_url(  # noqa: PLR0913
        cls,
        driver: str,
        host: str,
        port: int,
        uid: str,
        password: str,
        db: str,
    ) -> str:
        odbc_str = (
            f"DRIVER={driver};"
            f"SERVER={host},{port};"
            f"DATABASE={db};"
            f"UID={uid};"
            f"PWD={password};"
            "TrustServerCertificate=yes;"
        )
        return f"mssql+aioodbc:///?odbc_connect={quote_plus(odbc_str)}"

    @property
    def DMG_TELEMETRY_ASYNC_DATABASE_URL(self) -> str:  # noqa: N802
        return self._get_odbc_url(
            self.ODBC_DRIVER,
            self.DMG_HOST,
            self.DMG_PORT,
            self.DMG_USER,
            self.DMG_PASSWORD,
            self.DMG_DATABASE,
        )

    @property
    def KAINAR_TELEMETRY_ASYNC_DATABASE_URL(self) -> str:  # noqa: N802
        return self._get_odbc_url(
            self.ODBC_DRIVER,
            self.KAINAR_HOST,
            self.KAINAR_PORT,
            self.KAINAR_USER,
            self.KAINAR_PASSWORD,
            self.KAINAR_DATABASE,
        )

    @property
    def ZHMG_TELEMETRY_ASYNC_DATABASE_URL(self) -> str:  # noqa: N802
        return self._get_odbc_url(
            self.ODBC_DRIVER,
            self.ZHMG_HOST,
            self.ZHMG_PORT,
            self.ZHMG_USER,
            self.ZHMG_PASSWORD,
            self.ZHMG_DATABASE,
        )

    @property
    def ZHYLMG_TELEMETRY_ASYNC_DATABASE_URL(self) -> str:  # noqa: N802
        return self._get_odbc_url(
            self.ODBC_DRIVER,
            self.ZHYLMG_HOST,
            self.ZHYLMG_PORT,
            self.ZHYLMG_USER,
            self.ZHYLMG_PASSWORD,
            self.ZHYLMG_DATABASE,
        )

    # ABAI WEB CLIENT
    ABAI_LOGIN: str
    ABAI_PASS: str
    ABAI_DOMAIN: str = "emg_new"
    ABAI_CONNECT_THROUGH: str = "abai.kmg.kz:443:10.32.10.98:8443"

    # UTO transport
    UTO_LOGIN: str
    UTO_PASS: str
    UTO_CONNECT_THROUGH: str | None = None

    # ARGUS GPS (apps/gps): SDK мониторинга транспорта ЭМГ. Пустой логин или
    # пароль — загрузчики треков не запускаются (пишут ошибку и выходят).
    # CONNECT_THROUGH — если DNS контейнера не знает хост:
    # "admin.argus.emg.kmg.kz:443:10.32.10.113:443".
    ARGUS_BASE_URL: str = "https://admin.argus.emg.kmg.kz/sdk/"
    ARGUS_LOGIN: str = ""
    ARGUS_PASS: str = ""
    ARGUS_CONNECT_THROUGH: str | None = None

    # TOUCAN KBRS CLIENT
    KBRS_HOST: str = "10.32.10.86"
    KBRS_LOGIN: str
    KBRS_PASSWORD: str
    KBRS_POOL_SIZE: int = 10

    # Фоновый опросчик замеров КБРС (apps/kbrs/tasks/poll_measures):
    # период опроса, keepalive-пинг простаивающих сессий, скользящее окно
    # списка замеров, «живость» замера (перечитываем, пока end_time ближе
    # к now, чем grace) и размер страницы TNOMeasureList.
    KBRS_POLL_INTERVAL_SECONDS: int = 60
    KBRS_KEEPALIVE_INTERVAL_SECONDS: int = 240
    KBRS_POLL_WINDOW_HOURS: int = 24
    KBRS_POLL_REFRESH_GRACE_MINUTES: int = 120
    KBRS_POLL_PAGE_COUNT: int = 200
    # Досылка архива: прибор со слабой связью дописывает данные в замер часы
    # спустя, когда тот уже не «живой» (сервер КБРС читает архив медленно).
    # Раз в KBRS_LATE_SWEEP_MINUTES разобранные замеры, начатые за последние
    # KBRS_LATE_SWEEP_WINDOW_HOURS, перекачиваются; выросший — разбирается
    # заново и перепривязывается к ремонту.
    KBRS_LATE_SWEEP_MINUTES: int = 30
    KBRS_LATE_SWEEP_WINDOW_HOURS: int = 72

    # S3 (minio)
    S3_ACCESS_KEY: str
    S3_SECRET_KEY: str
    S3_ENDPOINT_URL: str
    # Host used to sign download URLs handed to the frontend. When set, the
    # backend still talks to the internal ``S3_ENDPOINT_URL`` for uploads and
    # reads, but presigned URLs point here (typically a reverse-proxied MinIO
    # exposed to the browser). Leave empty to hand out the internal URL.
    S3_PUBLIC_URL: str | None = None
    # The same MinIO for browsers inside the field network: ``S3_PUBLIC_URL`` is
    # not reachable from there. Used when the front or the API was opened by an
    # address starting with ``S3_INTERNAL_HOST_PREFIX``. Empty — every client
    # gets ``S3_PUBLIC_URL``.
    S3_INTERNAL_PUBLIC_URL: str | None = None
    S3_INTERNAL_HOST_PREFIX: str = "10.32.10."

    # Единый бакет приложения: документы ремонтов, динамограммы, СПО, замеры
    # КБРС. Строки ``files_file`` хранят только ключ, поэтому бакет один на
    # всех читателей и писателей. Прежнее имя переменной принимается как алиас.
    S3_BUCKET_NAME: str = Field(
        default="prs-analytics-bucket",
        validation_alias=AliasChoices("S3_BUCKET_NAME", "PRS_REPAIRS_BUCKET_NAME"),
    )

    # Redis
    REDIS_USER: str
    REDIS_USER_PASSWORD: str
    REDIS_HOST: str
    REDIS_PORT: int

    @property
    def REDIS_URL(self) -> str:  # noqa: N802
        return f"redis://{self.REDIS_USER}:{self.REDIS_USER_PASSWORD}@{self.REDIS_HOST}:{self.REDIS_PORT}"

    @property
    def APP_REDIS_DB_URL(self) -> str:  # noqa: N802
        return self.REDIS_URL + "/0"

    @property
    def CELERY_BROKER_REDIS_DB_URL(self) -> str:  # noqa: N802
        return self.REDIS_URL + "/1"

    @property
    def CELERY_BACKEND_REDIS_DB_URL(self) -> str:  # noqa: N802
        return self.REDIS_URL + "/2"

    # openapi
    API_PREFIX: str = f"/{APP_NAME}/api"
    WS_PREFIX: str = f"/{APP_NAME}/ws"
    DOCS_URL: str = API_PREFIX + "/docs/"
    OPENAPI_URL: str = f"{API_PREFIX}/openapi.json"

    # DEPLOY
    BACKEND_HOST: str = "localhost"
    BACKEND_PORT: int = 8080
    BACKEND_WORKERS: int = 1
    RELOAD: bool = False

    # LLM
    LLM_BASE_URL: str | None = None
    LLM_API_KEY: SecretStr
    LLM_MODEL_NAME: str
    # Проход ИИ-разбора по всем динамограммам фонда в расписании beat
    # (wells.dynamograms.analyze). Выключен, пока пилот не подтвердит, что
    # модель отвечает по схеме v3; ручной запуск модуля работает и без флага.
    DYNAMOGRAM_AI_FUND_ENABLED: bool = False
    # Параллельные вызовы модели в проходе по фонду. Сервер модели общий с
    # аналитикой ремонта: 4 он держит (~200 разборов за проход), но 28.10.2026
    # вместе с тяжёлым прогоном аналитики (перевод ремонтов на v3) перестал
    # успевать — тогда снижать здесь.
    DYNAMOGRAM_AI_FUND_CONCURRENCY: int = 4
    # Итоговое состояние скважин в расписании beat (wells.state.refresh). Включать
    # после первого ручного прогона модуля: он ищет начало состояния привода по
    # истории каждой станции и может идти дольше лимита таски.
    WELL_STATE_REFRESH_ENABLED: bool = False
    # Запись уведомлений (apps/notifications). Выключенный флаг делает эмиттер
    # пустышкой: таски-производители работают как раньше, журнал не растёт.
    # Чтение журнала, WS и отметка «просмотрено» работают при любом значении.
    NOTIFICATIONS_ENABLED: bool = False

    # SMTP — рассылка суточных ведомостей. Пустой SMTP_HOST выключает отправку:
    # таск рассылки логирует письмо и выходит, ничего не падает.
    SMTP_HOST: str | None = None
    SMTP_PORT: int = 587
    SMTP_USER: str | None = None
    SMTP_PASSWORD: SecretStr | None = None
    # STARTTLS на 587 (по умолчанию) либо неявный TLS на 465.
    SMTP_STARTTLS: bool = True
    SMTP_SSL: bool = False
    SMTP_TIMEOUT_SECONDS: int = 30
    SMTP_FROM: str | None = None

    # Получатели ведомостей R2/R9: общий список через запятую и необязательное
    # переопределение по НГДУ — JSON вида {"KMG": ["a@x", "b@x"], "12": [...]}
    # (ключ — код AbaiNGDUIDsEnum или его abai id). НГДУ без своего списка
    # получает общий; пустой общий и пустое переопределение — письмо не шлётся.
    DAILY_SHEET_MAIL_TO: str = ""
    DAILY_SHEET_MAIL_TO_BY_NGDU: str = ""

    # REPAIRS:
    FREQUENT_REPAIR_THRESHOLD: int = 3
