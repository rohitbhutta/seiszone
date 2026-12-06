"""Recording at a custom sample rate (2.7.0, Recordings > New recording > Sample rates > Custom):
a channel is low-pass filtered and resampled DOWN to the chosen rate, never up - a rate above
the instrument's is refused (the dialog shows it in red, core/recorder.py records such a channel
at its own rate).

Resampler: one contiguous run of samples of one channel, fed record by record (streaming).
Output sample k is at time k / rate_out (UTC epoch), so the samples of every channel, file and
restart fall on the same clean grid (50 sps: .00, .02, .04 ... s). Each output sample is

    y(t) = sum_i x_i h(t - t_i) / sum_i h(t - t_i)

with h a Blackman-windowed sinc low-pass: corner CUTOFF x the new Nyquist frequency (90 %), and
ZEROS zero crossings on each side (kernel half-width 17.8 / rate_out s: 0.36 s at 50 sps).
Dividing by the sum of the weights keeps the level (DC gain 1) also at the ends of a run, where
only one side of the kernel has samples. An output sample is made once the input reaches
half a kernel past it, so a live channel is written a fraction of a second later than its
records arrive; finish() makes the rest at the end of a run (a gap, a stop).

Any ratio works (250 -> 100 sps as well as 200 -> 50 sps): the kernel is evaluated at the exact
time of each output sample, not by keeping every n-th sample. Samples are counts (int32 after
rounding), like the instrument's.
"""

import math

import numpy as np

CUTOFF = 0.9             # low-pass corner as a fraction of the new Nyquist frequency (rate_out / 2)
ZEROS = 16               # zero crossings of the sinc on each side of the kernel
CHUNK_TAPS = 2_000_000   # products computed at once (memory bound for a long first run)
PHASES = 10000           # positions between two input samples the weights are computed for (1e-4 sample)
MAX_RATE_IN = 5000.0     # sps: faster input is not resampled (a damaged record could claim any rate)
MAX_TAPS = 400_001       # kernel length at most (200 -> 1 sps needs 7 113)
CACHE_VALUES = 8_000_000  # kernel values kept for the phases (64 MB at most)
EPS = 1e-6


def half_width(rate_out):
    """Seconds the kernel reaches on each side of an output sample."""
    return ZEROS / (CUTOFF * float(rate_out))


def _window(r):
    """Blackman window on |r| <= 1 (0 outside)."""
    w = 0.42 + 0.5 * np.cos(np.pi * r) + 0.08 * np.cos(2 * np.pi * r)
    return np.where(np.abs(r) <= 1.0, w, 0.0)


