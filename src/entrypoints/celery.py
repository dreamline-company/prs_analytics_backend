from celery.schedules import crontab

from apps.celery_app import celery_app

# Импорт регистрирует почасовой подбор доноров контура компенсации.
from apps.compensation.tasks.assign_donors.assign_donors import (  # noqa: F401
    assign_compensation_donors,
)

# Импорт регистрирует ежедневный расчёт пула доноров по методике.
from apps.compensation.tasks.build_pool.build_pool import (  # noqa: F401
    build_compensation_pool,
)

# Импорт регистрирует celery-задачи детекторов (диспетчер, подметальщик, R2,
# R9, R10).
from apps.detectors.cits_events.tasks.run_incidents.run_incidents import (  # noqa: F401
    run_cits_events_incidents,
)
from apps.detectors.load_imbalance.tasks.run_incidents.run_incidents import (  # noqa: F401
    run_load_imbalance_incidents,
)
from apps.detectors.rod_breaks.tasks.run_incidents.run_incidents import (  # noqa: F401
    run_rod_break_incidents,
)
from apps.detectors.rod_breaks.tasks.verify.verify import (  # noqa: F401
    verify_rod_break_incidents,
)

# Импорт регистрирует утреннюю сборку суточных ведомостей R2/R9 по НГДУ.
from apps.detectors.tasks.build_daily_sheets.build_daily_sheets import (  # noqa: F401
    build_daily_sheets,
)
from apps.detectors.tasks.dispatch.dispatch import (  # noqa: F401
    dispatch_detectors,
    sweep_detectors,
)

# Импорт регистрирует таску генерации ИИ-заключений по эпизодам R2/R9.
from apps.detectors.tasks.generate_conclusion.generate_conclusion import (  # noqa: F401
    generate_conclusion,
)

# Импорт регистрирует утреннюю рассылку суточных ведомостей R2/R9 на почту.
from apps.detectors.tasks.mail_daily_sheets.mail_daily_sheets import (  # noqa: F401
    mail_daily_sheets,
)

# Импорт регистрирует утренний отчёт «Обрыв штанг» (R2) и его рассылку.
from apps.detectors.tasks.r2_loss_report.r2_loss_report import (  # noqa: F401
    build_r2_loss_report,
)

# Импорт регистрирует утренний отчёт «Сигналы для технолога» (R2, R9) и рассылку.
from apps.detectors.tasks.tech_signals_report.tech_signals_report import (  # noqa: F401
    build_tech_signals_report,
)

# Импорт регистрирует справочник машин и загрузку GPS-треков из «Аргуса».
from apps.gps.tasks.load_tracks.load_tracks import (  # noqa: F401
    NIGHTLY_REREAD_HOURS,
    load_gps_tracks,
)
from apps.gps.tasks.sync_units.sync_units import sync_gps_units  # noqa: F401

# Импорт регистрирует таску последовательной синхронизации оргструктуры.
from apps.org.tasks.sync_org.sync_org import sync_org  # noqa: F401

# Импорт регистрирует закрытие ремонтов по телеметрии (скважина уже работает).
from apps.repairs.tasks.close_by_telemetry.close_by_telemetry import (  # noqa: F401
    close_repairs_by_telemetry,
)

# Импорт регистрирует добытчики источников ремонтов (ABAI, КБРС, УТО) и
# аналитику ремонтов (по событию и страховочный проход).
from apps.repairs.tasks.fetch_sources.fetch_docs import fetch_repair_docs  # noqa: F401
from apps.repairs.tasks.fetch_sources.fetch_dynamograms import (  # noqa: F401
    fetch_repair_dynamograms,
)
from apps.repairs.tasks.fetch_sources.fetch_spo_toucan import (  # noqa: F401
    fetch_repair_spo_toucan,
)
from apps.repairs.tasks.fetch_sources.fetch_transport import (  # noqa: F401
    fetch_repair_transport,
)
from apps.repairs.tasks.fetch_sources.link_spo import link_repair_spo  # noqa: F401
from apps.repairs.tasks.fill_analytics.fill_repair_analytics import (  # noqa: F401
    run_repair_analytics,
    sweep_repair_analytics,
)

