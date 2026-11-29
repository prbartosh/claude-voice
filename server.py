#!/usr/bin/env python3
"""Lokalny głos dla Claude (Supertonic 3 przez sherpa-onnx), jako serwer MCP (stdio).

  server.py              serwer MCP (uruchamiają go Claude Code i Claude Desktop); cienkie proxy do daemona
  server.py stop         przerywa mowę we wszystkich sesjach (hook UserPromptSubmit), bez daemona
  server.py mute [min]   wycisza mowę na min minut (domyślnie 60) i przerywa ją, bez daemona
  server.py unmute       wyłącza wyciszenie, bez daemona
  server.py say [--lang kod] "tekst"  test silnika bez MCP i bez daemona (bez --lang: język domyślny)
  server.py status       stan daemona (JSON), nie uruchamia go
  server.py shutdown     prosi działający daemon o wyjście, nie uruchamia go
  server.py daemon       wspólny daemon z modelem i kolejką mowy (startuje go serwer MCP)
"""
import array
import fcntl
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import uuid
from collections import deque

DIR = os.path.dirname(os.path.abspath(__file__))
MODEL = os.path.join(DIR, "model")
CONFIG = os.path.join(DIR, "config.json")
CONFIG_LOCK = os.path.join(DIR, "config.lock")  # flock na czas odczytu, zmiany i zapisu config.json
TOKEN = os.path.join(DIR, "current")  # wspólny dla wszystkich procesów: zmiana = przerwij
TMP = os.path.join(DIR, "tmp")
MUTE = os.path.join(DIR, "mute")  # wyciszenie: czas końca (epoch); wspólny dla wszystkich procesów
CACHE = os.path.join(DIR, "cache")  # WAV krótkich kawałków: <sha1>.wav
CACHE_CHARS = 80  # kawałki do tylu znaków (po słowniku) idą do cache
CACHE_FILES = 200  # limit plików w cache; nadmiar: najstarsze po mtime
MUTE_MAX = 1440  # najdłuższe wyciszenie w minutach (doba)
VOICES = os.path.join(DIR, "voices")
LOG = os.path.join(DIR, "voice.log")
SOCK = os.path.join(DIR, "daemon.sock")  # limit ścieżki Unix socketu na macOS: 104 bajty
DAEMON_LOCK = os.path.join(DIR, "daemon.lock")  # trzyma go daemon przez całe życie
SPAWN_LOCK = os.path.join(DIR, "spawn.lock")  # klienci na czas sprawdzania i startu daemona
AFPLAY = "/usr/bin/afplay"
IDLE = int(os.environ.get("CLAUDE_VOICE_IDLE", "600"))  # daemon kończy się po tylu sekundach ciszy
STALE = 600  # katalogi w tmp/ starsze niż 10 min to resztki po zabitych procesach (poza last-*)
SLOTS = 3  # głosy sesji: slot 0 = głos bazowy, 1 i 2 = warianty
LANG = "pl"  # domyślny język mowy, gdy config.json nie ma poprawnego "lang"
LANGS = frozenset("en ko ja ar bg cs da de el es et fi fr hi hr hu id it lt lv nl pl pt ro ru sk sl sv tr uk vi".split())  # Supertonic 3
DEFAULTS = {"voice": 5, "mix": {}, "speed": 1.05, "steps": 8, "threads": 4, "max_chars": 1200, "lexicon": {},
            "session_voices": True, "variants": None, "variant_weight": 0.6, "announce_project": True, "announce_speed": 1.0,
            "max_wait": 60, "max_queue": 3, "lang": LANG}

INSTRUCTIONS = """\
Lokalny syntezator mowy. Narzędzie speak odtwarza tekst na głośnikach użytkownika.

KIEDY MÓWIĆ (tylko w tych przypadkach):
- użytkownik w bieżącej wiadomości prosi o odpowiedź głosem (np. "powiedz", "na głos", "odpowiedz głosem", "przeczytaj mi");
- użytkownik włączył w tej rozmowie tryb rozmowy głosowej (np. "rozmawiajmy", "tryb głosowy", "mów do mnie"). Tryb trwa do końca rozmowy albo do "wyłącz głos" / "koniec rozmowy głosowej".
Poza tym nie wywołuj speak, nawet jeśli wiadomość wygląda na dyktowaną.

JAK MÓWIĆ:
- Wywołaj speak raz, na końcu tury, gdy odpowiedź jest gotowa (po pracy z innymi narzędziami). Przy długiej pracy w trybie rozmowy możesz najpierw powiedzieć jedno krótkie zdanie, np. "Sprawdzam, daj mi chwilę."
- Tekst dla speak to osobna, krótka wersja mówiona: 1-4 zdania, naturalny język mówiony. Bez markdownu, kodu, ścieżek, adresów URL, tabel, list i emoji. Gdy liczba lub skrót są niejednoznaczne, zapisz je słownie.
- Język: wypowiedzi domyślnie w języku o kodzie <LANG>, bez parametru lang. Inny język tylko, gdy użytkownik o to prosi (np. "powiedz to po angielsku"): wtedy cały tekst wypowiedzi w tym języku i lang z jego kodem (np. "en"). Jedna wypowiedź = jeden język.
- Obce słowa i nazwy w tekście dla speak zapisuj tak, jak wymawia je mówiący w języku wypowiedzi, razem z odmianą, po polsku np. "githab", "na githabie", "dżira", "w dżirze". Taka pisownia tylko w speak, na ekranie zostaje zwykła. Słownik wymowy (pronunciation) dalej poprawia to, co mimo tego brzmi źle (tylko w języku domyślnym).
- Pełna odpowiedź (kod, szczegóły, listy) zostaje normalnie w tekście na ekranie. Nie pisz na ekranie, że mówisz.
- Zmiana głosu lub tempa na prośbę użytkownika: voice_settings. Przerwanie: stop_speaking.
- Gdy użytkownik poprawia wymowę (np. "czytaj X jako Y", "źle wymawiasz X"): pronunciation z term i say. Potem pisz X normalnie, słownik zadziała sam.
- Gdy użytkownik prosi "powtórz", "co mówiłeś": replay, bez pisania nowej wypowiedzi.
- Gdy użytkownik mówi "wycisz się", "mam spotkanie" itp.: mute (domyślnie 60 minut, albo tyle, ile poda). "Możesz znów mówić": mute z minutes=0.
- Gdy speak zwraca, że jest wyciszone, nie ponawiaj mowy i nie proś o wyłączenie wyciszenia; odpowiedź zostaje na ekranie.
"""


