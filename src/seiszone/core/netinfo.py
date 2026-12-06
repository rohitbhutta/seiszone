"""This PC's network: its IPv4 addresses with their masks, its routers (default gateways), and
what is wrong with an address typed as "another computer" (core/gcf_server, core/gcf_receiver,
the Data server window).

  * local_networks()   [(ip, mask)] of the adapters that are up (no loopback, no 169.254.x.x)
  * local_addresses()  this PC's IPv4 addresses, the one with the default route first
  * gateways()         the routers of this PC's default routes (e.g. 192.168.1.1)
  * broadcasts()       255.255.255.255 and the broadcast address of every local network
  * address_problem(ip, allow_broadcast)  a sentence for the user, or None when the address
                       can be another computer

Windows: iphlpapi (GetIpAddrTable, GetIpForwardTable) through ctypes, read only, no extra
package. Elsewhere, and if those fail: the host name's addresses (mask 255.255.255.0 assumed)
and no gateway. Nothing is sent: the default-route address is found with a UDP socket that is
connected but never used.

Why: on 2026-12-06 the user's PC sent all data to 192.168.1.1 - its Wi-Fi router, not the other
PC - so nothing arrived and nothing said why.

  * udp_socket(bind, port, broadcast)  a bound, non-blocking UDP socket for
                       loop.create_datagram_endpoint(sock=...), with Windows' "connection reset"
                       report switched off (SIO_UDP_CONNRESET / SIO_UDP_NETRESET): a datagram sent
                       to a port where nothing listens makes Windows report WSAECONNRESET on the
                       next receive, and Python's proactor loop then stops reading that socket
                       for good (found 2026-12-06: a GCF server or receiver went deaf after one
                       datagram to a PC whose port was closed).
"""

import ctypes
import ipaddress
import logging
import socket
import struct
import sys

log = logging.getLogger("seiszone")

ERROR_INSUFFICIENT_BUFFER = 122


def _dword_ip(v):
    """An IPv4 address held as a DWORD in network byte order."""
    return socket.inet_ntoa(struct.pack("<I", v & 0xFFFFFFFF))


def _usable(ip):
    try:
        a = ipaddress.IPv4Address(ip)
    except ValueError:
        return False
    return not (a.is_loopback or a.is_link_local or a.is_unspecified or a.is_multicast)


def _win_table(fn_name, row_type):
    """Rows of an iphlpapi table (GetIpAddrTable / GetIpForwardTable), or None."""
    if sys.platform != "win32":
        return None
    try:
        fn = getattr(ctypes.windll.iphlpapi, fn_name)
    except (AttributeError, OSError):
        return None
    size = ctypes.c_ulong(0)
    fn(None, ctypes.byref(size), False)
    for _ in range(3):
        buf = ctypes.create_string_buffer(size.value or 4)
        rc = fn(buf, ctypes.byref(size), False)
        if rc == ERROR_INSUFFICIENT_BUFFER:
            continue
        if rc != 0:
            return None
        n = struct.unpack_from("<I", buf, 0)[0]
        width = ctypes.sizeof(row_type)
        return [row_type.from_buffer_copy(buf.raw[4 + i * width:4 + (i + 1) * width]) for i in range(n)]
    return None


class _AddrRow(ctypes.Structure):      # MIB_IPADDRROW
    _fields_ = [("addr", ctypes.c_ulong), ("index", ctypes.c_ulong), ("mask", ctypes.c_ulong),
                ("bcast", ctypes.c_ulong), ("reasm", ctypes.c_ulong), ("unused", ctypes.c_ushort),
                ("type", ctypes.c_ushort)]


class _RouteRow(ctypes.Structure):     # MIB_IPFORWARDROW
    _fields_ = [("dest", ctypes.c_ulong), ("mask", ctypes.c_ulong), ("policy", ctypes.c_ulong),
                ("next_hop", ctypes.c_ulong), ("if_index", ctypes.c_ulong), ("type", ctypes.c_ulong),
                ("proto", ctypes.c_ulong), ("age", ctypes.c_ulong), ("next_hop_as", ctypes.c_ulong),
                ("metric1", ctypes.c_ulong), ("metric2", ctypes.c_ulong), ("metric3", ctypes.c_ulong),
                ("metric4", ctypes.c_ulong), ("metric5", ctypes.c_ulong)]


def _primary():
    """The address of the adapter with the default route (no packet is sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("198.51.100.1", 9))      # a documentation address: only the route is looked up
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


def _adapters():
    """[(ip, mask, interface index)] from Windows, or []."""
    out = []
    for r in _win_table("GetIpAddrTable", _AddrRow) or []:
        ip, mask = _dword_ip(r.addr), _dword_ip(r.mask)
        if _usable(ip) and all(ip != x[0] for x in out):
            out.append((ip, mask, int(r.index)))
    return out


def _default_routes():
    """[(router, interface index, metric)] of the default routes (0.0.0.0/0)."""
    out = []
    for r in _win_table("GetIpForwardTable", _RouteRow) or []:
        if r.dest == 0 and r.mask == 0:
            out.append((_dword_ip(r.next_hop), int(r.if_index), int(r.metric1)))
    return out


def local_networks():
    """[(ip, mask)] of this PC's IPv4 adapters (loopback and 169.254.x.x left out)."""
    out = [(ip, mask) for ip, mask, _i in _adapters()]
    if not out:
        try:
            names = socket.gethostbyname_ex(socket.gethostname())[2]
        except OSError:
            names = []
        for ip in names + [_primary() or ""]:
            if _usable(ip) and (ip, "255.255.255.0") not in out:
                out.append((ip, "255.255.255.0"))
    return out


