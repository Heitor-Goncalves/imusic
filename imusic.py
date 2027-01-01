"""iMusic: janela para baixar musicas do YouTube ja com nome, album e capa.

Usa o yt-dlp. As opcoes de download seguem o projeto
Download-Simply-Videos-From-YouTube, de Pierre-Henry Soria (licenca MIT).
"""
import base64
import ctypes
import difflib
import errno
import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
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

import mutagen
from mutagen.flac import FLAC, Picture
from mutagen.id3 import APIC, ID3, TALB, TCON, TDRC, TIT2, TPE1, TPE2, TRCK, ID3NoHeaderError
from mutagen.mp4 import MP4, MP4Cover
from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadCancelled, sanitize_filename

EXECUTAVEL = getattr(sys, "frozen", False)
RECURSOS = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
DADOS = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "iMusic"
if not DADOS.exists() and (DADOS.parent / "Tocai" / "config.json").exists():  # nome antigo do programa
    DADOS.mkdir(parents=True)
    shutil.copy2(DADOS.parent / "Tocai" / "config.json", DADOS / "config.json")
DADOS.mkdir(parents=True, exist_ok=True)
# O executavel leva o ffmpeg e o motor de JavaScript dentro da pasta "bin".
os.environ["PATH"] = str(RECURSOS / "bin") + os.pathsep + os.environ.get("PATH", "")

SIMULTANEAS, MAX_RETRIES = 3, 3
CORES = ("prata", "preto")  # do aparelho
TEMAS = ("claro", "escuro", "midnight")
CONFIG = DADOS / "config.json"
TOKEN = secrets.token_urlsafe(24)
SEM_JANELA = getattr(subprocess, "CREATE_NO_WINDOW", 0)
HOSTS_YT = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}
MAX_CORPO = 16 * 1024 * 1024
MAX_ARQUIVO = 4 * 1024 ** 3
MAX_ARQUIVOS = 1000
EXTENSOES = {".mp3", ".m4a", ".mp4", ".m4v", ".flac", ".ogg", ".opus"}
EXTENSOES_IPOD = EXTENSOES | {".mkv", ".webm", ".avi", ".mov", ".wmv", ".flv", ".mpg", ".mpeg", ".ts", ".3gp",
                              ".wav", ".aif", ".aiff", ".wma", ".aac"}
