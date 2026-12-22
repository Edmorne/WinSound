#!/usr/bin/env python3
"""WinSound (Ubuntu) - Bilgisayardaki sesi Wi-Fi uzerinden telefona yayinlar.

Bilgisayarin hoparlorune giden sesi PulseAudio/PipeWire "monitor" kaynagindan
(parec ile) yakalar ve WebSocket ile tarayiciya gonderir. Telefonda Safari'den
adresi acip "Baslat"a basmak yeterli.
"""

import asyncio
import json
import os
import shlex
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

from aiohttp import web, WSMsgType

import webmic

PORT = int(os.environ.get("WINSOUND_PORT", "8765"))
RATE = 48000
CHANNELS = 2
CHUNK_MS = 5
FRAMES = RATE * CHUNK_MS // 1000
CHUNK_BYTES = FRAMES * CHANNELS * 2
HERE = Path(__file__).resolve().parent

clients: "set[asyncio.Queue]" = set()


def lan_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def default_sink() -> str:
    """Varsayilan ses cikisinin adi (bos donerse @DEFAULT_MONITOR@ kullanilir)."""
    try:
        out = subprocess.run(
            ["pactl", "get-default-sink"], capture_output=True, text=True, timeout=3
        )
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
        # Eski pactl surumleri icin
        out = subprocess.run(["pactl", "info"], capture_output=True, text=True, timeout=3)
        for line in out.stdout.splitlines():
            if line.split(":", 1)[0].strip() in ("Default Sink", "Varsayılan Hedef"):
                return line.split(":", 1)[1].strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def sink_description(sink: str) -> str:
    try:
        out = subprocess.run(["pactl", "list", "sinks"], capture_output=True, text=True, timeout=3)
        cur = None
        for line in out.stdout.splitlines():
            s = line.strip()
            if s.startswith("Name:") or s.startswith("Ad:"):
                cur = s.split(":", 1)[1].strip()
            elif (s.startswith("Description:") or s.startswith("Açıklama:")) and cur == sink:
                return s.split(":", 1)[1].strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return sink or "varsayilan cikis"


def capture_cmd(sink: str) -> list:
    # Test/ozel kullanim icin komut disaridan verilebilir
    custom = os.environ.get("WINSOUND_CAPTURE_CMD")
    if custom:
        return shlex.split(custom)
    device = f"{sink}.monitor" if sink else "@DEFAULT_MONITOR@"
    return [
        "parec",
        f"--device={device}",
        "--format=s16le",
        f"--rate={RATE}",
        f"--channels={CHANNELS}",
        "--latency-msec=5",
        "--process-time-msec=2",
        "--client-name=WinSound",
        "--stream-name=WinSound yakalama",
    ]


def capture_loop(loop: asyncio.AbstractEventLoop):
    def push(data: bytes):
        for q in list(clients):
            if q.qsize() > 60:  # telefon geride kaldiysa eskiyi at (~300 ms)
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            q.put_nowait(data)

    while True:
        sink = default_sink()
        cmd = capture_cmd(sink)
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
        except OSError as e:
            print("parec baslatilamadi (pulseaudio-utils kurulu mu?):", e, file=sys.stderr)
            time.sleep(2)
            continue
        print(f" Yakalanan ses : {sink_description(sink)}")

        # Varsayilan cikis degisirse (ör. kulaklik takildi) yakalamayi yeniden baslat
        stop = threading.Event()

        def watch_sink():
            while not stop.wait(3):
                if not os.environ.get("WINSOUND_CAPTURE_CMD") and default_sink() != sink:
                    print(" Ses cikisi degisti, yeniden baglaniliyor...")
                    proc.terminate()
                    return

        threading.Thread(target=watch_sink, daemon=True).start()

        buf = bytearray()
        try:
            while True:
                data = proc.stdout.read(CHUNK_BYTES - len(buf))
                if not data:
                    break  # parec kapandi
                buf += data
                if len(buf) < CHUNK_BYTES:
                    continue
                chunk, buf = bytes(buf), bytearray()
                if clients:
                    loop.call_soon_threadsafe(push, chunk)
        finally:
            stop.set()
            proc.kill()
            err = proc.stderr.read().decode(errors="replace").strip() if proc.stderr else ""
            proc.wait()
        if err:
            print("parec:", err, file=sys.stderr)
        time.sleep(0.5)


# ---------- Telefon mikrofonu: PulseAudio sanal mikrofonu ----------
MIC_SINK, MIC_SOURCE, MIC_LABEL = "winsound_mic", "winsound_mikrofon", "WinSound_Telefon_Mikrofonu"


def pactl(*args) -> str:
    return subprocess.run(["pactl", *args], capture_output=True, text=True, timeout=5, check=True).stdout


