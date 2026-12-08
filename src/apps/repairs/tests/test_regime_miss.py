"""Невыход на техрежим: факт ниже плана — отклонение, иначе нет."""

from apps.repairs.services.regime_miss import regime_miss_of


def _metrics(deviation: object) -> dict:
    return {
        "tech_regime": {"plan": 11.0, "current": 5.0, "deviation_pct": deviation},
    }


def test_below_plan_is_a_miss() -> None:
    miss = regime_miss_of(_metrics(-54.55))

    assert miss is not None
    assert miss.plan == 11.0
    assert miss.current == 5.0
    assert miss.deviation_pct == -54.55


def test_on_or_above_plan_is_not_a_miss() -> None:
    assert regime_miss_of(_metrics(0.0)) is None
    assert regime_miss_of(_metrics(241.18)) is None


def test_unknown_result_is_not_a_miss() -> None:
    # Ремонт не завершён / нет замеров / нет плана: «выход на режим» не посчитан
    assert regime_miss_of(_metrics(None)) is None
    assert regime_miss_of({"tech_regime": {}}) is None
    assert regime_miss_of({}) is None
    assert regime_miss_of(None) is None
    assert regime_miss_of(_metrics("n/a")) is None
