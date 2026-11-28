# -*- coding: utf-8 -*-
"""Standalone LAN discovery/heartbeat/health diagnostic for Print Tunnel V3.

Run this on each test client while its normal PrintClient_V2.py window is closed.
"""
from __future__ import print_function
import argparse
import json
import socket
import sys
import time

UDP_PORT = 9102
HEALTH_PORT = 9199
PROTOCOL = 3


def valid_printers(items):
    result = []
    for item in items:
        if not isinstance(item, dict):
            continue
        name, port = item.get("name"), item.get("port")
        if isinstance(name, str) and name and isinstance(port, int) and 9200 <= port <= 9299:
            result.append({"name": name, "port": port})
    return result


def make_hello(device):
    return {"type": "HELLO", "protocol": PROTOCOL, "device": device}


def parse_packet(data):
    packet = json.loads(data.decode("utf-8"))
    if not isinstance(packet, dict) or packet.get("protocol") != PROTOCOL:
        return None
    if packet.get("type") not in ("BEACON", "ACK"):
        return None
    return packet


def tcp_health(host, timeout=2.0):
    conn = None
    try:
        conn = socket.create_connection((host, HEALTH_PORT), timeout=timeout)
        conn.settimeout(timeout)
        conn.sendall(b"PING\n")
        return conn.recv(32).strip() == b"PONG"
    except Exception:
        return False
    finally:
        if conn:
            conn.close()


def self_test():
    hello = make_hello("TEST-PC")
    assert hello["type"] == "HELLO" and hello["protocol"] == 3
    beacon = {"type": "BEACON", "protocol": 3, "server": "192.0.2.10",
              "printers": [{"name": "Office", "port": 9200}]}
    parsed = parse_packet(json.dumps(beacon).encode("utf-8"))
    assert parsed and parsed["server"] == "192.0.2.10"
    assert len(valid_printers(parsed["printers"])) == 1
    assert len(valid_printers([{"name": "bad", "port": 9100}])) == 0
    assert parse_packet(b'{"type":"BEACON","protocol":2}') is None
    print("SELF-TEST PASS: protocol, discovery packet and printer-port validation")


def run(duration):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    try:
        sock.bind(("", UDP_PORT))
        sock.settimeout(0.5)
    except Exception as exc:
        print("ERROR: Cannot bind UDP %d: %s" % (UDP_PORT, exc))
        print("Close PrintClient_V2.py on this PC and run the diagnostic again.")
        return 2

    device = socket.gethostname()
    server = None
    last_hello = 0
    last_ack = 0
    last_health = False
    last_health_check = 0
    last_state = None
    ack_count = 0
    reconnects = 0
    started = time.time()
    print("Testing for %d seconds from %s. Waiting for server beacon..." % (duration, device))
    try:
        while time.time() - started < duration:
            now = time.time()
            if server and now - last_hello >= 2:
                try:
                    sock.sendto(json.dumps(make_hello(device)).encode("utf-8"), (server, UDP_PORT))
                except Exception:
                    pass
                last_hello = now

            try:
                data, addr = sock.recvfrom(65535)
                packet = parse_packet(data)
                if packet:
                    host = packet.get("server") or addr[0]
                    if packet["type"] == "BEACON":
                        if host != server:
                            print("DISCOVERED server: %s" % host)
                            server = host
                            last_ack = 0
                            last_health = False
                        sock.sendto(json.dumps(make_hello(device)).encode("utf-8"), (server, UDP_PORT))
                        last_hello = time.time()
                    elif packet["type"] == "ACK":
                        server = host
                        last_ack = time.time()
                        ack_count += 1
                        printers = valid_printers(packet.get("printers", []))
                        print("ACK #%d from %s | available printers: %d" % (ack_count, server, len(printers)))
            except socket.timeout:
                pass
            except Exception as exc:
                print("UDP warning: %s" % exc)

            now = time.time()
            alive = bool(server and last_ack and now - last_ack <= 6)
            if alive and now - last_health_check >= 3:
                last_health = tcp_health(server)
                last_health_check = time.time()
            elif not alive:
                last_health = False
                last_health_check = 0

            state = "CONNECTED" if alive and last_health else "DISCONNECTED"
            if state != last_state:
                if state == "CONNECTED":
                    reconnects += 1
                    print("PASS: heartbeat ACK + TCP PONG; connection is live")
                else:
                    print("WAIT: no confirmed live connection; discovery continues")
                last_state = state
            time.sleep(0.1)
    finally:
        sock.close()

    print("RESULT: ACKs=%d | successful connection periods=%d" % (ack_count, reconnects))
    if ack_count and reconnects:
        print("LAN TEST PASS: server discovery, heartbeat and TCP health confirmed.")
        print("For reconnect verification, stop the server briefly, restart it, and rerun this test.")
        return 0
    print("LAN TEST NOT PASSED: check same LAN/VLAN, firewall UDP 9102 and TCP 9199.")
    return 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Print Tunnel V3 LAN connection diagnostic")
    parser.add_argument("--duration", type=int, default=30, help="test duration in seconds (default 30)")
    parser.add_argument("--self-test", action="store_true", help="run local protocol checks without LAN")
    args = parser.parse_args()
    if args.self_test:
        self_test()
        sys.exit(0)
    sys.exit(run(max(5, min(args.duration, 3600))))
