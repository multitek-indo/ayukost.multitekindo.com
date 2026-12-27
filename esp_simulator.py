"""Synthetic ESP clients for an isolated test broker. No GPIO, no tenant data."""
import argparse
import asyncio
import getpass
import json
import ssl
import time

import aiomqtt

from mqtt_service import broker_host, device_id, mqtt_connection_options, topic


class SimulatedESP:
    def __init__(self, number):
        self.number = number
        self.on = False
        self.last = 0
        self.commands = []
        self.ready = asyncio.Event()

    async def run(self, host, port, user, password, tls):
        n = self.number
        async with aiomqtt.Client(host, port, username=user, password=password,
                                 identifier=f"ayu-simulator-{n:02d}", tls_context=tls, timeout=12,
                                 **mqtt_connection_options({"tls": tls is not None, "port": port})) as client:
            codes = await client.subscribe(topic(n, "cmd"), qos=1)
            if not codes or getattr(codes[0], "value", codes[0]) not in (0, 1):
                raise PermissionError(f"ACL cmd ditolak untuk kamar {n:02d}")
            self.ready.set()
            async for msg in client.messages:
                if msg.retain or len(msg.payload) > 1024:
                    continue
                try:
                    body = json.loads(msg.payload)
                    if (body["room"] != n or body["device"] != device_id(n)
                            or body["op"] not in ("ping", "set") or not isinstance(body["id"], str)
                            or not body["ts"] - 3000 <= time.time()*1000 < body["expires"]):
                        continue
                    if body["op"] == "set":
                        if type(body["on"]) is not bool or body["ts"] < self.last:
                            continue
                        self.last = body["ts"]
                        self.on = body["on"]
                        self.commands.append(self.on)
                        self.commands = self.commands[-20:]
                        print(f"Kamar {n:02d} · SET {'ON' if self.on else 'OFF'}", flush=True)
                    reply = dict(room=n, device=device_id(n), id=body["id"],
                                 op=body["op"], on=self.on, kind="sim")
                except (ValueError, KeyError, TypeError, RecursionError):
                    continue
                await client.publish(topic(n, "state"), json.dumps(reply), qos=1, retain=False)


async def start(args):
    password = getpass.getpass("Password broker uji: ") if args.user else None
    tls = None if args.local_plain else ssl.create_default_context(cafile=args.ca)
    nodes = [SimulatedESP(n) for n in range(args.first, args.last+1)]
    tasks = [asyncio.create_task(node.run(args.host, args.port, args.user, password, tls)) for node in nodes]
    ready = asyncio.gather(*(node.ready.wait() for node in nodes))
    try:
        done, _ = await asyncio.wait([ready, *tasks], timeout=40, return_when=asyncio.FIRST_COMPLETED)
        for task in tasks:
            if task in done:
                task.result()
                raise ConnectionError("Koneksi simulator terhenti sebelum siap.")
        if ready not in done:
            raise TimeoutError("Simulator belum siap setelah 40 detik.")
    finally:
        if not ready.done():
            ready.cancel()
            await asyncio.gather(ready, return_exceptions=True)
    print(f"{len(nodes)} simulator terhubung. Tekan Ctrl+C untuk berhenti.", flush=True)
    await asyncio.gather(*tasks)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", type=int)
    parser.add_argument("--first", type=int, default=1)
    parser.add_argument("--last", type=int, default=60)
    parser.add_argument("--user")
    parser.add_argument("--ca")
    parser.add_argument("--local-plain", action="store_true")
    args = parser.parse_args()
    if args.port is None:
        args.port = 443 if args.host.strip().lower().startswith("wss://") else 8883
    if not 1 <= args.port <= 65535:
        parser.error("Port harus 1–65535.")
    try:
        args.host = broker_host(args.host, args.port, not args.local_plain)
    except ValueError as exc:
        parser.error(str(exc))
    if not 1 <= args.first <= args.last <= 60 or (args.local_plain and args.host != "127.0.0.1"):
        parser.error("Pilih kamar 1–60. Tanpa TLS hanya untuk 127.0.0.1.")
    try:
        asyncio.run(start(args))
    except KeyboardInterrupt:
        pass