# Импорт регистрирует таску последовательной синхронизации ремонтов.
from apps.repairs.tasks.sync_repairs.sync_repairs import sync_repairs  # noqa: F401

# Импорт регистрирует таску инкрементальной загрузки телеметрии SDMO.
from apps.telemetry.tasks.load_sdmo.incremental_load import (  # noqa: F401
    load_sdmo_incremental,
)
from apps.telemetry.tasks.load_sdmo.sources import configured_ngdus

# Импорт регистрирует таски инкрементальной загрузки замеров WinCC и
# техрежимов ABAI — источники добычи и плана для сводки НГДУ и матрицы.
from apps.telemetry.tasks.load_tech_regime.load_regime import (  # noqa: F401
    load_tech_regime_incremental,
)
from apps.telemetry.tasks.load_telemetry.load_wincc import (  # noqa: F401
    load_wincc_incremental,
    reconcile_wincc,
)

# Импорт регистрирует ИИ-разбор динамограмм всего фонда.
from apps.wells.tasks.analyze_dynamograms.analyze_dynamograms import (  # noqa: F401
    analyze_dynamograms,
)

# Импорт регистрирует таску синхронизации категорий и горизонтов скважин из ABAI.
from apps.wells.tasks.load_category_geo.load_category_geo import (  # noqa: F401
    sync_category_geo,
)

# Импорт регистрирует таску инкрементальной загрузки ГДИС из ABAI.
from apps.wells.tasks.load_gdis.load_gdis import load_gdis_incremental  # noqa: F401

# Импорт регистрирует таску синхронизации ГЗУ и других тех. объектов из ABAI.
from apps.wells.tasks.load_tech.load_tech import sync_tech  # noqa: F401

# Импорт регистрирует таску инкрементальной загрузки способов эксплуатации.
from apps.wells.tasks.load_well_expl.load_well_expl import (  # noqa: F401
    load_well_expl_incremental,
)

# Импорт регистрирует таску инкрементальной загрузки привязок скважин к оргструктуре.
from apps.wells.tasks.load_well_orgs.load_well_orgs import (  # noqa: F401
    load_well_orgs_incremental,
)

# Импорт регистрирует таску инкрементальной загрузки статусов скважин из ABAI.
from apps.wells.tasks.load_well_status.load_well_status import (  # noqa: F401
    load_well_status_incremental,
)

# Импорт регистрирует таску итогового состояния скважин (матрица и карточка).
from apps.wells.tasks.refresh_well_state.refresh_well_state import (  # noqa: F401
    refresh_well_state,
)
from core.settings import get_settings

settings = get_settings()
celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone=settings.TZ_NAME,
    enable_utc=True,
    task_track_started=True,
    task_time_limit=30 * 60,
    task_soft_time_limit=25 * 60,
    worker_prefetch_multiplier=1,
    task_acks_late=True,
)

