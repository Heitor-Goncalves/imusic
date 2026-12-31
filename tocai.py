"""Tocai: janela para baixar musicas do YouTube ja com nome, album e capa.

Usa o yt-dlp. As opcoes de download seguem o projeto
Download-Simply-Videos-From-YouTube, de Pierre-Henry Soria (licenca MIT).
"""
import base64
import difflib
import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
import webbrowser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from mutagen.id3 import APIC, ID3, TALB, TDRC, TIT2, TPE1, TPE2, TRCK
from mutagen.mp4 import MP4, MP4Cover
from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadCancelled, sanitize_filename

EXECUTAVEL = getattr(sys, "frozen", False)
RECURSOS = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
DADOS = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "Tocai"
DADOS.mkdir(parents=True, exist_ok=True)
# O executavel leva o ffmpeg e o motor de JavaScript dentro da pasta "bin".
os.environ["PATH"] = str(RECURSOS / "bin") + os.pathsep + os.environ.get("PATH", "")

SIMULTANEAS, MAX_RETRIES = 3, 3
CORES = ("azul", "rosa", "roxo", "grafite")
CONFIG = DADOS / "config.json"
TOKEN = secrets.token_urlsafe(24)
SEM_JANELA = getattr(subprocess, "CREATE_NO_WINDOW", 0)
HOSTS_YT = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}
MAX_CORPO = 16 * 1024 * 1024
VERSAO = "1.0.0"
logging.basicConfig(
    filename=DADOS / "tocai.log", encoding="utf-8", level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("tocai")


class ErroAmigavel(Exception):
    """Erro com texto pronto para mostrar na tela."""


# ---------------------------------------------------------------- textos

def norm(texto):
    texto = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode().lower()
    texto = re.sub(r"[\(\[].*?[\)\]]", " ", texto)
    return re.sub(r"[^a-z0-9]+", " ", texto).strip()


RUIDO = re.compile(
    r"\s*[\(\[][^\)\]]*\b(?:official|oficial|video|v[ií]deo|clipe|lyrics?|letra|audio|[aá]udio|"
    r"visualizer|full album|[aá]lbum completo|hd|hq|4k|remaster(?:ed)?)\b[^\)\]]*[\)\]]", re.I)
FEAT = re.compile(r"\s+[\(\[]?(?:feat\.?|ft\.?|part\.?)\s+.*$", re.I)


def limpar_titulo(titulo):
    titulo = re.split(r"\s+[|｜]\s+", titulo)[0]
    titulo = RUIDO.sub("", titulo)
    titulo = re.sub(r"^\s*\d{1,2}\s*[.)]\s+", "", titulo)
    return titulo.strip(" -–") or "Sem título"


def limpar_canal(canal):
    canal = re.sub(r"\s+-\s+(?:Topic|Tema|Tópico)$", "", canal or "")
    return re.sub(r"\s*(?:VEVO|Official|Oficial)$", "", canal).strip()


def partes(titulo):
    return [p.strip() for p in re.split(r"\s+[-–]\s+", titulo) if p.strip()]


def adivinhar_artista(titulos, canais):
    """Artista = o trecho que se repete nos titulos; senao, o canal mais comum."""
    contagem, original = Counter(), {}
    for t in titulos:
        for p in {norm(FEAT.sub("", p)): FEAT.sub("", p) for p in partes(t)[:3]}.items():
            contagem[p[0]] += 1
            original.setdefault(*p)
    if len(titulos) > 1 and contagem:
        chave, vezes = contagem.most_common(1)[0]
        if vezes >= max(2, len(titulos) * 0.5):
            return original[chave]
    if len(titulos) == 1 and len(partes(titulos[0])) > 1:
        return FEAT.sub("", partes(titulos[0])[0])
    canais = [c for c in map(limpar_canal, canais) if c]
    if canais:
        canal, vezes = Counter(canais).most_common(1)[0]
        if vezes >= len(titulos) * 0.5:
            return canal
    return ""


def separar(titulo, artista):
    """Devolve (nome da musica, artista da faixa)."""
    pedacos, alvo = partes(titulo), norm(artista)
    if len(pedacos) > 1:
        for i, p in enumerate(pedacos):
            if alvo and norm(FEAT.sub("", p)) == alvo:
                return " - ".join(pedacos[:i] + pedacos[i + 1:]), p
        if not alvo:
            return " - ".join(pedacos[1:]), pedacos[0]
    return titulo, artista


def adivinhar_album(lista, artista):
    nome = RUIDO.sub("", lista or "")
    nome = re.sub(r"^(?:Album|Álbum|Mix)\s+-\s+", "", nome, flags=re.I)
    nome = re.sub(r"\s*[\(\[](?:\d{4}|album|álbum)[\)\]]", "", nome, flags=re.I)
    pedacos = partes(nome)
    outros = [p for p in pedacos if norm(p) != norm(artista)]
    return " - ".join(outros) if outros else (artista if pedacos else "")


# ---------------------------------------------------------------- catalogos

def baixar_url(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.read(MAX_CORPO)


def baixar_json(url):
    return json.loads(baixar_url(url))


def eh_imagem(dados):
    return bool(dados) and (dados[:3] == b"\xff\xd8\xff" or dados[:8] == b"\x89PNG\r\n\x1a\n")


def itunes_album(artista, album):
    q = urllib.parse.urlencode({"term": f"{artista} {album}", "entity": "album", "country": "BR", "limit": 25})
    for r in baixar_json("https://itunes.apple.com/search?" + q)["results"]:
        if norm(r.get("collectionName")) == norm(album) and norm(artista) in norm(r.get("artistName")):
            det = baixar_json(f"https://itunes.apple.com/lookup?id={int(r['collectionId'])}&entity=song&country=BR&limit=200")
            faixas = []
            for f in det["results"]:
                if f.get("wrapperType") == "track":
                    faixas.append(f["trackName"])
            return {"album": album, "artista": r["artistName"], "ano": (r.get("releaseDate") or "")[:4],
                    "capa": r["artworkUrl100"].replace("100x100", "1000x1000"), "faixas": faixas, "fonte": "iTunes"}


def deezer_album(artista, album):
    q = urllib.parse.urlencode({"q": f"{artista} {album}", "limit": 25})
    for r in baixar_json("https://api.deezer.com/search/album?" + q).get("data", []):
        if norm(r["title"]) == norm(album) and norm(artista) in norm(r["artist"]["name"]):
            det = baixar_json(f"https://api.deezer.com/album/{int(r['id'])}")
            return {"album": album, "artista": r["artist"]["name"], "ano": (det.get("release_date") or "")[:4],
                    "capa": r["cover_xl"], "faixas": [t["title"] for t in det["tracks"]["data"]], "fonte": "Deezer"}


def itunes_musica(artista, titulo):
    q = urllib.parse.urlencode({"term": f"{artista} {titulo}", "entity": "song", "country": "BR", "limit": 25})
    for r in baixar_json("https://itunes.apple.com/search?" + q)["results"]:
        if norm(r.get("trackName")) == norm(titulo) and norm(artista) in norm(r.get("artistName")):
            return {"album": r["collectionName"], "artista": r["artistName"], "ano": (r.get("releaseDate") or "")[:4],
                    "capa": r["artworkUrl100"].replace("100x100", "1000x1000"), "faixas": [],
                    "num": r.get("trackNumber"), "total": r.get("trackCount"), "fonte": "iTunes"}


def procurar(funcoes, *args):
    if not all(norm(a) for a in args):
        return None
    for f in funcoes:
        try:
            achado = f(*args)
            if achado:
                return achado
        except Exception as e:
            log.warning("%s falhou: %s", f.__name__, e)
    return None


def casar(titulo, oficiais, usados):
    """Indice da faixa oficial que corresponde ao titulo do YouTube, ou None."""
    alvo = norm(titulo)
    melhor, nota = None, 0
    for i, o in enumerate(oficiais):
        if i in usados:
            continue
        n = 1.0 if norm(o) == alvo and alvo else difflib.SequenceMatcher(None, norm(o), alvo).ratio()
        if n > nota:
            melhor, nota = i, n
    return melhor if nota >= 0.84 else None


def quadrar(dados):
    """Corta a miniatura do YouTube (16:9) em um quadrado."""
    try:
        r = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", "pipe:0", "-vf", "crop='min(iw,ih)':'min(iw,ih)'",
             "-frames:v", "1", "-q:v", "2", "-f", "mjpeg", "pipe:1"],
            input=dados, capture_output=True, timeout=30, creationflags=SEM_JANELA)
        return r.stdout if eh_imagem(r.stdout) else dados
    except Exception:
        return dados