class Resampler:
    """Streaming resampler of one contiguous run of samples from rate_in down to rate_out."""

    def __init__(self, rate_in, rate_out, t0):
        self.rate_in = float(rate_in)
        self.rate_out = float(rate_out)
        if not 0 < self.rate_out <= self.rate_in * (1 + EPS):
            raise ValueError(f"cannot resample {rate_in:g} sps to {rate_out:g} sps (only down)")
        if not self.rate_in <= MAX_RATE_IN:
            raise ValueError(f"{rate_in:g} sps is above {MAX_RATE_IN:g} sps: not resampled")
        if 2 * int(math.ceil(half_width(self.rate_out) * self.rate_in)) + 3 > MAX_TAPS:
            raise ValueError(f"{rate_in:g} -> {rate_out:g} sps needs too long a filter: not resampled")
        self.fc = CUTOFF * self.rate_out / 2.0          # corner (Hz)
        self.half = half_width(self.rate_out)          # s
        self.base = float(t0)                          # time of the run's first sample
        self.dropped = 0                               # input samples no longer needed (x starts after them)
        self.x = np.empty(0, dtype=np.float64)
        self.k = math.ceil(self.base * self.rate_out - EPS)   # next output sample (index on the grid)
        self.fed = 0                                   # input samples fed
        w = int(math.ceil(self.half * self.rate_in)) + 1
        self._offs = np.arange(-w, w + 1)              # input samples around an output sample
        self._rows = {}                                # phase -> kernel weights (PHASES steps per sample)

    def _weights(self, phase):
        """Kernel rows for output samples at fractional input positions phase / PHASES."""
        uniq, inv = np.unique(phase, return_inverse=True)
        rows = []
        for p in uniq.tolist():
            row = self._rows.get(p)
            if row is None:
                if (len(self._rows) + 1) * self._offs.size > CACHE_VALUES:
                    self._rows.clear()
                tau = (p / PHASES - self._offs) / self.rate_in               # s from each input sample
                row = self._rows[p] = np.sinc(2.0 * self.fc * tau) * _window(tau / self.half)
            rows.append(row)
        return np.stack(rows)[inv.reshape(-1)]

    @property
    def t0(self):
        """Time of x[0] (counted in samples from the start: no rounding builds up over days)."""
        return self.base + self.dropped / self.rate_in

    @property
    def next_in(self):
        """Time the next input sample of this run is expected."""
        return self.base + (self.dropped + len(self.x)) / self.rate_in

    def feed(self, samples):
        """Add the next samples of the run; returns (k, y): the output samples now complete,
        sample j at time (k + j) / rate_out (y may be empty)."""
        s = np.asarray(samples, dtype=np.float64)
        if s.size:
            self.x = np.concatenate([self.x, s]) if self.x.size else s.copy()
            self.fed += s.size
        return self._make(final=False)

    def finish(self):
        """The output samples of the run up to where its next input sample would be (the run
        ends): a run that goes on later in a new Resampler starts exactly at the next grid
        sample, so none is lost or made twice where they meet."""
        return self._make(final=True)

    def _make(self, final):
        n = self.x.size
        if not n:
            return self.k, np.empty(0)
        t0 = self.t0
        last = t0 + (n - 1) / self.rate_in
        if final:     # every grid sample before the time of the next input sample
            k_end = math.ceil(self.next_in * self.rate_out - EPS) - 1
        else:
            k_end = math.floor((last - self.half) * self.rate_out + EPS)
        if k_end < self.k:
            return self.k, np.empty(0)
        ks = np.arange(self.k, k_end + 1, dtype=np.float64)
        offs = self._offs
        step = max(1, CHUNK_TAPS // offs.size)
        out = np.empty(ks.size)
        for a in range(0, ks.size, step):
            u = (ks[a:a + step] / self.rate_out - t0) * self.rate_in        # fractional input index
            base = np.floor(u)
            # the weights depend only on where the output falls between two input samples: on a
            # fixed grid that is a handful of phases (200 -> 50 sps: one), each computed once
            phase = np.rint((u - base) * PHASES).astype(np.int64)
            h = self._weights(phase)
            idx = base.astype(np.int64)[:, None] + offs[None, :]
            if idx[0, 0] < 0 or idx[-1, -1] >= n:                           # an end of the run
                ok = (idx >= 0) & (idx < n)
                h = np.where(ok, h, 0.0)
                idx = np.clip(idx, 0, n - 1)
            vals = self.x[idx]
            den = h.sum(axis=1)
            den[den == 0] = 1.0
            out[a:a + step] = np.einsum("ij,ij->i", vals, h) / den
        k0 = self.k
        self.k = k_end + 1
        # the input still needed: from half a kernel before the next output sample
        keep = int(math.floor((self.k / self.rate_out - self.half - t0) * self.rate_in)) - 1
        if keep > 0:
            keep = min(keep, n)
            self.x = self.x[keep:]
            self.dropped += keep
        return k0, out


def to_counts(y):
    """Resampled values as int32 counts (rounded, clipped to the int32 range)."""
    return np.clip(np.rint(np.asarray(y, dtype=np.float64)), -2147483648, 2147483647).astype(np.int64)