# Limites de video de cada aparelho, conforme as especificacoes tecnicas da Apple.
IPODS = {
    "classic": {"nome": "iPod Classic", "larg": 640, "alt": 480, "perfil": "baseline", "nivel": "3.0", "kbps": 1500},
    "nano3": {"nome": "iPod Nano 3ª a 5ª", "larg": 640, "alt": 480, "perfil": "baseline", "nivel": "3.0", "kbps": 1500},
    "nano7": {"nome": "iPod Nano 7ª", "larg": 720, "alt": 576, "perfil": "main", "nivel": "3.0", "kbps": 2000},
    "touch1": {"nome": "iPod Touch 1ª a 3ª", "larg": 640, "alt": 480, "perfil": "baseline", "nivel": "3.0", "kbps": 1500},
    "touch4": {"nome": "iPod Touch 4ª", "larg": 1280, "alt": 720, "perfil": "main", "nivel": "3.1", "kbps": 4000},
    "touch5": {"nome": "iPod Touch 5ª a 7ª", "larg": 1920, "alt": 1080, "perfil": "main", "nivel": "4.0", "kbps": 8000},
    "video": {"nome": "iPod Video 5ª", "larg": 320, "alt": 240, "perfil": "baseline", "nivel": "1.3", "kbps": 700},
}
VERSAO = "2.1.2"
logging.basicConfig(
    filename=DADOS / "imusic.log", encoding="utf-8", level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("imusic")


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


def genero_itunes(r):
    g = r.get("primaryGenreName") or ""
    return "" if g in ("Music", "Música") else g


def itunes_album(artista, album):
    q = urllib.parse.urlencode({"term": f"{artista} {album}", "entity": "album", "country": "BR",
                                "lang": "pt_br", "limit": 25})
    for r in baixar_json("https://itunes.apple.com/search?" + q)["results"]:
        if norm(r.get("collectionName")) == norm(album) and norm(artista) in norm(r.get("artistName")):
            det = baixar_json(f"https://itunes.apple.com/lookup?id={int(r['collectionId'])}"
                              "&entity=song&country=BR&lang=pt_br&limit=200")
            faixas = [f["trackName"] for f in det["results"] if f.get("wrapperType") == "track"]
            return {"album": album, "artista": r["artistName"], "ano": (r.get("releaseDate") or "")[:4],
                    "genero": genero_itunes(r), "capa": r["artworkUrl100"].replace("100x100", "1000x1000"),
                    "faixas": faixas, "fonte": "iTunes"}


def genero_deezer(det):
    lista = (det.get("genres") or {}).get("data") or []
    return lista[0]["name"] if lista else ""


def deezer_album(artista, album):
    q = urllib.parse.urlencode({"q": f"{artista} {album}", "limit": 25})
    for r in baixar_json("https://api.deezer.com/search/album?" + q).get("data", []):
        if norm(r["title"]) == norm(album) and norm(artista) in norm(r["artist"]["name"]):
            det = baixar_json(f"https://api.deezer.com/album/{int(r['id'])}")
            return {"album": album, "artista": r["artist"]["name"], "ano": (det.get("release_date") or "")[:4],
                    "genero": genero_deezer(det), "capa": r["cover_xl"],
                    "faixas": [t["title"] for t in det["tracks"]["data"]], "fonte": "Deezer"}


def deezer_musica(artista, titulo):
    q = urllib.parse.urlencode({"q": f'artist:"{artista}" track:"{titulo}"', "limit": 25})
    for r in baixar_json("https://api.deezer.com/search?" + q).get("data", []):
        if norm(r["title"]) == norm(titulo) and norm(artista) in norm(r["artist"]["name"]):
            det = baixar_json(f"https://api.deezer.com/album/{int(r['album']['id'])}")
            nomes = [t["title"] for t in det["tracks"]["data"]]
            return {"album": r["album"]["title"], "artista": r["artist"]["name"], "titulo": r["title"],
                    "ano": (det.get("release_date") or "")[:4], "genero": genero_deezer(det),
                    "capa": r["album"]["cover_xl"], "faixas": [],
                    "num": nomes.index(r["title"]) + 1 if r["title"] in nomes else None,
                    "total": det.get("nb_tracks"), "fonte": "Deezer"}


def itunes_musica(artista, titulo):
    q = urllib.parse.urlencode({"term": f"{artista} {titulo}", "entity": "song", "country": "BR",
                                "lang": "pt_br", "limit": 25})
    for r in baixar_json("https://itunes.apple.com/search?" + q)["results"]:
        if norm(r.get("trackName")) == norm(titulo) and norm(artista) in norm(r.get("artistName")):
            return {"album": r["collectionName"], "artista": r["artistName"], "titulo": r["trackName"],
                    "ano": (r.get("releaseDate") or "")[:4], "genero": genero_itunes(r),
                    "capa": r["artworkUrl100"].replace("100x100", "1000x1000"), "faixas": [],
                    "num": r.get("trackNumber"), "total": r.get("trackCount"), "fonte": "iTunes"}


def procurar_musica(artista, titulo):
    return procurar((deezer_musica, itunes_musica), FEAT.sub("", artista or ""), FEAT.sub("", titulo or "")) or {}


def capa_de(achado):
    try:
        dados = baixar_url(achado["capa"]) if achado.get("capa") else None
        return dados if eh_imagem(dados) else None
    except Exception as e:
        log.warning("capa: %s", e)
        return None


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


# ---------------------------------------------------------------- tags

def ler_tags(arquivo):
    """Le o que ja existe no arquivo: textos e capa."""
    m = mutagen.File(arquivo)
    if m is None:
        raise ErroAmigavel("Não reconheci esse arquivo.")
    r = {"segundos": int(getattr(m.info, "length", 0) or 0), "capa": None, "num": None, "total": 0}
    t = m.tags or {}
    if isinstance(m, MP4):
        nomes = {"titulo": "\xa9nam", "artista": "\xa9ART", "artista_album": "aART", "album": "\xa9alb",
                 "ano": "\xa9day", "genero": "\xa9gen"}
        numero = (t.get("trkn") or [(0, 0)])[0]
        r["num"], r["total"] = numero[0] or None, numero[1] or 0
        if t.get("covr"):
            r["capa"] = bytes(t["covr"][0])
    elif isinstance(t, ID3):
        nomes = {"titulo": "TIT2", "artista": "TPE1", "artista_album": "TPE2", "album": "TALB",
                 "ano": "TDRC", "genero": "TCON"}
        numero = str(t.get("TRCK", ""))
        if t.getall("APIC"):
            r["capa"] = t.getall("APIC")[0].data
    else:
        nomes = {"titulo": "title", "artista": "artist", "artista_album": "albumartist", "album": "album",
                 "ano": "date", "genero": "genre"}
        numero = (t.get("tracknumber") or [""])[0]
        if getattr(m, "pictures", None):
            r["capa"] = m.pictures[0].data
        elif t.get("metadata_block_picture"):
            r["capa"] = Picture(base64.b64decode(t["metadata_block_picture"][0])).data
    if not isinstance(m, MP4):
        partes_num = re.findall(r"\d+", numero)
        r["num"] = int(partes_num[0]) or None if partes_num else None
        r["total"] = int(partes_num[1]) if len(partes_num) > 1 else 0
    for campo, chave in nomes.items():
        valor = t.get(chave) if t else None
        if isinstance(valor, list):
            valor = valor[0] if valor else ""
        r[campo] = str(valor or "").strip()
    r["ano"] = r["ano"][:4]
    if not eh_imagem(r["capa"]):
        r["capa"] = None
    return r


def gravar_tags(arquivo, d, capa):
    """Grava so os campos preenchidos. O que estiver vazio fica como estava no arquivo."""
    ext = Path(arquivo).suffix.lower()
    png = bool(capa) and capa[:4] == b"\x89PNG"
    mime = "image/png" if png else "image/jpeg"
    num, total = d.get("num"), d.get("total") or 0
    total = total if num and total >= num else 0
    if ext in (".mp4", ".m4a", ".m4v"):
        m = MP4(arquivo)
        for chave, campo in (("\xa9nam", "titulo"), ("\xa9ART", "artista"), ("aART", "artista_album"),
                             ("\xa9alb", "album"), ("\xa9day", "ano"), ("\xa9gen", "genero")):
            if d.get(campo):
                m[chave] = d[campo]
        if num:
            m["trkn"] = [(num, total)]
        if capa:
            m["covr"] = [MP4Cover(capa, MP4Cover.FORMAT_PNG if png else MP4Cover.FORMAT_JPEG)]
        m.save()
    elif ext == ".mp3":
        try:
            t = ID3(arquivo)
        except ID3NoHeaderError:
            t = ID3()
        for classe, campo in ((TIT2, "titulo"), (TPE1, "artista"), (TPE2, "artista_album"), (TALB, "album"),
                              (TDRC, "ano"), (TCON, "genero")):
            if d.get(campo):
                t.setall(classe.__name__, [classe(encoding=1, text=d[campo])])
        if num:
            t.setall("TRCK", [TRCK(encoding=0, text=f"{num}/{total}" if total else str(num))])
        if capa:
            t.delall("APIC")
            t.add(APIC(encoding=0, mime=mime, type=3, desc="", data=capa))
        t.update_to_v23()
        t.save(arquivo, v2_version=3)
    else:
        m = mutagen.File(arquivo)
        if m.tags is None:
            m.add_tags()
        for chave, campo in (("title", "titulo"), ("artist", "artista"), ("albumartist", "artista_album"),
                             ("album", "album"), ("date", "ano"), ("genre", "genero")):
            if d.get(campo):
                m[chave] = [d[campo]]
        if num:
            m["tracknumber"] = [str(num)]
            if total:
                m["tracktotal"] = [str(total)]
        if capa:
            foto = Picture()
            foto.type, foto.mime, foto.data = 3, mime, capa
            if isinstance(m, FLAC):
                m.clear_pictures()
                m.add_picture(foto)
            else:
                m["metadata_block_picture"] = [base64.b64encode(foto.write()).decode()]
        m.save()


def pistas_da_pasta(caminho, artista):
    """Pares (artista, album) sugeridos por pastas como "Artista - Album" ou "Artista/Album"."""
    nomes = [adivinhar_album(n, "") for n in re.split(r"[\\/]", caminho) if n][-2:][::-1]
    pares = []
    for n in nomes:
        p = partes(n)
        if artista:
            pares += [(artista, x) for x in p]
        if len(p) == 2:
            pares += [(p[0], p[1]), (p[1], p[0])]
    if len(nomes) == 2:
        pares.append((nomes[1], nomes[0]))
    return pares


def nome_do_arquivo(nome):
    """Tira do nome do arquivo o que nao e musica: numero, codigo do YouTube e afins."""
    nome = re.sub(r"\s*\[[\w-]{11}\]$", "", Path(nome).stem).replace("⧸", "/").replace("_", " ")
    m = re.match(r"^(\d{1,3})\s*[-._)]\s*(?=\D|\d+\.\s)", nome)
    num = int(m.group(1)) if m else None
    return limpar_titulo(nome[m.end():] if m else nome), num


# ---------------------------------------------------------------- video de iPod

def codificador_h264(m):
    lista = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True,
                           creationflags=SEM_JANELA).stdout
    taxa = [f"{m['kbps']}k", f"{m['kbps'] * 2}k"]
    if " libx264 " in lista:
        return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-maxrate", taxa[0], "-bufsize", taxa[0],
                "-profile:v", m["perfil"], "-level", m["nivel"]]
    if " libopenh264 " in lista:
        return ["-c:v", "libopenh264", "-profile:v", "constrained_baseline" if m["perfil"] == "baseline" else "main",
                "-b:v", f"{int(m['kbps'] * .8)}k", "-maxrate", taxa[0]]
    return ["-c:v", "h264_mf", "-b:v", f"{int(m['kbps'] * .8)}k"]


