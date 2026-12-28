"""One-shot diagnostics for an explicitly isolated LAB broker. No scheduling or retries."""
import asyncio
import json
import os
import secrets
import time

import aiomqtt
import mqtt_service as mqtt
from storage import cipher


class BenchError(Exception):
    """Only fixed operator-facing messages may cross the HTTP boundary."""


def revision(unit):
    # A hardware controller understands the same SET. Never rely on kind alone.
    allowed = os.getenv("AYUKOST_BENCH_BROKER", "").strip().lower()
    if (mqtt.MONITOR_ONLY or not unit["key"] or not unit["tls"] or
            not unit["username"] or not unit["secret"] or
            allowed != f'{unit["host"]}:{unit["port"]}'):
        return None
    profile, generation = unit["key"]
    return f'{unit["room"]}:{profile}:{generation}:{unit["version"]}'


async def exchange(client, unit, target=None):
    packet = mqtt.Device(unit["room"])
    payload = packet.packet(target)
    request = packet.pending
    async with asyncio.timeout_at(packet.due):
        await client.publish(unit["cmd"], payload, qos=1, retain=False)
        async for msg in client.messages:
            if msg.retain or str(msg.topic) != unit["state"] or len(msg.payload) > 1024:
                continue
            try:
                reply = json.loads(msg.payload)
            except (ValueError, TypeError, RecursionError):
                continue
            if not isinstance(reply, dict) or reply.get("id") != request["id"]:
                continue
            if (reply.get("kind") != "bench" or type(reply.get("room")) is not int
                    or reply["room"] != unit["room"] or reply.get("device") != unit["device"]
                    or reply.get("op") != request["op"] or type(reply.get("on")) is not bool):
                raise BenchError("Identitas atau balasan BENCH tidak sesuai. Periksa papan dan topik.")
            if time.monotonic() >= packet.due:
                raise TimeoutError
            if target is not None and reply["on"] is not target:
                raise BenchError("Status BENCH berbeda dari perintah. Periksa Serial Monitor.")
            return {"id": request["id"], "on": reply["on"], "at": int(time.time())}
    raise BenchError("Koneksi LAB berakhir tanpa balasan.")


async def send(unit, target, tls, recheck):
    # Independent subscription keeps BENCH replies out of automatic ACK handling.
    if not revision(unit) or tls is None:
        raise BenchError("Broker LAB belum siap.")
    password = cipher().decrypt(unit["secret"]).decode()
    async with aiomqtt.Client(
        unit["host"], unit["port"], username=unit["username"], password=password,
        tls_context=tls, identifier="ayu-lab-" + secrets.token_hex(6), timeout=6,
        max_queued_incoming_messages=16, **mqtt.mqtt_connection_options(unit)
    ) as client:
        codes = await client.subscribe(unit["state"], qos=1)
        if not codes or len(codes) != 1 or getattr(codes[0], "value", codes[0]) not in (0, 1):
            raise BenchError("Izin membaca topik balasan LAB ditolak.")
        await exchange(client, unit)
        await recheck()
        return await exchange(client, unit, target)