def miniatura(video_id):
    for nome in ("maxresdefault", "hqdefault"):
        try:
            dados = baixar_url(f"https://i.ytimg.com/vi/{video_id}/{nome}.jpg")
            if eh_imagem(dados):
                return quadrar(dados)
        except Exception:
            pass
    return None


# ---------------------------------------------------------------- youtube

def validar_link(texto):
    texto = (texto or "").strip()
    if not re.match(r"^https?://", texto):
        texto = "https://" + texto
    u = urllib.parse.urlparse(texto)
    if (u.hostname or "").lower() not in HOSTS_YT:
        raise ErroAmigavel("Esse link não é do YouTube. Copie o endereço de um vídeo ou de uma playlist.")
    q = urllib.parse.parse_qs(u.query)
    lista, video = q.get("list", [""])[0], q.get("v", [""])[0]
    if u.hostname.lower() == "youtu.be":
        video = u.path.strip("/").split("/")[0]
    m = re.match(r"^/(?:shorts|live|embed)/([\w-]{11})", u.path)
    if m:
        video = m.group(1)
    # Listas "RD..." sao mixes automaticos e sem fim: baixa so o video.
    if re.fullmatch(r"[\w-]+", lista) and not (lista.startswith("RD") and video):
        return "https://www.youtube.com/playlist?list=" + lista
    if re.fullmatch(r"[\w-]{11}", video):
        return "https://www.youtube.com/watch?v=" + video
    raise ErroAmigavel("Não achei um vídeo nem uma playlist nesse link.")


