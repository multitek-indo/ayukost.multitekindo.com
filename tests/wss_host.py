"""Run the existing Arduino controller's protocol code on a test host, without GPIO."""
import asyncio
import json
import os
from pathlib import Path
import subprocess
from zipfile import ZipFile

import aiomqtt
import mqtt_service as mqtt

HERE = Path(__file__).resolve().parent
ARDUINO_JSON = "e03d8ae8857098b377fb5c95b9b2357ebf15ddff"  # v7.3.1


def build(folder):
    firmware = HERE.parent / "firmware" / "src"
    source = (firmware / "AyuKost V1.0.cpp").read_bytes()
    with ZipFile(firmware / "AyuKost_WSS_1.0.3_Arduino_IDE.zip") as archive:
        assert archive.read("AyuKost_WSS/ayukost.cpp") == source, "Arduino ZIP differs from controller"
    # Replace only platform includes/config and network startup. Include identity,
    # clock, message parsing, output logic, serialization and event dispatch verbatim.
    start = source.index(b"constexpr int RELAY =")
    end = source.index(b"static esp_mqtt_client_handle_t startMqtt()")
    (folder / "controller.inc").write_bytes(source[start:end])
    library = Path(os.environ.get("ARDUINOJSON_DIR", folder / "ArduinoJson"))
    if "ARDUINOJSON_DIR" not in os.environ:
        subprocess.run(["git", "clone", "--depth=1", "--branch=v7.3.1",
                        "https://github.com/bblanchon/ArduinoJson.git", str(library)], check=True)
    revision = subprocess.check_output(["git","-C",str(library),"rev-parse","HEAD"], text=True).strip()
    if revision != ARDUINO_JSON:
        raise RuntimeError("Use the pinned ArduinoJson 7.3.1 commit")
    exe = folder / "controller"
    subprocess.run(["g++", "-std=c++17", "-I", str(library / "src"), "-I", str(folder),
                    str(HERE / "wss_host.cpp"), "-o", str(exe)], check=True)
    return exe


async def handle(proc, topic, body, retained=False):
    assert not any(c in body for c in (b"\n", b"\t"))
    proc.stdin.write(topic.encode()+b"\t"+str(int(retained)).encode()+b"\t"+body+b"\n")
    await proc.stdin.drain()
    reply = await asyncio.wait_for(proc.stdout.readline(), 3)
    if not reply:
        raise RuntimeError("Controller exited unexpectedly")
    return reply.rstrip(b"\n")


async def run_board(exe, port, password, tls, ready, commands):
    proc = await asyncio.create_subprocess_exec(str(exe), stdin=asyncio.subprocess.PIPE,
                                               stdout=asyncio.subprocess.PIPE)
    try:
        name, cmd, state = (await asyncio.wait_for(proc.stdout.readline(), 3)).decode().strip().split("\t")
        assert (name,cmd,state) == (mqtt.device_id(60),mqtt.topic(60,"cmd"),mqtt.topic(60,"state"))
        invalid = json.loads(mqtt.Device(60).packet(True))
        for change in ({"room":59}, {"device":"wrong"}, {"expires":0}, {"id":"bad"}, {"on":"1"}):
            assert not await handle(proc, cmd, json.dumps({**invalid, **change}).encode())
        assert not await handle(proc, cmd, json.dumps(invalid).encode(), True)
        assert not await handle(proc, mqtt.topic(59,"cmd"), json.dumps(invalid).encode())
        async with aiomqtt.Client("127.0.0.1",port,username="qa",password=password,identifier=name,
                                  tls_context=tls,transport="websockets",websocket_path="/mqtt") as client:
            codes = await client.subscribe(cmd, qos=1)
            assert codes and getattr(codes[0],"value",codes[0]) in (0,1)
            ready.set()
            async for msg in client.messages:
                response = await handle(proc, str(msg.topic), msg.payload, msg.retain)
                if not response:
                    continue
                topic, payload = response.split(b"\t",1)
                assert topic.decode() == state
                body = json.loads(payload)
                if body["op"] == "set":
                    commands.append((body["id"],body["on"]))
                await client.publish(state,payload,qos=1,retain=False)
    finally:
        proc.stdin.close()
        await asyncio.wait_for(proc.wait(), 3)
