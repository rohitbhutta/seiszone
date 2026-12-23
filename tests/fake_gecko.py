"""A pretend Kelunji Gecko behind a USR-W610 in TCP Server mode: it waits on its own address and port
until somebody calls (core/gecko.py GeckoLink, core/probe.py). It behaves like the captured recorder
(tests/data/gecko_native_capture.bin): it greets after the hub's hello, says its station name, answers
the question for its site name, sends after `sampling 1`, and sends again what was not acknowledged.

Several of them can use the SAME port, each with its own address (127.0.0.2, 127.0.0.3 ...), like
real ones on a network."""

import asyncio
import threading
import time

import numpy as np

from seiszone.core import gecko, mseed

HELD = 6            # seconds of data it holds when it starts ("could not be sent before")


class FakeGecko:
    """answer: "gecko" (a recorder), "silent" (the W610 accepts, the recorder says nothing), "noise" (a
    wrong serial speed: unreadable bytes without a pause) or "hub" (a program that receives Geckos). name: what its records are called, (net, sta, loc)."""

    def __init__(self, serial=0x02000143, name=("SS", "SMR03", "00"), sitename="Tank Hill", host="127.0.0.1",
                 port=0, channels=("HNZ", "HNN", "HNE"), rate=100, answer="gecko", records=True):
        self.serial, self.name, self.sitename, self.host = serial, name, sitename, host
        self.channels, self.rate, self.answer, self.records = channels, rate, answer, records
        self.connections = 0            # how often it was called
        self.commands = []              # texts it was sent
        self.frames = []                # types of all frames it was sent
        self.waiting = {}               # number -> (channel, record bytes) not acknowledged yet
        self.made = 0                   # records measured so far
        self.start = int(time.time()) - HELD - 1
        self._writers = set()
        self._next = self.start
        self._loop = asyncio.new_event_loop()
        ready = threading.Event()
        self.port = port
        self.error = None

        async def main():
            try:
                self._server = await asyncio.start_server(self._client, host, port)
                self.port = self._server.sockets[0].getsockname()[1]
            except OSError as e:
                self.error = e
                return
            finally:
                ready.set()
            self._stop = asyncio.Event()
            await self._stop.wait()
            for w in list(self._writers):
                w.transport.abort()
            self._server.close()
            others = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
            for t in others:
                t.cancel()
            await asyncio.gather(*others, return_exceptions=True)

        self._thread = threading.Thread(target=lambda: self._loop.run_until_complete(main()), daemon=True)
        self._thread.start()
        ready.wait(10)
        if self.error:
            raise self.error

    @property
    def address(self):
        return f"{self.host}:{self.port}"

    def drop(self):
        """The line breaks (it can be called again at once)."""
        self._loop.call_soon_threadsafe(lambda: [w.transport.abort() for w in list(self._writers)])

    def close(self):
        if self._thread.is_alive():
            self._loop.call_soon_threadsafe(self._stop.set)
            self._thread.join(10)

    def _measure(self):
        """Every full second until now becomes one record per channel."""
        net, sta, loc = self.name
        while self._next + 1 <= time.time():
            for k, cha in enumerate(self.channels):
                n = np.arange(self.rate) + self._next % 1000
                for rec in mseed.encode_records(net, sta, loc, cha, self.rate, float(self._next), n * (k + 1)):
                    self.waiting[self.made] = (cha, rec.raw)
                    self.made += 1
            self._next += 1

    async def _client(self, reader, writer):
        self.connections += 1
        self._writers.add(writer)
        parser, sent, seq, sampling = gecko.FrameParser(), {}, 0, False
        done = set()

        def say(ftype, payload=b""):
            nonlocal seq
            writer.write(gecko.make_frame(ftype, gecko.HUB_ID, seq, payload, src=self.serial))
            seq = (seq + 1) & 0xFF

        try:
            if self.answer == "hub":
                writer.write(gecko.make_frame(gecko.T_HUB_HELLO, 0))
            while True:
                if self.answer == "noise":
                    writer.write(bytes(range(7, 250)) * 40)
                    await writer.drain()
                    await asyncio.sleep(0)
                    if reader.at_eof():
                        return
                    continue
                try:
                    data = await asyncio.wait_for(reader.read(65536), 0.05)
                    if not data:
                        return
                except TimeoutError:
                    data = b""
                for ftype, _src, _dst, n, payload in parser.feed(data):
                    self.frames.append(ftype)
                    if self.answer != "gecko":
                        continue
                    if ftype == gecko.T_HUB_HELLO:
                        say(gecko.T_HELLO)
                        say(gecko.T_TEXT, "station_name={0}.{2}.{1}".format(*self.name).encode())
                    elif ftype == gecko.T_TEXT:
                        self.commands.append(payload.decode())
                        sampling = sampling or payload == b"sampling 1"
                        if payload == b'? "sitename"':
                            say(gecko.T_TEXT, f'"sitename"="{self.sitename}"'.encode())
                    elif ftype == gecko.T_ACK:
                        last = sent.get(n)
                        for k in [k for k in self.waiting if last is not None and k <= last and k in done]:
                            del self.waiting[k]
                if sampling and self.records:
                    self._measure()
                    for k, (_cha, raw) in list(self.waiting.items()):
                        if k not in done:
                            done.add(k)
                            sent[seq] = k
                            say(gecko.T_MSEED, raw)
                await writer.drain()
        except (ConnectionError, OSError):
            pass
        finally:
            self._writers.discard(writer)
            writer.close()


def several(n, port=0, **kw):
    """n Geckos on the same port, each with its own address, serial number and station name."""
    out = []
    for i in range(n):
        g = FakeGecko(serial=0x02000200 + i, host=f"127.0.0.{2 + i}", port=port,
                      **{"name": ("SS", f"GK{i + 1:02d}", "00"), "sitename": f"Site {i + 1}", **kw})
        port = g.port
        out.append(g)
    return out