def traduzir_erro(erro):
    t = str(erro).lower()
    for chaves, msg in (
        (("private",), "É privado no YouTube"),
        (("sign in", "confirm your age", "not a bot"), "O YouTube pediu login"),
        (("not available in your country", "geo"), "Bloqueado no seu país"),
        (("unavailable", "removed", "does not exist"), "Não está mais disponível"),
        (("ffmpeg", "ffprobe"), "O ffmpeg falhou ou não está instalado"),
        (("403", "forbidden"), "O YouTube recusou. Tente de novo mais tarde"),
        (("getaddrinfo", "timed out", "urlopen", "connection"), "Sem conexão com a internet"),
        (("no space",), "O disco está cheio"),
        (("permission", "denied"), "Sem permissão para gravar na pasta"),
    ):
        if any(c in t for c in chaves):
            return msg
    return "Não deu para baixar"


class Registro:
    def debug(self, m): pass
    def info(self, m): pass
    def warning(self, m): log.warning(m)
    def error(self, m): log.error(m)


def ler_youtube(url):
    with YoutubeDL({"quiet": True, "no_warnings": True, "extract_flat": True,
                    "skip_download": True, "logger": Registro()}) as y:
        return y.extract_info(url, download=False)


def url_do_video(video_id):
    return "https://www.youtube.com/watch?v=" + video_id


# ---------------------------------------------------------------- aplicativo

