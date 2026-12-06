"""2.7.0: core/resample.py - the custom sample rate of a recording: low-pass filtered, never
aliased, samples on the clock grid, any ratio, fed record by record."""

import numpy as np
import pytest

from seiszone.core.resample import Resampler, half_width, to_counts

T0 = 1796590000.0037


def run(rate_in, rate_out, x, t0=T0, chunk=437):
    r = Resampler(rate_in, rate_out, t0)
    ks, ys = [], []
    for a in range(0, len(x), chunk):
        k, y = r.feed(x[a:a + chunk])
        if len(y):
            ks.append(k)
            ys.append(y)
    k, y = r.finish()
    if len(y):
        ks.append(k)
        ys.append(y)
    for (k1, y1), k2 in zip(zip(ks, ys), ks[1:]):
        assert k1 + len(y1) == k2                      # fed in pieces: one contiguous output
    return ks[0], np.concatenate(ys)


@pytest.mark.parametrize("rate_in,rate_out", [(200, 50), (250, 100), (100, 20), (200, 1), (100, 100), (50, 40)])
def test_resampled_signal_keeps_what_fits_and_loses_what_would_alias(rate_in, rate_out):
    n = rate_in * 120
    t = T0 + np.arange(n) / rate_in
    f = min(1.0, rate_out / 10)                        # well inside the new band
    alias = 0.75 * rate_in / 2 if rate_in > rate_out * 1.3 else None
    x = 1000 * np.sin(2 * np.pi * f * t) + 200
    if alias:
        x = x + 400 * np.sin(2 * np.pi * alias * t)    # above the new Nyquist frequency
    k, y = run(rate_in, rate_out, x)
    tt = np.arange(k, k + y.size) / rate_out
    assert abs(tt[0] - T0) < 1 / rate_out + 1e-9 and tt[0] >= T0 - 1e-6
    assert abs(y.size - 120 * rate_out) <= 1
    edge = int(half_width(rate_out) * rate_out) + 2
    inner = slice(edge, -edge)
    assert np.abs(y[inner] - (1000 * np.sin(2 * np.pi * f * tt[inner]) + 200)).max() < 5


def test_only_down_and_nothing_absurd():
    with pytest.raises(ValueError):
        Resampler(50, 100, T0)
    with pytest.raises(ValueError):                      # a damaged record could claim any rate
        Resampler(1e6, 1, T0)
    with pytest.raises(ValueError):                      # a filter far too long
        Resampler(5000, 0.01, T0)
    r = Resampler(5000, 1, T0)
    k, y = r.feed(np.zeros(5000 * 40))
    assert len(r._rows) * r._offs.size <= 8_000_000


def test_counts():
    assert to_counts([1.4, -1.6, 3e10]).tolist() == [1, -2, 2147483647]