def sondar(arquivo):
    """Diz se o arquivo tem video de verdade (capa nao conta) e quantos segundos dura."""
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                        "format=duration:stream=codec_type:stream_disposition=attached_pic", "-of", "json", str(arquivo)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=SEM_JANELA)
    d = json.loads(r.stdout or "{}")
    faixas = d.get("streams") or []
    video = any(f.get("codec_type") == "video" and not (f.get("disposition") or {}).get("attached_pic") for f in faixas)
    if not video and not any(f.get("codec_type") == "audio" for f in faixas):
        raise ErroAmigavel("Não tem música nem vídeo")
    try:
        return video, float((d.get("format") or {}).get("duration") or 0)
    except ValueError:
        return video, 0


def converter_para_ipod(origem, destino, segundos, avancar, cancelar, modelo="classic"):
    """H.264 e AAC dentro dos limites do modelo escolhido, ate 30 quadros por segundo."""
    m = IPODS[modelo]
    rodar_ffmpeg(["-i", str(origem), "-map", "0:V:0", "-map", "0:a:0?", "-vf",
                  f"scale=w='min({m['larg']},iw)':h='min({m['alt']},ih)'"
                  ":force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1",
                  "-fpsmax", "30", "-pix_fmt", "yuv420p", *codificador_h264(m),
                  "-c:a", "aac", "-b:a", "160k", "-ac", "2", "-ar", "44100",
                  "-movflags", "+faststart", "-f", "ipod", str(destino)], segundos, avancar, cancelar)


def rodar_ffmpeg(argumentos, segundos, avancar, cancelar):
    comando = ["ffmpeg", "-v", "error", "-nostdin", "-y", *argumentos[:-1], "-progress", "pipe:1", argumentos[-1]]
    p = subprocess.Popen(comando, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         encoding="utf-8", errors="replace", creationflags=SEM_JANELA)
    ultimas = []
    for linha in p.stdout:
        if cancelar.is_set():
            p.kill()
            p.wait()
            raise DownloadCancelled()
        m = re.match(r"out_time_us=(\d+)", linha)
        if m and segundos:
            avancar(min(99, int(int(m.group(1)) / 10000 / segundos)))
        elif "=" not in linha:
            ultimas = (ultimas + [linha.strip()])[-5:]
    if p.wait():
        raise RuntimeError("ffmpeg: " + " | ".join(ultimas))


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
        (("unable to obtain file audio codec",), "Não consegui ler o áudio baixado. Tente de novo"),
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


def pasta_de_espera(pasta):
    """Cria uma pasta escondida no mesmo disco de `pasta`, o mais longe possivel dela (comeca pela raiz)."""
    disco = os.stat(pasta).st_dev
    for acima in reversed(pasta.resolve().parents):
        try:
            if os.stat(acima).st_dev != disco:
                continue
            espera = Path(tempfile.mkdtemp(prefix=".imusic-", dir=acima))
        except OSError:
            continue
        if sys.platform == "win32":
            ctypes.windll.kernel32.SetFileAttributesW(str(espera), 2)
        return espera
    raise ErroAmigavel("Não consegui gravar nessa pasta. Escolha outra.")


def trocar_de_lugar(origem, final):
    """Renomeia de uma vez so. Insiste um pouco se o antivirus ou o iTunes estiver mexendo ali."""
    for tentativa in range(20):
        try:
            final.parent.mkdir(parents=True, exist_ok=True)
            return os.replace(origem, final)
        except (PermissionError, FileNotFoundError):
            if tentativa == 19 or not origem.exists():
                raise
            time.sleep(0.25)


def entregar(arquivo, final):
    """Poe o arquivo pronto na pasta escolhida, ja inteiro e com o nome certo, e nao deixa sobras.

    O iTunes vigia a pasta "Adicionar Automaticamente ao iTunes" e puxa qualquer arquivo que aparece nela,
    de qualquer tipo. Por isso nada provisorio pode passar por la. Entre discos diferentes o Windows copia
    aos poucos, entao a copia e feita antes, em uma pasta de espera no disco de destino.
    """
    try:
        return trocar_de_lugar(arquivo, final)
    except OSError as e:
        if e.errno != errno.EXDEV and getattr(e, "winerror", 0) != 17:
            raise
    espera = pasta_de_espera(final.parent)
    try:
        copia = espera / final.name
        shutil.copyfile(arquivo, copia)
        trocar_de_lugar(copia, final)
        arquivo.unlink(missing_ok=True)
    finally:
        shutil.rmtree(espera, ignore_errors=True)


# ---------------------------------------------------------------- aplicativo