class App:
    def __init__(self):
        self.trava = threading.RLock()
        self.cancelar = threading.Event()
        self.ultima_batida = time.time()
        self.fechar_em = None
        self.capa, self.capa_versao = None, 0
        self.disco = None
        self.versao = 0
        self.fase = "vazio"  # vazio, lendo, pronto, baixando, fim
        self.erro = ""
        self.pasta_final = None
        self.pasta = str(Path.home() / "Music" / "Tocai")
        self.cor = "azul"
        try:
            config = json.loads(CONFIG.read_text("utf-8"))
            if config.get("cor") in CORES:
                self.cor = config["cor"]
            salva = config.get("pasta", "")
            if salva and Path(salva).is_dir():
                self.pasta = salva
        except (OSError, ValueError):
            pass

    def estado(self):
        with self.trava:
            return {"fase": self.fase, "erro": self.erro, "versao": self.versao, "disco": self.disco,
                    "capa": self.capa_versao if self.capa else 0, "pasta": self.pasta, "cor": self.cor,
                    "ffmpeg": bool(shutil.which("ffmpeg"))}

    def por_capa(self, dados):
        with self.trava:
            self.capa, self.capa_versao = dados, self.capa_versao + 1

    # ---- ler o link
    def analisar(self, texto):
        url = validar_link(texto)
        with self.trava:
            if self.fase in ("lendo", "baixando"):
                raise ErroAmigavel("Espere terminar o que já está em andamento.")
            self.fase, self.erro, self.disco, self.capa = "lendo", "", None, None
        threading.Thread(target=self._analisar, args=(url,), daemon=True).start()

    def _analisar(self, url):
        try:
            disco, capa = self.montar(ler_youtube(url))
            with self.trava:
                self.disco, self.fase, self.versao = disco, "pronto", self.versao + 1
                self.por_capa(capa)
        except ErroAmigavel as e:
            self._falhou(str(e))
        except Exception as e:
            log.exception("analisar")
            self._falhou(traduzir_erro(e) + ".")

    def _falhou(self, msg):
        with self.trava:
            self.fase, self.erro = "vazio", msg

    def montar(self, info):
        if not info:
            raise ErroAmigavel("O YouTube não devolveu nada para esse link.")
        eh_lista = info.get("_type") == "playlist"
        entradas = [e for e in (info.get("entries") or []) if e and e.get("id")] if eh_lista else [info]
        entradas = [e for e in entradas if (e.get("title") or "") not in ("[Private video]", "[Deleted video]")]
        if not entradas:
            raise ErroAmigavel("Essa playlist está vazia ou é privada.")
        titulos = [limpar_titulo(e.get("title") or "") for e in entradas]
        canais = [e.get("channel") or e.get("uploader") or "" for e in entradas]
        artista = adivinhar_artista(titulos, canais)
        nomes = [separar(t, artista) for t in titulos]
        if eh_lista:
            album = adivinhar_album(info.get("title"), artista)
            achado = procurar((itunes_album, deezer_album), artista, album)
        else:
            album = nomes[0][0]
            achado = procurar((itunes_musica,), artista, nomes[0][0])
        achado = achado or {}
        oficiais = achado.get("faixas") or []
        usados, faixas = {}, []
        for i, (nome, da_faixa) in enumerate(nomes):
            k = casar(nome, oficiais, usados)
            if k is not None:
                usados[k] = True
            faixas.append({"i": i, "id": entradas[i]["id"], "titulo": nome, "artista": da_faixa,
                           "num": k + 1 if k is not None else None, "extra": bool(oficiais) and k is None,
                           "segundos": int(entradas[i].get("duration") or 0),
                           "estado": "espera", "pct": 0, "aviso": ""})
        proximo = len(oficiais)
        for f in faixas:
            if f["num"] is None:
                proximo += 1
                f["num"] = proximo
        if not eh_lista and achado.get("num"):
            faixas[0]["num"] = achado["num"]
        faixas.sort(key=lambda f: f["num"])
        capa = None
        if achado.get("capa"):
            try:
                capa = baixar_url(achado["capa"])
            except Exception as e:
                log.warning("capa: %s", e)
        if not eh_imagem(capa):
            capa = miniatura(entradas[0]["id"])
        return {
            "album": achado.get("album") or album or "Sem álbum",
            "artista": artista or ("Vários artistas" if eh_lista else ""),
            "ano": achado.get("ano", ""), "fonte": achado.get("fonte", ""),
            "total": len(oficiais) or achado.get("total") or 0, "faixas": faixas,
            "faltam": [{"num": i + 1, "titulo": t} for i, t in enumerate(oficiais) if i not in usados],
        }, capa

    # ---- baixar
    def baixar(self, pedido):
        with self.trava:
            if self.fase not in ("pronto", "fim") or not self.disco:
                raise ErroAmigavel("Cole um link primeiro.")
            if not shutil.which("ffmpeg"):
                raise ErroAmigavel("Falta o ffmpeg, que converte o áudio. Instale e abra o Tocaí de novo.")
            for campo in ("album", "artista", "ano"):
                self.disco[campo] = str(pedido.get(campo, "")).strip()[:200]
            por_i = {f["i"]: f for f in self.disco["faixas"]}
            fila = []
            for p in pedido.get("faixas", []):
                f = por_i.get(p.get("i"))
                if not f:
                    continue
                f["titulo"] = str(p.get("titulo", "")).strip()[:200] or f["titulo"]
                if f["estado"] == "pronto" and pedido.get("tipo") == self.disco.get("tipo"):
                    continue
                if p.get("marcada"):
                    f.update(estado="espera", pct=0, aviso="")
                    fila.append(f)
                else:
                    f.update(estado="fora", pct=0, aviso="")
            if not fila:
                raise ErroAmigavel("Marque pelo menos uma música.")
            video = pedido.get("tipo") == "video"
            self.disco["tipo"] = "video" if video else "musica"
            nome = " - ".join(x for x in (self.disco["artista"], self.disco["album"]) if x)
            destino = Path(self.pasta) / (sanitize_filename(nome)[:120].strip(" .") or "Musicas")
            try:
                destino.mkdir(parents=True, exist_ok=True)
            except OSError:
                raise ErroAmigavel("Não consegui gravar nessa pasta. Escolha outra.")
            self.pasta_final = destino
            self.cancelar.clear()
            self.fase, self.erro = "baixando", ""
        threading.Thread(target=self._baixar, args=(fila, video, destino), daemon=True).start()

    def _baixar(self, fila, video, destino):
        temp = destino / ".tocai-temp"
        try:
            temp.mkdir(exist_ok=True)
            with ThreadPoolExecutor(SIMULTANEAS) as ex:
                list(ex.map(lambda f: self._faixa(f, video, destino, temp), fila))
        except Exception:
            log.exception("baixar")
        finally:
            shutil.rmtree(temp, ignore_errors=True)
            with self.trava:
                self.fase = "fim"

    def _faixa(self, f, video, destino, temp):
        def muda(**k):
            with self.trava:
                f.update(k)

        def gancho(d):
            if self.cancelar.is_set():
                raise DownloadCancelled()
            if d["status"] == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                if total:
                    muda(estado="baixando", pct=min(99, int(100 * d.get("downloaded_bytes", 0) / total)))
            elif d["status"] == "finished":
                muda(estado="convertendo", pct=99)

        if self.cancelar.is_set():
            return muda(estado="cancelada")
        ext = "mp4" if video else "mp3"
        nome = sanitize_filename(f"{f['num']:02} - {f['titulo']}")[:140].strip(" .")
        final = destino / f"{nome}.{ext}"
        if final.exists():
            return muda(estado="pronto", pct=100, aviso="Já estava na pasta")
        muda(estado="baixando", pct=0)
        opcoes = {
            "format": "bestvideo+bestaudio/best" if video else "bestaudio/best",
            "outtmpl": str(temp).replace("%", "%%") + os.sep + f"{f['i']}.%(ext)s",
            "retries": MAX_RETRIES, "fragment_retries": MAX_RETRIES, "noplaylist": True,
            "quiet": True, "no_warnings": True, "noprogress": True, "logger": Registro(),
            "progress_hooks": [gancho], "remote_components": ["ejs:github"], "js_runtimes": {"deno": {}, "quickjs": {}},
            "postprocessors": [] if video else [
                {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}],
        }
        if video:
            opcoes["merge_output_format"] = "mp4"
            opcoes["postprocessors"] = [{"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"}]
        try:
            with YoutubeDL(opcoes) as y:
                y.extract_info(url_do_video(f["id"]), download=True)
            if self.cancelar.is_set():
                return muda(estado="cancelada")
            arquivo = temp / f"{f['i']}.{ext}"
            aviso = ""
            try:
                self.etiquetar(arquivo, f, video)
            except Exception:
                log.exception("tags")
                aviso = "Baixou, mas sem as informações"
            os.replace(arquivo, final)
            muda(estado="pronto", pct=100, aviso=aviso)
        except DownloadCancelled:
            muda(estado="cancelada", pct=0)
        except Exception as e:
            log.exception("faixa %s", f["id"])
            muda(estado="erro", pct=0, aviso=traduzir_erro(e))

    def etiquetar(self, arquivo, f, video):
        with self.trava:
            d, capa = dict(self.disco), self.capa
        artista = f["artista"] or d["artista"]
        png = bool(capa) and capa[:4] == b"\x89PNG"
        total = d["total"] if d["total"] >= f["num"] else 0
        if video:
            m = MP4(arquivo)
            m["\xa9nam"], m["\xa9ART"], m["aART"], m["\xa9alb"] = f["titulo"], artista, d["artista"], d["album"]
            m["trkn"] = [(f["num"], total)]
            if d["ano"]:
                m["\xa9day"] = d["ano"]
            if capa:
                m["covr"] = [MP4Cover(capa, MP4Cover.FORMAT_PNG if png else MP4Cover.FORMAT_JPEG)]
            m.save()
            return
        t = ID3()
        for classe, valor in ((TIT2, f["titulo"]), (TPE1, artista), (TPE2, d["artista"]), (TALB, d["album"]),
                              (TRCK, f"{f['num']}/{total}" if total else str(f["num"])), (TDRC, d["ano"])):
            if valor:
                t.add(classe(encoding=1, text=valor))
        if capa:
            t.add(APIC(encoding=0, mime="image/png" if png else "image/jpeg", type=3, desc="", data=capa))
        t.update_to_v23()
        t.save(arquivo, v2_version=3)

    # ---- pasta
    def escolher_pasta(self):
        saida = DADOS / f"pasta-{secrets.token_hex(4)}.txt"
        programa = [sys.executable] if EXECUTAVEL else [sys.executable, os.path.abspath(__file__)]
        try:
            subprocess.run([*programa, "--pasta", self.pasta, str(saida)], creationflags=SEM_JANELA)
            nova = saida.read_text("utf-8").strip() if saida.exists() else ""
        finally:
            saida.unlink(missing_ok=True)
        if nova and Path(nova).is_dir():
            with self.trava:
                self.pasta = str(Path(nova))
            self.salvar_config()

    def salvar_config(self):
        CONFIG.write_text(json.dumps({"pasta": self.pasta, "cor": self.cor}, ensure_ascii=False), "utf-8")

    def pintar(self, cor):
        if cor not in CORES:
            raise ErroAmigavel("Essa cor não existe.")
        with self.trava:
            self.cor = cor
        self.salvar_config()

    def abrir_pasta(self):
        alvo = self.pasta_final if self.pasta_final and self.pasta_final.is_dir() else Path(self.pasta)
        if not alvo.is_dir():
            raise ErroAmigavel("Essa pasta ainda não existe.")
        if sys.platform == "win32":
            os.startfile(alvo)
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(alvo)])