def log(msg):
    try:
        if os.path.exists(LOG) and os.path.getsize(LOG) > 1_000_000:
            os.remove(LOG)
        with open(LOG, "a") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass


def tmp_name(path):
    """Unikalny plik tymczasowy do zapisu atomowego (kilka procesów i wątków naraz)."""
    return f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"


def config():
    cfg = dict(DEFAULTS)
    try:
        with open(CONFIG) as f:
            cfg.update(json.load(f))
    except (OSError, ValueError):
        pass
    return cfg


def cfg_num(cfg, key, lo, hi):
    """Liczba z konfiguracji w zakresie [lo, hi]; błędna wartość = domyślna."""
    try:
        v = float(cfg.get(key))
        if lo <= v <= hi:
            return v
    except (TypeError, ValueError):
        pass
    return float(DEFAULTS[key])


def default_lang(cfg):
    """Domyślny język mowy z konfiguracji (klucz lang); kod spoza LANGS = pl."""
    lang = cfg.get("lang")
    lang = lang.strip().lower() if isinstance(lang, str) else None
    return lang if lang in LANGS else LANG


def update_config(fn):
    """Zmiana config.json pod blokadą (wątki i procesy naraz): świeży odczyt, fn(cfg) zmienia słownik w miejscu,
    zapis atomowy, gdy coś się zmieniło. Zwraca wynik fn."""
    with open(CONFIG_LOCK, "a") as lf:  # osobne otwarcie przy każdym wywołaniu: flock działa też między wątkami
        fcntl.flock(lf, fcntl.LOCK_EX)
        cfg = {}
        try:
            with open(CONFIG) as f:
                cfg = json.load(f)
        except (OSError, ValueError):
            pass
        if not isinstance(cfg, dict):
            cfg = {}
        before = json.dumps(cfg, sort_keys=True)
        res = fn(cfg)
        if json.dumps(cfg, sort_keys=True) != before:
            tmp = tmp_name(CONFIG)
            with open(tmp, "w") as f:
                json.dump(cfg, f, indent=2, ensure_ascii=False)
            os.replace(tmp, CONFIG)
        return res


def save_config(changes):
    update_config(lambda cfg: cfg.update(changes))


# ---------- przerywanie (działa między procesami: Claude Code, Desktop, hook) ----------

def current_token():
    try:
        with open(TOKEN) as f:
            return f.read().strip()
    except OSError:
        return ""


def last_dir(cid):
    """Kawałki ostatniej wypowiedzi połączenia, do powtórki. Pod TMP, więc stop_all ubija też ich odtwarzanie."""
    return os.path.join(TMP, f"last-{cid}")


def clear_last():
    """Usuń całą pamięć powtórki (start i koniec daemona)."""
    try:
        for d in os.listdir(TMP):
            if d.startswith("last-"):
                shutil.rmtree(os.path.join(TMP, d), ignore_errors=True)
    except OSError:
        pass


def stop_all():
    tmp = tmp_name(TOKEN)
    with open(tmp, "w") as f:
        f.write(uuid.uuid4().hex)
    os.replace(tmp, TOKEN)
    subprocess.run(["/usr/bin/pkill", "-f", f"^{AFPLAY} {re.escape(TMP + os.sep)}"], capture_output=True)


# ---------- wyciszenie (plik mute, bez daemona) ----------

def muted_until():
    """Czas końca wyciszenia (epoch) albo None. Przeterminowany lub błędny plik = brak wyciszenia."""
    try:
        with open(MUTE) as f:
            until = float(f.read().strip())
    except (OSError, ValueError):
        return None
    return until if until > time.time() else None


def set_mute(minutes):
    """minutes > 0: wycisz do teraz + minutes i przerwij mowę; 0: wyłącz wyciszenie. Zwraca czas końca albo None."""
    if minutes <= 0:
        try:
            os.remove(MUTE)
        except FileNotFoundError:
            pass
        return None
    until = time.time() + minutes * 60
    tmp = tmp_name(MUTE)
    with open(tmp, "w") as f:
        f.write(f"{until:.0f}")
    os.replace(tmp, MUTE)  # najpierw plik, potem stop: żaden kawałek nie ruszy pomiędzy
    stop_all()
    return until


def hhmm(t):
    return time.strftime("%H:%M", time.localtime(t))


def mute_note(until):
    return f"Wyciszone do {hhmm(until)}, nic nie powiedziano."


# ---------- tekst ----------

def clean(md):
    """Siatka bezpieczeństwa, gdyby w tekście do mowy trafił markdown."""
    t = md
    t = re.sub(r"```.*?(```|$)", " ", t, flags=re.S)
    t = re.sub(r"^\s*\|.*\|\s*$", " ", t, flags=re.M)
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", t)
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"https?://\S+", "link", t)
    t = re.sub(r"`([^`]*)`", r"\1", t)
    t = re.sub(r"^\s{0,3}#{1,6}\s*", "", t, flags=re.M)
    t = re.sub(r"^\s*([-*+]|\d+[.)])\s+", "", t, flags=re.M)
    t = re.sub(r"(?<!\w)(\*\*|__|\*|_|~~)(\S.*?\S|\S)\1(?!\w)", r"\2", t)
    t = re.sub(r"^\s*>\s?", "", t, flags=re.M)
    t = re.sub(r"<[^>]+>", " ", t)
    t = re.sub(r"[—–]", ", ", t)
    lines = [ln.strip() for ln in t.splitlines()]
    t = " ".join(ln if ln[-1:] in ".!?:;," else ln + "." for ln in lines if ln)
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"\s+([.,!?;:])", r"\1", t)
    return re.sub(r"([.!?])\.+", r"\1", t)


def apply_lexicon(t, lex):
    """Słownik wymowy {"tekst": "jak czytać"}: całe słowa i frazy, bez względu na wielkość liter, dłuższe klucze najpierw.
    Jedno przejście, więc podstawiony tekst nie jest dopasowywany ponownie. Błędne wpisy pomija."""
    if not isinstance(lex, dict):
        return t
    items = {}
    for k, v in lex.items():
        if isinstance(k, str) and isinstance(v, str) and k.split() and v.strip():
            k = " ".join(k.split())
            items[k.casefold()] = (k, " ".join(v.split()))
    if not items:
        return t
    rules = sorted(items.values(), key=lambda kv: -len(kv[0]))
    pats = [re.escape(k).replace("\\ ", r"\s+") for k, _ in rules]  # spacja w kluczu: dowolny odstęp
    alts = "|".join(f"(?P<k{i}>{p})" for i, p in enumerate(pats))
    rx = re.compile(rf"(?<!\w)(?:{alts})(?!\w)", re.IGNORECASE | re.UNICODE)
    return rx.sub(lambda m: rules[int(m.lastgroup[1:])][1], t)  # funkcja, nie wzorzec: "\1" w say zostaje dosłownie


