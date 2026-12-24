"""Spans: which time of a channel this PC holds, as merged [start, end) intervals (UTC epoch s).

The DataHub keeps one per channel for the last day (hub.holes, hub.coverage). The backfill asks it
what is missing, so it fetches exactly that - also after a restart (saved with the viewers' history) - and
data from an instrument's memory card are cut to the missing samples: never a sample twice.
"""

import bisect

MAX_SPANS = 2000         # pieces kept per channel (a very broken link: the oldest go first)


class Spans:
    __slots__ = ("a", "b")

    def __init__(self):
        self.a = []      # starts, ascending
        self.b = []      # ends (b[i] < a[i + 1])

    def list(self):
        return list(zip(self.a, self.b))

    @classmethod
    def load(cls, pairs):
        s = cls()
        for a, b in pairs or ():
            s.add(float(a), float(b), 0.0)
        return s

    def add(self, start, end, tol):
        """[start, end) is held. Pieces closer than tol s (half a sample) are one piece."""
        if end <= start:
            return
        a, b = self.a, self.b
        if b and a[-1] <= start <= b[-1] + tol:              # the normal case: it goes on
            if end > b[-1]:
                b[-1] = end
            return
        i = bisect.bisect_left(b, start - tol)               # the first piece that touches it
        j = bisect.bisect_right(a, end + tol, i)             # after the last one
        if i < j:
            start, end = min(start, a[i]), max(end, b[j - 1])
        a[i:j], b[i:j] = [start], [end]
        if len(a) > MAX_SPANS:
            del a[:len(a) - MAX_SPANS], b[:len(b) - MAX_SPANS]

    def drop_before(self, t):
        """Forget what lies before t."""
        i = bisect.bisect_right(self.b, t)
        if i:
            del self.a[:i], self.b[:i]
        if self.a and self.a[0] < t:
            self.a[0] = t

    def holes(self, t0, t1, shortest):
        """[(from, to)] of [t0, t1) that is not held, without holes shorter than `shortest` s."""
        out, at = [], t0
        for k in range(bisect.bisect_right(self.b, t0), len(self.a)):
            if self.a[k] >= t1:
                break
            if self.a[k] - at >= shortest:
                out.append((at, self.a[k]))
            at = max(at, self.b[k])
        if t1 - at >= shortest:
            out.append((at, t1))
        return out


def joined(pieces, most):
    """[[from, to]] (ascending) with the nearest ones made one, until there are at most `most`."""
    out = [list(p) for p in pieces]
    while len(out) > most:
        i = min(range(1, len(out)), key=lambda k: out[k][0] - out[k - 1][1])
        out[i - 1][1] = out.pop(i)[1]
    return out


def common(one, two):
    """What two ascending lists of [from, to) pairs have in common."""
    out, i, j = [], 0, 0
    while i < len(one) and j < len(two):
        a, b = max(one[i][0], two[j][0]), min(one[i][1], two[j][1])
        if b > a:
            out.append((a, b))
        if one[i][1] < two[j][1]:
            i += 1
        else:
            j += 1
    return out
