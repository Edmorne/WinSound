"""WinSound telefon mikrofonu: HTTPS sertifikasi, titresim tamponu ve web uclari.

Windows ve Ubuntu surumleri bu dosyayi ortak kullanir (ubuntu/ altindaki kopya aynidir).
Safari mikrofonu yalnizca HTTPS sayfada actigi icin sunucu ikinci bir HTTPS portu acar.
"""

import array
import asyncio
import datetime
import ipaddress
import os
import ssl
import sys
import threading
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import web, WSMsgType

RATE = 48000
BLOCK = 480  # 10 ms


def data_dir() -> Path:
    # Ozel anahtar proje klasorunde (OneDrive/GitHub) durmasin
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state"
    d = Path(base) / "WinSound"
    d.mkdir(parents=True, exist_ok=True)
    return d


def ssl_context(ip: str) -> ssl.SSLContext:
    """Bu bilgisayarin IP'si icin kendinden imzali sertifika (yoksa/eskidiyse uretir)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    pem = data_dir() / f"https-{ip}.pem"
    now = datetime.datetime.utcnow()
    valid = False
    if pem.exists():
        try:
            valid = x509.load_pem_x509_certificate(pem.read_bytes()).not_valid_after > now + datetime.timedelta(days=7)
        except ValueError:
            pass
    if not valid:
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "WinSound")])
        cert = (
            x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=800))
            .add_extension(x509.SubjectAlternativeName([
                x509.IPAddress(ipaddress.ip_address(ip)),
                x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
                x509.DNSName("localhost"),
            ]), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(key, hashes.SHA256())
        )
        fd = os.open(pem, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
            f.write(cert.public_bytes(serialization.Encoding.PEM))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(pem)
    return ctx


def same_origin(request) -> bool:
    """Baska bir web sitesinin tarayici uzerinden mikrofona/sese erismesini engeller."""
    origin = request.headers.get("Origin")
    return not origin or urlsplit(origin).netloc == request.host


class JitterBuffer:
    """Wi-Fi'den duzensiz gelen mono int16 sesi duzenli 10 ms bloklara cevirir."""

    START_MS, STEP_MS, MAX_MS = 40, 20, 200

    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        with self.lock:
            self.buf = bytearray()
            self.target_ms = self.START_MS
            self.primed = False
            self.underruns = 0

    def _bytes(self, ms):
        return ms * RATE // 1000 * 2

    def push(self, data: bytes):
        with self.lock:
            self.buf += data[: len(data) & ~1]
            # Gecikme birikmesin: hedefin 100 ms ustune cikarsa hedefe geri don
            if len(self.buf) > self._bytes(self.target_ms + 100):
                del self.buf[: len(self.buf) - self._bytes(self.target_ms)]

    def pull(self) -> bytes:
        n = BLOCK * 2
        with self.lock:
            if not self.primed:
                if len(self.buf) < self._bytes(self.target_ms):
                    return bytes(n)
                self.primed = True
            if len(self.buf) < n:
                out = bytes(self.buf) + bytes(n - len(self.buf))
                self.buf.clear()
                self.primed = False
                self.underruns += 1
                self.target_ms = min(self.MAX_MS, self.target_ms + self.STEP_MS)
                return out
            out = bytes(self.buf[:n])
            del self.buf[:n]
            return out


def to_stereo(mono: bytes) -> array.array:
    m = array.array("h", mono)
    s = array.array("h", bytes(len(mono) * 2))
    s[0::2] = m
    s[1::2] = m
    return s


class PhoneMic:
    """open_output() -> (write(mono_int16_bytes), close()); write cihaz hizinda bloklar."""

    def __init__(self, name, open_output):
        self.name = name            # programlarda secilecek mikrofonun adi (None = yok)
        self.open_output = open_output
        self.jitter = JitterBuffer()
        self.owner = None           # mikrofonu su an kullanan baglanti
        self.last = 0.0
        self.stop = None

    def claim(self, owner):
        """Son baglanan telefon mikrofonu devralir."""
        if self.owner == owner:
            return
        self.release(self.owner)
        self.owner = owner
        self.jitter.reset()
        self.stop = threading.Event()
        threading.Thread(target=self._play, args=(self.stop,), daemon=True).start()
        print(f"Telefon mikrofonu acildi -> {self.name}")

    def release(self, owner):
        if owner is None or self.owner != owner:
            return
        self.stop.set()
        self.owner = None
        print(f"Telefon mikrofonu kapandi (takilma: {self.jitter.underruns})")

    def _play(self, stop):
        while not stop.is_set():
            close = None
            try:
                write, close = self.open_output()
                while not stop.is_set():
                    write(self.jitter.pull())
            except Exception as e:
                print("Mikrofon cikisi hatasi:", e, file=sys.stderr)
                stop.wait(1)
            finally:
                if close:
                    try:
                        close()
                    except Exception:
                        pass

    # ---- web uclari ----
    async def ws(self, request):
        if not same_origin(request) or not self.name:
            raise web.HTTPForbidden()
        ws = web.WebSocketResponse(heartbeat=10, max_msg_size=1 << 16)
        await ws.prepare(request)
        owner = object()
        self.claim(owner)
        try:
            async for msg in ws:
                if msg.type == WSMsgType.BINARY:
                    if self.owner is not owner:
                        break  # baska telefon devraldi
                    self.jitter.push(msg.data)
                elif msg.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
                    break
        finally:
            self.release(owner)
        return ws

    async def post(self, request):
        """WebSocket acilamazsa (iOS bazen onaylanmamis sertifikada reddeder) yedek yol."""
        if not same_origin(request) or not self.name:
            raise web.HTTPForbidden()
        owner = "post:" + request.query.get("id", "")[:40]
        data = await request.content.read(1 << 16)
        if not data:
            self.release(owner)
            return web.Response(status=204)
        self.claim(owner)
        self.jitter.push(data)
        self.last = asyncio.get_running_loop().time()
        asyncio.get_running_loop().call_later(5, self._expire, owner)
        return web.Response(status=204)

    def _expire(self, owner):
        if self.owner == owner and asyncio.get_running_loop().time() - self.last > 4.9:
            self.release(owner)


async def listen(runner, first, ctx=None, tries=20):
    """first'ten baslayarak ilk bos portu acar; portu dondurur (yoksa None)."""
    for p in range(first, first + tries):
        try:
            await web.TCPSite(runner, "0.0.0.0", p, ssl_context=ctx).start()
            return p
        except OSError:
            print(f" Port {p} dolu (baska bir program kullaniyor), sonraki deneniyor...")
    return None


def add_routes(app, mic: PhoneMic, state: dict, clients: set, rate: int):
    async def config(request):
        return web.json_response({"https": state.get("https"), "mic": mic.name})

    async def stream(request):
        """PC sesi icin yedek yol: WebSocket acilamazsa duz HTTP akisi."""
        if not same_origin(request):
            raise web.HTTPForbidden()
        resp = web.StreamResponse(headers={"Content-Type": "application/octet-stream",
                                           "Cache-Control": "no-store", "X-Rate": str(rate)})
        await resp.prepare(request)
        q = asyncio.Queue()
        clients.add(q)
        try:
            while True:
                await resp.write(await q.get())
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            clients.discard(q)
        return resp

    app.router.add_get("/config", config)
    app.router.add_get("/stream", stream)
    app.router.add_get("/mic", mic.ws)
    app.router.add_post("/mic", mic.post)