def project_label(project):
    """Zapowiedź projektu: nazwa z myślnikami i podkreśleniami jako spacje, z kropką; bez projektu "Claude Desktop."."""
    name = " ".join(re.sub(r"[-_]+", " ", project or "").split()).rstrip(".!?,;: ")
    return (name or "Claude Desktop") + "."


def announce_cfg(cfg):
    """Konfiguracja zapowiedzi projektu: własne tempo announce_speed (0.7-1.5, domyślnie 1.0), niezależne od speed."""
    return dict(cfg, speed=cfg_num(cfg, "announce_speed", 0.7, 1.5))


def truncate(t, limit, lang):
    """Utnij do limit znaków, najlepiej na końcu zdania; po polsku z dopiskiem, że reszta jest na ekranie."""
    if len(t) <= limit:
        return t
    cut = t[:limit]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return (cut[: end + 1] if end > limit * 0.5 else cut) + (" Resztę masz na ekranie." if lang == "pl" else "")


def chunks(t, first=120, size=280):
    """Pierwszy kawałek krótki (szybki start), kolejne generują się w trakcie odtwarzania."""
    out, cur = [], ""
    for s in re.split(r"(?<=[.!?])\s+", t):
        if cur and len(cur) + len(s) > (size if out else first):
            out.append(cur)
            cur = s
        else:
            cur = f"{cur} {s}".strip()
    if cur:
        out.append(cur)
    return out


# ---------- głosy ----------

def mixed_voice_file(mixes):
    """Plik głosów: wiersz k to ważona mieszanka presetów mixes[k], np. [{"5": 1.0}, {"5": 0.7, "6": 0.3}].
    Format voice.bin: nagłówek 6 x int64 (n,50,256,n,8,16), potem style_ttl [n,50,256] i style_dp [n,8,16]
    (float32, każdy wiersz o normie 1). Silnik wybiera wiersz przez gen.sid."""
    mixes = [{str(k): float(v) for k, v in sorted(m.items())} for m in mixes]
    key = json.dumps(mixes, sort_keys=True)
    out = os.path.join(VOICES, "voices-" + hashlib.sha1(key.encode()).hexdigest()[:12] + ".bin")
    if os.path.exists(out):
        return out
    raw = open(os.path.join(MODEL, "voice.bin"), "rb").read()
    n, t1, t2, _, d1, d2 = struct.unpack("<6q", raw[:48])
    data = array.array("f", raw[48:])

    def blend(mix, offset, rows, cols):
        total = sum(mix.values())
        res = [0.0] * (rows * cols)
        for sid, w in mix.items():
            base, w = offset + int(sid) * rows * cols, w / total
            for i in range(rows * cols):
                res[i] += data[base + i] * w
        for r in range(rows):
            row = res[r * cols:(r + 1) * cols]
            nrm = sum(x * x for x in row) ** 0.5 or 1.0
            res[r * cols:(r + 1) * cols] = [x / nrm for x in row]
        return res

    ttl, dp = array.array("f"), array.array("f")
    for m in mixes:
        ttl.extend(blend(m, 0, t1, t2))
        dp.extend(blend(m, n * t1 * t2, d1, d2))
    os.makedirs(VOICES, exist_ok=True)
    tmp = tmp_name(out)
    with open(tmp, "wb") as f:
        f.write(struct.pack("<6q", len(mixes), t1, t2, len(mixes), d1, d2))
        ttl.tofile(f)
        dp.tofile(f)
    os.replace(tmp, out)
    return out


def voice_rows(cfg):
    """Wiersze pliku głosów: głos bazowy (preset voice albo mix), przy session_voices także warianty dla slotów 1 i 2.
    Wariant = baza x (1 - variant_weight) + preset wariantu x variant_weight. variants null: dwa najbliższe numerem
    presety tej samej płci (0-4 żeńskie, 5-9 męskie) co preset bazowy (w mieszance: ten o największej wadze)."""
    mix = cfg.get("mix") or {}
    base = validate_mix(mix) if mix else {str(int(cfg["voice"])): 1.0}
    total = sum(base.values())
    base = {k: v / total for k, v in base.items()}
    if not cfg.get("session_voices"):
        return [base]
    main = int(max(base.items(), key=lambda kv: (kv[1], -int(kv[0])))[0])
    variants = cfg.get("variants")
    picked = []
    if isinstance(variants, list):
        for v in variants:
            try:
                if not isinstance(v, bool) and 0 <= int(v) <= 9 and int(v) == float(v):
                    picked.append(int(v))
            except (TypeError, ValueError):
                pass
    if not picked:
        group = range(0, 5) if main < 5 else range(5, 10)
        picked = sorted((p for p in group if p != main), key=lambda p: (abs(p - main), p))
    w = cfg_num(cfg, "variant_weight", 0.0, 1.0)  # 0: warianty równe głosowi bazowemu
    rows = [base]
    for v in picked[:SLOTS - 1]:
        row = {k: x * (1 - w) for k, x in base.items()}
        row[str(v)] = row.get(str(v), 0.0) + w
        rows.append({k: x for k, x in row.items() if x > 0})
    return rows


def validate_mix(mix):
    if not isinstance(mix, dict) or not mix:
        raise ValueError("mix musi być niepustym słownikiem, np. {\"5\": 0.6, \"7\": 0.4}")
    for k, v in mix.items():
        if str(k) not in [str(i) for i in range(10)] or float(v) <= 0:
            raise ValueError("klucze mix to numery głosów 0-9, wagi dodatnie")
    return {str(k): float(v) for k, v in mix.items()}


# ---------- cache krótkich kawałków ----------

def cache_get(key, dst):
    """Trafienie: skopiuj WAV z cache do dst (katalog roboczy w TMP, więc stop_all ubija jego odtwarzanie)."""
    src = os.path.join(CACHE, key + ".wav")
    try:
        shutil.copyfile(src, dst)
        os.utime(src)  # świeży mtime: najstarsze wypadają pierwsze
        return True
    except OSError:
        return False


