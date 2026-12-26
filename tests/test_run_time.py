"""v2.19.0: long runs at the slowest compressor speed instead of short ones at full speed.

The pump below behaves like the Alsavo in the history of 16 to 26 December: it starts when the setpoint is 2.5 K above the
return water, stops when it is 2 K below it, and moves its frequency up or down as long as there is a gap (between -0.5 and
-1.5 K it slows down to 30 Hz and runs on). The house was fitted on the return temperature of 26 December.
"""
import math
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from engine.controller import Inputs, SmartController
from engine.modulation import ModulationLearner

TZ = ZoneInfo("Europe/Amsterdam")
SETTINGS = {
    "basis_temperatuur": 22.0, "stooklijn": 0.5, "minimum_runtime": 60.0, "minimum_stilstand": 15.0, "setpoint_dag": 20.2,
    "setpoint_nacht": 20.2, "nacht_start": 21.0, "nacht_eind": 9.0, "bedtijd": 21.0, "tolerantie_laag": 0.2,
    "max_freq_dag": 80.0, "max_freq_stil": 30.0, "boost_wachttijd": 40.0, "pomp_max_freq": 70.0,
}
# what the controller had learned on 26 December (model format 1: standstill counted as "stops at this gap")
MOD_V1 = {"0": [1082.6, 0.002, 31.5286, 4.4761], "1": [1163.1, 0, 55.4376, 6.1594], "2": [667.6, 0, 60.5827, 6.2068],
          "6": [66.6, 1, 59.902, 7.5364], "7": [9.8, 1, 55.102, 7.2273], "-1": [646.6, 0.0208, 30.3736, 4.5245],
          "-2": [339.6, 0.0254, 30, 4.6053], "-3": [287.6, 0.6002, 30.0022, 4.4286], "-5": [343.6, 0, 0, 0],
          "_range": [80, 30]}
MODEL = {
    "room": {"A": [[2541.04, 2749.18, -2.9265, -344.426], [2749.18, 86893.54, -116.4, -7270.21],
                   [-2.9265, -116.4, 0.74413, 9.876], [-344.426, -7270.21, 9.876, 633.624]],
             "b": [239.09, 2039.65, -1.91, -177.87], "weight": 633.6},
    "floor": {"A": [[10841.4, -2172.16], [-2172.16, 2541.69]], "b": [1140.95, -93.81], "weight": 632.9},
    "windows_room": 2030, "windows_floor": 2016, "c_adapt": 0.304}


def _controller(pi_i=-0.7):
    c = SmartController()
    c.import_state({"mod": MOD_V1, "model": MODEL, "pi_i": pi_i, "trim": {"3": 1.75, "4": 0.55}, "dT_sup": 6.0,
                    "summer_mean": 10.0})
    return c


class Pump:
    """Heat pump + floor-heating house, one-minute steps."""

    def __init__(self, c, start, outside, room, ret, settings=None, fixed_room=False):
        self.c, self.t, self.to, self.tr = c, start, outside, room
        self.p = self.r = self.w = ret
        self.sc = ret - 0.4
        self.on, self.f, self.sp, self.sw, self.window = False, 0.0, 20.0, "on", False
        self.set, self.fixed_room = {**SETTINGS, **(settings or {})}, fixed_room
        self.runs, self.log, self.t_on, self.kwh = [], [], None, 0.0

    def minute(self):
        gap = self.sp - self.r
        on = self.sw != "off" and (gap > -2.0 if self.on else gap >= 2.5)
        if on and not self.on:
            self.t_on = self.t
        elif self.on and not on:
            self.runs.append((self.t_on, (self.t - self.t_on).total_seconds() / 60, self.t))
        self.on = on
        if on:
            m = (self.t - self.t_on).total_seconds() / 60
            self.f = (min(60, 14 + 12 * m) if m < 4 else max(30, self.f - 1.7) if gap < -0.3
                      else min(60, self.f + 1.7) if gap > 0.3 else self.f)
        else:
            self.f = 0.0
        dt = 0.0 if not on else self.f * 0.115 if self.f >= 30 else 1.0
        self.w = self.r + dt
        q = 1.14 * (self.w - self.p) if self.sw != "off" else 0.0
        self.r += (self.p - self.r) / 4.2
        self.p += (q - 2.18 * (self.p - self.sc)) / 0.212 / 60
        self.sc += (2.18 * (self.p - self.sc) - 1.25 * (self.sc - self.tr)) / 1.96 / 60
        if not self.fixed_room:
            self.tr += (1.25 * (self.sc - self.tr) - 0.19 * (self.tr - self.to) + 0.4) / 8.3 / 60
        self.t += timedelta(minutes=1)

    def cycle(self):
        ret = round(self.r, 1)
        d = self.c.step(Inputs(
            now=self.t, room=round(self.tr, 2), outside=self.to, flow=round(self.w, 1), ret=ret, floor=round(self.r - 3.6, 1),
            freq=round(self.f), power_w=self.f * 26.0, flow_lh=980.0, control_mode="retour", price_enabled=False,
            weather=[(self.t + timedelta(hours=h), self.to, 90.0) for h in range(1, 25)], cloud_now=90.0,
            switch_state=self.sw, target_current=self.sp, settings=self.set, windows_open=self.window))
        if d.setpoint is not None:
            self.sp = d.setpoint
        self.sw = d.switch or self.sw
        self.log.append((self.t, d, self.f, self.on))
        return d

    def run(self, hours):
        for _ in range(int(hours * 30)):
            self.cycle()
            self.minute()
            self.minute()
        return self

    def all_runs(self):
        return self.runs + ([(self.t_on, (self.t - self.t_on).total_seconds() / 60, None)] if self.on else [])


