"""Exercise both transports with a private, authenticated loopback Mosquitto."""
import asyncio
import os
from pathlib import Path
import secrets
import socket
import subprocess
import tempfile
import time
from unittest.mock import patch

from mqtt_integration import exercise, mqtt_service, run, storage


def run_transport(wss):
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        storage.ROOT = folder / "database"
        admin, password = secrets.token_hex(20), secrets.token_hex(18)
        storage.init(admin)
        with socket.socket() as tcp, socket.socket() as ws:
            for sock in (tcp, ws):
                sock.bind(("127.0.0.1", 0))
            tcp_port, ws_port = tcp.getsockname()[1], ws.getsockname()[1]
        cert = folder / "cert.pem"
        key = folder / "key.pem"
        users = folder / "users"
        run("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key),
            "-out", str(cert), "-days", "1", "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1")
        run("mosquitto_passwd", "-b", "-c", str(users), "qa", password)
        config = folder / "broker.conf"
        listeners = [(tcp_port, "mqtt")]
        if wss:
            listeners.append((ws_port, "websockets"))
        config.write_text(f"persistence false\nallow_anonymous false\npassword_file {users}\nlog_type error\n" +
                          "".join(f"listener {p} 127.0.0.1\nprotocol {transport}\ncertfile {cert}\nkeyfile {key}\n"
                                  for p, transport in listeners))
        proc = subprocess.Popen(["mosquitto", "-c", str(config)])
        try:
            port = ws_port if wss else tcp_port
            for _ in range(80):
                if proc.poll() is not None:
                    raise RuntimeError("Test broker stopped")
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=.2):
                        break
                except OSError:
                    time.sleep(.1)
            else:
                raise RuntimeError("Test broker unavailable")
            print("WSS /mqtt" if wss else "MQTT TCP TLS", flush=True)
            # Route only this test process to the ephemeral loopback listener.
            with patch.dict(os.environ, SSL_CERT_FILE=str(cert)), patch.object(mqtt_service, "MQTT_WSS_PORT", ws_port):
                asyncio.run(exercise(port, password, admin))
                from ota_wire import exercise_ota
                asyncio.run(exercise_ota(port, password, wss))
        finally:
            proc.terminate()
            proc.wait(timeout=10)


if __name__ == "__main__":
    run_transport(False)
    run_transport(True)
