"""The brain: turns sensor readings + settings into a heat pump decision.

``SmartController.step`` is pure Python (no Home Assistant objects), so the
whole control loop can be simulated in tests against a synthetic house.
"""
from __future__ import annotations

import bisect
import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .dhw import DhwController
from .model import HouseModel
from .defrost import DefrostLearner
from .coil import WATER_DROP, CoilTracker
from .usage import UsageStats
from .icing import IcingMonitor
from .modulation import ModulationLearner
from .planner import PlanInput, PlanResult, plan as run_plan
from .prices import PriceCurve, PriceStats, weight_for
from .settings import DEFAULTS
from .solar import sun_gain

COP_MIN, COP_MAX = 0.5, 8.0  # anything outside is a measurement artefact, not a COP
S_MIN = 20.0            # lowest water setpoint we ever ask for
KP, KI = 1.2, 0.25
PV_IMPORT_TOLERANCE_W = 100.0   # up to this grid import still counts as "no import" for the PV surplus
CP_WATER = 4.186       # kJ/(l*K), pure water
GLYCOL_CP_LOSS = 0.0032  # relative loss of volumetric heat capacity per % glycol (ethylene/propylene, 20-40 %)
START_GAP = 2.8        # default of "pomp_start_verschil": K above the measured water temperature that starts the compressor
COAST_GAP_MIN = 2.5
SEVERE_K = 0.8       # K below the comfort band from which the frequency limit is lifted
SETTLE_MIN = 8.0     # minutes of steady frequency and gap before the frequency table learns
SOFT_GAP = -1.0        # gap (K, setpoint minus water) for soft running while nothing is learned yet: the pump slows down but runs on
FLOOR_EXTRA = 1.5      # K the measured floor may be above the level the room needs before a slow run is no longer extended
PI_SOFT_MAX = 2.0      # K the integrator may build up while the pump runs at its slowest speed
SOFT_TRY_MIN = 120.0   # minutes at the slowest speed before the controller concludes that it is too little
START_MIN = 5.0        # minutes after a start in which the setpoint stays at the water temperature: never brake a starting pump
COAST_GAP = 3.0        # default of "pomp_stop_verschil": K below the measured water temperature while coasting, so the compressor really stops
KI_UP, KI_DOWN, PI_MAX = 1.0, 0.5, 6.0   # a persistent shortfall is corrected quickly and over a wide range
TRIM_RATE, TRIM_TAU_H, TRIM_BIN, TRIM_MIN, TRIM_MAX = 0.35, 4.0, 3.0, -4.0, 6.0   # curve trim: K per hour per K of lasting error, averaging time h, bin width K, limits K
KP_PLANNED = 0.5       # the planner already anticipates; keep the reactive part gentle      # feedback on top of the model (K per K, K per K*h)
SAMPLE_MIN = 5
LEARN_MIN = 15
WINDOW = 18             # samples (~90 minutes)
PROGRAM_DAY, PROGRAM_NIGHT, PROGRAM_MANUAL = "Dag", "Nacht", "Handmatig"


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


@dataclass
class Inputs:
    now: datetime
    room: float | None
    outside: float | None
    room_deficit: float = 0.0            # shortfall of a guard room (K): extra heat demand only, never part of the learning
    flow: float | None = None
    ret: float | None = None
    floor: float | None = None
    freq: float | None = None
    power_w: float | None = None
    flow_lh: float | None = None
    tank: float | None = None
    price_now: float | None = None
    price_forecast: list = field(default_factory=list)   # [(datetime, price)]
    pv_w: float | None = None
    weather: list = field(default_factory=list)          # [(datetime, temp, cloud%|None)]
    cloud_now: float | None = None
    coil_temp: float | None = None      # coil/evaporator temperature of the pump (optional)
    coil_samples: tuple = ()            # (time, value) of every coil change since the previous cycle (event driven)
    unit_outside: float | None = None   # the heat pump's own outdoor sensor (information only)
    lat: float = 52.0
    lon: float = 5.0
    control_mode: str = "retour"
    hvac_on: bool = True
    regeling_actief: bool = True
    learning_enabled: bool = True
    preheat_enabled: bool = True
    price_enabled: bool = True
    frost_enabled: bool = True
    boost_enabled: bool = True
    cost_fixed_price: bool = True
    modulation_enabled: bool = True
    dhw_enabled: bool = False
    windows_open: bool = False            # any configured window/door sensor reports open
    away: bool = False                    # nobody home (raw; the controller debounces it)
    return_at: datetime | None = None     # announced time of return, if known
    grid_import_w: float | None = None    # power drawn from the grid (positive = import)
    preset: str = PROGRAM_DAY
    manual_temp: float = 21.0
    switch_state: str | None = None   # "on" / "off" / None (no switch configured)
    target_current: float | None = None
    setpoint_step: float = 1.0
    settings: dict = field(default_factory=dict)


@dataclass
class Decision:
    setpoint: float | None = None      # quantised value to write, None = leave alone
    setpoint_raw: float | None = None
    switch: str | None = None          # "on" / "off" / None
    dhw_request: bool | None = None
    dhw_setpoint: float | None = None
    program: str = PROGRAM_DAY
    room_setpoint: float = 21.0
    revert_manual: bool = False
    reason: str = ""
    sensor_problem: bool = False
    defrost: bool = False
    summer: bool = False
    expensive: bool = False
    preheating: bool = False
    coasting: bool = False
    bivalent: bool = False
    dhw_active: bool = False
    heating: bool = False
    window_open: bool = False
    away: bool = False
    grid_limited: bool = False
    pv_surplus: bool = False
    freq_limited: bool = False         # setpoint limited by the maximum frequency setting
    ice_level: str = "ok"             # ok / let_op / ijs (icing suspected)
    ice_warning: bool = False
    defrost_hold: bool = False        # switch-off postponed: defrost running, just done or expected soon
    boost: str | None = None          # None / "boost" (push the water up) / "hold" (stay at minimum frequency)
    boosting: bool = False
    frost: bool = False               # frost protection active: the pump is never switched off
    frost_forced: bool = False        # ... and it had to be switched on
    next_defrost_min: float | None = None
    soft: bool = False                 # setpoint held just above the return temperature (low frequency)
    cop_today: float | None = None
    cop_yesterday: float | None = None
    starts_today: int = 0
    starts_yesterday: int | None = None
    shadow: bool = False               # computed, but nothing is sent to the heat pump
    switch_state: str | None = None    # observed state of the heat pump switch
    thermal_kw: float = 0.0
    cop: float = 0.0
    electric_w: float = 0.0
    energy_thermal_kwh: float = 0.0
    energy_electric_kwh: float = 0.0
    diag: dict = field(default_factory=dict)


class EveningTracker:
    """Learns from the evening result: if the room was too cold an hour after
    bedtime, charge the floor a bit more tomorrow (and vice versa)."""

    def __init__(self) -> None:
        self.bias = 0.0
        self.last_date: str | None = None
        self.last_error: float | None = None

    def update(self, now: datetime, tr: float, sp: float, bedtime_h: float) -> None:
        h = (bedtime_h + 1.0) % 24.0
        check = now.replace(hour=int(h), minute=int((h % 1) * 60), second=0, microsecond=0)
        if check <= now < check + timedelta(minutes=30) and self.last_date != now.date().isoformat():
            err = tr - sp
            if err < -0.15:
                self.bias += min(0.5, -err)
            elif err > 0.4:
                self.bias -= min(0.5, err - 0.4)
            self.bias = _clamp(self.bias, -1.5, 3.0)
            self.last_error = err
            self.last_date = now.date().isoformat()

    def to_dict(self):
        return {"bias": self.bias, "last_date": self.last_date, "last_error": self.last_error}

    def from_dict(self, d):
        try:
            self.bias = float(d.get("bias", 0.0))
            self.last_date = d.get("last_date")
            self.last_error = d.get("last_error")
        except (TypeError, ValueError):
            self.bias = 0.0


def _slope(ts, ys):
    n = len(ts)
    tm, ym = sum(ts) / n, sum(ys) / n
    den = sum((t - tm) ** 2 for t in ts)
    return 0.0 if den == 0 else sum((t - tm) * (y - ym) for t, y in zip(ts, ys)) / den


def _interp(points, t, default):
    """points: sorted [(datetime, value)]; linear interpolation, clamped at the ends."""
    if not points:
        return default
    keys = [p[0] for p in points]
    i = bisect.bisect_right(keys, t)
    if i == 0:
        return points[0][1]
    if i >= len(points):
        return points[-1][1]
    (t0, v0), (t1, v1) = points[i - 1], points[i]
    span = (t1 - t0).total_seconds()
    return v0 if span <= 0 else v0 + (v1 - v0) * (t - t0).total_seconds() / span