def test_cold_room_in_mild_weather_gives_one_long_slow_run():
    # 26 December, 07:00: room 19.6 against 20.2, 10 degC outside. The old controller started the compressor five times in
    # three hours (13-44 minutes, 10-13 minutes apart), mostly at 50-60 Hz.
    h = Pump(_controller(), datetime(2026, 12, 26, 6, 30, tzinfo=TZ), 10.0, 19.6, 19.9, fixed_room=True).run(3.0)
    assert len(h.all_runs()) == 1
    run = [f for t, d, f, on in h.log if on and (t - h.t_on) >= timedelta(minutes=30)]
    assert run and max(run) <= 35


def test_days_in_mild_weather_have_no_short_runs():
    h = Pump(_controller(), datetime(2026, 12, 26, 0, 0, tzinfo=TZ), 9.0, 20.1, 21.0).run(72)
    runs = [r for r in h.runs]
    assert runs and min(m for _, m, _ in runs) >= 58
    assert len(runs) <= 13
    for (_, _, end), (start, _, _) in zip(runs, runs[1:]):
        assert start - end >= timedelta(minutes=14)
    assert all(19.4 <= d.room_setpoint and 19.4 <= h.tr <= 21.0 for _, d, _, _ in h.log[-5:])


@pytest.mark.parametrize("outside, room", [(-2.0, 19.7), (-6.0, 19.2)])
def test_cold_weather_runs_faster_when_the_slowest_speed_is_too_little(outside, room):
    # 30 Hz is a preference, not a limit: in frost it gives 3 kW where the house needs 4.6 kW
    h = Pump(_controller(pi_i=0.0), datetime(2026, 12, 26, 9, 0, tzinfo=TZ), outside, 19.9, 24.0).run(96)
    last = h.log[-24 * 30:]
    assert max(f for _, _, f, _ in last) >= 50
    assert sum(d.room_setpoint - 20.2 for _, d, _, _ in last) == 0 and h.tr >= room


def test_open_window_ends_the_hold():
    h = Pump(_controller(), datetime(2026, 12, 26, 6, 30, tzinfo=TZ), 10.0, 19.6, 19.9, fixed_room=True).run(1.0)
    assert h.on
    h.window = True
    h.run(0.4)
    assert not any(d.reason == "minimale_draaitijd" for t, d, _, _ in h.log[-5:])


def _inp(t, **kw):
    base = dict(now=t, room=20.0, outside=8.0, flow=26.0, ret=22.0, freq=0.0, switch_state="on", target_current=22.0,
                settings={**SETTINGS, "setpoint_dag": 20.2})
    base.update(kw)
    return Inputs(**base)


def test_no_new_start_within_the_minimum_standstill():
    c, t = SmartController(), datetime(2026, 12, 26, 12, 0, tzinfo=TZ)
    c.step(_inp(t, freq=45.0, power_w=1000.0, ret=24.0, flow=28.0, target_current=22.0, room=19.4))
    for m in range(2, 16, 2):                       # stopped: the cold room asks for a start, the compressor must rest first
        d = c.step(_inp(t + timedelta(minutes=m), room=19.4, ret=23.0, flow=23.0))
        assert d.setpoint <= 23.0 and d.reason == "minimale_stilstand"
    for m in range(16, 24, 2):
        d = c.step(_inp(t + timedelta(minutes=m), room=19.4, ret=22.5, flow=22.5, target_current=d.setpoint))
    assert d.setpoint >= 25.0


def test_second_start_has_its_own_minimum_run_time():
    # the run clock of the controller started at the first compressor start; planned coasting stopped a second start after
    # 3 and 7 minutes (18 December)
    c, t = SmartController(), datetime(2026, 12, 26, 12, 0, tzinfo=TZ)
    freq = {**{m: 40.0 for m in range(0, 70)}, **{m: 0.0 for m in range(70, 90)}, **{m: 40.0 for m in range(90, 200)}}
    coast = None
    for m in range(0, 170, 2):
        d = c.step(_inp(t + timedelta(minutes=m), room=19.9 if m < 100 else 21.0, freq=freq[m], ret=25.0,
                        flow=29.0 if freq[m] else 25.0, power_w=900.0 if freq[m] else 0.0, target_current=25.0))
        if m >= 90 and d.coasting and coast is None:
            coast = m
    assert coast is not None and 150 <= coast <= 154


def test_standstill_is_no_evidence_for_the_gap_that_stops_the_compressor():
    c, t = SmartController(), datetime(2026, 12, 26, 12, 0, tzinfo=TZ)
    for m in range(0, 200, 2):                      # circulating at a gap of 0 K: tells nothing
        c.step(_inp(t + timedelta(minutes=m), ret=22.0, target_current=22.0))
    assert not c.mod.bins
    for m in range(200, 240, 2):                    # running at -1 K: that works
        c.step(_inp(t + timedelta(minutes=m), ret=23.0, target_current=22.0, freq=30.0, power_w=800.0))
    assert c.mod.floor() == -1.0
    c.step(_inp(t + timedelta(minutes=240), ret=24.0, target_current=22.0, freq=0.0, power_w=0.0))
    assert c.mod.bins[-4][1] == 0.0                 # stopped at -2 K


def test_old_frequency_table_is_cleaned_once():
    m = ModulationLearner()
    m.from_dict(MOD_V1)
    assert m.floor() == -1.5 and m.freq_at_floor() == pytest.approx(30.0, abs=0.1)
    assert -5 not in m.bins                         # never seen running there
    again = ModulationLearner()
    again.bins = {-3: [20.0, 0.1, 30.0, 4.0], 2: [20.0, 1.0, 40.0, 4.0]}
    copy = ModulationLearner()
    copy.from_dict(again.to_dict())
    assert copy.bins[-3][1] == pytest.approx(0.1)   # new format: a learned stop stays learned
