"""Производители уведомлений: из событий доменов — строки журнала.

Каталог событий — ``docs/methods/notifications_events.md`` (решения 23.11.2026).
Модули здесь только строят ``NotificationCreateDTO`` (тексты, факты,
источник, ``dedup_key``); пишут их сами таски-производители через
``notification_emitter.emit`` прямо перед своим ``commit`` и публикуют
``publish_notifications`` после него.
"""