def cache_put(key, src):
    """Zapisz WAV do cache (atomowo) i przytnij cache do CACHE_FILES najnowszych plików."""
    try:
        os.makedirs(CACHE, exist_ok=True)
        dst = os.path.join(CACHE, key + ".wav")
        tmp = tmp_name(dst)
        shutil.copyfile(src, tmp)
        os.replace(tmp, dst)
        files = []
        for name in os.listdir(CACHE):
            path = os.path.join(CACHE, name)
            try:
                mtime = os.path.getmtime(path)
            except OSError:
                continue
            if name.endswith(".wav"):
                files.append((mtime, path))
            elif name.endswith(".tmp") and time.time() - mtime > STALE:  # resztki po zabitych procesach
                os.remove(path)
        files.sort()
        for _, path in files[:max(0, len(files) - CACHE_FILES)]:
            try:
                os.remove(path)
            except FileNotFoundError:
                pass
    except OSError as e:
        log(f"cache: {e!r}")


# ---------- silnik ----------

class Speaker:
    def __init__(self):
        self.q = deque()  # niezaczęte zlecenia (dict: cid, token, text, lang, project, deadline); wspólne dla wszystkich sesji
        self.lock = threading.Lock()
        self.cond = threading.Condition(self.lock)  # worker czeka na zlecenia; zmiany kolejki tylko pod self.lock
        self.engine = None
        self.engine_key = None
        self.last_error = None
        self.player = None
        self.work = None
        self.playing = None  # id połączenia, którego mowa właśnie gra (zmiana pod self.lock)
        self.prev_cid = None  # połączenie, którego mowa ostatnio ruszyła (tylko wątek workera): zmiana = zapowiedź
        self.gone = set()  # zamknięte połączenia: ich mowa nie gra
        self.last = {}  # id połączenia -> ostatnia wypowiedź {"text", "lang", "wavs", "complete"} (tylko daemon)
        self.slots = {}  # id połączenia -> slot głosu (od pierwszej mowy do rozłączenia)
        self.projects = {}  # id połączenia -> nazwa projektu z ostatniego zlecenia
        self.clients = 0
        self.exiting = False

    @staticmethod
    def voice(cfg, slot=0):
        """(plik głosów, sid): jeden silnik, głos sesji = wiersz pliku głosów."""
        rows = voice_rows(cfg)
        return mixed_voice_file(rows), min(max(int(slot), 0), len(rows) - 1)

    def _engine(self, cfg, slot, lang):
        import sherpa_onnx as so

        voice_file, sid = self.voice(cfg, slot)
        key = (voice_file, int(cfg["threads"]))
        if self.engine is None or self.engine_key != key:
            m = MODEL
            model = so.OfflineTtsModelConfig(
                supertonic=so.OfflineTtsSupertonicModelConfig(
                    duration_predictor=f"{m}/duration_predictor.int8.onnx",
                    text_encoder=f"{m}/text_encoder.int8.onnx",
                    vector_estimator=f"{m}/vector_estimator.int8.onnx",
                    vocoder=f"{m}/vocoder.int8.onnx",
                    tts_json=f"{m}/tts.json",
                    unicode_indexer=f"{m}/unicode_indexer.bin",
                    voice_style=voice_file,
                ),
                num_threads=int(cfg["threads"]),
            )
            self.engine = None  # stary silnik zwolniony przed wczytaniem nowego
            self.engine = so.OfflineTts(so.OfflineTtsConfig(model=model))
            self.engine_key = key
        gen = so.GenerationConfig()
        gen.sid = sid
        gen.speed = float(cfg["speed"])
        gen.num_steps = int(cfg["steps"])
        gen.extra = {"lang": lang}  # gen.extra["lang"] = ... nie działa: getter zwraca kopię
        return so, self.engine, gen

    def cancelled(self, cid, token):
        """Mowa anulowana: wyjście daemona, rozłączenie, stop albo wyciszenie (zlecenie wypada, nie czeka na koniec wyciszenia)."""
        return self.exiting or cid in self.gone or token != current_token() or muted_until() is not None

    def render(self, part, path, cfg, slot, lang):
        """Zapisz WAV z tekstem part (już po słowniku) do path w języku lang. Kawałki do CACHE_CHARS znaków: z cache
        albo do cache, klucz to tekst, plik głosów, sid, speed, steps i język. Silnik wczytywany tylko przy syntezie."""
        key = None
        if len(part) <= CACHE_CHARS:
            voice_file, sid = self.voice(cfg, slot)
            raw = json.dumps([part, os.path.basename(voice_file), sid, float(cfg["speed"]), int(cfg["steps"]), lang], ensure_ascii=False)
            key = hashlib.sha1(raw.encode()).hexdigest()
            if cache_get(key, path):
                return
        so, tts, gen = self._engine(cfg, slot, lang)
        audio = tts.generate(part, gen)
        if not so.write_wave(path, audio.samples, audio.sample_rate):
            raise RuntimeError(f"write_wave failed: {path}")
        if key:
            cache_put(key, path)

    def remove_jobs(self, cid):
        """Usuń niezaczęte zlecenia połączenia. Pod self.lock."""
        kept = [j for j in self.q if j["cid"] != cid]
        self.q.clear()
        self.q.extend(kept)

    def expire(self):
        """Zlecenia, które czekały dłużej niż max_wait, wypadają. Pod self.lock."""
        now = time.monotonic()
        while any(j["deadline"] < now for j in self.q):
            for j in self.q:
                if j["deadline"] < now:
                    self.q.remove(j)
                    log(f"kolejka: zlecenie połączenia {j['cid']} czekało za długo, wypada")
                    break

    def forget(self, cid):
        """Usuń pamięć powtórki połączenia. Bez self.lock; tylko gdy worker nie gra już mowy tego połączenia."""
        self.last.pop(cid, None)
        shutil.rmtree(last_dir(cid), ignore_errors=True)

    def drop(self, cid):
        """Połączenie zamknięte: usuń jego zlecenia i slot, przerwij odtwarzanie tylko, gdy gra jego mowa."""
        with self.lock:
            self.gone.add(cid)
            self.slots.pop(cid, None)
            self.projects.pop(cid, None)
            self.remove_jobs(cid)
            busy = self.playing == cid
            if busy and self.player and self.player.poll() is None:
                self.player.terminate()
        if not busy:
            self.forget(cid)  # gdy gra jego mowa, sprząta worker po jej końcu

    def play(self, cid, token, text, keep=False, slot=0, announce=None, lang=None):
        """Powiedz tekst w języku lang (None: domyślny z konfiguracji). keep: zachowaj kawałki w last_dir(cid) do powtórki
        (daemon). announce: zapowiedź przed tekstem."""
        cfg = config()
        lang = lang or default_lang(cfg)
        self.synth(cid, token, truncate(clean(text), int(cfg["max_chars"]), lang), cfg, keep, slot, announce, lang)

    def start(self, cid, token, path):
        """Uruchom afplay dla kawałka, chyba że mowę anulowano. Ten sam lock co drop(): po anulowaniu żaden kawałek już nie ruszy."""
        with self.lock:
            if self.cancelled(cid, token):
                return False
            self.player = subprocess.Popen([AFPLAY, path])
            self.prev_cid = cid
            return True

    def synth(self, cid, token, spoken, cfg, keep, slot, announce, lang):
        """Synteza i odtwarzanie tekstu już po clean() i truncate() w języku lang. Słownik wymowy tuż przed
        syntezą, tylko w języku domyślnym. Zapowiedź (gdy announce i announce_project) to osobny pierwszy kawałek w języku
        domyślnym, poza pamięcią powtórki."""
        base = default_lang(cfg)
        os.makedirs(TMP, exist_ok=True)
        for d in os.listdir(TMP):  # resztki po procesach zabitych w trakcie mowy; last-* sprząta daemon
            old = os.path.join(TMP, d)
            try:
                if not d.startswith("last-") and time.time() - os.path.getmtime(old) > STALE:
                    shutil.rmtree(old, ignore_errors=True)
            except OSError:
                pass
        if keep:  # nowa wypowiedź sesji zastępuje poprzednią
            work = last_dir(cid)
            shutil.rmtree(work, ignore_errors=True)
            os.makedirs(work)
            last = self.last[cid] = {"text": spoken, "lang": lang, "wavs": [], "complete": False}
        else:
            work = tempfile.mkdtemp(dir=TMP)
        lex = cfg.get("lexicon")
        parts = [("a", apply_lexicon(announce, lex), False)] if announce and cfg.get("announce_project") else []
        parts += [(str(i), p, True) for i, p in enumerate(chunks(apply_lexicon(spoken, lex) if lang == base else spoken))]
        self.work = work
        self.player = None
        ok = True  # kompletna: każdy afplay skończył się kodem 0 i nic jej nie anulowało
        try:
            for name, part, own in parts:
                if self.cancelled(cid, token):
                    ok = False
                    break
                path = os.path.join(work, f"{name}.wav")
                self.render(part, path, cfg if own else announce_cfg(cfg), slot, lang if own else base)
                if keep and own:
                    last["wavs"].append(path)
                if self.player and self.player.wait() != 0:
                    ok = False
                if not self.start(cid, token, path):
                    ok = False
                    break
            if self.player and self.player.wait() != 0:
                ok = False
            if keep:
                last["complete"] = ok and not self.cancelled(cid, token)
        finally:
            if self.player and self.player.poll() is None:
                self.player.terminate()
            if not keep:
                shutil.rmtree(work, ignore_errors=True)
            self.work = None

    def replay(self, cid, token, slot=0, announce=None):
        """Powtórz ostatnią wypowiedź połączenia: kompletna gra zapisane kawałki bez syntezy (poza ewentualną zapowiedzią),
        przerwana syntezuje się od nowa."""
        last = self.last.get(cid)
        if not last:
            return
        cfg = config()
        if not (last["complete"] and last["wavs"] and all(os.path.exists(p) for p in last["wavs"])):
            return self.synth(cid, token, last["text"], cfg, True, slot, announce, last["lang"])  # brak pliku: np. sprzątanie starej wersji
        paths = list(last["wavs"])
        if announce and cfg.get("announce_project") and not self.cancelled(cid, token):
            path = os.path.join(last_dir(cid), "a.wav")
            self.render(apply_lexicon(announce, cfg.get("lexicon")), path, announce_cfg(cfg), slot, default_lang(cfg))
            paths.insert(0, path)
        self.player = None
        try:
            for path in paths:
                if self.player:
                    self.player.wait()
                if not self.start(cid, token, path):
                    break
            if self.player:
                self.player.wait()
        finally:
            if self.player and self.player.poll() is None:
                self.player.terminate()