class SmartController:
    def __init__(self) -> None:
        self.model = HouseModel()
        self.tracker = EveningTracker()
        self.prices = PriceStats()
        self.dhw = DhwController()
        self.mod = ModulationLearner()
        self.defl = DefrostLearner()
        self.ice = IcingMonitor()
        self.coil = CoilTracker()
        self.usage = UsageStats()
        self._usage_out: dict = {}
        # persistent scalars
        self.pi_i = 0.0
        self._manual_pts: list[tuple[float, float]] = []   # user's curve corrections: (outdoor C, K)
        self.trim: dict[int, float] = {}      # learned correction of the heating curve per outdoor-temperature bin
        self.summer_mean: float | None = None
        self.summer = False
        self.f_est: float | None = None
        self.dT_sup = 3.5
        self.energy_th = 0.0
        self.energy_el = 0.0
        self.day_key: str | None = None
        self.today = {"th": 0.0, "el": 0.0, "starts": 0}
        self.yesterday: dict | None = None
        self._reset_runtime()

    def _reset_runtime(self) -> None:
        self._win: list = []
        self._tr_win: list = []
        self._lw: list = []
        self._last_heating = False
        self._plan_diag: dict = {}
        self._run_min = 0.0
        self._run_tracked = False     # run minutes only count once this process has seen a defrost start (not after a restart)
        self._floor_hold = False
        self._tr_rate = 0.0
        self._e_ema = 0.0
        self._floor_gap: float | None = None
        self._to_now: float | None = None
        self._last_sample: datetime | None = None
        self._last_learn: datetime | None = None
        self._last_step: datetime | None = None
        self._plan_key = None
        self._plan: PlanResult | None = None
        self._prev_s: float | None = None
        self._heat_state: str | None = None
        self._heat_since: datetime | None = None
        self._run_clock_set = False   # the run clock restarted at the real compressor start of this run state
        self._last_on: datetime | None = None
        self._last_off: datetime | None = None
        self._last_switch: str | None = None
        self._manual_prog: str | None = None
        self._last: Decision | None = None
        self._q_acc = 0.0
        self._q_last: datetime | None = None
        self._open_since: datetime | None = None
        self._away_since: datetime | None = None
        self._grid_hi_since: datetime | None = None
        self._grid_block_since: datetime | None = None
        self._grid_lock_until: datetime | None = None
        self._was_heating: bool | None = None
        self._stopped_at: datetime | None = None
        self._comp_on: datetime | None = None      # last real compressor start (a dip of less than 2 minutes is no new start)
        self._x_prev: float | None = None          # water temperature of the previous cycle
        self._soft_lim = False                     # the previous cycle held the setpoint for soft running
        self._push = False                         # the slowest speed turned out too little: follow the heating curve again
        self._tgt_value: float | None = None
        self._defrost_until: datetime | None = None
        self._unit_diff: float | None = None
        self._frost_cold = False
        self._floor_src = None
        self._f_meas: float | None = None
        self._frost_water = False
        self._frost_safe_since: datetime | None = None
        self._ret_low_since: datetime | None = None
        self.frost_reason: str | None = None
        self._tgt_since: datetime | None = None
        self._probe_until: datetime | None = None
        self._probe_next: datetime | None = None
        self._boost: str | None = None
        self._boost_since: datetime | None = None
        self._deficit_since: datetime | None = None
        self._boost_next: datetime | None = None

    def reset_model(self, fraction: float = 1.0) -> None:
        """Relearn ``fraction`` (0..1) of the house model, evening correction, curve trim and integrator."""
        if fraction >= 0.999:
            self.model.reset()
            self.mod.reset()
            self.tracker = EveningTracker()
            self.pi_i = 0.0
            self.trim = {}
        else:
            keep = max(0.0, 1.0 - fraction)
            self.model.shrink(keep)
            self.mod.shrink(keep)
            self.tracker.bias *= keep
            self.pi_i *= keep
            self.trim = {k: v * keep for k, v in self.trim.items()}
        self._e_ema = 0.0
        self._win = []

    # ----------------------------------------------------------- persistence
    def export_state(self, pump: bool = True, house: bool = True) -> dict:
        """The learned state. ``pump`` = what belongs to the heat pump (frequency table, defrost, coil): fine to share
        with someone who has the same pump. ``house`` = everything that belongs to this house and installation."""
        out: dict = {}
        if pump:
            out.update({"mod": self.mod.to_dict(), "defl": self.defl.to_dict(), "coil": self.coil.to_dict()})
        if house:
            out.update({
                "model": self.model.to_dict(), "tracker": self.tracker.to_dict(), "prices": self.prices.to_dict(),
                "ice": self.ice.to_dict(), "usage": self.usage.to_dict(), "dhw": self.dhw.to_dict(),
                "pi_i": self.pi_i, "trim": {str(k): round(v, 3) for k, v in self.trim.items()},
                "summer_mean": self.summer_mean, "summer": self.summer,
                "dT_sup": self.dT_sup, "energy_th": self.energy_th, "energy_el": self.energy_el,
                "day_key": self.day_key, "today": self.today, "yesterday": self.yesterday,
            })
        return out

    def import_state(self, d: dict, pump: bool = True, house: bool = True) -> None:
        if not d:
            return
        # each part is restored on its own: one damaged part must not wipe the learned house model (or the rest)
        def part(fn) -> None:
            try:
                fn()
            except (TypeError, ValueError, AttributeError, KeyError):
                pass

        if pump:
            part(lambda: self.mod.from_dict(d.get("mod", {})))
            part(lambda: self.defl.from_dict(d.get("defl", {})))
            part(lambda: self.coil.from_dict(d.get("coil", {})))
        if house:
            try:
                self.model.from_dict(d.get("model", {}))
            except (TypeError, ValueError, AttributeError, KeyError):
                self.model.reset()          # a corrupted model starts fresh
            part(lambda: self.tracker.from_dict(d.get("tracker", {})))
            part(lambda: self.prices.from_dict(d.get("prices", {})))
            part(lambda: self.dhw.from_dict(d.get("dhw", {})))
            part(lambda: self.ice.from_dict(d.get("ice", {})))
            part(lambda: self.usage.from_dict(d.get("usage", {})))
            part(lambda: setattr(self, "pi_i", float(d.get("pi_i", 0.0))))
            part(lambda: setattr(self, "trim", {int(k): _clamp(float(v), TRIM_MIN, TRIM_MAX)
                                                for k, v in (d.get("trim") or {}).items()}))
            part(lambda: setattr(self, "summer_mean", d.get("summer_mean")))
            part(lambda: setattr(self, "summer", bool(d.get("summer", False))))
            part(lambda: setattr(self, "dT_sup", float(d.get("dT_sup", 3.5))))
            part(lambda: setattr(self, "energy_th", float(d.get("energy_th", 0.0))))
            part(lambda: setattr(self, "energy_el", float(d.get("energy_el", 0.0))))
            part(lambda: setattr(self, "day_key", d.get("day_key")))

            def counters() -> None:
                t = d.get("today") or {}
                self.today = {"th": float(t.get("th", 0.0)), "el": float(t.get("el", 0.0)), "starts": int(t.get("starts", 0))}
                y = d.get("yesterday")
                self.yesterday = None if not y else {"th": float(y["th"]), "el": float(y["el"]), "starts": int(y["starts"])}

            part(counters)

    # ----------------------------------------------------------- helpers
    @staticmethod
    def _program(t: datetime, s: dict) -> str:
        h = t.hour + t.minute / 60.0
        ns, ne = s["nacht_start"], s["nacht_eind"]
        night = (h >= ns or h < ne) if ns > ne else (ns <= h < ne)
        return PROGRAM_NIGHT if night else PROGRAM_DAY

    @staticmethod
    def _heating(inp: Inputs, thr: float, min_w: float = 250.0) -> bool:
        if inp.freq is not None:
            return inp.freq >= thr
        if inp.power_w is not None:
            return inp.power_w >= min_w
        if inp.flow is not None and inp.ret is not None:
            return inp.flow - inp.ret > 1.5
        return False

    def _quantize(self, raw: float, step: float, current: float | None, dt_h: float, now: datetime) -> float:
        """Round to the device resolution with error diffusion.

        A whole-degree setpoint would otherwise leave a permanent +-0.5 K error
        on the floor temperature. Instead the output steps up or down once the
        accumulated error is large enough, so the *average* equals ``raw``.
        """
        if current is None or abs(raw - current) >= 1.5 * step:
            self._q_acc = 0.0
            self._q_last = now
            return round(raw / step) * step
        self._q_acc += (raw - current) * dt_h
        quiet_for = (now - self._q_last) if self._q_last else timedelta(hours=1)
        if quiet_for >= timedelta(minutes=20):
            thr = 0.25 * step
            if self._q_acc >= thr and raw > current:
                self._q_acc, self._q_last = 0.0, now
                return current + step
            if self._q_acc <= -thr and raw < current:
                self._q_acc, self._q_last = 0.0, now
                return current - step
        return current

    def _learn(self, inp: Inputs, valid: bool, heating: bool, f_meas, sun_now: float) -> None:
        now = inp.now
        if self._last_sample and (now - self._last_sample) < timedelta(minutes=SAMPLE_MIN):
            return
        self._last_sample = now
        if not valid:
            self._win.append(None)
            self._win = self._win[-2 * WINDOW:]
            return
        self._win.append((now.timestamp() / 3600.0, inp.room, inp.outside, f_meas, inp.flow,
                          1.0 if heating else 0.0, sun_now))
        self._win = self._win[-2 * WINDOW:]
        if len(self._win) < WINDOW or (self._last_learn and now - self._last_learn < timedelta(minutes=LEARN_MIN)):
            return
        w = self._win[-WINDOW:]
        if any(x is None for x in w):
            return
        ts = [x[0] for x in w]
        if not 1.0 <= ts[-1] - ts[0] <= 2.3:
            return
        mean = lambda i: sum(x[i] for x in w) / WINDOW  # noqa: E731
        tr, to, f, sun = mean(1), mean(2), mean(3), mean(6)
        self.model.learn_room(_slope(ts, [x[1] for x in w]), f - tr, tr - to, sun)
        if all(x[4] is not None for x in w):
            drive = sum(x[5] * max(0.0, x[4] - x[3]) for x in w) / WINDOW
            self.model.learn_floor(_slope(ts, [x[3] for x in w]), drive, f - tr)
            # supply-vs-return offset while heating (used to translate return setpoints)
            hot = [x[4] - x[3] for x in w if x[5] > 0 and x[4] is not None]
            if len(hot) > WINDOW // 2:
                self.dT_sup = _clamp(0.98 * self.dT_sup + 0.02 * (sum(hot) / len(hot)), 0.5, 10.0)
        self._last_learn = now

    # ----------------------------------------------------------- main step
    def step(self, inp: Inputs) -> Decision:
        now = inp.now
        s = {**DEFAULTS, **inp.settings}
        self._manual_pts = [(-5.0, s["stooklijn_corr_min5"]), (5.0, s["stooklijn_corr_5"]), (15.0, s["stooklijn_corr_15"])]
        if not any(c for _, c in self._manual_pts):
            self._manual_pts = []
        dt_h = 0.0
        if self._last_step is not None:
            dt_h = _clamp((now - self._last_step).total_seconds() / 3600.0, 0.0, 0.5)
        self._last_step = now
        d = Decision()
        d.shadow = not inp.regeling_actief   # first of all: every exit below (also "sensor missing") must respect it
        # The running totals keep their real value in every decision. Without this the early exit below (sensors not
        # there yet right after a restart) published 0.0 for ~2 minutes: Home Assistant reads that as a meter reset
        # and then counts the return to e.g. 1455 kWh as consumption (a huge bar in the daily statistics).
        d.energy_thermal_kwh, d.energy_electric_kwh = round(self.energy_th, 3), round(self.energy_el, 3)
        d.starts_today = self.today["starts"]

        program_now = self._program(now, s)
        d.program = program_now
        if inp.room is None or inp.outside is None:
            d.sensor_problem = True
            d.reason = "sensor_ontbreekt"
            d.room_setpoint = self._last.room_setpoint if self._last else s["setpoint_dag"]
            # frost protection must not depend on the room sensor: the outdoor sensor or the return water is enough
            self._frost_check(inp, s, now, d)
            if d.frost:
                d.reason = "vorstbeveiliging"
                d.setpoint = float(round(s["min_setpoint"]))
                if inp.switch_state == "off":
                    d.switch, d.frost_forced = "on", True
            self._finish(d, now)
            return d

        self._frost_check(inp, s, now, d)

        # ---- manual preset reverts at the next day/night switch
        if inp.preset == PROGRAM_MANUAL:
            if self._manual_prog is None:
                self._manual_prog = program_now
            elif program_now != self._manual_prog:
                d.revert_manual = True
                self._manual_prog = None
        else:
            self._manual_prog = None
        manual_active = inp.preset == PROGRAM_MANUAL and not d.revert_manual

        # ---- away (debounced) and open windows
        if inp.away:
            self._away_since = self._away_since or now
        else:
            self._away_since = None
        away_active = bool(self._away_since and now - self._away_since >= timedelta(minutes=s["afwezig_vertraging"]))
        if inp.windows_open:
            self._open_since = self._open_since or now
        else:
            self._open_since = None
        window_active = bool(self._open_since and now - self._open_since >= timedelta(minutes=s["raam_vertraging"]))
        d.away, d.window_open = away_active, window_active

        def sp_at(t: datetime) -> float:
            prog = self._program(t, s)
            if manual_active and prog == self._manual_prog:
                return inp.manual_temp
            if away_active and not manual_active and (inp.return_at is None or t < inp.return_at):
                return s["afwezig_setpoint"]
            return s["setpoint_nacht"] if prog == PROGRAM_NIGHT else s["setpoint_dag"]

        sp_now = sp_at(now)
        d.room_setpoint = sp_now
        d.program = PROGRAM_MANUAL if manual_active else program_now
        # tr_main = what the main sensor really measures: the learned house model, the floor estimate, the evening
        # correction and the plan all work with this one. tr = what the heating demand looks at: the same, minus
        # the shortfall of a guard room (a cold bedroom asks for more heat but does not make the living room "cold").
        tr_main, to_now = inp.room, inp.outside
        tr = tr_main - max(0.0, inp.room_deficit)

        # ---- bookkeeping: heating state, defrost, energy
        heating = self._heating(inp, s["min_freq"], s["pomp_min_vermogen"])
        # the coil changes by ~1 K/s during a defrost: feed every change seen since the last cycle so the peak is the
        # real maximum, not whatever the 2-minute poll happened to catch
        # a coil jump is only a defrost when the water reversed too (a compressor stop or a fan speed change also moves
        # the coil by several K): tell the tracker what the water did this cycle
        self.coil.note_water(now, (inp.flow - inp.ret < -WATER_DROP) if inp.flow is not None and inp.ret is not None
                             else None)
        for ts_, v_ in sorted(inp.coil_samples, key=lambda x: x[0]):
            if ts_ < now:
                self.coil.update(ts_, v_, self._last_heating)
        self._last_heating = heating
        coil_defrost = self.coil.update(now, inp.coil_temp, heating)
        d.defrost = bool(heating and (coil_defrost or (inp.flow is not None and inp.ret is not None
                                                       and inp.flow - inp.ret < -0.5)))
        # water temperatures are unreliable during and shortly after a defrost: no COP, no learning
        dtw_now = (inp.flow - inp.ret) if inp.flow is not None and inp.ret is not None else None
        started_before = self.defl.last_start
        self.defl.update(now, d.defrost, dtw_now, heating, inp.unit_outside,
                         run_min=self._run_min if self._run_tracked and self.defl.last_start is not None else None)
        # compressor running minutes since the last defrost started: a long standstill must not look like "late"
        if self.defl.last_start != started_before:
            self._run_min, self._run_tracked = 0.0, True
        elif heating and not d.defrost:
            self._run_min += dt_h * 60.0
        if d.defrost:
            self._defrost_until = now + timedelta(minutes=self.defl.wait_minutes(s["ontdooi_wachttijd"]))
        settling = d.defrost or (self._defrost_until is not None and now < self._defrost_until)
        sun_now = sun_gain(now, inp.lat, inp.lon, inp.cloud_now)
        d.bivalent = to_now < s["bivalent_temp"]
        d.heating = heating and not d.defrost
        d.switch_state = inp.switch_state

        power_w = inp.power_w or 0.0
        if settling or not heating or not inp.flow_lh or inp.flow is None or inp.ret is None:
            d.thermal_kw = 0.0
        else:
            dtw = inp.flow - inp.ret
            d.thermal_kw = round(max(0.0, inp.flow_lh * CP_WATER * (1.0 - GLYCOL_CP_LOSS * s["glycol"]) * dtw / 3600.0), 2) if dtw > 0 else 0.0
        d.electric_w = round(power_w, 1)
        if d.thermal_kw > 0 and power_w > 10.0:
            cop = d.thermal_kw / (power_w / 1000.0)
            d.cop = round(cop, 2) if COP_MIN <= cop <= COP_MAX else 0.0
        unit_diff = (inp.unit_outside - inp.outside) if inp.unit_outside is not None and inp.outside is not None else None
        self.ice.update(now, cop=d.cop, heating=d.heating, settling=settling, defrost=d.defrost,
                        unit_diff=unit_diff, outside=inp.outside, freq_running=heating,
                        last_end=self.defl.last_end, last_interval=self.defl.last_interval,
                        mean_interval=self.defl.interval, n_defrosts=self.defl.n,
                        since_last_min=self._run_min if self.defl.last_start is not None else None,
                        coil_weak_streak=self.coil.weak_streak, coil_cold=self.coil.cold)
        d.ice_level, d.ice_warning = self.ice.level, self.ice.level == "ijs"
        d.next_defrost_min = self.defl.minutes_until_next(now, self._run_min if self._run_tracked else None)
        # Never switch the unit off in the middle of (or right before) a defrost: the ice stays on the
        # coil and the pump may not be able to start again. Circulating is fine, so we coast instead.
        soon = bool(heating and d.next_defrost_min is not None
                    and -5.0 <= d.next_defrost_min <= s["ontdooi_vooraf"])
        d.defrost_hold = bool(d.defrost or settling or self.ice.level != "ok" or soon)
        e_dt = min(dt_h, 0.1)
        self.energy_th += d.thermal_kw * e_dt
        self.energy_el += power_w / 1000.0 * e_dt
        d.energy_thermal_kwh, d.energy_electric_kwh = round(self.energy_th, 3), round(self.energy_el, 3)

        # ---- learn how the heat pump reacts to the gap between setpoint and return temperature
        # Only learn when the reaction has settled: the compressor frequency and the gap have both been steady
        # for a few minutes (this also lets the boost, where the setpoint keeps following the return, teach
        # the table at its higher gaps; a frequency that is still ramping down is never recorded).
        if inp.target_current != self._tgt_value:
            self._tgt_value, self._tgt_since = inp.target_current, now
        gap_now = (inp.target_current - inp.ret) if inp.target_current is not None and inp.ret is not None else None
        th_l = now.timestamp() / 60.0
        self._lw = [x for x in self._lw if th_l - x[0] <= SETTLE_MIN] + [(th_l, gap_now, inp.freq)]
        steady = (gap_now is not None and th_l - self._lw[0][0] >= SETTLE_MIN - 1.0 and len(self._lw) >= 3
                  and all(x[1] is not None and abs(x[1] - gap_now) <= 0.5 for x in self._lw)
                  and (inp.freq is None or all(x[2] is not None and abs(x[2] - inp.freq) <= 3.0 for x in self._lw)))
        # A compressor that stands still says nothing about the gap it would have kept running at: it only starts at
        # +2.5 K but keeps running down to -2 K. Counting standstill made every small gap look like "stops here", so
        # soft running used +3 K (= 60 Hz) instead of -1.5 K (= 30 Hz). Only a running compressor and the moment it
        # stops are evidence.
        if (inp.hvac_on and not settling and not self.dhw.active and not window_active
                and inp.switch_state != "off" and inp.learning_enabled and gap_now is not None):
            if steady and d.heating:
                self.mod.observe(gap_now, True, inp.freq, d.thermal_kw or None)
            elif self._was_heating and not heating:
                for _ in range(3):
                    self.mod.observe(gap_now, False, None, None)

        # ---- daily statistics: COP and compressor starts per day
        key = now.date().isoformat()
        if key != self.day_key:
            if self.day_key is not None:
                self.yesterday = self.today
            self.day_key, self.today = key, {"th": 0.0, "el": 0.0, "starts": 0}
        self.today["th"] += d.thermal_kw * e_dt
        self.today["el"] += power_w / 1000.0 * e_dt
        if self._was_heating and not heating:
            self._stopped_at = now
        if heating and self._was_heating is False and (
                self._stopped_at is None or now - self._stopped_at >= timedelta(minutes=2)):
            self.today["starts"] += 1
        if heating and not self._was_heating and (
                self._comp_on is None or self._stopped_at is None or now - self._stopped_at >= timedelta(minutes=2)):
            self._comp_on = now
        self._was_heating = heating
        d.starts_today = self.today["starts"]
        d.cop_today = _day_cop(self.today)
        if self.yesterday:
            d.cop_yesterday, d.starts_yesterday = _day_cop(self.yesterday), self.yesterday["starts"]

        # ---- usage statistics (degree days, cost, run time, defrosts)
        price_used = (inp.price_now if inp.price_now is not None and not inp.cost_fixed_price
                      else s["vaste_stroomprijs"])
        self.usage.update(now, dt_h=dt_h, e_dt=e_dt, outside=inp.outside, base=s["graaddag_basis"],
                          el_kwh=power_w / 1000.0 * e_dt, th_kwh=d.thermal_kw * e_dt, price=price_used,
                          heating=heating, defrost=d.defrost, regeling_actief=inp.regeling_actief,
                          in_band=(None if inp.room is None or not inp.hvac_on or self.summer else
                                   d.room_setpoint - s["tolerantie_laag"] - 0.1 <= inp.room <= d.room_setpoint + s["tolerantie_hoog"] + 0.1))
        self._usage_out = self.usage.summary(self.today["starts"])

        # ---- prices
        price_enabled = inp.price_enabled and s["prijs_gevoeligheid"] > 0
        if inp.price_now is not None:
            self.prices.add(now.timestamp(), inp.price_now)
        ref = self.prices.reference()
        curve = PriceCurve(inp.price_forecast, ref, s["prijs_gevoeligheid"]) if inp.price_forecast else None
        if ref is None and curve is not None:
            ref = curve.ref
        weight_now = weight_for(inp.price_now, ref, s["prijs_gevoeligheid"]) if price_enabled else 1.0
        # Surplus = panels above the threshold AND the house is not importing: with a grid sensor, production that
        # the house itself uses up is not "free" (positive grid power = import, as for the net-import limit)
        pv_surplus = inp.pv_w is not None and inp.pv_w >= s["pv_drempel"] and (
            inp.grid_import_w is None or inp.grid_import_w <= PV_IMPORT_TOLERANCE_W)
        d.pv_surplus = pv_surplus
        d.expensive = bool(price_enabled and inp.price_now is not None
                           and inp.price_now > s["max_stroomprijs"])

        def price_fn(t: datetime) -> float:
            w = 1.0
            if price_enabled:
                if curve is not None and curve.covers(t):
                    w = curve.weight(t)
                elif (t - now) < timedelta(hours=1):
                    w = weight_now
            if pv_surplus and (t - now) < timedelta(hours=2):
                w *= 0.4
            return w

        # ---- floor state: measured proxy or decayed estimate
        f_meas = inp.floor if inp.floor is not None else inp.ret
        self._floor_src = "vloersensor" if inp.floor is not None else "retour"
        self._f_meas = f_meas
        dhw_busy = self.dhw.active
        proxy_ok = f_meas is not None and inp.switch_state != "off" and not dhw_busy
        beta = self.model.params.beta
        if proxy_ok:
            self.f_est = f_meas if self.f_est is None else 0.5 * self.f_est + 0.5 * f_meas
        elif self.f_est is not None:
            self.f_est += -beta * (self.f_est - tr_main) * dt_h
        f_known = self.f_est is not None

        # ---- learning
        if inp.learning_enabled:
            valid = proxy_ok and inp.hvac_on and not settling and not dhw_busy and not inp.windows_open
            self._learn(inp, valid, heating, f_meas, sun_now)

        # ---- summer mode (24h mean with hysteresis)
        a = 1.0 - math.exp(-dt_h / 24.0)
        self.summer_mean = to_now if self.summer_mean is None else self.summer_mean + a * (to_now - self.summer_mean)
        if self.summer:
            self.summer = self.summer_mean > s["stookgrens"] - 1.0
        else:
            self.summer = self.summer_mean >= s["stookgrens"]
        d.summer = self.summer

        # ---- domestic hot water
        dhw = self.dhw.step(now, inp.tank, s, weight_now, pv_surplus, inp.dhw_enabled and inp.regeling_actief)
        d.dhw_request, d.dhw_setpoint, d.dhw_active = dhw.request, dhw.setpoint, dhw.active

        # ---- evening learning (bias for the floor target at bedtime)
        if not away_active:
            self.tracker.update(now, tr_main, sp_now, s["bedtijd"])

        self._unit_diff = (round(inp.unit_outside - inp.outside, 1)
                           if inp.unit_outside is not None and inp.outside is not None else None)
        self._to_now = to_now
        d.diag = self._diag(s, f_known, sun_now)
        d.diag["pv_overschot"] = pv_surplus
        mode = inp.control_mode
        x_meas = inp.flow if mode == "aanvoer" else inp.ret

        # ---- states in which we do not touch space heating
        if not inp.hvac_on:
            d.reason = "uit"
            if d.frost:
                d.reason = "vorstbeveiliging"
                d.setpoint = float(round(s["min_setpoint"]))
                if inp.switch_state == "off":
                    d.switch, d.frost_forced = "on", True
            elif d.defrost_hold and inp.switch_state == "on":
                d.reason = "wacht_ontdooien"
                d.setpoint = float(round(s["min_setpoint"]))
            elif inp.regeling_actief and inp.switch_state == "on":
                d.switch = "off"
            elif inp.regeling_actief and inp.switch_state is None:
                d.setpoint = float(round(s["min_setpoint"]))      # no power switch configured: idle at the minimum
            self._finish(d, now)
            return d
        if dhw.active:
            d.reason = "tapwater"
            self._finish(d, now)
            return d
        if d.defrost:
            d.reason = "ontdooien"
            self._finish(d, now)
            return d

        # ---- heating curve: blend learned model with the manual curve
        conf = self.model.confidence()
        use_learned = f_known and self.model.plausible()      # "learning off" stops learning, not using
        wl = _clamp((conf - 0.35) / 0.45, 0.0, 1.0) if use_learned else 0.0
        w_off = self.dT_sup if mode == "retour" else 0.0
        s_max = max(s["max_flow_temp"], s["min_setpoint"] + 1.0)

        def s_manual(to, sun, sp):
            return (s["basis_temperatuur"] + s["setpoint_offset"] + s["stooklijn"] * (20.0 - to)
                    + 1.5 * (sp - 21.0) - s["zon_factor"] * sun)

        def s_base(t, to, sun, sp):
            man = s_manual(to, sun, sp)
            if wl <= 0.0:
                return _clamp(man + self.curve_corr(to), s["min_setpoint"], s_max)
            # retour mode: the setpoint *is* the floor/return temperature; aanvoer: supply water
            eq = (self.model.floor_equilibrium(sp, to, sun) if mode == "retour"
                  else self.model.water_equilibrium(sp, to, sun))
            lrn = _clamp(eq, man - 12.0, man + 6.0)   # a too steep manual curve may not pin the learned setpoint high
            return _clamp(wl * lrn + (1.0 - wl) * man + self.curve_corr(to), s["min_setpoint"], s_max)

        # ---- weather forecast helpers
        fc_t = sorted([(t, v) for t, v, _ in inp.weather], key=lambda x: x[0])
        fc_c = sorted([(t, c) for t, _, c in inp.weather if c is not None], key=lambda x: x[0])
        if fc_t and fc_t[0][0] > now:
            fc_t.insert(0, (now, to_now))

        def to_fn(t):
            return _interp(fc_t, t, to_now)

        d.diag["verwacht_buiten"] = round(to_fn(now + timedelta(hours=s["horizon"])), 1)

        def sun_fn(t):
            return sun_gain(t, inp.lat, inp.lon, _interp(fc_c, t, inp.cloud_now))

        # ---- quiet hours + bedtime
        bed_h = s["bedtijd"] % 24.0
        ne = s["nacht_eind"]

        def quiet_fn(t):
            h = t.hour + t.minute / 60.0
            return (h >= bed_h or h < ne) if bed_h > ne else (bed_h <= h < ne)

        bedtime = now.replace(hour=int(bed_h), minute=int((bed_h % 1) * 60), second=0, microsecond=0)
        if bedtime <= now:
            bedtime += timedelta(days=1)

        # ---- frequency limit: translate max Hz (day / quiet hours) into a max gap above the return temp
        def floor_warm_enough():
            # the measured floor is (almost) at the level the model needs and the room is not getting colder: the
            # heat is on its way (slab to room takes hours), pushing harder only overshoots later
            return (self._floor_gap is not None and self._floor_gap <= 1.0 and self._tr_rate >= 0.0
                    and tr >= s["min_kamertemp"])

        def fmax_fn(t):
            fmax = s["max_freq_stil"] if quiet_fn(t) else s["max_freq_dag"]
            # Normal running stays at the efficient boost frequency: a setpoint far above what the pump can reach
            # (history: 38-40 C at 0 C outside, 70 Hz for hours, never back to 30 Hz) only wastes energy. Only a
            # room that is already below its comfort band may use the full frequency range.
            if fmax > 0 and s["boost_freq"] > 0 and (tr >= sp_now - s["tolerantie_laag"] - SEVERE_K or floor_warm_enough()):
                fmax = min(fmax, s["boost_freq"])
            return fmax

        def gap_cap_fn(t):
            if not inp.modulation_enabled:
                return None
            fmax = fmax_fn(t)
            return self.mod.gap_cap(fmax) if fmax > 0 else None

        # ---- plan
        plan_ok = inp.preheat_enabled and wl >= 0.3 and f_known
        pl = PlanResult()
        if plan_ok:
            key = (now.replace(minute=(now.minute // 5) * 5, second=0, microsecond=0), sp_now,
                   round(tr_main, 1), manual_active, round(self.tracker.bias, 2))
            if key != self._plan_key or self._plan is None:
                self._plan = run_plan(PlanInput(
                    now=now, tr=tr_main, f=self.f_est, model=self.model, to_fn=to_fn, sun_fn=sun_fn,
                    sp_fn=sp_at, price_fn=price_fn, s_base_fn=s_base, w_offset=w_off,
                    s_min=s["min_setpoint"], s_max=s_max, bedtime=bedtime, quiet_fn=quiet_fn,
                    quiet_boost=s["stille_boost_max"], tol_low=s["tolerantie_laag"],
                    tol_high=s["tolerantie_hoog"], d_max=s["voorverwarm_max"],
                    bias=self.tracker.bias + self.curve_corr(to_now), hard_min_room=s["min_kamertemp"],
                    allow_coast=True, mode=mode, gap_cap_fn=gap_cap_fn,
                    quiet_energy_mult=1.0 + 2.0 * s["stille_voorkeur"]))
                self._plan_key = key
            pl = self._plan
        d.diag.update({
            "plan": pl.kind, "plan_reden": pl.reason or "-", "voorspeld_kamer_na_bedtijd": _r(pl.tr_check),
            "voorspeld_vloer_bedtijd": _r(pl.f_bed), "vloer_doel_bedtijd": _r(pl.f_target),
            "voorspeld_kamer_min": _r(pl.tr_min), "voorspeld_kamer_max": _r(pl.tr_max),
            "start_voorverwarmen": pl.start.isoformat() if pl.start else None,
        })

        # expected setpoint for the coming hours, from the weather forecast and the sun (what the plan builds on)
        if use_learned and f_known:
            fut = []
            for hh in (0, 2, 4, 6, 8, 10, 12):
                tt = now + timedelta(hours=hh)
                to_f, sun_f, sp_f = to_fn(tt), sun_fn(tt), sp_at(tt)
                fut.append({"tijd": tt.strftime("%H:%M"), "buiten": round(to_f, 1), "kamerdoel": round(sp_f, 1),
                            "vloer": round(self.model.floor_equilibrium(sp_f, to_f, sun_f) + self.curve_corr(to_f), 1),
                            "setpoint": round(s_base(tt, to_f, sun_f, sp_f), 1)})
            d.diag["verwacht_setpoint"] = fut
        # ---- decide run / coast (with minimum run and standstill times)
        in_quiet = quiet_fn(now)
        start_kick = heat_floor = False
        emergency = tr < s["min_kamertemp"] or tr < sp_now - s["tolerantie_laag"] - 0.3
        over = tr > sp_now + s["tolerantie_hoog"]
        # only a clearly cold room lifts the frequency limit; a shortfall of a few tenths stays at the efficient 50 Hz
        severe = tr < s["min_kamertemp"] or (tr < sp_now - s["tolerantie_laag"] - SEVERE_K and not floor_warm_enough())
        grid_block = self._grid_limiter(inp, s, now)
        d.grid_limited = grid_block
        # room trend over the last ~40 min (K/h)
        th = now.timestamp() / 3600.0
        self._tr_win = [x for x in self._tr_win if th - x[0] <= 0.67] + [(th, tr_main)]
        self._tr_rate = (_slope([x[0] for x in self._tr_win], [x[1] for x in self._tr_win])
                         if len(self._tr_win) >= 5 and th - self._tr_win[0][0] >= 0.25 else 0.0)
        # floor heat check: how far the measured floor is below the temperature that holds the room at its target
        floor_gap = None
        if use_learned and f_known and inp.floor is not None and self.f_est is not None:   # real floor sensor only
            # "full" = the floor temperature that holds the room at its target, plus a little extra to close
            # a current shortfall in reasonable time (a floor exactly at equilibrium only creeps towards the target)
            aim = sp_now + 0.7 * min(max(sp_now - tr, 0.0), 1.5)
            floor_gap = self.model.floor_equilibrium(aim, to_now, sun_now) + self.curve_corr(to_now) - self.f_est
        self._floor_gap = floor_gap
        boost = self._boost_step(inp, s, now, tr, sp_now, x_meas, in_quiet, s_max,
                                 blocked=self.summer or window_active or grid_block, floor_gap=floor_gap)
        d.boost, d.boosting = boost, boost is not None
        if boost is not None:       # the planner keeps its own view; say clearly that the shortfall logic is in charge
            d.diag["plan_reden"] = f"tekort {'boost' if boost == 'boost' else 'aanhouden'} gaat voor (plan: {d.diag.get('plan_reden')})"
        cap_coast = d.expensive and not emergency and tr >= sp_now - s["tolerantie_laag"]
        # the planner may only coast inside the comfort band: a room that is already below it (history: 19.4-19.7
        # for hours against a setpoint of 20.0, because the model thought the floor was warm enough) keeps heating
        below_band = tr < sp_now - s["tolerantie_laag"]
        plan_coast = pl.coast_now and not below_band
        # A pump that can run on slowly heats until the room is at its target, not just back inside the band: stopping at
        # the lower edge means the next start a few hours later. Only without price control, because then coasting pays.
        slow_run = (heating and mode == "retour" and inp.modulation_enabled and (self.mod.floor() or 0.0) <= -0.5
                    and tr < sp_now and not (floor_gap is not None and floor_gap < -FLOOR_EXTRA))
        if slow_run and not (price_enabled and inp.price_now is not None):
            plan_coast = False
        # A room that is warm because the slab still gives off heat must not make the floor cool far below what the
        # room needs: the pump would then have to recharge it hard (and the room undershoots). While the floor is
        # clearly below its equilibrium the pump keeps running softly (minimum frequency) instead of coasting.
        floor_hold = False
        if ((over or (plan_coast and tr <= sp_now + 0.3)) and use_learned and f_known and inp.floor is not None
                and self.f_est is not None and not (self.summer or window_active or grid_block)
                and tr <= sp_now + s["tolerantie_hoog"] + 1.0):
            eq_now = self.model.floor_equilibrium(sp_now, to_now, sun_now) + self.curve_corr(to_now)
            # planned coasting with the room just at its target: only hold when the floor is clearly too cold
            floor_hold = eq_now - self.f_est > (0.5 if over else 1.5)
        self._floor_hold = floor_hold
        want_coast = ((self.summer or (over and not floor_hold) or cap_coast or (plan_coast and not floor_hold)
                       or window_active or grid_block) and not emergency)
        if boost is not None:       # a persistent shortfall beats price and planned coasting (never summer/window/grid)
            want_coast = bool(self.summer or window_active or grid_block)
        want = "coast" if want_coast else "run"
        # The minimum run time protects the compressor, so it counts from the moment the compressor really starts:
        # the pump only starts once the setpoint is ~2.8 K above the return water, often 25-50 minutes after the
        # controller switched to "run". Counted from the decision, runs lasted only 14-40 minutes (history 4-8 Dec).
        # A run in which the compressor never starts keeps the old clock (from the decision).
        if self._heat_state == "run" and heating and not self._run_clock_set:
            self._heat_since, self._run_clock_set = now, True
        if self._heat_state is None:
            self._heat_state, self._heat_since, self._run_clock_set = want, now, bool(heating)
        elif want != self._heat_state:
            need = s["minimum_runtime"] if self._heat_state == "run" else s["minimum_stilstand"]
            since = self._heat_since
            if (self._heat_state == "run" and heating and self._comp_on is not None
                    and not (window_active or grid_block or self.summer)):
                since = max(since, self._comp_on)       # a second start within the same "run" period has its own clock
            if emergency or now - since >= timedelta(minutes=need):
                self._heat_state, self._heat_since, self._run_clock_set = want, now, bool(heating)
        d.coasting = self._heat_state == "coast"

        # ---- heating-curve trim: learn the lasting (6 h average) room error, not the planned transients
        if (inp.learning_enabled and not (manual_active or window_active or away_active or settling or self.summer)
                and pl.delta_now <= 0.05):      # (no learning while the plan is pre-heating)
            e_raw = sp_now - tr_main  # the real main room (a cold guard room must not teach the curve); only the part outside the tolerance counts
            e_eff = max(0.0, e_raw - s["tolerantie_laag"]) if e_raw > 0 else min(0.0, e_raw + s["tolerantie_hoog"] + 0.3)
            self._e_ema += (1.0 - math.exp(-dt_h / TRIM_TAU_H)) * (e_eff - self._e_ema)
            if abs(self._e_ema) > 0.15 and boost is None:
                self._trim_add(to_now, TRIM_RATE * self._e_ema * dt_h)

        # ---- setpoint
        start_gap = s["pomp_start_verschil"]                      # pump profile: K above the water that starts the compressor
        coast_min = min(COAST_GAP_MIN, s["pomp_stop_verschil"])   # ... and the least that still stops it
        if d.coasting:
            self._prev_s = None       # the rate limit must restart from the measured water, not the pre-coast setpoint
            # The pump only stops its compressor once the water is ~2 K above its setpoint (seen in
            # real history: stop at +2.0, start at -2.5). A setpoint of "return - 1" therefore kept the
            # compressor running at minimum frequency for up to an hour into the quiet hours.
            fl = self.mod.floor()
            gap_c = max(coast_min, 1.0 - fl) if fl is not None and fl < 0 else s["pomp_stop_verschil"]    # learned stop gap + 1 K
            raw = _clamp((x_meas - gap_c) if x_meas is not None else s["min_setpoint"], s["min_setpoint"], s_max)
            d.reason = ("zomermodus" if self.summer else "raam_open" if window_active
                        else "netlimiet" if grid_block else "dure_stroom" if cap_coast
                        else "te_warm" if over else "uitlopen" if plan_coast else "wacht_draaitijd")
        else:
            e = sp_now - tr           # what the heating asks for now: includes the shortfall of a guard room
            e_main = sp_now - tr_main  # what the main room really lacks: only this one feeds the (stored) integrator
            # no extra push while the room is already recovering by itself
            if e_main > 0.3 and self._tr_rate < 0.15:
                ki = KI_UP
            elif e_main < -0.1:
                ki = KI_DOWN
            else:
                ki = KI
            # while running softly the setpoint does not follow the curve: limit the wind-up
            if not (self._soft_lim and e_main > 0 and self.pi_i >= PI_SOFT_MAX):
                self.pi_i = _clamp(self.pi_i + ki * e_main * dt_h, -2.0, PI_MAX)
            if abs(e_main) < 0.1:
                self.pi_i *= 1.0 - min(1.0, 0.2 * dt_h)
            delta = min(pl.delta_now, s["stille_boost_max"]) if in_quiet else pl.delta_now
            kp = KP_PLANNED if plan_ok else KP
            kick = _clamp(kp * e, -2.5, 2.5) + delta
            kick = min(kick, s["stille_boost_max"] if in_quiet else 5.0)
            pv = s["pv_boost"] if (pv_surplus and tr < sp_now + s["tolerantie_hoog"]) else 0.0
            raw = s_base(now, to_now, sun_fn(now), sp_now) + self.pi_i + kick + pv
            raw, soft = self._soft_running(raw, inp, s, now, e, pl.delta_now, tr, sp_now, in_quiet)
            d.soft = soft
            cap = gap_cap_fn(now)
            if cap is not None and not soft and inp.ret is not None and not severe:
                base_now = s_base(now, to_now, sun_fn(now), sp_now)     # the integrator may not bypass the Hz limit
                # the house base level may exceed the frequency limit by 2 K at most: a base the pump cannot reach
                # (history: 38 C at 0 C outside) must not keep it at 70 Hz while "frequentie begrensd" is on
                # The pump's own controller keeps ramping up while the gap stays positive, so a table value alone
                # does not hold the limit: while the frequency is above it, tighten the gap by 0.15 K per Hz.
                fm = fmax_fn(now)
                over_hz = max(0.0, (inp.freq or 0.0) - fm) if fm > 0 else 0.0
                cap_eff = max(0.3, cap - 0.15 * over_hz)
                limited = max(min(base_now, inp.ret + cap_eff + 2.0), inp.ret + cap_eff)
                if over_hz > 0:
                    limited = inp.ret + cap_eff
                if raw > limited:
                    raw, d.freq_limited = limited, True
            # Minimum heating setpoint (user setting): while the room is below target the water is brought up to
            # at least this temperature, at the allowed frequency (setpoint follows return + frequency gap).
            heat_floor = False
            if s["stook_min"] > 0 and x_meas is not None and tr < sp_now and boost is None:
                lim = x_meas + (cap if cap is not None else 4.0)
                tgt = min(s["stook_min"], max(lim, x_meas + start_gap))
                if raw < tgt:
                    raw, heat_floor = tgt, True
            # Room clearly too cold but the compressor idle (just circulating): a setpoint that is not far
            # enough above the water temperature never starts the pump, whatever the heating curve says.
            start_kick = bool(
                not d.heating and boost is None and x_meas is not None and inp.switch_state != "off"
                and tr < sp_now - s["tolerantie_laag"] - (0.3 if in_quiet else 0.0)
                and raw < x_meas + start_gap)
            if start_kick:
                raw = x_meas + start_gap
            if boost == "boost":
                fb = s["boost_freq"]
                if in_quiet and s["max_freq_stil"] > 0:
                    fb = min(fb, s["max_freq_stil"])
                gap = max(start_gap, self.mod.gap_cap(fb) or s["pomp_stop_verschil"])
                raw, d.freq_limited = max(raw, x_meas + gap), False
            elif boost == "hold" and not (self._push or severe):     # too cold for the slowest speed: follow the heating curve
                raw = x_meas + (self._soft_gap(s) + s["modulatie_marge"] if self.mod.floor() is not None else -1.0)
            raw = _clamp(raw, s["min_setpoint"], s_max)
            if self._prev_s is not None and dt_h > 0:
                lim = max(0.5, 12.0 * dt_h)
                raw = _clamp(raw, self._prev_s - lim, self._prev_s + lim)
            self._prev_s = raw
            d.preheating = pl.delta_now > 0
            d.reason = (f"tekort_boost (retour naar {s['boost_retour']:.0f})" if boost == "boost"
                        else "tekort_aanhouden" if boost == "hold"
                        else f"voorverwarmen ({pl.reason})") if (d.preheating or boost) else (
                "regelen_geleerd" if wl >= 0.99 else "regelen_stooklijn" if wl <= 0 else "regelen_gemengd")
        d.setpoint_raw = round(raw, 2)
        if (boost == "boost" or start_kick or heat_floor) and not d.coasting:
            # follow the rising water temperature step by step so the compressor keeps its high frequency
            step = max(inp.setpoint_step, 0.1)
            d.setpoint = (math.ceil(raw / step - 1e-9) if start_kick else round(raw / step)) * step
            self._q_acc, self._q_last = 0.0, now
        else:
            d.setpoint = self._quantize(raw, max(inp.setpoint_step, 0.1), inp.target_current, dt_h, now)

        # ---- minimum run and standstill time of the compressor itself. The run/coast decision above has its own clock, but
        # a compressor also stops and starts because the setpoint moves while the controller stays on "run": a cold room
        # pushes the setpoint 2.8 K above the water until the pump starts, then the setpoint falls back to the heating
        # curve and the pump stops again (history 26 Dec: runs of 13-25 minutes, 10-13 minutes apart).
        #
        # Between -0.5 and -1.5 K (setpoint minus water) the pump slows down to its minimum frequency and keeps running.
        # That is where the setpoint stays while the compressor must run on and as long as that gives enough heat: long
        # runs at 30 Hz instead of short ones at 60 Hz.
        run_hold = stop_hold = False
        free = not d.coasting and x_meas is not None and not (self.summer or window_active or grid_block)
        if free and heating:
            step = max(inp.setpoint_step, 0.1)
            g = self._soft_gap(s) if mode == "retour" else SOFT_GAP
            rise = _clamp(x_meas - self._x_prev, 0.0, 0.5) if self._x_prev is not None else 0.0
            if self._comp_on is not None and now - self._comp_on < timedelta(minutes=START_MIN):
                g = max(g, -0.3)
            soft_sp = min(max(math.ceil((x_meas + rise + g) / step - 1e-9),
                              round((x_meas + g + s["modulatie_marge"]) / step)) * step,
                          math.floor(s_max / step) * step)
            cur = inp.target_current
            if cur is not None and x_meas + rise + g <= cur <= x_meas + min(g + 1.2 * step, -0.3) and cur <= s_max:
                soft_sp = cur           # still in the right range: leave the setpoint alone
            soft_sp = max(soft_sp, s["min_setpoint"])
            soft_ok = mode == "retour" and inp.modulation_enabled
            must_run = self._comp_on is not None and now - self._comp_on < timedelta(minutes=s["minimum_runtime"])
            # below target and the floor not yet at the level the room needs: stopping now only means starting again soon
            wanted = soft_ok and (below_band or slow_run)
            if (must_run or wanted) and not over and d.setpoint < soft_sp:
                d.setpoint, run_hold = soft_sp, must_run
                d.soft = soft_ok
            # Cold weather: two hours at the slowest speed and the room is still too cold, does not recover and the heating
            # curve asks for warmer water. Then the slowest speed is too little; go faster until the room is back.
            if self._push:
                self._push = tr < sp_now - 0.1
            elif (self._comp_on is not None and now - self._comp_on >= timedelta(minutes=SOFT_TRY_MIN)
                  and tr < sp_now - s["tolerantie_laag"] - (0.3 if in_quiet else 0.0)
                  and raw > x_meas + 0.5 and self._tr_rate < 0.1):
                self._push = True
            # The slowest speed is a preference, not a limit: "zacht draaien" keeps the pump there as long as that is enough,
            # the maximum frequency settings stay the limit for when it is not.
            slowest = soft_ok and (self.mod.floor() or 0.0) <= -0.5       # this pump runs on with the setpoint below the water
            if slowest and not severe and not self._push and (boost != "boost" or in_quiet) and d.setpoint > soft_sp:
                d.setpoint, d.soft, d.freq_limited = soft_sp, True, True
        else:
            self._push = False
        if (free and not heating and self._stopped_at is not None and tr >= s["min_kamertemp"]
                and now - self._stopped_at < timedelta(minutes=s["minimum_stilstand"])):
            # a setpoint that is not above the water never starts the compressor
            step = max(inp.setpoint_step, 0.1)
            hi = max(math.floor(x_meas / step + 1e-9) * step, s["min_setpoint"])
            if d.setpoint > hi:
                d.setpoint, stop_hold = hi, True
        self._soft_lim = bool(free and heating and d.soft and d.freq_limited)
        self._x_prev = x_meas
        if run_hold:
            d.reason = "minimale_draaitijd"
        elif stop_hold:
            d.reason = "minimale_stilstand"

        # ---- hard on/off with compressor protection
        sw = inp.switch_state
        if sw is not None:
            if sw != self._last_switch:
                (setattr(self, "_last_on", now) if sw == "on" else setattr(self, "_last_off", now))
                self._last_switch = sw
            off_wanted = (self.summer or (d.coasting and tr >= sp_now + s["waakhond_marge"])) and not d.frost and not d.defrost_hold
            if d.frost and sw == "off":
                d.switch, d.frost_forced = "on", True
            elif off_wanted and sw == "on":
                if self._last_on is None or now - self._last_on >= timedelta(minutes=s["minimum_runtime"]):
                    d.switch = "off"
            elif not off_wanted and sw == "off":
                if self._last_off is None or now - self._last_off >= timedelta(minutes=s["minimum_stilstand"]):
                    d.switch = "on"
        self._finish(d, now)
        return d

    def curve_corr(self, to: float) -> float:
        """Total heating-curve correction (K): the learned trim plus the user's own corrections at -5 / 5 / 15 C."""
        pts = self._manual_pts
        man = 0.0
        if pts:
            if to <= pts[0][0]:
                man = pts[0][1]
            elif to >= pts[-1][0]:
                man = pts[-1][1]
            else:
                for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
                    if x0 <= to <= x1:
                        man = y0 + (y1 - y0) * (to - x0) / (x1 - x0)
                        break
        return self.trim_at(to) + man

    def trim_at(self, to: float) -> float:
        """Learned heating-curve correction (K) for an outdoor temperature: linear between bins, flat outside."""
        if not self.trim:
            return 0.0
        pts = sorted((k * TRIM_BIN, v) for k, v in self.trim.items())
        if to <= pts[0][0]:
            return pts[0][1]
        if to >= pts[-1][0]:
            return pts[-1][1]
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            if x0 <= to <= x1:
                return y0 + (y1 - y0) * (to - x0) / (x1 - x0)
        return 0.0

    def _trim_add(self, to: float, amount: float) -> None:
        """Spread ``amount`` over the two bins around ``to`` (a new bin starts at the current curve value)."""
        pos = to / TRIM_BIN
        lo = math.floor(pos)
        w_hi = pos - lo
        cur = self.trim_at(to)
        for k, w in ((lo, 1.0 - w_hi), (lo + 1, w_hi)):
            if w <= 0.0:
                continue
            v = self.trim.get(k, cur)
            self.trim[k] = _clamp(v + amount * w, TRIM_MIN, TRIM_MAX)

    def _boost_step(self, inp: Inputs, s: dict, now: datetime, tr: float, sp_now: float, x_meas,
                    in_quiet: bool, s_max: float, blocked: bool, floor_gap: float | None = None) -> str | None:
        """Shortfall boost: when the room stays too cold, push the water up at high frequency until the
        target return temperature is reached, then stay at minimum frequency so it does not rise further."""
        deficit = sp_now - tr
        if not inp.boost_enabled or blocked or x_meas is None or not inp.hvac_on:
            self._boost = self._boost_since = self._deficit_since = None
            return None
        # "floor full" is only believed while the room really responds (reaches the target within ~3 h);
        # otherwise the learned floor model is wrong and the floor is not warm enough after all
        rising = self._tr_rate >= max(deficit, 0.0) / 3.0
        trigger = s["boost_tekort"] * (2.0 if in_quiet else 1.0)      # at night only for a clear shortfall
        if self._boost is None:
            self._deficit_since = (self._deficit_since or now) if deficit >= trigger else None
            if (self._deficit_since and now - self._deficit_since >= timedelta(minutes=s["boost_wachttijd"])
                    and (self._boost_next is None or now >= self._boost_next)
                    and not (floor_gap is not None and floor_gap < 0.5 and rising)):   # floor full and room responding
                self._boost, self._boost_since = "boost", now
        elif self._boost == "boost":
            # With a floor sensor and a learned model the target is calculated (the floor is full); the fixed
            # return target is then only a fallback, the pump's maximum water temperature the safety limit.
            reached = ((floor_gap <= 0.0 and rising) or x_meas >= s_max - 0.5) if floor_gap is not None \
                else x_meas >= min(s["boost_retour"], s_max)
            if reached or deficit <= 0.05 or now - self._boost_since >= timedelta(minutes=120):
                self._boost, self._boost_since = "hold", now
        else:   # hold
            # the floor is already warmer than the room needs and the room responds: more heat only overshoots
            # (history: floor 22 for a room target of 20 -> room 21.6 for hours)
            floor_full = floor_gap is not None and floor_gap <= -0.5 and rising
            if deficit <= 0.1 or floor_full or now - self._boost_since >= timedelta(minutes=180):
                self._boost, self._boost_since, self._deficit_since = None, None, None
                self._boost_next = now + timedelta(minutes=s["boost_pauze"])
        return self._boost

    def _frost_check(self, inp, s: dict, now: datetime, d: Decision) -> None:
        """Frost protection: below the outdoor limit (released after 15 min above it) or when the
        return water stays under its limit for 5 min, the pump must keep circulating."""
        if not inp.frost_enabled:
            self._frost_cold, self._frost_safe_since, self._ret_low_since = False, None, None
            self._frost_water = False
            self.frost_reason = None
            return
        if inp.outside is not None and inp.outside < s["vorst_buiten"]:
            self._frost_cold, self._frost_safe_since = True, None
        elif self._frost_cold and inp.outside is not None:
            self._frost_safe_since = self._frost_safe_since or now
            if now - self._frost_safe_since >= timedelta(minutes=15):
                self._frost_cold, self._frost_safe_since = False, None
        if inp.ret is not None and inp.ret < s["vorst_retour"]:
            self._ret_low_since = self._ret_low_since or now
            if now - self._ret_low_since >= timedelta(minutes=5):
                self._frost_water = True
        else:
            self._ret_low_since = None          # the 5 minutes must be continuous: a dip that ended does not count later
            if inp.ret is None or inp.ret >= s["vorst_retour"] + 1.0:
                self._frost_water = False       # released only 1 K above the limit (hysteresis)
        water = self._frost_water
        d.frost = self._frost_cold or water
        self.frost_reason = "water" if water else "buiten" if self._frost_cold else None

    def _diag(self, s: dict, f_known: bool, sun_now: float = 0.0) -> dict:
        p = self.model.params
        return {
            "model_vertrouwen": round(self.model.confidence(), 2),
            "model_geloofwaardig": self.model.plausible(),
            "huis_tijdconstante_u": round(1.0 / p.k, 1),
            "vloer_tijdconstante_u": round(1.0 / p.beta, 1),
            "vloer_opwarmtijd_u": round(1.0 / p.alpha, 2),
            "stooklijn_helling_geleerd": round(p.k / p.gamma, 3),
            "leervensters": self.model.windows_room,
            "model_bias_k_per_u": round(self.model.c_adapt, 3),
            "zon_reductie_k": round(p.sigma * sun_now / p.gamma, 2),
            "avond_bias_k": round(self.tracker.bias, 2),
            "avond_laatste_afwijking": _r(self.tracker.last_error),
            "vloer_geschat": _r(self.f_est),
            "vloer_bron": self._floor_src,
            "tekort_boost": self._boost or "uit", "vloer_aanhouden": self._floor_hold, "stooklijn_correctie": round(self.trim_at(self._to_now), 2) if self._to_now is not None else None, "stooklijn_handmatig": round(self.curve_corr(self._to_now) - self.trim_at(self._to_now), 2) if self._to_now is not None else None, "vloer_tekort": _r(self._floor_gap), "vloer_gemeten": _r(self._f_meas),
            "gemiddelde_buiten_24u": _r(self.summer_mean),
            "tapwater_modus": self.dhw.mode,
            "tapwater_wacht_tot": self.dhw.retry_after.isoformat() if self.dhw.retry_after else None,
            "tapwater_laatste_timeout": self.dhw.last_timeout,
            "geleerde_stooklijn": self._learned_curve(s),
            "vloer_setpoint_tabel": self._floor_table(s),
            "ontdooien": self.defl.summary(),
            "ijsvorming": self.ice.summary(),
            "vorstbeveiliging": self.frost_reason,
            **self._usage_out,
            "ontdooi_kwaliteit": self.coil.summary(),
            "ontdooi_piek": self.coil.last_peak,
            "ontdooi_wachttijd_min": round(self.defl.wait_minutes(s["ontdooi_wachttijd"]), 1),
            "buiten_verschil_unit": self._unit_diff,
            "modulatie_minimaal_verschil": self.mod.floor(),
            "modulatie_frequentie_op_minimum": self.mod.freq_at_floor(),
            **self._freq_table_out(s),
        }

    def _freq_table_out(self, s: dict) -> dict:
        lo, hi = self.mod.f_range(s["pomp_min_freq"], s["pomp_max_freq"])
        rows = self.mod.curve(s["pomp_min_freq"], s["pomp_max_freq"])
        full = {f"{r['verschil']:+.1f}": r["frequentie"] for r in rows}
        reach = next((r["verschil"] for r in rows if hi > 0 and r["frequentie"] >= hi), None)
        return {
            "frequentie_tabel": full or None,
            "frequentie_tabel_bron": {f"{r['verschil']:+.1f}": r["bron"] for r in rows} or None,
            "frequentie_tabel_kw": {f"{r['verschil']:+.1f}": r["vermogen_kw"] for r in rows} or None,
            "pomp_min_frequentie": lo or None,
            "pomp_max_frequentie": hi or None,
            "verschil_voor_max_frequentie": reach,
        }

    def _floor_table(self, s: dict):
        """Per outdoor temperature: the floor (return) temperature that holds the room at the day setpoint and the
        pump setpoint that goes with it (learned floor + curve trim, within the pump limits)."""
        if self.model.confidence() < 0.5 or not self.model.plausible():
            return None
        out = {}
        smax = max(s["max_flow_temp"], s["min_setpoint"] + 1.0)
        rooms = [round(s["setpoint_dag"] + dk, 1) for dk in (-0.4, 0.0, 0.6)]
        for to in (-5, 0, 5, 10, 15):
            row = {}
            for r in rooms:
                eq = self.model.floor_equilibrium(r, to, 0.0)
                raw = eq + self.curve_corr(to)
                sp = _clamp(raw, s["min_setpoint"], smax)
                row[f"{r:.1f}"] = {"vloer": round(eq, 1), "setpoint": round(sp, 1), "berekend": round(raw, 1)}
            main = row[f"{s['setpoint_dag']:.1f}"] if f"{s['setpoint_dag']:.1f}" in row else row[f"{rooms[1]:.1f}"]
            out[str(to)] = {"vloer": main["vloer"], "setpoint": main["setpoint"], "berekend": main["berekend"], "kamer": row}
        return out

    def _learned_curve(self, s: dict):
        """Setpoint the model would use at a few outdoor temperatures (sp=day, no sun)."""
        if self.model.confidence() < 0.5 or not self.model.plausible():
            return None
        out = {}
        for to in (-5, 0, 5, 10, 15):
            out[str(to)] = round(self.model.floor_equilibrium(s["setpoint_dag"], to, 0.0), 1)
        return out

    def _soft_gap(self, s: dict) -> float:
        """Smallest gap (K, setpoint minus return water) at which the compressor keeps running, never closer than 0.5 K
        to the gap that stops it ("pomp_stop_verschil" is that gap plus 1 K)."""
        fl = self.mod.floor()
        return SOFT_GAP if fl is None else max(fl, 1.5 - s["pomp_stop_verschil"])

    def _soft_running(self, raw: float, inp: Inputs, s: dict, now: datetime, e: float,
                      delta_now: float, tr: float, sp_now: float, in_quiet: bool):
        """When little heat is needed, hold the setpoint just above the return temperature.

        The learned floor is the smallest gap that still kept the compressor running; the heat
        pump then modulates down instead of running hard and stopping. A small, occasional probe
        one step below the floor keeps the knowledge up to date.
        """
        if not (inp.modulation_enabled and inp.ret is not None):
            return raw, False
        floor = self.mod.floor()
        low_demand = e <= 0.15 and delta_now <= 0.0 and tr >= sp_now - 0.15
        if floor is None or not low_demand:
            self._probe_until = None
            return raw, False
        gap = floor + s["modulatie_marge"]
        if self._probe_until and now < self._probe_until:
            gap = floor - 0.5
        elif self._probe_until:
            self._probe_until, self._probe_next = None, now + timedelta(hours=2)
        elif (self.mod.needs_probe() and tr >= sp_now + 0.1
              and (self._probe_next is None or now >= self._probe_next)):
            self._probe_until = now + timedelta(minutes=30)
            gap = floor - 0.5
        target = inp.ret + gap
        if target < raw:
            return target, True
        return raw, False

    def _grid_limiter(self, inp: Inputs, s: dict, now: datetime) -> bool:
        """Back off when the house draws too much from the grid (capacity tariff, battery saver).

        Needs the limit to be exceeded for 5 minutes (ignores cooking spikes), blocks for at
        most 45 minutes and then stays released for 15 minutes so comfort cannot suffer.
        """
        limit, imp = s["netimport_limiet"], inp.grid_import_w
        if limit <= 0 or imp is None:
            self._grid_hi_since = self._grid_block_since = None
            return False
        if self._grid_block_since is not None:
            if imp < 0.8 * limit:
                self._grid_block_since = None
            elif now - self._grid_block_since >= timedelta(minutes=45):
                self._grid_block_since = None
                self._grid_lock_until = now + timedelta(minutes=15)
            return self._grid_block_since is not None
        if imp > limit:
            self._grid_hi_since = self._grid_hi_since or now
            if now - self._grid_hi_since >= timedelta(minutes=5) and (
                    self._grid_lock_until is None or now >= self._grid_lock_until):
                self._grid_block_since = now
                return True
        else:
            self._grid_hi_since = None
        return False

    _PLAN_KEYS = ("plan", "plan_reden", "voorspeld_kamer_na_bedtijd", "voorspeld_vloer_bedtijd", "vloer_doel_bedtijd",
                  "voorspeld_kamer_min", "voorspeld_kamer_max", "start_voorverwarmen", "verwacht_buiten",
                  "verwacht_setpoint")

    def _finish(self, d: Decision, now: datetime) -> None:
        if "plan" in d.diag:        # a full cycle: remember the plan values for cycles that stop early
            self._plan_diag = {k: d.diag[k] for k in self._PLAN_KEYS if k in d.diag}
        elif self._plan_diag:       # defrost / tapwater / ...: keep showing the last known plan instead of "unknown"
            for k, v in self._plan_diag.items():
                d.diag.setdefault(k, v)
        if d.shadow:  # "schaduwmodus": everything is calculated and visible, nothing is sent
            d.switch = None
            d.frost_forced = False
            d.dhw_request = None
        self._last = d


def _day_cop(day: dict):
    return round(day["th"] / day["el"], 2) if day["el"] > 0.5 else None


def _r(v, n=2):
    return None if v is None else round(v, n)
