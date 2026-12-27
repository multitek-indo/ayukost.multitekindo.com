"""Synthetic ESP clients for an isolated test broker. No GPIO, no tenant data."""
import argparse
import asyncio
import getpass
import json
import ssl
import time

import aiomqtt

from mqtt_service import device_id, mqtt_connection_options, topic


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
            await client.subscribe(topic(n, "cmd"), qos=1)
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
    await asyncio.wait_for(asyncio.gather(*(node.ready.wait() for node in nodes)), 40)
    print(f"{len(nodes)} simulator terhubung. Tekan Ctrl+C untuk berhenti.", flush=True)
    await asyncio.gather(*tasks)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", type=int, default=8883)
    parser.add_argument("--first", type=int, default=1)
    parser.add_argument("--last", type=int, default=60)
    parser.add_argument("--user")
    parser.add_argument("--ca")
    parser.add_argument("--local-plain", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.first <= args.last <= 60 or (args.local_plain and args.host != "127.0.0.1"):
        parser.error("Pilih kamar 1–60. Tanpa TLS hanya untuk 127.0.0.1.")
    try:
        asyncio.run(start(args))
    except KeyboardInterrupt:
        pass
