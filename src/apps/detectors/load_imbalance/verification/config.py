"""Пороги и окна проверки событий R9 независимыми данными.

Перенос правила валидатора r9-validation (Adilet): инструкция «Суточный отчёт
по сигналам для технолога» от 09.12.2026, раздел «Перекос нагрузки на ШГН».
Исходники валидатора (``r9v/classify.py``, ``repair_class`` в
``r9v/fetch_abai.py``, справочник ``concl_classes.json``) нам не передавали:
где инструкция молчит, принятое решение помечено «допущение».

Все даты — по суткам (``datetime.date()``), время местное.
"""

RULE_VERSION = "r9-verify-v1"

# --- Сборка событий ---
# Эпизоды одной скважины — одно событие, если между концом предыдущего и
# началом следующего не больше стольких суток и между ними не было ремонта или
# статуса ПРС/КРС.
EVENT_GAP_DAYS = 14
# Подстроки статуса ABAI (название или причина, без регистра), которые
# разрывают событие, как ремонт.
EVENT_BREAK_STATUS_PATTERNS = ("прс", "крс")

# --- Окно проверки ---
# Ремонт и остановка ищутся в [начало − 1 сут; конец + 45 сут].
WINDOW_BEFORE_DAYS = 1
WINDOW_AFTER_DAYS = 45

# --- Ремонты ---
# Типы ремонта ABAI (``abai_repair_type_id``): 1 — КРС, 3 — ПРС. Ремонт без типа
# берётся (тип в ABAI проставлен не у всех); ТРС, прочие простои и наземный — нет.
REPAIR_TYPE_KRS = 1
REPAIR_TYPE_PRS = 3
COUNTED_REPAIR_TYPES = frozenset({REPAIR_TYPE_KRS, REPAIR_TYPE_PRS})
# Ремонт без даты окончания считается идущим не дольше стольких суток
# (висящие в ABAI ремонты; как в R2).
REPAIR_OPEN_MAX_DAYS = 7

# Классы ремонта.
REPAIR_CLASS_KRS = "krs"
REPAIR_CLASS_ROD_BREAK = "rod_break"
REPAIR_CLASS_POLISHED_ROD = "polished_rod"
REPAIR_CLASS_PUMP = "pump"
REPAIR_CLASS_OTHER = "other"

# Код вида работ «TP 4-2» — обрыв штанг, «TP 4-5» — полированный шток.
ROD_BREAK_WORD = "обрыв"
ROD_BREAK_CODE = "4-2"
POLISHED_ROD_CODE = "4-5"
# Коды вида работ по насосу. Допущение: те же, что в причинах остановки
# (TP 4-1 «Ревизия и смена насоса», TP 4-11, TP 4-12).
PUMP_CODES = frozenset({"4-1", "4-11", "4-12"})
# Слова о насосе в тексте работ.
PUMP_WORDS = (
    "смена насоса",
    "ревизия насоса",
    "замена насоса",
    "замена клапан",
    "замена плунжера",
    "негерметич",
    "утечк",
)

# --- Остановка по ABAI ---
# Причины, подтверждающие отказ насоса: начало строки (без регистра) или код вида
# работ в начале причины. Допущение: коды сравниваются точно — «TP 4-1» не
# захватывает TP 4-10, 4-13…4-19, которых в инструкции нет.
STOP_REASON_PREFIXES = ("нет подачи", "заклин")
STOP_REASON_CODES = frozenset({"4-1", "4-11", "4-12"})
# Длительный простой, во время которого сигнал не оценивается. Допущение:
# простой «не в работе» дольше 3 сут, причина или название которого содержит
# одно из слов.
LONG_IDLE_DAYS = 3
LONG_IDLE_PATTERNS = ("прс", "крс", "гтм", "опи", "грп", "освоен")
# Статусы «в работе» — не простой.
WORK_STATUS_CODES = frozenset({"WRK"})
# «Периодическая эксплуатация».
PERIODIC_STATUS_CODES = frozenset({"PEXP"})

# --- Пуск после ремонта ---
# Ремонт закончился за столько суток до начала события или после него.
AFTER_REPAIR_BEFORE_DAYS = 5
AFTER_REPAIR_AFTER_DAYS = 3

# --- Динамограммы ---
# Кандидаты — в [начало − 7 сут; конец + 45 сут], кроме снятых в ремонте.
DYN_BEFORE_DAYS = 7
DYN_AFTER_DAYS = 45
# «Ранняя» динамограмма и опровержение нормой — в [начало; конец + 7 сут].
DYN_EARLY_AFTER_END_DAYS = 7