app = App()


class Rotas(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def responder(self, codigo, corpo=b"", tipo="application/json; charset=utf-8"):
        if isinstance(corpo, (dict, list)):
            corpo = json.dumps(corpo, ensure_ascii=False).encode()
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(corpo)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(corpo)

    def liberado(self):
        """So a propria janela pode falar com o programa."""
        u = urllib.parse.urlparse(self.path)
        dado = urllib.parse.parse_qs(u.query).get("t", [""])[0]
        host = self.headers.get("Host", "")
        if host != f"127.0.0.1:{self.server.server_port}" or not secrets.compare_digest(dado.encode(), TOKEN.encode()):
            self.responder(403, {"erro": "Acesso negado."})
            return None
        return u.path

    def do_GET(self):
        rota = self.liberado()
        if rota == "/":
            self.responder(200, (RECURSOS / "tocai.html").read_bytes(), "text/html; charset=utf-8")
        elif rota == "/estado":
            app.ultima_batida, app.fechar_em = time.time(), None
            self.responder(200, app.estado())
        elif rota == "/capa" and app.capa:
            self.responder(200, app.capa, "image/png" if app.capa[:4] == b"\x89PNG" else "image/jpeg")
        elif rota:
            self.responder(404, {"erro": "Não encontrado."})

    def do_POST(self):
        rota = self.liberado()
        if not rota:
            return
        try:
            tamanho = int(self.headers.get("Content-Length") or 0)
            if tamanho > MAX_CORPO:
                raise ErroAmigavel("Essa imagem é grande demais.")
            dados = json.loads(self.rfile.read(tamanho) or b"{}")
            if rota == "/analisar":
                app.analisar(dados.get("url"))
            elif rota == "/baixar":
                app.baixar(dados)
            elif rota == "/cancelar":
                app.cancelar.set()
            elif rota == "/capa":
                imagem = base64.b64decode(dados.get("imagem", ""))
                if not eh_imagem(imagem):
                    raise ErroAmigavel("Use uma imagem JPG ou PNG.")
                app.por_capa(imagem)
            elif rota == "/cor":
                app.pintar(dados.get("cor"))
            elif rota == "/pasta":
                app.escolher_pasta()
            elif rota == "/abrir":
                app.abrir_pasta()
            elif rota == "/fechar":
                app.fechar_em = time.time() + 4
            else:
                return self.responder(404, {"erro": "Não encontrado."})
            self.responder(200, app.estado())
        except ErroAmigavel as e:
            self.responder(400, {"erro": str(e)})
        except Exception as e:
            log.exception(rota)
            self.responder(500, {"erro": traduzir_erro(e) + "."})


def abrir_janela(url):
    """Abre como janela propria no Edge ou Chrome; senao, no navegador padrao."""
    if sys.platform == "win32":
        for base in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
            for exe in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
                caminho = Path(os.environ.get(base, "")) / exe
                if os.environ.get(base) and caminho.exists():
                    subprocess.Popen([str(caminho), f"--app={url}", "--window-size=1120,780"])
                    return
    webbrowser.open(url)


def janela_da_pasta(inicial, saida):
    """Roda em um processo separado, porque o tkinter exige a thread principal."""
    import tkinter
    from tkinter import filedialog
    raiz = tkinter.Tk()
    raiz.withdraw()
    raiz.attributes("-topmost", True)
    Path(saida).write_text(filedialog.askdirectory(initialdir=inicial, title="Onde salvar"), "utf-8")


def autoteste(saida):
    """Confere, sem internet, se o executavel saiu completo. Usado na compilacao."""
    import tempfile
    import tkinter  # noqa: F401
    import yt_dlp_ejs  # noqa: F401
    linhas = []
    with tempfile.TemporaryDirectory() as t:
        mp3 = Path(t) / "teste.mp3"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=1", "-b:a", "192k", str(mp3)],
                       check=True, creationflags=SEM_JANELA)
        app.disco = {"album": "Álbum", "artista": "Artista", "ano": "2026", "total": 1}
        app.etiquetar(mp3, {"titulo": "Canção", "artista": "", "num": 1}, False)
        assert str(ID3(mp3)["TIT2"]) == "Canção"
        linhas.append("mp3 e tags ok")
    with YoutubeDL({"quiet": True, "js_runtimes": {"deno": {}, "quickjs": {}}}) as y:
        motores = {n: r.info.version for n, r in y._js_runtimes.items() if r and r.info}
        assert motores, "sem motor de JavaScript"
        linhas.append(f"javascript ok {motores}")
    servidor = ThreadingHTTPServer(("127.0.0.1", 0), Rotas)
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    with urllib.request.urlopen(f"http://127.0.0.1:{servidor.server_port}/?t={TOKEN}") as r:
        assert "Tocaí".encode() in r.read()
    linhas.append("janela ok")
    Path(saida).write_text("\n".join(linhas), "utf-8")


def main():
    servidor = ThreadingHTTPServer(("127.0.0.1", 0), Rotas)
    servidor.daemon_threads = True
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    abrir_janela(f"http://127.0.0.1:{servidor.server_port}/?t={TOKEN}")
    while True:
        time.sleep(1)
        agora = time.time()
        fechou = app.fechar_em and agora > app.fechar_em
        sumiu = agora - app.ultima_batida > 180
        if fechou or (sumiu and app.fase != "baixando"):
            break
    app.cancelar.set()
    for _ in range(20):
        if app.fase != "baixando":
            break
        time.sleep(0.5)
    servidor.shutdown()


if __name__ == "__main__":
    try:
        if sys.argv[1:2] == ["--pasta"]:
            janela_da_pasta(*sys.argv[2:4])
        elif sys.argv[1:2] == ["--autoteste"]:
            autoteste(sys.argv[2])
        else:
            main()
    except Exception:
        log.exception("o Tocai parou")
        raise
