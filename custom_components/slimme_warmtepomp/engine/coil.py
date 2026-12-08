"""Defrost quality from the heat pump's own coil (evaporator) temperature.

The coil temperature (e.g. the Tuya datapoint 'pg_temp') jumps by tens of kelvin during a defrost.
That makes it a faster and more reliable defrost detector than the water temperatures, and its
peak tells whether the defrost actually melted the ice:

  * healthy defrost  : coil peaks at 25-45 degC
  * ineffective      : coil peaks at 0-12 degC; ice stays and builds up cycle after cycle

Observed on a real installation: with a too short defrost time and too low end temperature
every defrost peaked at 0.6-3 degC and the unit iced up within hours. The reference is learned
(`peak_ref`), the absolute floor is WEAK_PEAK.

A coil jump alone is not a defrost. When the compressor stops, the coil warms to the air temperature, and a
fan speed change moves it by several K as well (history 4-8 Dec 2026: 7 "weak defrosts" of 4.5-9.6 degC, none of
them real, the alarm stayed on for days). A real defrost reverses the pump, so the supply water drops far
below the return (-5 to -10 K in 76 of 76 cases; a normal stop stays within -0.3 K). A jump therefore only
counts when the water confirms it (`note_water`) or the coil gets hot (>= WEAK_PEAK). Without water
temperatures the coil alone decides, as before.
"""
from __future__ import annotations

from collections import deque
from datetime import datetime, timedelta

RISE_K = 6.0            # coil rise within RISE_S that marks the start of a defrost
RISE_S = 150            # the integration samples every 2 minutes: a rise must also be seen across two samples
EVENT_MIN = 5.0         # minutes after the start in which the peak is taken
PRE_MIN = 12.0          # minutes before the start in which the minimum (ice load) is taken
WEAK_PEAK = 15.0        # absolute: below this a defrost has not melted the ice
COLD_PRE = -12.0        # coil colder than this right before a defrost = heavily iced
WATER_DROP = 1.0        # K: supply this far below the return = the pump runs in reverse (a real defrost)
WATER_WINDOW = timedelta(minutes=4)   # the water must have shown it this long before the coil jump, or during it
STREAK_TTL = timedelta(hours=6)       # a series of weak defrosts older than this no longer counts


class CoilTracker:
    def __init__(self) -> None:
        self._hist: deque = deque()
        self._start: datetime | None = None
        self._peak: float | None = None
        self._pre: float | None = None
        self._cool_until: datetime | None = None
        self.peak_ref: float | None = None
        self.last_peak: float | None = None
        self.last_pre: float | None = None
        self.last_start: datetime | None = None
        self.weak_streak = 0
        self.last_weak: datetime | None = None   # start of the last weak defrost (the streak expires after STREAK_TTL)
        self.n = 0
        self.ignored = 0                         # coil jumps that were no defrost (since the last restart)
        self._water_known = False
        self._water_last: datetime | None = None

    # ---------------------------------------------------------------- update
    def note_water(self, now: datetime, drop: bool | None) -> None:
        """Tell the tracker once per cycle whether the supply water is far below the return (``None`` = unknown)."""
        self._water_known = drop is not None
        if drop:
            self._water_last = now

    def _confirmed(self) -> bool:
        """The coil jump in progress is a defrost: the coil gets hot, or the water reversed too."""
        if self._peak is not None and self._peak >= WEAK_PEAK:
            return True
        if not self._water_known:
            return True
        return (self._water_last is not None and self._start is not None
                and self._water_last >= self._start - WATER_WINDOW)

    def update(self, now: datetime, coil: float | None, heating: bool) -> bool:
        """Feed one sample; returns True while a defrost is in progress according to the coil."""
        if self.weak_streak and (self.last_weak is None or now - self.last_weak > STREAK_TTL):
            self.weak_streak = 0     # old (or unknown age: stored by an earlier version) series: start again
        if coil is None:
            return False
        self._hist.append((now, coil))
        while self._hist and now - self._hist[0][0] > timedelta(minutes=PRE_MIN + 4):
            self._hist.popleft()

        if self._start is None:
            if heating and (self._cool_until is None or now >= self._cool_until):
                old = [c for t, c in self._hist if timedelta(seconds=20) <= now - t <= timedelta(seconds=RISE_S)]
                if old and coil - min(old) >= RISE_K:
                    self._start, self._peak = now, coil
                    before = [c for t, c in self._hist if now - t >= timedelta(seconds=RISE_S)
                              and now - t <= timedelta(minutes=PRE_MIN + 2)]
                    self._pre = min(before) if before else None
            return self._start is not None and self._confirmed()

        self._peak = max(self._peak, coil)
        if now - self._start >= timedelta(minutes=EVENT_MIN):
            self._finish(now)
            return False
        # the defrost is over when the coil falls well off its peak again
        return self._confirmed() and not (self._peak - coil >= 8.0 and now - self._start >= timedelta(minutes=1))

    def _finish(self, now: datetime) -> None:
        peak = self._peak
        if not self._confirmed():     # compressor stop or fan speed: no defrost, so no ice signal and no defrost count
            self.ignored += 1
            self._start = self._peak = self._pre = None
            self._cool_until = now + timedelta(minutes=5)
            return
        weak = peak < WEAK_PEAK or (self.peak_ref is not None and self.n >= 3 and peak < 0.5 * self.peak_ref)
        self.last_peak, self.last_pre, self.last_start = peak, self._pre, self._start
        self.n += 1
        if weak:
            self.weak_streak += 1
            self.last_weak = self._start
        else:
            self.weak_streak = 0
            self.peak_ref = peak if self.peak_ref is None else self.peak_ref + 0.2 * (peak - self.peak_ref)
        self._start = self._peak = self._pre = None
        self._cool_until = now + timedelta(minutes=10)

    # ---------------------------------------------------------------- read-out
    @property
    def cold(self) -> bool:
        return self.last_pre is not None and self.last_pre < COLD_PRE

    def summary(self) -> dict:
        r = lambda x: None if x is None else round(x, 1)
        return {"laatste_piek": r(self.last_peak), "voor_ontdooien_min": r(self.last_pre),
                "referentie_piek": r(self.peak_ref), "zwakke_reeks": self.weak_streak, "aantal": self.n,
                "genegeerd": self.ignored}

    def to_dict(self) -> dict:
        return {"peak_ref": self.peak_ref, "n": self.n, "weak": self.weak_streak,
                "last_peak": self.last_peak, "last_pre": self.last_pre,
                "last_weak": self.last_weak.isoformat() if self.last_weak else None}

    def from_dict(self, d: dict) -> None:
        d = d or {}
        self.peak_ref, self.n = d.get("peak_ref"), int(d.get("n", 0))
        self.weak_streak = int(d.get("weak", 0))
        self.last_peak, self.last_pre = d.get("last_peak"), d.get("last_pre")
        try:
            lw = datetime.fromisoformat(d["last_weak"]) if d.get("last_weak") else None
        except (TypeError, ValueError):
            lw = None
        self.last_weak = lw if lw is not None and lw.tzinfo is not None else None