DYN_CLASS_LEAK = "leak"
DYN_CLASS_UNDERFILL = "underfill"
DYN_CLASS_NORMAL = "normal"
DYN_CLASS_OTHER = "other"
# Класс заключения по тексту (подстрока, без регистра); порядок проверки —
# утечка, недозаполнение, норма. Допущение: у нас нет справочника кодов
# заключений (``concl_classes.json``), поэтому класс берётся по тексту.
DYN_LEAK_PATTERNS = ("утечк", "выход плунжера")
DYN_UNDERFILL_PATTERNS = ("недозаполн", "низкий уровень", "влияние газа")
DYN_NORMAL_PATTERNS = ("нормальн",)
# Коды заключений ABAI → класс; пусто, пока нет справочника.
DYN_CLASS_BY_CODE: dict[int, str] = {}

# --- Подача по ГЗУ (жидкость, м³/сут) ---
SUPPLY_BEFORE_DAYS = 30  # медиана за 30 сут до начала
SUPPLY_AFTER_DAYS = 14  # против медианы за 14 сут после начала
SUPPLY_RECENT_DAYS = 7  # «вернулась ли» — медиана за последние 7 сут
SUPPLY_DROP_CONFIRM = 0.25  # упала на 25 % и больше — подтверждение
SUPPLY_RECOVERED_SHARE = 0.80  # вернулась выше 80 % — не подтверждение
SUPPLY_DROP_WEAK = 0.125  # 12,5–25 % — «Ложный (снижение подачи 12–25%)»
SUPPLY_MIN_BEFORE = 3.0  # меньше — «Не оценим (нет замеров ГЗУ)»

# --- Итоги ---
OUTCOME_CONFIRMED_REPAIR = "confirmed_repair"
OUTCOME_REPAIR_ROD_BREAK = "repair_rod_break"
OUTCOME_CONFIRMED_STOP = "confirmed_stop"
OUTCOME_UNASSESSABLE_IDLE = "unassessable_idle"
OUTCOME_CONFIRMED_STUDY = "confirmed_study"
OUTCOME_REPAIR_OTHER = "repair_other"
OUTCOME_CONFIRMED_UNDERFILL = "confirmed_underfill"
OUTCOME_UNASSESSABLE_AFTER_REPAIR = "unassessable_after_repair"
OUTCOME_CONFIRMED_SUPPLY = "confirmed_supply"
OUTCOME_REFUTED_STUDY = "refuted_study"
OUTCOME_UNASSESSABLE_PERIODIC = "unassessable_periodic"
OUTCOME_PENDING = "pending"
OUTCOME_UNASSESSABLE_NO_GZU = "unassessable_no_gzu"
OUTCOME_FALSE_WEAK_DROP = "false_weak_drop"
OUTCOME_FALSE = "false"

OUTCOME_LABELS_RU = {
    OUTCOME_CONFIRMED_REPAIR: "Подтверждён ремонтом",
    OUTCOME_REPAIR_ROD_BREAK: "Ремонт по иной причине (обрыв штанг)",
    OUTCOME_CONFIRMED_STOP: "Подтверждён остановкой",
    OUTCOME_UNASSESSABLE_IDLE: "Не оценим (сигнал во время простоя)",
    OUTCOME_CONFIRMED_STUDY: "Подтверждён исследованием",
    OUTCOME_REPAIR_OTHER: "Ремонт по иной причине",
    OUTCOME_CONFIRMED_UNDERFILL: "Подтверждён недозаполнением",
    OUTCOME_UNASSESSABLE_AFTER_REPAIR: "Не оценим (пуск после ремонта)",
    OUTCOME_CONFIRMED_SUPPLY: "Подтверждён по подаче",
    OUTCOME_REFUTED_STUDY: "Опровергнут исследованием",
    OUTCOME_UNASSESSABLE_PERIODIC: "Не оценим (периодическая эксплуатация)",
    OUTCOME_PENDING: "Ожидает",
    OUTCOME_UNASSESSABLE_NO_GZU: "Не оценим (нет замеров ГЗУ)",
    OUTCOME_FALSE_WEAK_DROP: "Ложный (снижение подачи 12–25%)",
    OUTCOME_FALSE: "Ложный",
}
