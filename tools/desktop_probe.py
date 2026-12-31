"""Bounded RustDesk greeting checks for authorized NingBridge peers. No login."""
import ipaddress
import socket
import time

from check_mac import require

PORT = 21118
LIMIT = 512


def addresses(config):
    """The current provisioning tools assign 11/12/13 within the private /24."""
    local = ipaddress.IPv4Interface(config['ipv4'])
    net = local.network
    require(net.prefixlen == 24 and local.ip == net[12],
            'Different address plan. Check assignments before probing.')
    return {name: str(net[i]) for name, i in [('Windows', 11), ('Mac', 12), ('Android', 13)]}


def frame_size(data):
    if not data:
        return None
    width = 1 + (data[0] & 3)
    if len(data) < width:
        return None
    size = int.from_bytes(data[:width], 'little') >> 2
    require(0 < size <= LIMIT - width, 'Unexpected frame size')
    return width, width + size


def is_greeting(data):
    """Check the first Message.Hash, including both bounded string lengths.

    RustDesk 1.5.5 uses a short protobuf message here. Neither field is emitted.
    """
    try:
        sizes = frame_size(data)
    except ValueError:
        return False
    if not sizes:
        return False
    start, end = sizes
    if len(data) < end or end - start < 8 or data[start] != 0x4a:
        return False
    if data[start + 1] >= 128 or data[start + 1] != end - start - 2:
        return False
    pos = start + 2
    for tag in (0x0a, 0x12):
        if pos + 2 > end or data[pos] != tag or not 0 < data[pos + 1] < 128:
            return False
        pos += data[pos + 1] + 2
    return pos == end


def greeting_ms(host, port=PORT, *, source=None, timeout=5):
    started = time.monotonic()
    with socket.create_connection((host, port), timeout=timeout,
                                  source_address=(source, 0) if source else None) as conn:
        data = bytearray()
        while len(data) < LIMIT:
            conn.settimeout(max(0.001, started + timeout - time.monotonic()))
            piece = conn.recv(LIMIT - len(data))
            if not piece:
                break
            data.extend(piece)
            bounds = frame_size(data)
            if bounds and len(data) >= bounds[1]:
                break
        require(is_greeting(data), 'Expected RustDesk login greeting')
    return round((time.monotonic() - started) * 1000, 1)