celery_app.conf.beat_schedule = {
    # Инкрементальная догрузка телеметрии SDMO — каждые 5 минут (источник
    # пишет ~раз в 5 минут; детекторы запускаются по факту прихода данных).
    # Запись на каждый НГДУ с настроенной базой: недоступный или медленный
    # источник не задерживает остальные, наложение прогонов одного НГДУ
    # снимает блокировка внутри таска.
    **{
        f"telemetry-sdmo-incremental-{ngdu.name.lower()}": {
            "task": "telemetry.sdmo.incremental_load",
            "schedule": crontab(minute="*/5"),
            "kwargs": {"abai_ngdu_id": int(ngdu)},
        }
        for ngdu in configured_ngdus()
    },
    # Замеры дебитов из WinCC четырёх НГДУ — раз в час (замер на скважину
    # приходит раз в 2–3 суток, чаще опрашивать смысла нет). Сводка НГДУ
    # считает добычу по замерам не старше 7 суток.
    "telemetry-wincc-incremental": {
        "task": "telemetry.wincc.incremental_load",
        "schedule": crontab(minute=20),
    },
    # Сверка замеров WinCC за 90 суток: часовая загрузка перечитывает только
    # неделю, а замеры месторождения, молчавшего дольше, ЦИТС дописывает
    # задним числом. До утренних расчётов (R10, пул доноров).
    "telemetry-wincc-reconcile": {
        "task": "telemetry.wincc.reconcile",
        "schedule": crontab(hour=3, minute=35),
    },
    # Техрежимы (план Qн/Qж) из ABAI — раз в сутки после синхронизации
    # оргструктуры и ремонтов. Режимы месячные; сводка допускает лаг до 31 дня.
    "telemetry-tech-regime-incremental": {
        "task": "telemetry.tech_regime.incremental_load",
        "schedule": crontab(hour=5, minute=45),
    },
    # Страховка детекторов: догнать станции, чьи курсоры отстали от данных
    # (потерянные задачи, первичный прогон истории, включённые правила).
    "detectors-sweep": {
        "task": "detectors.sweep",
        "schedule": crontab(minute="*/15"),
    },
    # Проверка эпизодов R2 независимыми данными (ремонты, статусы ABAI, привод
    # СДМО, замеры нефти) — после статусов ABAI (:10) и замеров ЦИТС (:20).
    "detectors-rod-breaks-verify": {
        "task": "detectors.rod_breaks.verify",
        "schedule": crontab(minute=30),
    },
    # R9 — правило суточное: считает вчерашние закрытые сутки. Гарантированный
    # прогон раз в день; диспетчер по приходу данных его продублирует не чаще
    # min_interval_sec, а повторный прогон идемпотентен.
    "detectors-load-imbalance-daily": {
        "task": "detectors.load_imbalance.run_incidents",
        "schedule": crontab(hour=4, minute=10),
    },
    # R10 — события по замерам ЦИТС относительно техрежима за вчерашние сутки:
    # после техрежима (05:45) и часовых загрузок замеров WinCC и статусов
    # ABAI. Пропущенные сутки раннер догоняет сам по курсору НГДУ.
    "detectors-cits-events-daily": {
        "task": "detectors.cits_events.run_incidents",
        "schedule": crontab(hour=6, minute=30),
    },
    # R10 по сегодняшним неполным суткам — раз в час, после часовых загрузок
    # замеров (:20) и статусов (:10): сигнал в тот же день. Только открывает и
    # повышает эпизоды; до утреннего расчёта вчерашних суток пропускается.
    "detectors-cits-events-intraday": {
        "task": "detectors.cits_events.run_incidents",
        "schedule": crontab(minute=40),
        "kwargs": {"intraday": True},
    },
    # Суточные ведомости R2/R9 по подключённым НГДУ за вчера: после суточного
    # прогона R9 и ночных загрузок ABAI. Уже собранные даты пропускаются;
    # запрос за произвольную дату идёт через API тем же сборщиком.
    "detectors-daily-sheets": {
        "task": "detectors.daily_sheet.build",
        "schedule": crontab(hour=7, minute=30),
    },
    # Рассылка вчерашних ведомостей по НГДУ на почту (SMTP_*,
    # DAILY_SHEET_MAIL_TO*). Ведомость берётся из кэша утренней сборки, а при
    # её отсутствии собирается на месте; повторно за дату не уходит.
    "detectors-daily-sheets-mail": {
        "task": "detectors.daily_sheet.mail",
        "schedule": crontab(hour=7, minute=50),
    },
    # Отчёт «Обрыв штанг» за вчера по всем НГДУ: скважины с сигналом R2 без
    # ремонта и недобор нефти; одно письмо тем же получателям, что ведомости,
    # повторно за дату не уходит.
    "detectors-r2-loss-report": {
        "task": "detectors.r2_loss_report.build",
        "schedule": crontab(hour=7, minute=35),
    },
    # «Сигналы для технолога» за вчера: файл на НГДУ — ЭВН (отбор «Обрыв
    # штанг») и ШГН (события R9, подтверждённые или ожидающие проверки); письмо
    # на НГДУ: общий список ведомостей и список НГДУ, повторно не уходит.
    "detectors-tech-signals-report": {
        "task": "detectors.tech_signals_report.build",
        "schedule": crontab(hour=7, minute=40),
    },
    # Ежедневная догрузка привязок скважин к оргструктуре из ABAI (новые id +
    # правки dend/org). После org.sync, чтобы матрица по НГДУ опиралась на
    # свежую оргструктуру; её читают /wells/matrix, /wells/coords и разрешение
    # НГДУ по скважине в fill_repair_analytics.
    "wells-well-org-incremental": {
        "task": "wells.well_org.incremental_load",
        "schedule": crontab(hour=5, minute=15),
    },
    # Технологические объекты ABAI и привязки к ним скважин (ГЗУ и номер
    # отвода) — раз в сутки полной сверкой: таблицы маленькие, а правки
    # закрытых периодов и удаления инкрементом не поймать.
    "wells-tech-sync": {
        "task": "wells.tech.sync",
        "schedule": crontab(hour=5, minute=20),
    },
    # Категории (нефтяная, нагнетательная…) и горизонты скважин из ABAI — раз в
    # сутки полной сверкой, как ГЗУ: таблицы маленькие, меняются по десятку
    # периодов в месяц, а правки закрытых периодов инкрементом не поймать.
    "wells-category-geo-sync": {
        "task": "wells.category_geo.sync",
        "schedule": crontab(hour=5, minute=25),
    },
    # Ежедневная догрузка периодов эксплуатации из ABAI (новые id + правки dend).
    "wells-well-expl-incremental": {
        "task": "wells.well_expl.incremental_load",
        "schedule": crontab(hour=5, minute=30),
    },
    # Статусы скважин из ABAI (в работе / простой с причиной / периодическая)
    # — раз в час: новые id + правки dend открытых интервалов. Их читает R10,
    # чтобы не показывать скважины, где простой уже поставили технологи.
    "wells-well-status-incremental": {
        "task": "wells.well_status.incremental_load",
        "schedule": crontab(minute=10),
    },
    # Итоговое состояние скважин (ремонт, ABAI, привод СДМО, детекторы) —
    # каждые 5 минут со сдвигом на 2 минуты после загрузки СДМО (*/5). В
    # расписании — только с WELL_STATE_REFRESH_ENABLED (после первого ручного
    # прогона).
    **(
        {
            "wells-state-refresh": {
                "task": "wells.state.refresh",
                "schedule": crontab(minute="2-59/5"),
            },
        }
        if settings.WELL_STATE_REFRESH_ENABLED
        else {}
    ),
    # Контур компенсации: доноры под стоящие скважины — раз в час, после
    # статусов ABAI (:10). Потеря — по таблице состояний, величина — факт ABAI
    # за 10 суток до остановки; донор — только своей ГЗУ; крупная потеря
    # перехватывает доноров «на согласовании» у меньших.
    "compensation-assign-donors": {
        "task": "compensation.assign_donors",
        "schedule": crontab(minute=15),
    },
    # Пул доноров по методике (ред. 3) — раз в сутки, после ГЗУ (05:20) и
    # ГДИС (05:40): критерии, ступень и прирост по погружению.
    "compensation-build-pool": {
        "task": "compensation.build_pool",
        "schedule": crontab(hour=6, minute=10),
    },
    # Ежедневная догрузка ГДИС из ABAI: метрики -> исследования -> значения,
    # плюс перечитывание исследований за 90 дней (заключения дописывают позже).
    "wells-gdis-incremental": {
        "task": "wells.gdis.incremental_load",
        "schedule": crontab(hour=5, minute=40),
    },
    # ИИ-разбор динамограмм фонда, от свежих к старым: каждые полчаса с
    # бюджетом 20 минут — история (~100 тыс.) догоняется за несколько суток,
    # новые разбираются в ближайший проход. Пары до/после ремонта разбирает
    # и аналитика ремонта — через тот же анализатор. В расписании — только с
    # DYNAMOGRAM_AI_FUND_ENABLED (включается после пилота).
    **(
        {
            "wells-dynamograms-analyze": {
                "task": "wells.dynamograms.analyze",
                "schedule": crontab(minute="10,40"),
            },
        }
        if settings.DYNAMOGRAM_AI_FUND_ENABLED
        else {}
    ),
    # Ежедневная синхронизация оргструктуры из ABAI: типы организаций ->
    # организации -> бригады -> дедупликация бригад (порядок внутри таска).
    "org-sync-daily": {
        "task": "org.sync",
        "schedule": crontab(hour=4, minute=40),
    },
    # Синхронизация ремонтов из ABAI каждые 30 минут: виды работ -> ремонты ->
    # актуализация незавершённых (порядок внутри таска). Раз в сутки новый
    # ремонт доходил до страницы, состояния скважины, закрытия и проверки R2
    # только на следующее утро; прогон на проде — пара секунд. Через 2 минуты
    # после статусов ABAI (:10), чтобы состояние скважины видело и то и другое.
    "repairs-sync": {
        "task": "repairs.sync",
        "schedule": crontab(minute="12,42"),
    },
    # Аналитика ремонтов. Источники тянут отдельные таски, аналитика идёт по
    # событию от них (repairs.analytics.run_repair с debounce), а кроны ниже —
    # страховка: догоняют потерянные события и первичный проход по кандидатам.
    # ABAI не пушит изменения — только опрос: два запроса на ремонт, поэтому
    # каждые 15 минут. СПО в основном приходит событием из опросчика КБРС
    # (repairs.link_spo по measure_id); прямой Toucan — редкий запасной путь
    # для ремонтов без замеров в kbrs_measure.
    "repairs-fetch-docs": {
        "task": "repairs.fetch.docs",
        "schedule": crontab(minute="*/15"),
    },
    "repairs-fetch-dynamograms": {
        "task": "repairs.fetch.dynamograms",
        "schedule": crontab(minute="5-59/15"),
    },
    "repairs-link-spo-sweep": {
        "task": "repairs.link_spo",
        "schedule": crontab(minute="*/30"),
    },
    # Ремонты, у которых скважина уже работает по ЦИТС/СДМО, а ABAI их ещё не
    # закрыл, — закрываются на нашей стороне. Раз в час, после загрузок.
    "repairs-close-by-telemetry": {
        "task": "repairs.close_by_telemetry",
        "schedule": crontab(minute=20),
    },
    "repairs-fetch-spo-toucan": {
        "task": "repairs.fetch.spo_toucan",
        "schedule": crontab(minute=40, hour="*/6"),
    },
    "repairs-fetch-transport": {
        "task": "repairs.fetch.transport",
        "schedule": crontab(minute=50, hour="*/2"),
    },
    "repairs-analytics-sweep": {
        "task": "repairs.analytics.sweep",
        "schedule": crontab(minute=30),
    },
    # Справочник машин «Аргуса» — раз в сутки (полный get_units, ~8 МБ).
    "gps-units-sync": {
        "task": "gps.units.sync",
        "schedule": crontab(hour=4, minute=50),
    },
    # GPS-треки — каждые 15 минут с перечиткой 2 ч; новая машина догоняет
    # историю (180 суток) за несколько прогонов.
    "gps-tracks-incremental": {
        "task": "gps.tracks.incremental",
        "schedule": crontab(minute="7-59/15"),
    },
    # Ночная перечитка 72 ч: точки, которые трекер без связи дослал позже.
    # В 05:00 — между 15-минутными прогонами, чтобы не упереться в их замок.
    "gps-tracks-nightly-reread": {
        "task": "gps.tracks.incremental",
        "schedule": crontab(hour=5, minute=0),
        "kwargs": {"reread_hours": NIGHTLY_REREAD_HOURS},
    },
}