def local_addresses():
    """This PC's IPv4 addresses, those of the adapter with the default route to a router (the
    local network: Wi-Fi or Ethernet) first, a VPN's after them."""
    adapters = _adapters()
    if adapters:
        metric = {}
        for _gw, index, m in _default_routes():
            metric[index] = min(m, metric.get(index, m))
        order = sorted(range(len(adapters)),
                       key=lambda k: (adapters[k][2] not in metric, metric.get(adapters[k][2], 0), k))
        return [adapters[k][0] for k in order]
    ips = [ip for ip, _m in local_networks()]
    first = _primary()
    if first and _usable(first):
        ips = [first] + [ip for ip in ips if ip != first]
    return list(dict.fromkeys(ips))


def gateways():
    """The routers of this PC's default routes (0.0.0.0/0)."""
    out = []
    for ip, _index, _m in _default_routes():
        if _usable(ip) and ip not in out:
            out.append(ip)
    return out


def broadcasts():
    """255.255.255.255 and the broadcast address of each local network (a router does not pass
    the first to other networks; the others reach every computer of that network)."""
    out = ["255.255.255.255"]
    for ip, mask in local_networks():
        try:
            net = ipaddress.IPv4Network(f"{ip}/{mask}", strict=False)
        except ValueError:
            continue
        if net.prefixlen < 31 and str(net.broadcast_address) not in out:
            out.append(str(net.broadcast_address))
    return out


def address_problem(ip, allow_broadcast=True, nets=None, routers=None):
    """Why `ip` cannot be another computer that runs SeismoVerse, as a sentence for the user, or
    None. nets / routers: local_networks() / gateways() (looked up when None)."""
    try:
        a = ipaddress.IPv4Address(str(ip).strip())
    except ValueError:
        return f"{ip} is not an IP address: type it like 192.168.1.20."
    nets = local_networks() if nets is None else nets
    routers = gateways() if routers is None else routers
    if a.is_loopback or str(a) in [n[0] for n in nets]:
        return f"{a} is this PC. Type the other computer's address: it is shown on that PC in Data server > Receive."
    if a.is_unspecified or a.is_multicast:
        return f"{a} is not the address of a computer."
    if str(a) in routers:
        return (f"{a} is this PC's router (its default gateway), not a computer - data sent there are lost. "
                "Type the other PC's address: it is shown on that PC in Data server > Receive, or click "
                "\"Find SeismoVerse PCs\".")
    if str(a) == "255.255.255.255":
        return None if allow_broadcast else "255.255.255.255 sends to everybody: type one computer's address."
    for ip_, mask in nets:
        try:
            net = ipaddress.IPv4Network(f"{ip_}/{mask}", strict=False)
        except ValueError:
            continue
        if net.prefixlen >= 31 or a not in net:
            continue
        if a == net.network_address:
            return f"{a} is the address of the network {net}, not of a computer."
        if a == net.broadcast_address and not allow_broadcast:
            return f"{a} sends to every computer of {net}: type one computer's address."
    return None


SIO_UDP_CONNRESET = 0x9800000C
SIO_UDP_NETRESET = 0x9800000F
_wsaioctl = None


def no_connreset(sock):
    """Windows: ICMP "port unreachable" / "TTL expired" no longer reset the UDP socket. True when
    switched off (False elsewhere, or if Windows refused)."""
    global _wsaioctl
    if sys.platform != "win32":
        return False
    try:
        if _wsaioctl is None:
            from ctypes import wintypes
            fn = ctypes.windll.ws2_32.WSAIoctl
            fn.argtypes = [ctypes.c_size_t, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                           wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p, ctypes.c_void_p]
            fn.restype = ctypes.c_int
            _wsaioctl = fn
        flag = ctypes.c_int(0)
        done = ctypes.c_ulong(0)
        ok = True
        for code in (SIO_UDP_CONNRESET, SIO_UDP_NETRESET):
            if _wsaioctl(sock.fileno(), code, ctypes.byref(flag), ctypes.sizeof(flag), None, 0,
                         ctypes.byref(done), None, None) != 0:
                ok = False
        return ok
    except Exception:  # noqa: BLE001 - the socket still works, only less robustly
        log.debug("SIO_UDP_CONNRESET could not be switched off", exc_info=True)
        return False


def udp_socket(bind, port, broadcast=False):
    """A bound, non-blocking IPv4 UDP socket for create_datagram_endpoint(sock=...): sending to a
    closed port never stops it from receiving (no_connreset). OSError as from bind()."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        if broadcast:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        no_connreset(s)
        s.bind((bind, int(port)))
        s.setblocking(False)
    except BaseException:
        s.close()
        raise
    return s