# ---------- daemon: jeden na komputer, trzyma model i kolejkę ----------

def daemon():
    if os.fork():  # rodzic wychodzi od razu: daemon ma ppid=1 i nie zostaje zombie
        os._exit(0)
    os.setsid()
    os.chdir("/")  # nie trzymaj katalogu sesji, która wystartowała daemon
    try:
        run_daemon()
    except Exception:
        log("daemon: " + traceback.format_exc())
        os._exit(1)


def run_daemon():
    lock = open(DAEMON_LOCK, "a")  # referencja przez całe życie procesu = flock trzymany
    for _ in range(60):  # stary daemon może właśnie wychodzić
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            time.sleep(0.05)
    else:
        os._exit(0)
    threading.excepthook = lambda a: log("daemon: " + "".join(traceback.format_exception(a.exc_type, a.exc_value, a.exc_traceback)))
    clear_last()  # resztki poprzedniego daemona; dopiero z daemon.lock, żeby nie ruszyć żywego
    try:
        os.unlink(SOCK)
    except FileNotFoundError:
        pass
    os.umask(0o077)
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(SOCK)
    os.chmod(SOCK, 0o600)
    srv.listen(16)
    sp = Speaker()
    log(f"daemon start pid {os.getpid()}")

    def quit_now(why, only_if_idle=False):
        with sp.lock:  # ten sam lock co przyjęcie speak: albo zlecenie weszło, albo trafi na exiting
            if only_if_idle and sp.q:
                return
            sp.exiting = True
            srv.close()
            try:
                os.unlink(SOCK)  # trzymamy daemon.lock, więc to nasz socket
            except OSError:
                pass
            if sp.player and sp.player.poll() is None:
                sp.player.terminate()
        if sp.work:
            shutil.rmtree(sp.work, ignore_errors=True)
        clear_last()
        log(f"daemon koniec pid {os.getpid()}: {why}")
        os._exit(0)

    def worker():
        idle_since = time.monotonic()
        while True:
            job = None
            with sp.lock:  # playing zmieniane pod lockiem: drop() wie, kto sprząta pamięć powtórki
                while job is None:
                    sp.expire()
                    while sp.q and job is None:
                        j = sp.q.popleft()
                        if not sp.cancelled(j["cid"], j["token"]):
                            job = j
                    left = idle_since + IDLE - time.monotonic()
                    if job is None and left <= 0:
                        break
                    if job is None:
                        sp.cond.wait(left)
                if job is not None:
                    cid, token = job["cid"], job["token"]
                    slot = sp.slots.get(cid, 0)
                    sp.playing = cid
            if job is None:
                quit_now("bezczynność", only_if_idle=True)  # bierze sp.lock sam i sprawdza kolejkę jeszcze raz
                continue
            announce = project_label(job["project"]) if sp.prev_cid not in (None, cid) else None  # zmiana mówiącego
            try:
                if job["text"] is None:
                    sp.replay(cid, token, slot, announce)
                else:
                    sp.play(cid, token, job["text"], keep=True, slot=slot, announce=announce, lang=job["lang"])
                sp.last_error = None
            except Exception as e:
                sp.last_error = repr(e)
                log(f"tts error: {e!r}")
            with sp.lock:
                sp.playing = None
                closed = cid in sp.gone
            if closed:
                sp.forget(cid)
            idle_since = time.monotonic()

    def handle(conn, cid):
        with sp.lock:
            sp.clients += 1
        try:
            with conn, conn.makefile("rb") as rf:
                for line in rf:
                    req = json.loads(line)
                    op = req.get("op")
                    if op in ("speak", "replay"):  # replay: tekst None, worker gra ostatnią wypowiedź połączenia
                        cfg = config()
                        max_wait, max_queue = cfg_num(cfg, "max_wait", 1, 86400), int(cfg_num(cfg, "max_queue", 1, 100))
                        project = req.get("project")
                        project = str(project)[:100] if project else None  # brak pola (stary klient): None
                        text = str(req.get("text", "")) if op == "speak" else None
                        lang = req.get("lang")
                        lang = lang if isinstance(lang, str) and lang in LANGS else default_lang(cfg)  # brak pola: domyślny z config.json
                        spoken = truncate(clean(text), int(cfg["max_chars"]), lang) if text is not None else None  # jak w play()
                        pref = req.get("slot")  # slot z poprzedniego życia daemona (klient go pamięta)
                        with sp.lock:
                            if sp.exiting:
                                return  # bez odpowiedzi: klient ponowi i wystartuje nowy daemon
                            if op == "replay" and cid not in sp.last:
                                res = {"ok": False, "empty": True}
                            else:
                                if op == "speak":
                                    sp.remove_jobs(cid)  # nowa wypowiedź zastępuje niezaczęte zlecenia tej sesji
                                    if spoken:  # pamięć powtórki od przyjęcia: replay zadziała też po wyrzuceniu zlecenia
                                        sp.last[cid] = {"text": spoken, "lang": lang, "wavs": [], "complete": False}
                                if cid not in sp.slots:  # pierwsza mowa: slot preferowany, gdy wolny, inaczej najniższy wolny, gdy brak wolnych ostatni
                                    free = set(range(SLOTS)) - set(sp.slots.values())
                                    sp.slots[cid] = pref if type(pref) is int and pref in free else min(free, default=SLOTS - 1)
                                sp.projects[cid] = project
                                sp.q.append({"cid": cid, "token": current_token(), "text": text, "lang": lang, "project": project,
                                             "deadline": time.monotonic() + max_wait})
                                sp.expire()
                                while len(sp.q) > max_queue:
                                    old = sp.q.popleft()
                                    log(f"kolejka: pełna, wypada najstarsze zlecenie połączenia {old['cid']}")
                                sp.cond.notify()
                                res = {"ok": True, "last_error": sp.last_error, "slot": sp.slots[cid]}
                    elif op == "status":
                        with sp.lock:
                            sp.expire()
                            now = time.monotonic()
                            res = {"running": True, "pid": os.getpid(), "queue": len(sp.q), "playing": sp.playing is not None,
                                   "model_loaded": sp.engine is not None, "clients": sp.clients,
                                   "speaking": sp.playing, "you": cid,
                                   "slots": [{"cid": c, "slot": s, "project": sp.projects.get(c)} for c, s in sorted(sp.slots.items())],
                                   "queued": [{"cid": j["cid"], "project": j["project"], "replay": j["text"] is None,
                                               "left_s": round(j["deadline"] - now, 1)} for j in sp.q]}
                    elif op == "shutdown":
                        conn.sendall(b'{"ok": true}\n')
                        quit_now("shutdown")
                    else:
                        res = {"ok": False, "error": f"nieznana operacja {op!r}"}
                    conn.sendall((json.dumps(res) + "\n").encode())
        except (OSError, ValueError) as e:
            log(f"daemon: połączenie {cid}: {e!r}")
        finally:
            with sp.lock:
                sp.clients -= 1
            sp.drop(cid)

    def on_term(*_):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)  # drugi SIGTERM w trakcie quit_now zakleszczyłby sp.lock
        quit_now("SIGTERM")

    signal.signal(signal.SIGTERM, on_term)  # wątek główny nigdy nie trzyma sp.lock
    threading.Thread(target=worker, daemon=True).start()
    cid = 0
    while True:
        try:
            conn, _ = srv.accept()
        except OSError:
            if sp.exiting:  # listener zamknięty przez quit_now, za chwilę os._exit
                threading.Event().wait()
            raise
        cid += 1
        threading.Thread(target=handle, args=(conn, cid), daemon=True).start()


