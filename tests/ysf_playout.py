"""Exercise the built gateway using only simulated loopback UDP peers."""
import json
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path


def receive(sock, prefix=b'YSFD'):
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        sock.settimeout(max(.01, deadline - time.monotonic()))
        packet = sock.recv(256)
        if packet.startswith(prefix):
            return packet
    raise TimeoutError(prefix)


def frame(n, end=False):
    return b'YSFD' + b'N0CALL    ' * 3 + bytes([(n % 128) * 2 + end]) + bytes(120)


def exercise(binary, delay):
    with ExitStack() as stack:
        path = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        def peer():
            sock = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
            sock.bind(('127.0.0.1', 0))
            return sock

        host, room, local, wide = (peer() for _ in range(4))
        uplink, downlink = local.getsockname(), wide.getsockname()
        hosts = path / 'hosts.json'
        hosts.write_text(json.dumps({'reflectors': [dict(
            designator='00001', country='ZZ', name='TEST', use_xx_prefix=False,
            user_count='000', description='Loopback', port=room.getsockname()[1],
            ipv4='127.0.0.1', ipv6=None)]}))
        config = path / 'test.ini'
        config.write_text(f'''[General]
Callsign=N0CALL
Suffix=ND
RptAddress=127.0.0.1
RptPort={host.getsockname()[1]}
LocalAddress=127.0.0.1
LocalPort={uplink[1]}
Daemon=0
[Info]
RXFrequency=438800000
TXFrequency=438800000
[Log]
DisplayLevel=1
MQTTLevel=0
[MQTT]
Address=127.0.0.1
Port=1
[Network]
Startup=ZZ-TEST
InactivityTimeout=0
Reconnect=1
[YSF Network]
Enable=1
JitterMaxMs={delay}
Port={downlink[1]}
Hosts={hosts}
[FCS Network]
Enable=0
[Remote Commands]
Enable=0
''')
        local.close()
        wide.close()
        proc = subprocess.Popen([binary, config], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            for sock, target in ((room, downlink), (host, uplink)):
                receive(sock, b'YSFP')
                sock.sendto(b'YSFPN0CALL    ', target)
            start = time.monotonic()
            for n in (126, 128, 128, 127, 129):
                room.sendto(frame(n, n == 129), downlink)
            host.sendto(frame(45), uplink)
            assert receive(room) == frame(45)
            assert time.monotonic() - start < .20, 'uplink was buffered'
            stamps = []
            for n in (126, 127, 128, 129) if delay else (126, 128, 128, 127, 129):
                assert receive(host) == frame(n, n == 129)
                stamps.append(round((time.monotonic() - start) * 1000))
            print(f'ceiling={delay} ms, delivery times (ms) {stamps}')
            if delay:
                assert delay - 15 <= stamps[0] < delay + 150
                assert all(65 <= b-a <= 155 for a, b in zip(stamps, stamps[1:]))
                # Skip one missing slot without synthesizing speech.
                room.sendto(frame(0), downlink)
                room.sendto(frame(2, True), downlink)
                assert receive(host) == frame(0)
                t = time.monotonic()
                assert receive(host) == frame(2, True)
                assert .15 < time.monotonic() - t < .30
                # Rapid handoff before the previous end has played.
                for n in (20, 21, 0, 1):
                    room.sendto(frame(n, n in (21, 1)), downlink)
                for n in (20, 21, 0, 1):
                    assert receive(host) == frame(n, n in (21, 1))
                # Stop answering polls. The process must relink on its
                # own, without any restart or intervention from systemd.
                time.sleep(31)
                room.sendto(b'YSFPN0CALL    ', downlink)
                # A lingering end marker can share the next first sequence.
                room.sendto(frame(0, True), downlink)
                room.sendto(frame(0), downlink)
                room.sendto(frame(1, True), downlink)
                assert receive(host) == frame(0)
                assert receive(host) == frame(1, True)
        finally:
            proc.terminate()
            log = proc.communicate(timeout=5)[0]
            if proc.returncode or sys.exc_info()[0]:
                print(log.decode(errors='replace'))
            assert proc.returncode == 0
        if delay:
            assert log.count(b'YSF heartbeat timeout') == 1, log
            assert log.count(b'Linked to ZZ-TEST') == 2, log
            assert b'duplicates=1' in log and b'missing=1' in log
            assert b'next=275 ms' in log and b'next=300 ms' in log


if __name__ == '__main__':
    for ceiling in (0, 300):
        exercise(Path(sys.argv[1]).resolve(), ceiling)
