"""WinSound - Bilgisayardaki sesi Wi-Fi uzerinden telefona yayinlar.

Bilgisayarin hoparlorune giden sesi (WASAPI loopback) yakalar ve
WebSocket ile tarayiciya gonderir. Telefonda Safari'den adresi acip
"Baslat"a basmak yeterli.
"""

import asyncio
import json
import socket
import sys
import threading
import time
from pathlib import Path

import pyaudiowpatch as pyaudio
from aiohttp import web, WSMsgType

PORT = 8765
CHUNK_MS = 5
HERE = Path(__file__).resolve().parent

clients: set[asyncio.Queue] = set()


def lan_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def open_loopback():
    pa = pyaudio.PyAudio()
    dev = pa.get_default_wasapi_loopback()
    rate = int(dev["defaultSampleRate"])
    channels = min(2, int(dev["maxInputChannels"])) or 2
    frames = rate * CHUNK_MS // 1000
    stream = pa.open(
        format=pyaudio.paInt16,
        channels=channels,
        rate=rate,
        input=True,
        input_device_index=dev["index"],
        frames_per_buffer=frames,
    )
    return pa, stream, dev["name"], rate, channels, frames


def capture_loop(loop: asyncio.AbstractEventLoop, stream, frames: int):
    def push(data: bytes):
        for q in list(clients):
            if q.qsize() > 60:  # telefon geride kaldiysa eskiyi at (~300 ms)
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            q.put_nowait(data)

    while True:
        try:
            # Ses gelene kadar bekler, gelir gelmez doner (yoklama yok = daha az dalgalanma).
            # PC'de ses calmiyorsa burada bekler; telefon tarafi bos kalinca kendisi sessizlik calar.
            data = stream.read(frames, exception_on_overflow=False)
        except Exception as e:  # cihaz degisti vb.
            print("Ses okuma hatasi:", e, file=sys.stderr)
            threading.Event().wait(0.5)
            continue
        if clients:
            loop.call_soon_threadsafe(push, data)


test_lock = threading.Lock()


def play_silence(seconds: float, rate: int, channels: int):
    """Gecikme testi: hoparlore duyulmayan sessizlik calar ki loopback
    gercek ses yolundan surekli veri uretsin (PC'de baska ses calmasa da)."""
    if not test_lock.acquire(blocking=False):
        return  # zaten bir test calisiyor
    try:
        pa = pyaudio.PyAudio()
        out = pa.open(format=pyaudio.paInt16, channels=channels, rate=rate, output=True)
        block = bytes(rate // 100 * channels * 2)  # 10 ms sessizlik
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            out.write(block)
        out.close()
        pa.terminate()
    except Exception as e:
        print("Test sesi calinamadi:", e, file=sys.stderr)
    finally:
        test_lock.release()


async def index(request):
    return web.FileResponse(HERE / "index.html")


async def ws_handler(request):
    ws = web.WebSocketResponse(heartbeat=10)
    await ws.prepare(request)
    sock = request.transport.get_extra_info("socket") if request.transport else None
    if sock is not None:  # kucuk paketleri bekletmeden gonder
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
    app = request.app
    await ws.send_json({"rate": app["rate"], "channels": app["channels"]})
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
                secs = max(3.0, min(30.0, float(cmd.get("seconds", 15)))) + 1
                threading.Thread(
                    target=play_silence, args=(secs, app["rate"], app["channels"]), daemon=True
                ).start()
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
    pa, stream, name, rate, channels, frames = open_loopback()
    app = web.Application()
    app["rate"], app["channels"] = rate, channels
    app.router.add_get("/", index)
    for fname in ("icon-180.png", "icon-512.png", "manifest.json"):
        app.router.add_get(f"/{fname}", lambda r, n=fname: web.FileResponse(HERE / n))
    app.router.add_get("/ws", ws_handler)

    loop = asyncio.get_running_loop()
    threading.Thread(target=capture_loop, args=(loop, stream, frames), daemon=True).start()

    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()

    print("=" * 52)
    print(" WinSound calisiyor")
    print(f" Yakalanan ses : {name} ({rate} Hz, {channels} kanal)")
    print(f" Telefonda Safari'de ac:  http://{lan_ip()}:{PORT}")
    print(" Kapatmak icin bu pencereyi kapat (veya Ctrl+C)")
    print("=" * 52)
    try:
        await asyncio.Event().wait()
    finally:
        stream.close()
        pa.terminate()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
