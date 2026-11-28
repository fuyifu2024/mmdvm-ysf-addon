#!/usr/bin/env python3
"""Compare YSF UDP forwarding in two local binaries without a modem.

Run in a network namespace containing only loopback. Simulated peers answer
polls and send identifiable YSFD datagrams in both directions.
"""

import argparse
import json
import math
import random
import socket
import statistics
import subprocess
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path


LOCAL = '127.0.0.1'
POLL = b'YSFPN0CALL    '
SAMPLES = 200


def address(sock):
    return sock.getsockname()


def bound_socket(stack):
    sock = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
    sock.bind((LOCAL, 0))
    return sock


def frame(sequence):
    calls = b'N0CALL    ' * 3
    return b'YSFD' + calls + b'\0' + bytes(116) + sequence.to_bytes(4, 'big')


def recv_until(sock, peer, predicate, timeout):
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f'no matching datagram from {peer}')
        sock.settimeout(remaining)
        packet, sender = sock.recvfrom(512)
        if sender == peer and predicate(packet):
            return packet


def configure(path, host, reflector, repeater, wide):
    hosts = path / 'hosts.json'
    hosts.write_text(json.dumps({'reflectors': [{
        'designator': '00001', 'country': 'ZZ', 'name': 'LOOPBACK',
        'use_xx_prefix': False, 'user_count': '000', 'description': 'Loopback test',
        'port': reflector[1], 'ipv4': LOCAL, 'ipv6': None,
    }]}))
    config = path / 'gateway.ini'
    config.write_text(f'''[General]
Callsign=N0CALL
Suffix=ND
RptAddress={LOCAL}
RptPort={host[1]}
LocalAddress={LOCAL}
LocalPort={repeater[1]}
Daemon=0
[Info]
RXFrequency=144300000
TXFrequency=144300000
[Log]
DisplayLevel=1
MQTTLevel=0
[MQTT]
Address={LOCAL}
Port=1
[Network]
Startup=ZZ-LOOPBACK
InactivityTimeout=0
[YSF Network]
Enable=1
Port={wide[1]}
Hosts={hosts}
[FCS Network]
Enable=0
[Remote Commands]
Enable=0
''')
    return config


def results(binary):
    with ExitStack() as stack:
        path = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        host = bound_socket(stack)
        reflector = bound_socket(stack)
        with ExitStack() as reservations:
            repeater = address(bound_socket(reservations))
            wide = address(bound_socket(reservations))
        config = configure(path, address(host), address(reflector), repeater, wide)
        log = stack.enter_context((path / 'gateway.log').open('w+'))
        proc = subprocess.Popen([binary, config], stdin=subprocess.DEVNULL,
                                stdout=log, stderr=log)
        try:
            for peer, gateway in ((reflector, wide), (host, repeater)):
                recv_until(peer, gateway, lambda p: p.startswith(b'YSFP'), 12)
                peer.sendto(POLL, gateway)
            paths = [(host, repeater, reflector, wide), (reflector, wide, host, repeater)]
            # Confirm bounded bursts preserve data and order in both directions.
            for sender, inlet, receiver, outlet in paths:
                packets = [frame(i) for i in range(12)]
                for packet in packets:
                    sender.sendto(packet, inlet)
                for packet in packets:
                    actual = recv_until(receiver, outlet, lambda p: p.startswith(b'YSFD'), 1)
                    if actual != packet:
                        raise ValueError('burst data changed or arrived out of order')
            random_pause = random.Random(572)
            delays = [[], []]
            for i in range(SAMPLES):
                for j, (sender, inlet, receiver, outlet) in enumerate(paths):
                    time.sleep(random_pause.uniform(.001, .007))
                    packet = frame(i + 12 + j * SAMPLES)
                    start = time.perf_counter_ns()
                    sender.sendto(packet, inlet)
                    actual = recv_until(receiver, outlet, lambda p: p.startswith(b'YSFD'), 1)
                    delays[j].append((time.perf_counter_ns() - start) / 1_000_000)
                    if actual != packet:
                        raise ValueError('forwarded frame differs from sent frame')
        except (OSError, ValueError) as exc:
            log.seek(0)
            raise RuntimeError(f'{binary}: {exc}\n{log.read()[-2500:]}') from exc
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                raise RuntimeError(f'{binary} did not shut down after SIGTERM')
        if proc.returncode != 0:
            raise RuntimeError(f'{binary} exited with status {proc.returncode}')
        return delays


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('baseline', type=lambda p: Path(p).resolve())
    parser.add_argument('candidate', type=lambda p: Path(p).resolve())
    args = parser.parse_args()
    for label, binary in [('baseline', args.baseline), ('candidate', args.candidate)]:
        for direction, samples in zip(('Host => reflector', 'Reflector => host'), results(binary)):
            p95 = sorted(samples)[math.ceil(len(samples) * .95) - 1]
            print(f'{label:9s} {direction:19s} {len(samples)} frames '
                  f'median={statistics.median(samples):.3f} ms p95={p95:.3f} ms')


if __name__ == '__main__':
    main()
