from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from detector import NotEnoughData
from forecast import ErrorForecaster

START = datetime(2026, 12, 1, tzinfo=timezone.utc)


def history(days=28, growth=0.0):
    """Erreurs surtout l'apres-midi, avec une hausse eventuelle jour apres jour."""
    rng, hours = np.random.default_rng(5), {}
    for i in range(days * 24):
        time = START + timedelta(hours=i)
        mean = (1.5 if 12 <= time.hour < 22 else 0.2) * (1 + growth * i / 24)
        hours[time] = int(rng.poisson(mean))
    return hours


def test_forecast_is_close_to_the_real_average():
    model = ErrorForecaster().fit(history())
    days = model.next_days(START + timedelta(days=28))
    assert len(days) == 7
    assert all(13 < d["expected"] < 23 and d["low"] < d["expected"] < d["high"] for d in days)
    assert model.trend(days)[0] == "stable"


def test_forecast_follows_the_hour_of_the_day():
    hours = ErrorForecaster().fit(history()).next_hours(START + timedelta(days=28))
    assert hours[17]["expected"] > 3 * hours[4]["expected"]


def test_growth_is_reported():
    model = ErrorForecaster().fit(history(growth=0.1))
    assert model.trend(model.next_days(START + timedelta(days=28)))[0] == "rising"


def test_no_error_at_all_and_short_history():
    calm = ErrorForecaster().fit(dict.fromkeys(history(5), 0))
    day = calm.next_days(START)[0]
    assert (day["expected"], day["low"], day["high"]) == (0, 0, 0)
    with pytest.raises(NotEnoughData):
        ErrorForecaster().fit(history(2))