def make_mic() -> webmic.PhoneMic:
    """Sanal cikis + ona bagli sanal mikrofon olusturur; programlar mikrofonu listede gorur."""
    try:
        old_sink = default_sink()
        if MIC_SINK not in pactl("list", "short", "sinks"):
            pactl("load-module", "module-null-sink", f"sink_name={MIC_SINK}",
                  "rate=48000", "channels=2", "sink_properties=device.description=WinSound_ic_hat")
        if MIC_SOURCE not in pactl("list", "short", "sources"):
            pactl("load-module", "module-remap-source", f"master={MIC_SINK}.monitor",
                  f"source_name={MIC_SOURCE}", f"source_properties=device.description={MIC_LABEL}")
        if old_sink and old_sink != MIC_SINK and default_sink() == MIC_SINK:
            pactl("set-default-sink", old_sink)  # ses cikisi sanal aygita kaymasin
    except (OSError, subprocess.SubprocessError) as e:
        print("Sanal mikrofon olusturulamadi:", getattr(e, "stderr", None) or e, file=sys.stderr)
        return webmic.PhoneMic(None, None)

    def open_output():
        proc = subprocess.Popen(
            ["pacat", "--playback", f"--device={MIC_SINK}", "--format=s16le", "--rate=48000",
             "--channels=2", "--latency-msec=20", "--client-name=WinSound", "--stream-name=Telefon mikrofonu"],
            stdin=subprocess.PIPE, bufsize=0)
        try:
            import fcntl
            fcntl.fcntl(proc.stdin, 1031, 4096)  # F_SETPIPE_SZ: borudaki gecikmeyi ~20 ms'de tut
        except OSError:
            pass

        def write(mono):
            proc.stdin.write(webmic.to_stereo(mono).tobytes())

        def close():
            proc.kill()
            proc.wait()

        return write, close

    return webmic.PhoneMic(MIC_LABEL, open_output)


async def index(request):
    return web.FileResponse(HERE / "index.html")


async def ws_handler(request):
    if not webmic.same_origin(request):
        raise web.HTTPForbidden()
    ws = web.WebSocketResponse(heartbeat=10)
    await ws.prepare(request)
    sock = request.transport.get_extra_info("socket") if request.transport else None
    if sock is not None:  # kucuk paketleri bekletmeden gonder
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
    await ws.send_json({"rate": RATE, "channels": CHANNELS})
    q: asyncio.Queue = asyncio.Queue()
    clients.add(q)
    peer = request.remote
    print(f"Baglandi: {peer}  (toplam {len(clients)})")

    async def reader():
        async for msg in ws:
            if msg.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
                break
            if msg.type != WSMsgType.TEXT:
                continue
            try:
                cmd = json.loads(msg.data)
            except ValueError:
                continue
            if cmd.get("cmd") == "ping":  # ag gecikmesi olcumu: hemen geri gonder
                q.put_nowait(json.dumps({"pong": cmd.get("t")}))
            elif cmd.get("cmd") == "test":
                # Linux'ta monitor kaynagi sessizken de surekli veri verir,
                # bu yuzden test icin ayrica ses calmaya gerek yok.
                print(f"Gecikme testi basladi: {peer}")

    rtask = asyncio.create_task(reader())
    try:
        while not ws.closed and not rtask.done():
            try:
                data = await asyncio.wait_for(q.get(), timeout=1)
            except asyncio.TimeoutError:
                continue
            if isinstance(data, str):
                await ws.send_str(data)
            else:
                await ws.send_bytes(data)
    except (ConnectionResetError, RuntimeError):
        pass
    finally:
        clients.discard(q)
        rtask.cancel()
        print(f"Ayrildi: {peer}  (toplam {len(clients)})")
    return ws


async def main():
    if not os.environ.get("WINSOUND_CAPTURE_CMD") and not shutil.which("parec"):
        print("HATA: 'parec' bulunamadi. Kurmak icin: sudo apt install pulseaudio-utils", file=sys.stderr)
        sys.exit(1)

    app = web.Application()
    app.router.add_get("/", index)
    for fname in ("icon-180.png", "icon-512.png", "manifest.json"):
        app.router.add_get(f"/{fname}", lambda r, n=fname: web.FileResponse(HERE / n))
    app.router.add_get("/ws", ws_handler)
    mic, state = make_mic(), {}
    webmic.add_routes(app, mic, state, clients, RATE)

    print("=" * 52)
    print(" WinSound calisiyor (Ubuntu)")
    print(f" Telefonda Safari'de ac:  http://{lan_ip()}:{PORT}")
    print(" Kapatmak icin Ctrl+C")
    print("=" * 52)

    loop = asyncio.get_running_loop()
    threading.Thread(target=capture_loop, args=(loop,), daemon=True).start()

    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    if mic.name:
        try:
            state["https"] = await webmic.listen(runner, PORT + 100, webmic.ssl_context(lan_ip()), tries=1)
        except Exception as e:
            print("HTTPS acilamadi, telefon mikrofonu kapali:", e, file=sys.stderr)
    if state.get("https"):
        print(f" Telefon mikrofonu: programlarda \"{mic.name}\" sec")
    await asyncio.Event().wait()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