# ---------- klient daemona (cienki serwer MCP i CLI) ----------

def connect():
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(5)  # zawieszony daemon ma dać błąd narzędzia, nie wiszące wywołanie
    try:
        s.connect(SOCK)
    except OSError:
        s.close()
        raise
    return s


def connect_or_spawn():
    try:
        return connect()
    except OSError:
        pass
    deadline = time.monotonic() + 15  # wspólny limit: kolejne sesje nie czekają po kolei, gdy daemon nie wstaje
    with open(SPAWN_LOCK, "a") as lf:
        while True:
            try:
                fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise TimeoutError("start daemona trwa za długo")
                time.sleep(0.05)
        try:
            return connect()
        except OSError:
            pass
        p = subprocess.Popen([sys.executable, os.path.abspath(__file__), "daemon"], start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
        try:
            p.wait(timeout=5)  # pośredni proces wychodzi zaraz po fork
        except subprocess.TimeoutExpired:
            pass
        deadline = min(deadline, time.monotonic() + 10)
        while True:
            try:
                return connect()
            except OSError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.05)


class Client:
    """Jedno trwałe połączenie na sesję MCP. Zamknięcie go (koniec procesu) anuluje mowę tej sesji w daemonie."""

    def __init__(self):
        self.lock = threading.Lock()
        self.sock = self.rf = None

    def close(self):
        for f in (self.rf, self.sock):
            if f:
                try:
                    f.close()
                except OSError:
                    pass
        self.sock = self.rf = None

    def request(self, obj):
        data = (json.dumps(obj) + "\n").encode()
        with self.lock:
            for retry in (False, True):
                if self.sock is None:
                    self.sock = connect_or_spawn()  # błąd startu daemona nie jest ponawiany
                    self.rf = self.sock.makefile("rb")
                try:
                    self.sock.sendall(data)
                    line = self.rf.readline()
                    if line:
                        return json.loads(line)
                    err = ConnectionError("daemon zamknął połączenie")
                except (OSError, ValueError) as e:
                    err = e
                self.close()
                if retry:
                    raise err