def perguntar(oque, inicial):
    """Abre a janela do Windows para escolher pasta ou arquivos."""
    saida = DADOS / f"escolha-{secrets.token_hex(4)}.json"
    programa = [sys.executable] if EXECUTAVEL else [sys.executable, os.path.abspath(__file__)]
    try:
        subprocess.run([*programa, "--escolher", oque, inicial, str(saida)], creationflags=SEM_JANELA)
        return json.loads(saida.read_text("utf-8")) if saida.exists() else []
    finally:
        saida.unlink(missing_ok=True)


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
        self.capas = {}      # capas das musicas avulsas, por indice da faixa
        self.grupos = []     # albuns encontrados na aba Corrigir tags
        self.grupo = 0
        self.itens_ipod = []  # arquivos da aba Para iPod
        self.reservados = set()  # nomes ja prometidos nesta conversao
        self.solta = None    # pasta temporaria dos arquivos arrastados
        self.pasta = str(Path.home() / "Music" / "iMusic")
        self.cor, self.tema = CORES[0], TEMAS[0]
        self.ipod = "classic"
        try:
            config = json.loads(CONFIG.read_text("utf-8"))
            if config.get("cor") in CORES:
                self.cor = config["cor"]
            if config.get("tema") in TEMAS:
                self.tema = config["tema"]
            if config.get("ipod") in IPODS:
                self.ipod = config["ipod"]
            salva = config.get("pasta", "")
            if salva and Path(salva).is_dir():
                self.pasta = salva
        except (OSError, ValueError):
            pass

    def estado(self):
        with self.trava:
            return {"fase": self.fase, "erro": self.erro, "versao": self.versao, "disco": self.disco,
                    "grupos": [{"nome": g["nome"], "qtd": len(g["itens"]), "feito": g["feito"]} for g in self.grupos],
                    "grupo": self.grupo, "ipod": self.ipod, "avulsas": sorted(self.capas),
                    "capa": self.capa_versao if self.capa else 0, "pasta": self.pasta, "cor": self.cor, "tema": self.tema,
                    "ffmpeg": bool(shutil.which("ffmpeg"))}

    def por_capa(self, dados):
        with self.trava:
            self.capa, self.capa_versao = dados, self.capa_versao + 1

    def comecar(self):
        self.fase, self.erro, self.disco, self.capa, self.capas = "lendo", "", None, None, {}
        self.grupos, self.grupo = [], 0

    # ---- ler o link
    def analisar(self, texto):
        url = validar_link(texto)
        with self.trava:
            if self.fase in ("lendo", "baixando"):
                raise ErroAmigavel("Espere terminar o que já está em andamento.")
            self.comecar()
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
            achado = procurar((itunes_album, deezer_album), artista, album) or {}
        else:
            album = nomes[0][0]
            achado = procurar_musica(artista, nomes[0][0])
        oficiais = achado.get("faixas") or []
        usados, faixas = {}, []
        for i, (nome, da_faixa) in enumerate(nomes):
            k = casar(nome, oficiais, usados)
            if k is not None:
                usados[k] = True
            faixas.append({"i": i, "id": entradas[i]["id"], "titulo": nome, "artista": da_faixa, "ordem": i + 1,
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
        avulsas = eh_lista and not artista and not achado
        if avulsas:
            self.completar_avulsas(faixas)
        capa = capa_de(achado) or miniatura(entradas[0]["id"])
        return {
            "modo": "baixar", "avulsas": avulsas, "genero": achado.get("genero", ""),
            "album": achado.get("album") or album or "Sem álbum",
            "artista": artista or ("Vários artistas" if eh_lista else ""),
            "ano": achado.get("ano", ""), "fonte": achado.get("fonte", ""),
            "total": len(oficiais) or achado.get("total") or 0, "faixas": faixas,
            "faltam": [{"num": i + 1, "titulo": t} for i, t in enumerate(oficiais) if i not in usados],
        }, capa

    def completar_avulsas(self, faixas):
        """Musicas de discos diferentes: cada uma ganha seu proprio album, ano, genero e capa."""
        def uma(f):
            a = procurar_musica(f["artista"], f["titulo"])
            if a:
                f.update(album=a["album"], artista=f["artista"] or a["artista"], artista_album=a["artista"],
                         ano=a["ano"], genero=a["genero"], num=a.get("num"), total=a.get("total") or 0, achou=True)
                if f.get("arquivo"):
                    f["titulo"] = a["titulo"]
                capa = capa_de(a)
                if capa:
                    with self.trava:
                        self.capas[f["i"]] = capa
            else:
                for campo in ("album", "ano", "genero"):
                    f.setdefault(campo, "")
                f["achou"] = False
        with ThreadPoolExecutor(4) as ex:
            list(ex.map(uma, faixas))

    # ---- corrigir arquivos que ja existem
    def ocupado(self):
        if self.fase in ("lendo", "baixando"):
            raise ErroAmigavel("Espere terminar o que já está em andamento.")

    def escolher(self, pasta, modo="corrigir"):
        self.ocupado()
        escolhidos = perguntar("pasta" if pasta else "ipod" if modo == "ipod" else "arquivos", self.pasta)
        if not escolhidos:
            return
        aceitas = EXTENSOES_IPOD if modo == "ipod" else EXTENSOES
        if pasta:
            raiz = Path(escolhidos[0])
            caminhos = sorted(p for p in raiz.rglob("*") if p.suffix.lower() in aceitas and p.is_file()
                              and not any(x.startswith(".") for x in p.relative_to(raiz).parts))
        else:
            caminhos = [Path(p) for p in escolhidos if Path(p).suffix.lower() in aceitas]
        itens = [{"arquivo": p, "rel": None, "nome": p.name, "de": str(p.parent),
                  "nome_grupo": p.parent.name if pasta else ""} for p in caminhos]
        self.receber(itens, modo)

    def receber(self, itens, modo):
        if modo == "ipod":
            self.converter(itens)
        else:
            self.abrir_arquivos(itens)

    def abrir_arquivos(self, itens):
        """Um grupo por pasta de origem, porque cada pasta costuma ser um disco."""
        if not itens:
            raise ErroAmigavel("Não achei músicas aí. Aceito MP3, M4A, MP4, M4V, FLAC, OGG e OPUS.")
        if len(itens) > MAX_ARQUIVOS:
            raise ErroAmigavel(f"São {len(itens)} arquivos. Mande até {MAX_ARQUIVOS} por vez.")
        with self.trava:
            self.ocupado()
            self.comecar()
            grupos = {}
            for it in itens:
                g = grupos.setdefault(it["de"], {"nome": it["nome_grupo"] or (Path(it["de"]).name if not it["rel"] else "") or "Arquivos soltos", "itens": [],
                                                 "disco": None, "capa": None, "capas": {}, "feito": False})
                g["itens"].append(it)
            self.grupos = list(grupos.values())
        threading.Thread(target=self._abrir_grupo, args=(0,), daemon=True).start()

    def trocar_grupo(self, n):
        with self.trava:
            self.ocupado()
            if not isinstance(n, int) or not 0 <= n < len(self.grupos):
                raise ErroAmigavel("Esse disco não existe mais.")
            self.fase, self.erro, self.disco = "lendo", "", None
        threading.Thread(target=self._abrir_grupo, args=(n,), daemon=True).start()

    def _abrir_grupo(self, n):
        try:
            g = self.grupos[n]
            with self.trava:
                self.grupo, self.capas, self.capa = n, g["capas"], g["capa"]
            if not g["disco"]:
                g["disco"], g["capa"] = self.montar_arquivos(g)
            with self.trava:
                self.disco, self.fase = g["disco"], "fim" if g["feito"] else "pronto"
                self.versao += 1
                self.por_capa(g["capa"])
        except ErroAmigavel as e:
            self._falhou(str(e))
        except Exception:
            log.exception("arquivos")
            self._falhou("Não consegui ler esses arquivos.")

    def montar_arquivos(self, g):
        faixas, primeira_capa = [], None
        for i, it in enumerate(g["itens"]):
            limpo, num = nome_do_arquivo(it["nome"])
            try:
                t = ler_tags(it["arquivo"])
            except Exception as e:
                log.warning("tags de %s: %s", it["nome"], e)
                t = None
            f = {"i": i, "arquivo": it["nome"], "rel": it["rel"], "limpo": limpo, "ordem": i + 1, "extra": False, "pct": 0,
                 "estado": "espera" if t else "erro", "aviso": "" if t else "Arquivo com defeito",
                 "legivel": bool(t)}
            t = t or {"titulo": "", "artista": "", "artista_album": "", "album": "", "ano": "", "genero": "",
                      "num": None, "total": 0, "segundos": 0, "capa": None}
            f.update({c: t[c] for c in ("titulo", "artista", "artista_album", "album", "ano", "genero", "num",
                                        "total", "segundos")})
            f["num"] = f["num"] or num
            f["tinha_capa"] = bool(t["capa"])
            if t["capa"]:
                self.capas[i] = t["capa"]
                primeira_capa = primeira_capa or t["capa"]
            faixas.append(f)
        legiveis = [f for f in faixas if f["legivel"]] or faixas
        comum = lambda campo: Counter(f[campo] for f in legiveis if f[campo]).most_common(1)
        maioria = lambda c: c[0][0] if c and c[0][1] >= max(1, len(legiveis) * 0.6) else ""
        artista = (maioria(comum("artista_album")) or maioria(Counter(FEAT.sub("", f["artista"]) for f in legiveis if f["artista"]).most_common(1))
                   or adivinhar_artista([f["limpo"] for f in legiveis], []))
        for f in faixas:
            nome, da_faixa = separar(f["titulo"] or f["limpo"], artista)
            f["titulo"], f["artista"] = nome, f["artista"] or da_faixa
        album = maioria(comum("album"))
        achado, chutes = {}, [(artista, album)]
        if len(legiveis) > 1:
            chutes += pistas_da_pasta(g["itens"][0]["de"], artista)
        for quem, chute in list(dict.fromkeys(c for c in chutes if all(c)))[:6]:
            achado = procurar((itunes_album, deezer_album), quem, chute) or {}
            # so aceita o disco se ele tiver pelo menos metade das musicas
            nomes = [separar(f["titulo"], quem)[0] for f in legiveis]
            if achado and sum(casar(n, achado["faixas"], {}) is not None for n in nomes) >= len(nomes) / 2:
                if not artista:
                    artista = achado["artista"]
                    for f in faixas:
                        f["titulo"], da_faixa = separar(f["titulo"], artista)
                        f["artista"] = f["artista"] or da_faixa
                break
            achado = {}
        avulsas = not achado and not album
        oficiais, usados = achado.get("faixas") or [], {}
        for f in faixas:
            k = casar(f["titulo"], oficiais, usados) if oficiais else None
            if k is not None:
                usados[k] = True
                f["num"], f["titulo"] = k + 1, oficiais[k]
            elif oficiais:
                f["extra"] = True
        if avulsas:
            self.completar_avulsas([f for f in faixas if f["legivel"]])
            for f in faixas:
                f.setdefault("achou", False)
        else:
            faixas.sort(key=lambda f: (f["extra"], f["num"] or 999, f["ordem"]))
        return {
            "modo": "corrigir", "avulsas": avulsas, "album": achado.get("album") or album,
            "artista": artista or achado.get("artista", ""),
            "ano": achado.get("ano") or maioria(comum("ano")), "genero": achado.get("genero") or maioria(comum("genero")),
            "fonte": achado.get("fonte", ""), "total": len(oficiais), "faixas": faixas,
            "faltam": [{"num": i + 1, "titulo": t} for i, t in enumerate(oficiais) if i not in usados],
        }, capa_de(achado) or primeira_capa

    def corrigir(self, pedido):
        with self.trava:
            if self.fase not in ("pronto", "fim") or not self.disco or self.disco["modo"] != "corrigir":
                raise ErroAmigavel("Escolha os arquivos primeiro.")
            fila = self.aplicar_pedido(pedido)
            g = self.grupos[self.grupo]
            arrastado = bool(g["itens"][0]["rel"])
            # arrastados: o navegador regrava os originais, se a pessoa permitir; senao viram copias
            self.disco["destino"] = "navegador" if arrastado and pedido.get("regravar") else \
                "copias" if arrastado else "originais"
            self.disco["copias"] = False  # vira True se um original nao aceitar ser regravado
            if self.disco["destino"] == "copias":
                self.pasta_final = self.pasta_das_copias(g)
                try:
                    self.pasta_final.mkdir(parents=True, exist_ok=True)
                except OSError:
                    raise ErroAmigavel("Não consegui gravar nessa pasta. Escolha outra.")
            else:
                self.pasta_final = None if arrastado else Path(g["itens"][0]["arquivo"]).parent
            self.cancelar.clear()
            self.fase, self.erro = "baixando", ""
        threading.Thread(target=self._corrigir, args=(fila, g), daemon=True).start()

    def pasta_das_copias(self, g):
        return Path(self.pasta) / "Corrigidas" / (sanitize_filename(g["nome"])[:120].strip(" .") or "Musicas")

    def salvar_copia(self, f, g, corrigida):
        """O original esta bloqueado (somente leitura, aberto, mudou de lugar): a versao corrigida vira copia."""
        nome = sanitize_filename(g["itens"][f["i"]]["nome"]) or corrigida.name
        pasta = self.pasta_das_copias(g)
        entregar(corrigida, pasta / nome)
        with self.trava:
            self.pasta_final, self.disco["copias"] = pasta, True
        f.update(estado="pronto", pct=100, aviso="Salvei uma cópia")

    def _corrigir(self, fila, g):
        destino = self.disco["destino"]
        temp = Path(tempfile.mkdtemp(prefix="imusic-"))
        for f in fila:
            if self.cancelar.is_set():
                f.update(estado="cancelada")
                continue
            try:
                it = g["itens"][f["i"]]
                origem = Path(it["arquivo"])
                # corrige uma copia e so entao troca, para nunca deixar o original pela metade.
                # copyfile, e nao copy2: a copia nao pode herdar o "somente leitura" do original
                copia = temp / f"{f['i']}{origem.suffix}"
                shutil.copyfile(origem, copia)
                self.etiquetar(copia, f)
                if destino == "copias":
                    entregar(copia, self.pasta_final / (sanitize_filename(it["nome"]) or copia.name))
                elif destino == "originais":
                    try:
                        if not os.access(origem, os.W_OK):
                            raise PermissionError(errno.EACCES, "somente leitura", str(origem))
                        entregar(copia, origem)
                    except OSError as e:
                        log.warning("original bloqueado, salvando copia: %s", e)
                        self.salvar_copia(f, g, copia)
                        continue
                else:
                    os.replace(copia, origem) if origem.parent.stat().st_dev == temp.stat().st_dev else shutil.copyfile(copia, origem)
                f.update(estado="gravar" if destino == "navegador" else "pronto", pct=99 if destino == "navegador" else 100)
            except Exception as e:
                log.exception("corrigir")
                f.update(estado="erro", pct=0, aviso="Sem permissão para gravar" if isinstance(e, PermissionError)
                         else "Não deu para corrigir")
        shutil.rmtree(temp, ignore_errors=True)
        self.fechar_correcao()

    def fechar_correcao(self):
        with self.trava:
            if self.fase == "baixando" and not any(f["estado"] in ("espera", "gravar") for f in self.disco["faixas"]):
                self.fase = "fim"
                self.grupos[self.grupo]["feito"] = all(f["estado"] in ("pronto", "fora") for f in self.disco["faixas"])

    def gravada(self, i, ok, motivo=""):
        """O navegador avisa que regravou (ou nao) um arquivo arrastado. Se nao deu, salva uma copia corrigida."""
        with self.trava:
            f = next((f for f in (self.disco or {}).get("faixas", []) if f["i"] == i and f["estado"] == "gravar"), None)
            g = self.grupos[self.grupo] if f else None
        if not f:
            return
        if ok:
            f.update(estado="pronto", pct=100, aviso="")
        else:
            corrigida = Path(g["itens"][i]["arquivo"])
            log.warning("o navegador nao regravou %s: %s", g["itens"][i]["nome"], str(motivo)[:300])
            temp = Path(tempfile.mkdtemp(prefix="imusic-"))
            try:
                copia = temp / corrigida.name
                shutil.copyfile(corrigida, copia)
                self.salvar_copia(f, g, copia)
            except Exception:
                log.exception("copia da corrigida")
                f.update(estado="erro", pct=0, aviso="Não deu para gravar")
            finally:
                shutil.rmtree(temp, ignore_errors=True)
        self.fechar_correcao()

    # ---- converter arquivos para iPod
    def converter(self, itens=None):
        """Comeca a converter na hora. Sem itens, refaz o que falta ou troca de modelo."""
        if itens is not None and not itens:
            raise ErroAmigavel("Não achei música nem vídeo aí.")
        if itens and len(itens) > MAX_ARQUIVOS:
            raise ErroAmigavel(f"São {len(itens)} arquivos. Mande até {MAX_ARQUIVOS} por vez.")
        if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
            raise ErroAmigavel("Falta o ffmpeg, que converte os arquivos. Instale e abra o iMusic de novo.")
        with self.trava:
            self.ocupado()
            if itens:
                self.comecar()
                self.itens_ipod = itens
                self.versao += 1
                self.disco = {"modo": "ipod", "avulsas": False, "album": "", "artista": "", "ano": "", "genero": "",
                              "fonte": "", "total": 0, "faltam": [], "faixas": [
                                  {"i": i, "num": i + 1, "titulo": Path(it["nome"]).stem, "arquivo": it["nome"],
                                   "artista": "", "segundos": 0, "extra": False, "estado": "espera", "pct": 0,
                                   "aviso": ""} for i, it in enumerate(itens)]}
            elif not self.disco or self.disco["modo"] != "ipod":
                raise ErroAmigavel("Escolha os arquivos primeiro.")
            trocou = self.disco.get("tipo") != "ipod-" + self.ipod
            self.disco["tipo"] = "ipod-" + self.ipod
            fila = [f for f in self.disco["faixas"] if trocou or f["estado"] != "pronto"]
            for f in fila:
                f.update(estado="espera", pct=0, aviso="")
            self.pasta_final = Path(self.pasta) / IPODS[self.ipod]["nome"]
            try:
                self.pasta_final.mkdir(parents=True, exist_ok=True)
            except OSError:
                self.fase = "fim"
                raise ErroAmigavel("Não consegui gravar nessa pasta. Escolha outra.")
            self.cancelar.clear()
            self.fase, self.erro = "baixando", ""
        threading.Thread(target=self._converter, args=(fila, self.ipod, self.pasta_final), daemon=True).start()

    def _converter(self, fila, modelo, destino):
        temp = Path(tempfile.mkdtemp(prefix="imusic-"))
        try:
            with ThreadPoolExecutor(2) as ex:
                list(ex.map(lambda f: self._converter_um(f, self.itens_ipod[f["i"]], modelo, destino, temp), fila))
        except Exception:
            log.exception("converter")
        finally:
            shutil.rmtree(temp, ignore_errors=True)
            with self.trava:
                self.reservados.clear()
                self.fase = "fim"

    def _converter_um(self, f, it, modelo, destino, temp):
        def muda(**k):
            with self.trava:
                f.update(k)
        if self.cancelar.is_set():
            return muda(estado="cancelada")
        try:
            muda(estado="ipod", pct=0)
            origem = Path(it["arquivo"])
            video, segundos = sondar(origem)
            muda(segundos=int(segundos))
            avancar = lambda n: muda(pct=n)
            aviso = ""
            if video:
                saida = temp / f"{f['i']}.m4v"
                converter_para_ipod(origem, saida, segundos, avancar, self.cancelar, modelo)
            elif origem.suffix.lower() in (".mp3", ".m4a"):
                saida = temp / f"{f['i']}{origem.suffix.lower()}"
                shutil.copyfile(origem, saida)  # sem herdar o "somente leitura"
                aviso = "Já servia, só copiei"
            else:
                saida = temp / f"{f['i']}.m4a"
                rodar_ffmpeg(["-i", str(origem), "-map", "0:a:0", "-c:a", "aac", "-b:a", "256k", "-ac", "2",
                              "-ar", "44100", "-movflags", "+faststart", "-f", "ipod", str(saida)],
                             segundos, avancar, self.cancelar)
            if not aviso:
                try:
                    t = ler_tags(origem)
                    t["titulo"] = t["titulo"] or f["titulo"]
                    gravar_tags(saida, t, t["capa"])
                except Exception:  # formatos sem tags conhecidas, como MKV
                    gravar_tags(saida, {"titulo": f["titulo"]}, None)
            pasta = destino / (sanitize_filename(it["nome_grupo"])[:120].strip(" .") if it["nome_grupo"] else "")
            nome = sanitize_filename(Path(it["nome"]).stem)[:140].strip(" .") or "Arquivo"
            with self.trava:  # nunca passa por cima de um arquivo que ja existe nem do vizinho de fila
                final, n = pasta / (nome + saida.suffix), 2
                while final.exists() or final in self.reservados:
                    final, n = pasta / f"{nome} ({n}){saida.suffix}", n + 1
                self.reservados.add(final)
            entregar(saida, final)
            muda(estado="pronto", pct=100, aviso=aviso)
        except DownloadCancelled:
            muda(estado="cancelada", pct=0)
        except ErroAmigavel as e:
            muda(estado="erro", pct=0, aviso=str(e))
        except Exception:
            log.exception("converter %s", it["nome"])
            muda(estado="erro", pct=0, aviso="Não deu para converter")

    # ---- arquivos arrastados
    def soltar_inicio(self, modo):
        with self.trava:
            self.ocupado()
            if self.solta:
                shutil.rmtree(self.solta["pasta"], ignore_errors=True)
            self.solta = {"pasta": Path(tempfile.mkdtemp(prefix="imusic-")), "itens": [],
                          "modo": "ipod" if modo == "ipod" else "corrigir"}

    def soltar_arquivo(self, rel, leitor, tamanho):
        caminho = [p for p in rel.replace("\\", "/").split("/") if p not in ("", ".", "..")]
        if not self.solta or not caminho or Path(caminho[-1]).suffix.lower() not in (
                EXTENSOES_IPOD if self.solta["modo"] == "ipod" else EXTENSOES):
            raise ErroAmigavel("Não reconheci esse arquivo.")
        if tamanho > MAX_ARQUIVO or len(self.solta["itens"]) >= MAX_ARQUIVOS:
            raise ErroAmigavel("É arquivo demais de uma vez. Mande em partes.")
        destino = self.solta["pasta"] / f"{len(self.solta['itens'])}{Path(caminho[-1]).suffix.lower()}"
        with open(destino, "wb") as saida:
            falta = tamanho
            while falta:
                bloco = leitor.read(min(falta, 1 << 20))
                if not bloco:
                    raise ErroAmigavel("O arquivo chegou pela metade. Tente de novo.")
                saida.write(bloco)
                falta -= len(bloco)
        self.solta["itens"].append({"arquivo": destino, "rel": rel, "nome": caminho[-1], "de": "/".join(caminho[:-1]),
                                    "nome_grupo": caminho[-2] if len(caminho) > 1 else ""})

    def soltar_fim(self):
        if self.solta:
            self.receber(self.solta["itens"], self.solta["modo"])

    def arquivo_corrigido(self, i):
        with self.trava:
            d = self.disco
            if d and d.get("destino") == "navegador" and any(f["i"] == i and f["estado"] == "gravar" for f in d["faixas"]):
                return Path(self.grupos[self.grupo]["itens"][i]["arquivo"])
        return None

    # ---- baixar
    def aplicar_pedido(self, pedido):
        """Guarda o que a pessoa editou na tela e devolve as faixas marcadas."""
        antigo = self.disco["artista"]
        for campo in ("album", "artista", "ano", "genero"):
            self.disco[campo] = str(pedido.get(campo, "")).strip()[:200]
        por_i = {f["i"]: f for f in self.disco["faixas"]}
        fila = []
        for p in pedido.get("faixas", []):
            f = por_i.get(p.get("i"))
            if not f or not f.get("legivel", True):
                continue
            f["titulo"] = str(p.get("titulo", "")).strip()[:200] or f["titulo"]
            base = FEAT.sub("", f["artista"])
            if not self.disco["avulsas"] and self.disco["artista"] and norm(base) == norm(antigo):
                f["artista"] = self.disco["artista"] + f["artista"][len(base):]  # preserva o "feat."
            if self.disco["avulsas"]:
                for campo in ("artista", "album", "genero"):
                    f[campo] = str(p.get(campo, "")).strip()[:200]
            if f["estado"] == "pronto" and pedido.get("tipo") == self.disco.get("tipo"):
                continue
            if p.get("marcada"):
                f.update(estado="espera", pct=0, aviso="")
                fila.append(f)
            else:
                f.update(estado="fora", pct=0, aviso="")
        if not fila:
            raise ErroAmigavel("Marque pelo menos uma música.")
        return fila

    def baixar(self, pedido):
        with self.trava:
            if self.fase not in ("pronto", "fim") or not self.disco or self.disco["modo"] != "baixar":
                raise ErroAmigavel("Cole um link primeiro.")
            if not shutil.which("ffmpeg"):
                raise ErroAmigavel("Falta o ffmpeg, que converte o áudio. Instale e abra o iMusic de novo.")
            tipo = pedido.get("tipo") if pedido.get("tipo") in ("musica", "video", "ipod") else "musica"
            tipo = "ipod-" + self.ipod if tipo == "ipod" else tipo
            fila = self.aplicar_pedido({**pedido, "tipo": tipo})
            self.disco["tipo"] = tipo
            nome = " - ".join(x for x in (self.disco["artista"], self.disco["album"]) if x)
            base = Path(self.pasta) / IPODS[self.ipod]["nome"] if tipo.startswith("ipod") else Path(self.pasta)
            destino = base / (sanitize_filename(nome)[:120].strip(" .") or "Musicas")
            try:
                destino.mkdir(parents=True, exist_ok=True)
            except OSError:
                raise ErroAmigavel("Não consegui gravar nessa pasta. Escolha outra.")
            self.pasta_final = destino
            self.cancelar.clear()
            self.fase, self.erro = "baixando", ""
        threading.Thread(target=self._baixar, args=(fila, tipo, destino), daemon=True).start()

    def _baixar(self, fila, tipo, destino):
        temp = Path(tempfile.mkdtemp(prefix="imusic-"))
        try:
            with ThreadPoolExecutor(SIMULTANEAS) as ex:
                list(ex.map(lambda f: self._faixa(f, tipo, destino, temp), fila))
        except Exception:
            log.exception("baixar")
        finally:
            shutil.rmtree(temp, ignore_errors=True)
            with self.trava:
                self.fase = "fim"

    def _faixa(self, f, tipo, destino, temp):
        def muda(**k):
            with self.trava:
                f.update(k)

        def gancho(d):
            if self.cancelar.is_set():
                raise DownloadCancelled()
            if d["status"] == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                if total:
                    muda(estado="baixando", pct=min(99, int((50 if ipod else 100) * d.get("downloaded_bytes", 0) / total)))
            elif d["status"] == "finished":
                muda(estado="convertendo", pct=50 if ipod else 99)

        video, ipod = tipo != "musica", tipo[5:] if tipo.startswith("ipod-") else ""
        if self.cancelar.is_set():
            return muda(estado="cancelada")
        ext = "m4v" if ipod else "mp4" if video else "mp3"
        if self.disco["avulsas"]:
            nome = f"{f['ordem']:02} - " + (f"{f['artista']} - " if f["artista"] else "") + f["titulo"]
        else:
            nome = f"{f['num']:02} - {f['titulo']}"
        nome = sanitize_filename(nome)[:140].strip(" .")
        final = destino / f"{nome}.{ext}"
        if final.exists():
            return muda(estado="pronto", pct=100, aviso="Já estava na pasta")
        muda(estado="baixando", pct=0)
        opcoes = {
            "format": f"bestvideo[height<={(a := max(480, IPODS[ipod]['alt']))}]+bestaudio/best[height<={a}]/best" if ipod
            else "bestvideo+bestaudio/best" if video else "bestaudio/best",
            "outtmpl": str(temp).replace("%", "%%") + os.sep + f"{f['i']}.%(ext)s",
            "retries": MAX_RETRIES, "fragment_retries": MAX_RETRIES, "noplaylist": True,
            "quiet": True, "no_warnings": True, "noprogress": True, "logger": Registro(),
            "progress_hooks": [gancho], "remote_components": ["ejs:github"], "js_runtimes": {"deno": {}, "quickjs": {}},
            "postprocessors": [] if video else [
                {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}],
        }
        if ipod:
            opcoes["merge_output_format"] = "mkv"
        elif video:
            opcoes["merge_output_format"] = "mp4"
            opcoes["postprocessors"] = [{"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"}]
        try:
            with YoutubeDL(opcoes) as y:
                info = y.extract_info(url_do_video(f["id"]), download=True)
            if self.cancelar.is_set():
                return muda(estado="cancelada")
            arquivo = temp / f"{f['i']}.{ext}"
            if ipod:
                bruto = next(p for p in temp.glob(f"{f['i']}.*") if p.suffix not in (".part", ".ytdl"))
                saida = temp / f"{f['i']}-ipod.m4v"
                muda(estado="convertendo", pct=50)
                converter_para_ipod(bruto, saida, info.get("duration") or f["segundos"],
                                    lambda n: muda(estado="ipod", pct=50 + n // 2), self.cancelar, ipod)
                arquivo = saida
            aviso = ""
            try:
                self.etiquetar(arquivo, f)
            except Exception:
                log.exception("tags")
                aviso = "Baixou, mas sem as informações"
            entregar(arquivo, final)
            muda(estado="pronto", pct=100, aviso=aviso)
        except DownloadCancelled:
            muda(estado="cancelada", pct=0)
        except Exception as e:
            log.exception("faixa %s", f["id"])
            muda(estado="erro", pct=0, aviso=traduzir_erro(e))

    def etiquetar(self, arquivo, f):
        with self.trava:
            d, capa = dict(self.disco), self.capa
            if d["avulsas"]:
                achou = f.get("achou")
                capa = self.capas.get(f["i"]) if achou else None
                if not capa and d["modo"] == "baixar":
                    capa = miniatura(f["id"])
        if d["avulsas"]:
            dados = {c: f.get(c) for c in ("titulo", "artista", "artista_album", "album", "ano", "genero", "num", "total")}
            dados["artista_album"] = dados["artista_album"] or dados["artista"]
            if d["modo"] == "baixar" and not f.get("achou"):
                dados["num"] = None
        else:
            dados = {"titulo": f["titulo"], "artista": f["artista"] or d["artista"], "artista_album": d["artista"],
                     "album": d["album"], "ano": d["ano"], "genero": d["genero"], "num": f["num"], "total": d["total"]}
        gravar_tags(arquivo, dados, capa)

    # ---- pasta
    def escolher_pasta(self):
        nova = (perguntar("pasta", self.pasta) or [""])[0]
        if nova and Path(nova).is_dir():
            with self.trava:
                self.pasta = str(Path(nova))
            self.salvar_config()

    def salvar_config(self):
        CONFIG.write_text(json.dumps({"pasta": self.pasta, "cor": self.cor, "tema": self.tema, "ipod": self.ipod}, ensure_ascii=False), "utf-8")

    def escolher_ipod(self, modelo):
        if modelo not in IPODS:
            raise ErroAmigavel("Não conheço esse iPod.")
        with self.trava:
            self.ocupado()
            self.ipod = modelo
        self.salvar_config()

    def pintar(self, cor, tema):
        """Muda so o que veio no pedido."""
        if cor not in (None, *CORES) or tema not in (None, *TEMAS):
            raise ErroAmigavel("Essa cor não existe.")
        with self.trava:
            self.cor, self.tema = cor or self.cor, tema or self.tema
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

    def parametro(self, nome):
        return urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get(nome, [""])[0]

    def do_GET(self):
        rota = self.liberado()
        if rota == "/":
            pagina = (RECURSOS / "imusic.html").read_text("utf-8")  # ja abre no tema certo, sem piscar
            pagina = pagina.replace("<body>", f'<body data-cor="{app.cor}" data-tema="{app.tema}">', 1)
            self.responder(200, pagina.encode(), "text/html; charset=utf-8")
        elif rota == "/estado":
            app.ultima_batida, app.fechar_em = time.time(), None
            self.responder(200, app.estado())
        elif rota == "/capa":
            i = self.parametro("i")
            capa = app.capas.get(int(i)) if i.isdigit() else app.capa
            if not capa:
                return self.responder(404, {"erro": "Sem capa."})
            self.responder(200, capa, "image/png" if capa[:4] == b"\x89PNG" else "image/jpeg")
        elif rota == "/arquivo" and self.parametro("i").isdigit() and app.arquivo_corrigido(int(self.parametro("i"))):
            arquivo = app.arquivo_corrigido(int(self.parametro("i")))
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(arquivo.stat().st_size))
            self.end_headers()
            with open(arquivo, "rb") as f:
                shutil.copyfileobj(f, self.wfile, 1 << 20)
        elif rota:
            self.responder(404, {"erro": "Não encontrado."})

    def do_POST(self):
        rota = self.liberado()
        if not rota:
            return
        try:
            tamanho = int(self.headers.get("Content-Length") or 0)
            if rota == "/solta":
                app.soltar_arquivo(self.parametro("nome"), self.rfile, tamanho)
                return self.responder(200, {})
            if tamanho > MAX_CORPO:
                raise ErroAmigavel("Essa imagem é grande demais.")
            dados = json.loads(self.rfile.read(tamanho) or b"{}")
            if rota == "/analisar":
                app.analisar(dados.get("url"))
            elif rota == "/baixar":
                app.baixar(dados)
            elif rota == "/escolher":
                app.escolher(dados.get("oque") == "pasta", dados.get("modo"))
            elif rota == "/solta-inicio":
                app.soltar_inicio(dados.get("modo"))
            elif rota == "/solta-fim":
                app.soltar_fim()
            elif rota == "/grupo":
                app.trocar_grupo(dados.get("n"))
            elif rota == "/corrigir":
                app.corrigir(dados)
            elif rota == "/converter":
                app.converter()
            elif rota == "/ipod":
                app.escolher_ipod(dados.get("modelo"))
            elif rota == "/gravada":
                app.gravada(dados.get("i"), bool(dados.get("ok")), dados.get("motivo", ""))
            elif rota == "/cancelar":
                app.cancelar.set()
            elif rota == "/capa":
                imagem = base64.b64decode(dados.get("imagem", ""))
                if not eh_imagem(imagem):
                    raise ErroAmigavel("Use uma imagem JPG ou PNG.")
                app.por_capa(imagem)
            elif rota == "/cor":
                app.pintar(dados.get("cor"), dados.get("tema"))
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
                    subprocess.Popen([str(caminho), f"--app={url}", "--window-size=1120,760"])
                    return
    webbrowser.open(url)


def janela_de_escolha(oque, inicial, saida):
    """Roda em um processo separado, porque o tkinter exige a thread principal."""
    import tkinter
    from tkinter import filedialog
    raiz = tkinter.Tk()
    raiz.withdraw()
    raiz.attributes("-topmost", True)
    if oque == "pasta":
        r = [filedialog.askdirectory(initialdir=inicial, title="Escolha a pasta")]
    else:
        r = filedialog.askopenfilenames(initialdir=inicial, title="Escolha os arquivos", filetypes=[
            ("Músicas e vídeos", " ".join("*" + e for e in sorted(EXTENSOES_IPOD if oque == "ipod" else EXTENSOES))), ("Todos os arquivos", "*.*")])
    Path(saida).write_text(json.dumps([x for x in r if x], ensure_ascii=False), "utf-8")


def autoteste(saida):
    """Confere, sem internet, se o executavel saiu completo. Usado na compilacao."""
    import tkinter  # noqa: F401
    import yt_dlp_ejs  # noqa: F401
    linhas = []
    with tempfile.TemporaryDirectory() as t:
        mp3 = Path(t) / "teste.mp3"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=1", "-b:a", "192k", str(mp3)],
                       check=True, creationflags=SEM_JANELA)
        gravar_tags(mp3, {"titulo": "Canção", "genero": "Forró", "num": 1}, None)
        lidas = ler_tags(mp3)
        assert (lidas["titulo"], lidas["genero"], lidas["num"]) == ("Canção", "Forró", 1), lidas
        linhas.append("mp3 e tags ok")
        origem, ipod = Path(t) / "v.mkv", Path(t) / "v.m4v"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=duration=2:size=1280x720:rate=60",
                        "-f", "lavfi", "-i", "sine=duration=2", "-c:v", "mpeg4", "-c:a", "aac", str(origem)],
                       check=True, creationflags=SEM_JANELA)
        converter_para_ipod(origem, ipod, 2, lambda n: None, threading.Event())
        gravar_tags(ipod, {"titulo": "Vídeo"}, None)
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,profile,width,height,level",
                            "-of", "csv=p=0", str(ipod)], capture_output=True, text=True, creationflags=SEM_JANELA)
        assert sondar(ipod)[0]
        assert "h264" in r.stdout and "Baseline" in r.stdout and "640,360" in r.stdout, r.stdout
        linhas.append("video de ipod ok: " + r.stdout.strip().replace("\n", " / "))
    with YoutubeDL({"quiet": True, "js_runtimes": {"deno": {}, "quickjs": {}}}) as y:
        motores = {n: r.info.version for n, r in y._js_runtimes.items() if r and r.info}
        assert motores, "sem motor de JavaScript"
        linhas.append(f"javascript ok {motores}")
    servidor = ThreadingHTTPServer(("127.0.0.1", 0), Rotas)
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    with urllib.request.urlopen(f"http://127.0.0.1:{servidor.server_port}/?t={TOKEN}") as r:
        assert "iMusic".encode() in r.read()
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
    if app.solta:
        shutil.rmtree(app.solta["pasta"], ignore_errors=True)
    servidor.shutdown()


if __name__ == "__main__":
    try:
        if sys.argv[1:2] == ["--escolher"]:
            janela_de_escolha(*sys.argv[2:5])
        elif sys.argv[1:2] == ["--autoteste"]:
            autoteste(sys.argv[2])
        else:
            main()
    except Exception:
        log.exception("o iMusic parou")
        raise
