"""WinSound - Bilgisayardaki sesi Wi-Fi uzerinden telefona yayinlar.

Bilgisayarin hoparlorune giden sesi (WASAPI loopback) yakalar ve
WebSocket ile tarayiciya gonderir. Telefonda Safari'den adresi acip
"Baslat"a basmak yeterli.
"""

import array
import asyncio
import json
import math
import os
import socket
import sys
import threading
import time
from pathlib import Path

import pyaudiowpatch as pyaudio
from aiohttp import web, WSMsgType

import webmic

# 8765 bu bilgisayarda Windrop tarafindan kullaniliyor; WinSound kendi portunu kullanir.
# Port doluysa sonraki bos port otomatik secilir.
PORT = int(os.environ.get("WINSOUND_PORT", "8766"))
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


# ---------- Telefon mikrofonu: sanal ses kablosu ----------
# Kablonun "hoparlor" ucuna yazilan ses, programlarda "mikrofon" olarak gorunur.
CABLES = ("CABLE Input", "Steam Streaming Microphone")


def find_cable():
    """(cikis aygiti, programlarda secilecek mikrofonun adi) veya (None, None)."""
    pa = pyaudio.PyAudio()
    try:
        api = pa.get_host_api_info_by_type(pyaudio.paWASAPI)["index"]
        devs = [d for d in map(pa.get_device_info_by_index, range(pa.get_device_count()))
                if d["hostApi"] == api and not d.get("isLoopbackDevice")]
    finally:
        pa.terminate()
    wanted = os.environ.get("WINSOUND_MIC_DEVICE")
    for key in ([wanted] if wanted else CABLES):
        for out in devs:
            if key in out["name"] and out["maxOutputChannels"] > 0:
                tag = out["name"][out["name"].find("("):]
                for inp in devs:
                    if inp["maxInputChannels"] > 0 and inp["name"].endswith(tag):
                        return out, inp
    return None, None


def measure_boost(out, inp) -> float:
    """Kablonun sesi kac kat yukselttigini olcer (Steam aygitinda Windows ~30 dB ekliyor)."""
    pa = pyaudio.PyAudio()
    got = []

    def rec(data, *_):
        got.append(data)
        return None, pyaudio.paContinue

    try:
        i = pa.open(format=pyaudio.paFloat32, channels=int(inp["maxInputChannels"]), rate=48000, input=True,
                    input_device_index=inp["index"], frames_per_buffer=480, stream_callback=rec)
        o = pa.open(format=pyaudio.paFloat32, channels=2, rate=48000, output=True,
                    output_device_index=out["index"], frames_per_buffer=480)
        amp = 0.004
        tone = array.array("f", [amp * math.sin(2 * math.pi * 500 * (n // 2) / 48000) for n in range(48000)])
        o.write(tone.tobytes())
        o.close()
        i.close()
        x = array.array("f", b"".join(got))
        peak = sorted(map(abs, x))[int(len(x) * 0.99)] if x else 0
        return peak / amp if peak > amp * 0.05 else 1.0
    except Exception as e:
        print("Kablo seviyesi olculemedi:", e, file=sys.stderr)
        return 1.0
    finally:
        pa.terminate()


def make_mic() -> webmic.PhoneMic:
    out, inp = find_cable()
    if not out:
        return webmic.PhoneMic(None, None)
    gain = 1 / max(1.0, measure_boost(out, inp)) / 32768

    def open_output():
        pa = pyaudio.PyAudio()
        try:
            st = pa.open(format=pyaudio.paFloat32, channels=2, rate=48000, output=True,
                         output_device_index=out["index"], frames_per_buffer=webmic.BLOCK)
        except Exception:
            pa.terminate()
            raise

        def write(mono):
            st.write(array.array("f", [v * gain for v in webmic.to_stereo(mono)]).tobytes())

        def close():
            st.close()
            pa.terminate()

        return write, close

    return webmic.PhoneMic(inp["name"], open_output)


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
    mic, state = make_mic(), {}
    webmic.add_routes(app, mic, state, clients, rate)

    loop = asyncio.get_running_loop()
    threading.Thread(target=capture_loop, args=(loop, stream, frames), daemon=True).start()

    runner = web.AppRunner(app)
    await runner.setup()
    port = await webmic.listen(runner, PORT)
    if port is None:
        print(f"HATA: {PORT}-{PORT + 19} arasinda bos port bulunamadi.", file=sys.stderr)
        sys.exit(1)
    if mic.name:
        try:
            state["https"] = await webmic.listen(runner, PORT + 100, webmic.ssl_context(lan_ip()))
        except Exception as e:
            print("HTTPS acilamadi, telefon mikrofonu kapali:", e, file=sys.stderr)

    print("=" * 52)
    print(" WinSound calisiyor")
    print(f" Yakalanan ses : {name} ({rate} Hz, {channels} kanal)")
    print(f" Telefonda Safari'de ac:  http://{lan_ip()}:{port}")
    if state.get("https"):
        print(f" Telefon mikrofonu: programlarda \"{mic.name}\" sec")
        print(f"   (mikrofonlu sayfa: https://{lan_ip()}:{state['https']})")
    else:
        print(" Telefon mikrofonu: sanal ses kablosu yok (README'ye bak)")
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