def daemon_call(op):
    """status / shutdown z CLI: tylko gdy daemon działa, nigdy go nie startuje."""
    try:
        s = connect()
    except OSError:
        return None
    try:
        with s, s.makefile("rb") as rf:
            s.sendall((json.dumps({"op": op}) + "\n").encode())
            res = json.loads(rf.readline() or "null")
            if op == "shutdown":
                rf.read()  # EOF = daemon wyszedł
            return res
    except (OSError, ValueError):
        return None


# ---------- MCP ----------

def serve():
    from mcp.server.mcpserver import MCPServer

    client = Client()
    mcp = MCPServer("voice", instructions=INSTRUCTIONS.replace("<LANG>", default_lang(config())))
    try:  # Claude Code uruchamia serwer w katalogu projektu, Claude Desktop w "/"
        cwd = os.path.realpath(os.getcwd())
        project = None if cwd in ("/", os.path.realpath(os.path.expanduser("~"))) else os.path.basename(cwd) or None
    except OSError:
        project = None

    slot = []  # slot głosu od daemona: po jego restarcie (np. po bezczynności) sesja prosi o ten sam

    def send(req):
        """(odpowiedź daemona, None) albo (None, komunikat błędu po polsku)."""
        if slot:
            req = dict(req, slot=slot[0])
        try:
            res = client.request(req)
        except (OSError, ValueError) as e:
            log(f"daemon niedostępny: {e!r}")
            return None, f"Błąd: usługa mowy nie odpowiada ({e!r}). Szczegóły w {LOG}."
        if res.get("error"):
            return None, f"Błąd usługi mowy: {res['error']}"
        if type(res.get("slot")) is int:  # brak pola: daemon sprzed tej zmiany
            slot[:] = [res["slot"]]
        return res, None

    def send_speak(text, lang=None):
        """Mowa przez daemon; przy wyciszeniu od razu komunikat, bez kontaktu z daemonem (i bez jego startu)."""
        until = muted_until()
        if until:
            return None, mute_note(until)
        return send({"op": "speak", "text": text, "project": project} | ({"lang": lang} if lang else {}))

    @mcp.tool()
    def speak(text: str, lang: str | None = None) -> str:
        """Powiedz tekst na głos (lokalnie). Zwraca od razu, mowa leci w tle.
        Tekst: krótka wersja mówiona, 1-4 zdania, bez markdownu, kodu, ścieżek i URL-i.
        lang: opcjonalny kod języka wypowiedzi, np. en, de, uk; bez niego język domyślny. Tylko gdy użytkownik prosi o inny język.
        Nowe wywołanie zastępuje Twoją wypowiedź, która jeszcze nie zaczęła grać."""
        lang = (lang or "").strip().lower() or None
        if lang and lang not in LANGS:
            return f"Nieznany kod języka {lang!r}, nic nie powiedziano. Obsługiwane: {', '.join(sorted(LANGS))}."
        if not os.path.exists(os.path.join(MODEL, "voice.bin")):
            return "Błąd: brak modelu. Uruchom ponownie install.sh."
        spoken = clean(text)
        if not spoken:
            return "Pusty tekst, nic nie powiedziano."
        res, err = send_speak(spoken, lang)
        if err:
            return err
        note = f" Uwaga, poprzednia próba: {res['last_error']}" if res.get("last_error") else ""
        return f"Mówię (ok. {max(1, round(len(spoken) / 14))} s).{note}"

    @mcp.tool()
    def stop_speaking() -> str:
        """Natychmiast przerwij mowę (także w innych sesjach Claude)."""
        stop_all()
        return "Przerwano."

    @mcp.tool()
    def voice_settings(
        voice: int | None = None,
        mix: dict[str, float] | None = None,
        speed: float | None = None,
        session_voices: bool | None = None,
        announce_project: bool | None = None,
        preview: bool = True,
    ) -> str:
        """Pokaż lub zmień głos (zmiana jest trwała).
        voice: preset 0-9 (0-4 żeńskie, 5-9 męskie); wyłącza mieszankę.
        mix: własny głos jako mieszanka presetów z wagami, np. {"5": 0.6, "7": 0.4}.
        speed: tempo 0.7-1.5 (1.0 normalne).
        session_voices: równoległe sesje Claude mówią lekko różnymi wariantami głosu.
        announce_project: gdy zmienia się mówiąca sesja, najpierw krótko mów nazwę projektu.
        preview: po zmianie głosu, mieszanki albo tempa powiedz próbne zdanie.
        Bez argumentów zwraca aktualne ustawienia."""
        changes = {}
        if voice is not None:
            if not 0 <= voice <= 9:
                return "voice musi być w zakresie 0-9."
            changes.update(voice=voice, mix={})
        if mix is not None:
            try:
                changes["mix"] = validate_mix(mix)
            except ValueError as e:
                return f"Błąd: {e}"
        if speed is not None:
            if not 0.7 <= speed <= 1.5:
                return "speed musi być w zakresie 0.7-1.5."
            changes["speed"] = speed
        if session_voices is not None:
            changes["session_voices"] = bool(session_voices)
        if announce_project is not None:
            changes["announce_project"] = bool(announce_project)
        err = None
        if changes:
            save_config(changes)
            if preview and changes.keys() & {"voice", "mix", "speed"}:  # podgląd tylko przy zmianie brzmienia
                if not muted_until():
                    stop_all()
                if default_lang(config()) == "pl":
                    _, err = send_speak("Tak teraz brzmi mój głos. Daj znać, czy zostawić.")
                else:
                    _, err = send_speak("This is how my voice sounds now. Let me know if I should keep it.", "en")
        cfg = config()
        who = f"mieszanka {cfg['mix']}" if cfg.get("mix") else f"preset {cfg['voice']} ({'żeński' if int(cfg['voice']) < 5 else 'męski'})"
        state = (f"Głos: {who}, tempo {cfg['speed']}. "
                 f"Głosy sesji: {'włączone' if cfg.get('session_voices') else 'wyłączone'}, "
                 f"zapowiedź projektu: {'włączona' if cfg.get('announce_project') else 'wyłączona'}. "
                 "Presety: 0-4 żeńskie, 5-9 męskie.")
        until = muted_until()
        if until and not err:
            state += f" Wyciszone do {hhmm(until)}."
        return ("Zapisano. " if changes else "") + state + (f" {err}" if err else "")

    @mcp.tool()
    def pronunciation(term: str | None = None, say: str | None = None, remove: bool = False, preview: bool = True) -> str:
        """Słownik wymowy (zmiana trwała, działa we wszystkich sesjach). Używaj, gdy użytkownik poprawia wymowę.
        Bez argumentów: lista wpisów.
        term + say: dodaj lub zmień wpis, np. term="Jira", say="Dżira".
        term + remove=true: usuń wpis.
        preview: po dodaniu powiedz przykładowe zdanie z tym słowem.
        Dopasowanie: całe słowo lub fraza (może mieć spacje, kropki, myślniki), bez względu na wielkość liter,
        dłuższe wpisy mają pierwszeństwo. Odmiana nie jest rozpoznawana: wpis "Jira" nie zmieni "Jirze",
        formy odmienione dodaj osobnymi wpisami."""
        lex = config().get("lexicon")
        lex = dict(lex) if isinstance(lex, dict) else {}
        if term is None:
            if say is not None or remove:
                return "Podaj term, czyli słowo albo frazę ze słownika."
            if not lex:
                return "Słownik wymowy jest pusty."
            return "Słownik wymowy: " + "; ".join(f'"{k}" czytam jako "{v}"' for k, v in sorted(lex.items(), key=lambda kv: str(kv[0]).casefold()))
        term = " ".join(term.split())
        if not term:
            return "term nie może być pusty."

        def same(lex):  # wpisy tego terminu, bez wielkości liter, jak dopasowanie
            return [k for k in lex if " ".join(str(k).split()).casefold() == term.casefold()]

        def edit_lexicon(fn):
            """fn(lex) zmienia świeżo odczytany słownik pod blokadą config.json; zwraca wynik fn."""
            def change(cfg):
                lex = cfg.get("lexicon")
                lex = dict(lex) if isinstance(lex, dict) else {}
                res = fn(lex)
                cfg["lexicon"] = lex
                return res
            return update_config(change)

        if remove:
            def drop(lex):
                found = same(lex)
                for k in found:
                    del lex[k]
                return bool(found)
            if not edit_lexicon(drop):
                return f'Nie ma wpisu "{term}".'
            return f'Usunięto wpis "{term}".'
        if say is None:
            found = same(lex)
            if found:
                return f'"{found[0]}" czytam jako "{lex[found[0]]}". Zmiana: podaj say, usunięcie: remove=true.'
            return "Podaj say (jak czytać) albo remove=true."
        say = " ".join(say.split())
        if not say:
            return "say nie może być pusty."
        # słownik działa na tekście po clean(), tylko w języku domyślnym: poza pl próbką jest samo słowo
        sample = clean(f"Teraz czytam to tak: {term}." if default_lang(config()) == "pl" else f"{term}.")
        if "\ue000" not in apply_lexicon(sample, {term: "\ue000"}):
            return ("Tego wpisu nie da się dopasować: przed mową tekst jest czyszczony z formatowania "
                    "(np. podkreślenia, gwiazdki, backticki, długi myślnik). Podaj słowo tak, jak wygląda w zwykłym zdaniu.")

        def put(lex):
            for k in same(lex):
                del lex[k]
            lex[term] = say
        edit_lexicon(put)
        err = None
        if preview:
            if not muted_until():
                stop_all()
            _, err = send_speak(sample)
        return f'Zapisano: "{term}" czytam jako "{say}".' + (f" {err}" if err else "")

    @mcp.tool()
    def replay() -> str:
        """Powtórz ostatnią wypowiedź z tej rozmowy, gdy użytkownik prosi "powtórz" albo "co mówiłeś".
        Nie pisz wtedy nowego tekstu do speak. Po dłuższej ciszy usługa mowy się wyłącza i pamięć powtórki znika."""
        until = muted_until()
        if until:
            return mute_note(until)
        res, err = send({"op": "replay", "project": project})
        if err:
            return err
        if res.get("empty"):
            return "Nie mam czego powtórzyć. Po dłuższej ciszy usługa mowy się wyłącza i pamięć powtórki znika."
        return "Powtarzam."

    @mcp.tool()
    def mute(minutes: int = 60) -> str:
        """Tryb spotkania: wycisz mowę na podaną liczbę minut (domyślnie 60) we wszystkich sesjach i przerwij to,
        co właśnie gra. minutes=0 wyłącza wyciszenie. Używaj, gdy użytkownik mówi "wycisz się", "mam spotkanie"
        (mute) albo "możesz znów mówić" (minutes=0)."""
        if not 0 <= minutes <= MUTE_MAX:
            return f"minutes musi być w zakresie 0-{MUTE_MAX}."
        until = set_mute(minutes)
        return f"Wyciszone do {hhmm(until)}." if until else "Wyciszenie wyłączone."

    signal.signal(signal.SIGTERM, lambda *_: os._exit(0))  # zamknięty socket = daemon anuluje mowę tej sesji
    mcp.run("stdio")


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "serve"
    if cmd == "stop":
        stop_all()
    elif cmd == "mute":
        try:
            minutes = int(sys.argv[2]) if len(sys.argv) > 2 else 60
            if not 0 <= minutes <= MUTE_MAX:
                raise ValueError
        except ValueError:
            sys.exit(f"Użycie: server.py mute [minuty 0-{MUTE_MAX}, domyślnie 60; 0 wyłącza]")
        until = set_mute(minutes)
        print(f"Wyciszone do {hhmm(until)}." if until else "Wyciszenie wyłączone.")
    elif cmd == "unmute":
        set_mute(0)
        print("Wyciszenie wyłączone.")
    elif cmd == "say":
        args, lang = sys.argv[2:], None
        if args[:1] == ["--lang"]:
            lang = (args[1] if len(args) > 1 else "").strip().lower()
            if lang not in LANGS:
                sys.exit(f"Nieznany kod języka {lang!r}. Obsługiwane: {', '.join(sorted(LANGS))}")
            args = args[2:]
        until = muted_until()
        if until:
            print(mute_note(until), file=sys.stderr)  # kod 0: install.sh (set -e) nie przerywa się na teście głosu
            return
        Speaker().play(0, current_token(), " ".join(args) or "Cześć, lokalny głos działa.", lang=lang)
    elif cmd == "serve":
        serve()
    elif cmd == "daemon":
        daemon()
    elif cmd == "status":
        print(json.dumps(daemon_call("status") or {"running": False}))
    elif cmd == "shutdown":
        daemon_call("shutdown")
    else:
        print(__doc__, file=sys.stderr)


if __name__ == "__main__":
    main()
