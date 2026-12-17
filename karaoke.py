#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
KARAOKÊ — tela cheia · ativação por HWID · bd.csv · pontuação · painel admin (F10)

Fluxo:
 1. Ativação (1ª vez): ID do cliente + COPIAR, depois campo da chave + ATIVAR.
 2. Configuração (1ª vez): pasta de músicas, bd.csv e sincronizar.
    Depois de configurado, o programa abre DIRETO na tela do karaokê.
 3. Karaokê: campo numérico neon; ao digitar, mostra os dados na parte de baixo;
    ENTER reproduz na própria tela (VLC embutido). Durante a reprodução, números
    e ENTER adicionam músicas à reserva; Q pontua a atual e toca a próxima.
    Ao terminar, mostra a pontuação com animação e sons.
 4. F10 = painel administrativo (todas as configurações, imagem de fundo e
    animação sobre o vídeo: desligada, central ou contorno).

Teclas:  F10 painel admin · F11 tela cheia · ESC sair · Q próxima reservada · ESPAÇO pausar
Durante a reprodução, a barra inferior desliza para baixo e aparece ao digitar números.

Dependências:
    pip install cryptography python-vlc pygame
    + VLC instalado no computador (mesma arquitetura do Python: 64 bits com 64 bits)
    Fundo padrão: imagens/tela.png; fundo alternativo e volume das teclas no painel.
    Sons opcionais: sounds/tecla.wav e sons_pontuacao/*.wav
"""
import array
import base64
import colorsys
import csv
import hashlib
import hmac
import io
import json
import math
import os
import posixpath
import random
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import unicodedata
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
import uuid
import wave
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

try:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
except Exception:
    Ed25519PublicKey = None

try:
    import pygame
    pygame.mixer.init()
    HAS_PYGAME = True
except Exception:
    HAS_PYGAME = False

try:
    import vlc          # python-vlc (precisa do VLC instalado)
except Exception:
    vlc = None

# ---------------------------------------------------------------- Config ---
# Chave PÚBLICA (só confere; não consegue gerar chaves).
# Preenchida pelo gerador: botão "SINCRONIZAR APP" do keygen_gui.py.
PUBLIC_KEY_B64 = "LIIw1Ax1qlRWQZX/yJuXfsiIAGKebk05w1PREIysa0g="

# --- Ativacao por codigo de 16 digitos (offline + online) ---
# Segredo do codigo OFFLINE, ofuscado (base64 do texto invertido).
# Gere com ferramentas/gerar_segredo.py do projeto ativacao-karaoke e
# cole aqui o valor "ofuscado" que ele mostra. Vazio = offline desligado.
ATIVACAO_SEGREDO_OFUSCADO = ""
# Chave publica Ed25519 da licenca ONLINE. Reaproveita o MESMO par de
# chaves do keygen atual: a privada correspondente (chave_privada.pem)
# vai no servidor como LICENCA_CHAVE_PRIVADA_B64. Converta com
# ferramentas/importar_chave_existente.py, rodando no seu PC.
ATIVACAO_CHAVE_PUBLICA_B64 = "LIIw1Ax1qlRWQZX/yJuXfsiIAGKebk05w1PREIysa0g="

# Adaptacao Linux/ISO: KARAOKE_APP_DIR permite guardar licenca/config
# na particao de dados VIDEOKE (persistente); sem a variavel, o
# comportamento original (~/.karaoke_app) e mantido.
APP_DIR = Path(os.environ.get("KARAOKE_APP_DIR")
               or Path.home() / ".karaoke_app")
APP_DIR.mkdir(parents=True, exist_ok=True)
# Versao da ISO (V10): um so lugar. O build grava /etc/videoke/version
# a partir de VIDEOKE_VERSION; sem o arquivo (Windows/dev), vale o
# padrao abaixo. Exibida no rodape, na ativacao e na tela principal.
def _videoke_version() -> str:
    v = os.environ.get("VIDEOKE_VERSION", "").strip()
    if v:
        return v
    try:
        v = Path("/etc/videoke/version").read_text(encoding="utf-8").strip()
        if v:
            return v
    except Exception:
        pass
    return "V10"
VIDEOKE_VERSION = _videoke_version()
LICENSE_FILE = APP_DIR / "license.json"
CONFIG_FILE = APP_DIR / "config.json"
BASE_DIR = Path(__file__).resolve().parent
KEY_SOUND = BASE_DIR / "sounds" / "tecla.wav"
SCORE_SOUND_DIR = BASE_DIR / "sons_pontuacao"
DEFAULT_BACKGROUND_IMAGE = BASE_DIR / "imagens" / "tela.png"

AUDIO_EXT = {".mp3", ".wav", ".ogg", ".flac"}
VIDEO_EXT = {".mp4", ".mkv", ".avi", ".mpg", ".mpeg", ".webm", ".mov", ".kar", ".mid"}
MEDIA_EXT = AUDIO_EXT | VIDEO_EXT
BAR_H = 100                      # altura da barra de informações (parte de baixo)

# ------------------------------------------------------------------ tema ---
BG, PANEL, TEXT, MUTED = "#07070f", "#0f0f24", "#070708", "#7b7ba8"
CYAN, MAGENTA, LIME, YELLOW, VIOLET, RED = "#00f0ff", "#ff2bd6", "#39ff14", "#fff200", "#9d4dff", "#ff3b5c"
ORANGE = "#ff9100"
# Adaptacao Linux/ISO: fontes do Windows nao existem no Debian.
if sys.platform.startswith("linux"):
    FONT, MONO = "DejaVu Sans", "DejaVu Sans Mono"
else:
    FONT, MONO = "Segoe UI", "Consolas"


def mix(c1: str, c2: str, t: float) -> str:
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def hsv_hex(h, s=1.0, v=1.0):
    r, g, b = colorsys.hsv_to_rgb(h % 1.0, s, v)
    return "#%02x%02x%02x" % (int(r * 255), int(g * 255), int(b * 255))


def round_rect(c, x0, y0, x1, y1, r, **kw):
    pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1,
           x1 - r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
    return c.create_polygon(pts, smooth=True, **kw)


def alive(w) -> bool:
    try:
        return w is not None and bool(w.winfo_exists())
    except Exception:
        return False


def glow_label(parent, text, color, size=24, bg=BG):
    f = tkfont.Font(family=FONT, size=size, weight="bold")
    w, h = f.measure(text) + 34, f.metrics("linespace") + 26
    c = tk.Canvas(parent, width=w, height=h, bg=bg, highlightthickness=0)
    for off, k in ((3, .86), (2, .72), (1, .48)):
        for dx, dy in ((-off, 0), (off, 0), (0, -off), (0, off)):
            c.create_text(w / 2 + dx, h / 2 + dy, text=text, font=f, fill=mix(color, bg, k))
    c.create_text(w / 2, h / 2, text=text, font=f, fill=color)
    return c


class AnimatedBar(tk.Canvas):
    """Faixa fina com cores neon em movimento."""
    N = 100

    def __init__(self, parent, bg=BG):
        super().__init__(parent, height=4, bg=bg, highlightthickness=0)
        self.items = [self.create_rectangle(0, 0, 0, 4, width=0) for _ in range(self.N)]
        self.bind("<Configure>", self._layout)
        self.bind("<Destroy>", lambda e: setattr(self, "_dead", True))
        self._dead = False
        self._tick()

    def _layout(self, _e=None):
        step = max(self.winfo_width(), 10) / self.N
        for i, it in enumerate(self.items):
            self.coords(it, i * step, 0, (i + 1) * step + 1, 4)

    def _tick(self):
        if self._dead:
            return
        t = (self.tk.call("clock", "milliseconds") / 6000.0) % 1.0
        for i, it in enumerate(self.items):
            self.itemconfig(it, fill=hsv_hex(t + i / self.N))
        self.after(60, self._tick)


class NeonButton(tk.Canvas):
    def __init__(self, parent, text, command, color=CYAN, width=240, height=46, size=11, bg=BG):
        super().__init__(parent, width=width, height=height, bg=bg, highlightthickness=0, cursor="hand2")
        self._text, self.command, self.color, self.bgc = text, command, color, bg
        self.enabled, self.hover = True, False
        self.font = (FONT, size, "bold")
        self.bind("<Configure>", lambda e: self.draw())
        self.bind("<Enter>", lambda e: self._set_hover(True))
        self.bind("<Leave>", lambda e: self._set_hover(False))
        self.bind("<ButtonRelease-1>", self._click)
        self.draw()

    def _set_hover(self, v):
        self.hover = v
        self.draw()

    def _click(self, e):
        if self.enabled and 0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.winfo_height():
            self.command()

    def set_text(self, t):
        self._text = t
        self.draw()

    def set_color(self, c):
        self.color = c
        self.draw()

    def set_enabled(self, v):
        self.enabled = v
        self.config(cursor="hand2" if v else "arrow")
        self.draw()

    def draw(self):
        self.delete("all")
        w = self.winfo_width() if self.winfo_width() > 10 else int(self.cget("width"))
        h = self.winfo_height() if self.winfo_height() > 10 else int(self.cget("height"))
        c = self.color if self.enabled else "#44446a"
        hot = self.hover and self.enabled
        round_rect(self, 4, 4, w - 4, h - 4, 12, fill="", outline=mix(c, self.bgc, .72), width=6)
        round_rect(self, 4, 4, w - 4, h - 4, 12, fill=c if hot else mix(c, self.bgc, .86), outline=c, width=2)
        self.create_text(w / 2, h / 2, text=self._text, font=self.font, fill="#05050c" if hot else c)


class NeonBox(tk.Canvas):
    """Caixa arredondada neon que hospeda um widget (Entry/Text)."""

    def __init__(self, parent, make_child, color=CYAN, height=48, radius=12, bg=BG):
        super().__init__(parent, height=height, bg=bg, highlightthickness=0)
        self.color, self.r, self.active = color, radius, False
        self.child = make_child(self)
        self._win = self.create_window(0, 0, window=self.child, anchor="center")
        self.bind("<Configure>", self._draw)
        self.child.bind("<FocusIn>", lambda e: self._focus(True), add="+")
        self.child.bind("<FocusOut>", lambda e: self._focus(False), add="+")

    def _focus(self, v):
        self.active = v
        self._draw()

    def _draw(self, _e=None):
        self.delete("frame")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 20:
            return
        a = self.active
        round_rect(self, 4, 4, w - 4, h - 4, self.r, fill=PANEL, outline="", tags="frame")
        round_rect(self, 4, 4, w - 4, h - 4, self.r, fill="", outline=mix(self.color, self["bg"], .55 if a else .75),
                   width=6 if a else 4, tags="frame")
        round_rect(self, 4, 4, w - 4, h - 4, self.r, fill="", outline=self.color if a else mix(self.color, self["bg"], .35),
                   width=2, tags="frame")
        self.tag_lower("frame")
        self.coords(self._win, w / 2, h / 2)
        self.itemconfigure(self._win, width=w - 30, height=h - 20)


def entry_factory(**kw):
    opts = dict(bd=0, bg=PANEL, fg=TEXT, insertbackground=CYAN, relief="flat", font=(FONT, 12),
                highlightthickness=0, readonlybackground=PANEL)
    opts.update(kw)
    return lambda p: tk.Entry(p, **opts)


# ------------------------------------------------------------ Licença ------
def _machine_seed() -> str:
    """Base estável do HWID: MAC real do dispositivo; se indisponível, ID da máquina do SO."""
    mac = uuid.getnode()
    if not (mac >> 40) & 1:            # bit 'multicast' = 1 => MAC inventado/aleatório (instável)
        return "MAC:%012X" % mac
    try:
        if sys.platform.startswith("win"):
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography") as k:
                return "WIN:" + str(winreg.QueryValueEx(k, "MachineGuid")[0])
        for p in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
            if os.path.exists(p):
                return "LNX:" + Path(p).read_text().strip()
        if sys.platform == "darwin":
            out = subprocess.check_output(["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"], text=True)
            m = re.search(r'"IOPlatformUUID" = "([^"]+)"', out)
            if m:
                return "MAC-OS:" + m.group(1)
    except Exception:
        pass
    f = APP_DIR / "hwid.txt"            # último recurso: ID gerado uma vez e guardado
    if not f.exists():
        f.write_text(uuid.uuid4().hex)
    return "FILE:" + f.read_text().strip()


def get_client_id() -> str:
    """ID do cliente (HWID): XXXX-XXXX-XXXX-XXXX."""
    d = hashlib.sha256(("KARAOKE|" + _machine_seed()).encode()).hexdigest().upper()[:16]
    return "-".join(d[i:i + 4] for i in range(0, 16, 4))


def key_fingerprint() -> str:
    return hashlib.sha256(PUBLIC_KEY_B64.encode()).hexdigest()[:8].upper() if PUBLIC_KEY_B64 else "VAZIA"


# --- Codigo de ativacao de 16 digitos: TT + 13 digitos + verificador ---
_TIPOS_ATIVACAO = {"01": None, "02": 30, "03": 90, "04": 365}


def _segredo_ativacao() -> str:
    if ATIVACAO_SEGREDO_OFUSCADO:
        try:
            return base64.b64decode(
                ATIVACAO_SEGREDO_OFUSCADO).decode()[::-1]
        except Exception:
            return ""
    # Alternativa sem recompilar a ISO: segredo em arquivo na particao
    # de dados (VIDEOKE/.karaoke_app/segredo.txt) ou variavel de ambiente.
    # ATENCAO: quem tiver acesso ao arquivo pode gerar codigos; para
    # distribuicao comercial, prefira embutir o valor ofuscado acima.
    segredo_env = os.environ.get("KARAOKE_SEGREDO", "").strip()
    if segredo_env:
        return segredo_env
    # Fallback V8: copia oculta fora da particao de dados, gravada
    # pelo instalador/sincronizacao em /etc/videoke/.ativacao
    # (640 root:videoke). Ocultacao, nao cofre: root le o arquivo.
    for caminho in (APP_DIR / "segredo.txt", BASE_DIR / "segredo.txt",
                    Path("/etc/videoke/.ativacao/segredo.txt")):
        try:
            if caminho.is_file():
                return caminho.read_text(encoding="utf-8").strip()
        except Exception:
            pass
    return ""


def _luhn_ok(digitos: str) -> bool:
    soma = 0
    for i, ch in enumerate(reversed(digitos[:15])):
        n = int(ch)
        if i % 2 == 0:
            n *= 2
            if n > 9:
                n -= 9
        soma += n
    return str((10 - soma % 10) % 10) == digitos[15]


def _analisar_codigo16(key: str):
    """Retorna (digitos, tipo, erro). digitos vazio se nao for codigo de 16."""
    digitos = re.sub(r"\D", "", key or "")
    if len(digitos) != 16 or re.search(r"[A-Za-z]", key or ""):
        return "", "", ""
    tipo = digitos[:2]
    if tipo not in _TIPOS_ATIVACAO:
        return digitos, tipo, f"Tipo de licenca desconhecido: {tipo}."
    if not _luhn_ok(digitos):
        return digitos, tipo, "Digito verificador nao confere: confira a digitacao."
    return digitos, tipo, ""


def _codigo_offline_esperado(tipo: str) -> str:
    segredo = _segredo_ativacao()
    cid = re.sub(r"[^A-Za-z0-9]", "", get_client_id()).upper()
    msg = f"KARAOKE-ATIVACAO-V1|{cid}|{tipo}".encode()
    digest = hmac.new(segredo.encode(), msg, hashlib.sha256).digest()
    base = tipo + f"{int.from_bytes(digest[:8], 'big') % 10**13:013d}"
    soma = 0
    for i, ch in enumerate(reversed(base)):
        n = int(ch)
        if i % 2 == 0:
            n *= 2
            if n > 9:
                n -= 9
        soma += n
    return base + str((10 - soma % 10) % 10)


def _expiracao_iso(tipo: str, inicio: datetime):
    dias = _TIPOS_ATIVACAO.get(tipo)
    if dias is None:
        return None
    return (inicio + timedelta(days=dias)).isoformat(timespec="seconds")


def _licenca_online_ok(licenca) -> bool:
    """Valida assinatura Ed25519, maquina e expiracao da licenca online."""
    try:
        payload = licenca["payload"]
        assinatura = base64.b64decode(licenca["assinatura"])
        canonico = json.dumps(payload, sort_keys=True,
                              separators=(",", ":"),
                              ensure_ascii=False).encode()
        Ed25519PublicKey.from_public_bytes(
            base64.b64decode(ATIVACAO_CHAVE_PUBLICA_B64)).verify(
                assinatura, canonico)
        cid = re.sub(r"[^A-Za-z0-9]", "", get_client_id()).upper()
        if re.sub(r"[^A-Za-z0-9]", "",
                  str(payload.get("client_id", ""))).upper() != cid:
            return False
        expira = payload.get("expira_em")
        if expira:
            dt = datetime.fromisoformat(str(expira).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) > dt:
                return False
        return True
    except Exception:
        return False


def _ativar_online(server_url: str, digitos: str):
    """POST /api/ativar. Retorna (ok, mensagem, licenca)."""
    url = server_url.rstrip("/") + "/api/ativar"
    corpo = json.dumps({"client_id": get_client_id(),
                        "code": digitos}).encode()
    req = urllib.request.Request(
        url, data=corpo, headers={"Content-Type": "application/json"},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            dados = json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        try:
            dados = json.loads(exc.read().decode())
            return False, dados.get("erro", "Servidor recusou a ativacao."), None
        except Exception:
            return False, f"Servidor recusou a ativacao ({exc.code}).", None
    except Exception:
        return False, "Sem conexao com o servidor de ativacao.", None
    if not dados.get("ok"):
        return False, dados.get("erro", "Ativacao recusada."), None
    licenca = dados.get("licenca") or {}
    if ATIVACAO_CHAVE_PUBLICA_B64 and not _licenca_online_ok(licenca):
        return False, "Licenca recebida nao confere (assinatura/maquina).", None
    return True, "OK", licenca


def tentar_ativar(key: str, server_url: str = ""):
    """Aceita codigo de 16 digitos (offline/online) e a chave longa antiga.

    Retorna (ok, mensagem, dados_para_salvar_em_license.json).
    """
    digitos, tipo, erro = _analisar_codigo16(key)
    if digitos:
        if erro:
            return False, erro, None
        # 1) Offline (instantaneo, sem rede)
        if _segredo_ativacao():
            if hmac.compare_digest(_codigo_offline_esperado(tipo), digitos):
                agora = datetime.now(timezone.utc)
                return True, "OK", {
                    "client_id": get_client_id(), "key": digitos,
                    "origem": "offline16", "tipo": tipo,
                    "ativado_em": agora.isoformat(timespec="seconds"),
                    "expira_em": _expiracao_iso(tipo, agora)}
        # 2) Online (codigo aleatorio gerado no painel)
        if server_url:
            ok, msg, licenca = _ativar_online(server_url, digitos)
            if ok:
                return True, "OK", {"client_id": get_client_id(),
                                    "origem": "online", "licenca": licenca}
            return False, msg, None
        return False, ("Codigo nao confere com o ID deste aparelho. "
                       "Confira o ID e o codigo."), None
    # 3) Chave longa Ed25519 (formato antigo, continua valendo)
    ok, msg = check_key(key)
    if ok:
        return True, "OK", {"client_id": get_client_id(),
                            "key": key.strip().upper(), "origem": "ed25519"}
    return False, msg, None


def check_key(key: str):
    """Confere a assinatura digital do ID deste dispositivo. Retorna (ok, mensagem)."""
    if Ed25519PublicKey is None:
        return False, "Falta a biblioteca: execute  pip install cryptography"
    if not PUBLIC_KEY_B64:
        return False, "Este aplicativo está sem chave pública. No gerador, clique em SINCRONIZAR APP."
    raw = re.sub(r"[^A-Z2-7]", "", key.upper())
    if len(raw) != 103:
        return False, f"Chave incompleta ou com excesso de caracteres ({len(raw)} de 103). Cole a chave inteira."
    try:
        sig = base64.b32decode(raw + "=" * (-len(raw) % 8))
        Ed25519PublicKey.from_public_bytes(base64.b64decode(PUBLIC_KEY_B64)).verify(sig, get_client_id().encode())
        return True, "OK"
    except Exception:
        return False, (f"Chave não confere com este ID ({get_client_id()}). Gere a chave para ESTE ID, "
                       f"com o par de chaves {key_fingerprint()}.")


def key_is_valid(key: str) -> bool:
    return check_key(key)[0]


def is_activated() -> bool:
    try:
        data = json.loads(LICENSE_FILE.read_text())
        if data.get("client_id") != get_client_id():
            return False
        origem = data.get("origem", "")
        if origem == "online":
            return _licenca_online_ok(data.get("licenca") or {})
        if origem == "offline16":
            digitos, tipo, erro = _analisar_codigo16(data.get("key", ""))
            if erro or not _segredo_ativacao():
                return False
            if not hmac.compare_digest(
                    _codigo_offline_esperado(tipo), digitos):
                return False
            dias = _TIPOS_ATIVACAO.get(tipo)
            if dias is not None:
                inicio = datetime.fromisoformat(data["ativado_em"])
                if inicio.tzinfo is None:
                    inicio = inicio.replace(tzinfo=timezone.utc)
                if datetime.now(timezone.utc) > inicio + timedelta(days=dias):
                    return False
            return True
        return key_is_valid(data.get("key", ""))
    except Exception:
        return False


def save_activation(key: str, dados: dict | None = None):
    if dados is None:
        dados = {"client_id": get_client_id(), "key": key.strip().upper()}
    LICENSE_FILE.write_text(json.dumps(dados))


# ------------------------------------------------------- Config / CSV ------
DEFAULTS = {
    "fullscreen": True,
    "score_enabled": True,
    "score_min": 60,
    "score_max": 100,
    "volume": 100,
    "video_animation": "off",
    # V8: por padrao todo video abre em 16:9 preenchendo a tela, sem
    # bordas. Opcoes no painel F10 > Aparencia (ver VIDEO_DISPLAY_MODES).
    "video_display_mode": "16:9-fill",
    "background_image": "",
    "key_volume": 70,
    "ativacao_server_url": "",
}


# Modos de exibicao do video (F10 > Aparencia), persistidos em
# config.json na chave video_display_mode.
VIDEO_DISPLAY_MODES = {
    "16:9 preencher tela (padrão)": "16:9-fill",
    "Manter proporção original": "original",
    "4:3": "4:3",
    "Zoom preencher sem distorcer (corta)": "zoom-crop",
}
VIDEO_DISPLAY_LABELS = {v: k for k, v in VIDEO_DISPLAY_MODES.items()}


def video_display_vlc_settings(mode, area_w=0, area_h=0):
    """(aspect_ratio, crop_geometry) do VLC para cada modo.

    16:9-fill (padrao): forca 16:9, preenche a tela sem bordas
    (video 4:3 e esticado). original: sem forcar nada (bordas se a
    proporcao diferir da tela). 4:3: forca 4:3. zoom-crop: corta o
    video na proporcao da area de exibicao, preenchendo sem
    distorcer (perde um pouco do topo/base ou das laterais).
    None = limpar o ajuste no VLC.
    """
    if mode == "original":
        return None, None
    if mode == "4:3":
        return "4:3", None
    if mode == "zoom-crop":
        if area_w > 0 and area_h > 0:
            divisor = math.gcd(int(area_w), int(area_h))
            return None, f"{int(area_w) // divisor}:{int(area_h) // divisor}"
        return None, "16:9"
    return "16:9", None  # 16:9-fill e qualquer valor desconhecido


def playback_has_ended(state_name, seen_playing, position_ms, length_ms,
                       stalled_seconds=0.0, end_event=False):
    """Decide se a midia terminou (V10, funcao pura/testavel).

    O VLC embutido no Linux nem sempre entrega o estado Ended ao
    polling: alguns arquivos param no ultimo quadro com estado
    Playing/Paused e o tempo congelado perto do fim -- a tela ficava
    travada, sem pontuacao. Por isso, alem do estado e do evento
    MediaPlayerEndReached, vale o watchdog: posicao a <=300 ms do
    fim, ou posicao congelada por >=3 s a menos de 5 s do fim.
    """
    if end_event and seen_playing:
        return True
    if state_name == "Ended":
        return True
    if state_name == "Stopped" and seen_playing:
        return True
    if not seen_playing or length_ms is None or length_ms <= 0:
        return False
    if position_ms is None or position_ms < 0:
        return False
    remaining = length_ms - position_ms
    if remaining <= 300:
        return True
    if remaining <= 5000 and stalled_seconds >= 3.0:
        return True
    return False


def scale_background_image(image, width: int, height: int):
    """Scale a Tk image to cover a screen area using Tk's integer transforms."""
    width, height = max(1, width), max(1, height)
    scale = max(width / image.width(), height / image.height())
    if scale >= 1:
        return image.zoom(math.ceil(scale), math.ceil(scale))
    factor = max(1, math.floor(1 / scale))
    return image.subsample(factor, factor)


def load_config() -> dict:
    try:
        cfg = json.loads(CONFIG_FILE.read_text())
    except Exception:
        cfg = {}
    for k, v in DEFAULTS.items():
        cfg.setdefault(k, v)
    return cfg


def save_config(cfg: dict):
    CONFIG_FILE.write_text(json.dumps(cfg))


def pin_hash(pin: str) -> str:
    return hashlib.sha256(("karaoke-pin|" + pin).encode()).hexdigest()


HEADER = ["codigo", "arquivo", "artista", "titulo"]


def _common_code_width(rows):
    lengths = [len(str(int(row["codigo"]))) for row in rows if row["codigo"].isdigit()]
    common_width = max(
        set(lengths),
        key=lambda length: (lengths.count(length), length),
    ) if lengths else 5
    return max(5, common_width)


def read_db(csv_path: Path):
    """Lê bd.csv nos formatos separados por ponto e vírgula ou vírgula."""
    rows = []
    if csv_path.exists():
        with open(csv_path, newline="", encoding="utf-8-sig") as f:
            reader = csv.reader(f, delimiter=";")
            next(reader, None)  # cabeçalho
            for r in reader:
                if not r:
                    continue
                if len(r) == 1 and "," in r[0]:
                    r = next(csv.reader([r[0]], delimiter=","))
                if not r or not r[0].strip():
                    continue
                r = [c.strip() for c in r] + [""] * (4 - len(r))
                rows.append({"codigo": r[0], "arquivo": r[1], "artista": r[2], "titulo": r[3]})
    width = _common_code_width(rows)
    for row in rows:
        code = row["codigo"]
        if code.isdigit():
            row["codigo"] = str(int(code)).zfill(width)
    unique_rows = []
    by_code = {}
    for row in rows:
        if not row["codigo"].isdigit():
            unique_rows.append(row)
            continue
        key = str(int(row["codigo"]))
        existing = by_code.get(key)
        if existing is None:
            by_code[key] = row
            unique_rows.append(row)
            continue
        for field in ("arquivo", "artista", "titulo"):
            if not existing[field] and row[field]:
                existing[field] = row[field]
    return unique_rows


def _column_index(cell_ref):
    letters = re.match(r"[A-Z]+", cell_ref.upper())
    if not letters:
        return None
    column = 0
    for char in letters.group():
        column = column * 26 + ord(char) - ord("A") + 1
    return column - 1


def _xlsx_rows(path: Path):
    main_ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rel_ns = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    package_rel_ns = "http://schemas.openxmlformats.org/package/2006/relationships"
    ns = {"m": main_ns}

    with zipfile.ZipFile(path) as archive:
        workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        relationships = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        targets = {
            relation.attrib["Id"]: relation.attrib["Target"]
            for relation in relationships.findall(f"{{{package_rel_ns}}}Relationship")
        }
        sheets = workbook.findall("m:sheets/m:sheet", ns)
        if not sheets:
            raise ValueError("A planilha XLSX não contém abas.")
        worksheet_paths = []
        for sheet in sheets:
            relationship_id = sheet.attrib.get(f"{{{rel_ns}}}id")
            if not relationship_id:
                continue
            target = targets.get(relationship_id)
            if not target:
                continue
            worksheet_path = posixpath.normpath(
                target.lstrip("/") if target.startswith("/") else posixpath.join("xl", target)
            )
            if worksheet_path.startswith("xl/"):
                worksheet_paths.append(worksheet_path)
        if not worksheet_paths:
            raise ValueError("Não foi possível localizar uma aba válida no XLSX.")

        shared_strings = []
        if "xl/sharedStrings.xml" in archive.namelist():
            shared_xml = ET.fromstring(archive.read("xl/sharedStrings.xml"))
            shared_strings = [
                "".join(text.text or "" for text in item.findall(".//m:t", ns))
                for item in shared_xml.findall("m:si", ns)
            ]

        number_formats = {}
        if "xl/styles.xml" in archive.namelist():
            styles = ET.fromstring(archive.read("xl/styles.xml"))
            custom_formats = {
                int(fmt.attrib["numFmtId"]): fmt.attrib["formatCode"]
                for fmt in styles.findall("m:numFmts/m:numFmt", ns)
            }
            xfs = styles.find("m:cellXfs", ns)
            if xfs is not None:
                for style_id, xf in enumerate(xfs.findall("m:xf", ns)):
                    number_formats[style_id] = custom_formats.get(
                        int(xf.attrib.get("numFmtId", "0")), ""
                    )

        for worksheet_path in worksheet_paths:
            worksheet = ET.fromstring(archive.read(worksheet_path))
            result = []
            data = worksheet.find("m:sheetData", ns)
            if data is None:
                continue
            for row in data.findall("m:row", ns):
                values = []
                for cell in row.findall("m:c", ns):
                    index = _column_index(cell.attrib.get("r", ""))
                    if index is None:
                        continue
                    while len(values) <= index:
                        values.append("")
                    cell_type = cell.attrib.get("t")
                    value = cell.find("m:v", ns)
                    text = value.text if value is not None and value.text else ""
                    if cell_type == "s" and text:
                        text = shared_strings[int(text)]
                    elif cell_type == "inlineStr":
                        text = "".join(item.text or "" for item in cell.findall(".//m:t", ns))
                    elif cell_type == "b":
                        text = "1" if text == "1" else "0"
                    elif cell_type in (None, "n") and text:
                        style_id = int(cell.attrib.get("s", "0"))
                        number_format = number_formats.get(style_id, "").split(";")[0]
                        if re.fullmatch(r"0{2,}", number_format) and text.isdigit():
                            text = text.zfill(len(number_format))
                    values[index] = text.strip() if isinstance(text, str) else text
                if any(value != "" for value in values):
                    result.append(values)
            if result:
                return result
        return []


def _normalize_column_name(value):
    value = unicodedata.normalize("NFKD", str(value)).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]", "", value.lower())


def _catalog_records(path: Path):
    if path.suffix.lower() == ".xlsx":
        source_rows = _xlsx_rows(path)
    elif path.suffix.lower() == ".csv":
        last_error = None
        source_rows = None
        for encoding in ("utf-8-sig", "cp1252"):
            try:
                with open(path, newline="", encoding=encoding) as file:
                    sample = file.read(8192)
                    file.seek(0)
                    try:
                        dialect = csv.Sniffer().sniff(sample, delimiters=";,\t")
                    except csv.Error:
                        source_rows = list(csv.reader(file, delimiter=";"))
                    else:
                        source_rows = list(csv.reader(file, dialect))
                break
            except UnicodeError as error:
                last_error = error
        if source_rows is None:
            raise ValueError(f"Não foi possível ler o CSV: {last_error}")
    else:
        raise ValueError("Formato não suportado. Selecione uma planilha .xlsx ou uma lista .csv.")

    if not source_rows:
        raise ValueError("A lista selecionada está vazia.")

    aliases = {
        "code": {"codigo", "code", "cod", "id", "codigomusica", "numeromusica", "numero"},
        "artist": {"interprete", "artista", "artist", "singer", "cantor", "banda"},
        "title": {"titulo", "musica", "title", "song", "nome", "nomedamusica", "nomemusica"},
    }
    columns = {}
    header_row = None
    for row_index, row in enumerate(source_rows[:20]):
        normalized = [_normalize_column_name(value) for value in row]
        found = {
            key: index
            for key, names in aliases.items()
            for index, value in enumerate(normalized)
            if value in names
        }
        if "code" in found and ("title" in found or "artist" in found):
            columns, header_row = found, row_index
            break

    records = []
    for row in source_rows[(header_row + 1) if header_row is not None else 0:]:
        cells = [str(value).strip() if value is not None else "" for value in row]
        if not any(cells):
            continue
        if columns:
            code = cells[columns["code"]] if columns["code"] < len(cells) else ""
            artist_index = columns.get("artist")
            title_index = columns.get("title")
            artist = cells[artist_index] if artist_index is not None and artist_index < len(cells) else ""
            title = cells[title_index] if title_index is not None and title_index < len(cells) else ""
        else:
            numeric_columns = [i for i, value in enumerate(cells) if value.isdigit()]
            if numeric_columns:
                code_index = numeric_columns[0]
                code = cells[code_index]
                text_values = [(i, value) for i, value in enumerate(cells) if value and not value.isdigit()]
                before = [value for index, value in text_values if index < code_index]
                after = [value for index, value in text_values if index > code_index]
                artist = before[-1] if before else ""
                title = after[0] if after else (text_values[0][1] if text_values else "")
            else:
                code, artist = "", ""
                title = next((value for value in cells if value), "")
        code = re.sub(r"\.0+$", "", code)
        if code and not code.isdigit():
            continue
        if title or artist or code:
            records.append({"codigo": code, "artista": artist, "titulo": title})
    if not records:
        raise ValueError("Nenhuma música com código ou título reconhecível foi encontrada.")
    unique_records = {}
    no_code_records = []
    for record in records:
        if record["codigo"]:
            unique_records[str(int(record["codigo"]))] = record
        else:
            no_code_records.append(record)
    return list(unique_records.values()) + no_code_records


def write_db(csv_path: Path, rows):
    """Grava mantendo o mesmo layout do arquivo original."""
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(HEADER)
        for r in rows:
            w.writerow([r["codigo"], r["arquivo"], r["artista"], r["titulo"]])


def build_index(folder: Path):
    """nome-do-arquivo (minúsculo) -> caminho, varrendo a pasta e subpastas."""
    index = {}

    def raise_walk_error(error):
        raise error

    for root, _dirs, files in os.walk(folder, onerror=raise_walk_error):
        for name in files:
            if os.path.splitext(name)[1].lower() not in MEDIA_EXT:
                continue
            path = Path(root) / name
            if path.is_file():
                index[name.lower()] = path
    return index


def _reconcile_media(rows, index):
    by_code = {
        str(int(row["codigo"])): row
        for row in rows
        if row["codigo"].isdigit()
    }
    used = set(by_code)
    known_files = {row["arquivo"].lower() for row in rows if row["arquivo"]}
    media_by_code = {}
    for name in sorted(index):
        stem = Path(name).stem
        if stem.isdigit():
            media_by_code.setdefault(str(int(stem)), Path(index[name]).name)

    linked = 0
    for code, row in by_code.items():
        if not row["arquivo"] and code in media_by_code:
            row["arquivo"] = media_by_code[code]
            known_files.add(row["arquivo"].lower())
            linked += 1

    next_code = max((int(code) for code in used), default=0)
    width = _common_code_width(rows)
    added = 0
    for name, path in sorted(index.items()):
        if name in known_files:
            continue
        numeric_stem = path.stem.isdigit()
        stem_code = str(int(path.stem)) if numeric_stem else ""
        if numeric_stem and stem_code not in used:
            code = int(path.stem)
        else:
            next_code += 1
            while str(next_code) in used:
                next_code += 1
            code = next_code
        code_text = str(code).zfill(width)
        rows.append({
            "codigo": code_text,
            "arquivo": path.name,
            "artista": "",
            "titulo": path.stem,
        })
        used.add(str(code))
        known_files.add(name)
        added += 1
        linked += 1
    return added, linked


def sync_db(folder: Path, csv_path: Path, index=None):
    """Adiciona ao CSV os arquivos novos da pasta. Retorna (novas, ausentes, total)."""
    rows = read_db(csv_path)
    if index is None:
        index = build_index(folder)
    novas, _linked = _reconcile_media(rows, index)
    ausentes = sum(1 for r in rows if r["arquivo"].lower() not in index)
    write_db(csv_path, rows)
    return novas, ausentes, len(rows)


def import_music_list(list_path: Path, csv_path: Path, folder: Path):
    records = _catalog_records(list_path)
    index = build_index(folder)
    rows = read_db(csv_path)
    by_code = {
        str(int(row["codigo"])): row
        for row in rows
        if row["codigo"].isdigit()
    }
    used = set(by_code)
    next_code = max((int(code) for code in used), default=0)
    width = _common_code_width(rows)
    added = updated = 0

    for record in records:
        code = record["codigo"]
        if not code:
            next_code += 1
            while str(next_code) in used:
                next_code += 1
            code = str(next_code).zfill(width)
        code_key = str(int(code))
        row = by_code.get(code_key)
        if row is None:
            row = {
                "codigo": code.zfill(width),
                "arquivo": "",
                "artista": record["artista"],
                "titulo": record["titulo"],
            }
            rows.append(row)
            by_code[code_key] = row
            used.add(code_key)
            added += 1
            continue
        changed = False
        for field in ("artista", "titulo"):
            value = record[field]
            if value and row[field] != value:
                row[field] = value
                changed = True
        if changed:
            updated += 1

    media_added, _newly_linked = _reconcile_media(rows, index)
    write_db(csv_path, rows)
    linked = sum(1 for row in rows if row["arquivo"].lower() in index)
    missing = sum(1 for row in rows if not row["arquivo"] or row["arquivo"].lower() not in index)
    return added, updated, media_added, linked, missing, len(rows), rows, index


# ------------------------------------------------------------- Sons --------
SR = 22050
_SOUNDS = {}
_ASSET_SOUNDS = {}
_WIN_ASSET_SOUNDS = {}


def score_sound_path(score: int) -> Path:
    if score == 100:
        name = "nota100.wav"
    elif score >= 95:
        name = "nota99-95.wav"
    elif score >= 90:
        name = "nota94-90.wav"
    elif score >= 85:
        name = "nota89-85.wav"
    elif score >= 80:
        name = "nota84-80.wav"
    elif score >= 75:
        name = "nota79-75.wav"
    elif score >= 70:
        name = "nota74-70.wav"
    else:
        name = "nota_baixa_generica.wav"
    return SCORE_SOUND_DIR / name


def wav_duration(path: Path) -> float:
    with wave.open(str(path), "rb") as sound:
        return sound.getnframes() / sound.getframerate()


def scaled_wav_bytes(path: Path, volume: float) -> bytes:
    cache_key = (path, round(volume * 100))
    cached = _WIN_ASSET_SOUNDS.get(cache_key)
    if cached is not None:
        return cached
    with wave.open(str(path), "rb") as source:
        params = source.getparams()
        if params.comptype != "NONE":
            raise wave.Error(f"Formato WAV não suportado: {params.comptype}")
        frames = bytearray(source.readframes(params.nframes))
    sample_width = params.sampwidth
    if sample_width == 1:
        for i, sample in enumerate(frames):
            frames[i] = max(0, min(255, round(128 + (sample - 128) * volume)))
    elif sample_width == 2:
        samples = array.array("h")
        samples.frombytes(frames)
        if sys.byteorder != "little":
            samples.byteswap()
        for i, sample in enumerate(samples):
            samples[i] = max(-32768, min(32767, round(sample * volume)))
        if sys.byteorder != "little":
            samples.byteswap()
        frames = bytearray(samples.tobytes())
    elif sample_width == 3:
        for offset in range(0, len(frames), 3):
            sample = int.from_bytes(frames[offset:offset + 3], "little", signed=True)
            scaled = max(-8388608, min(8388607, round(sample * volume)))
            frames[offset:offset + 3] = scaled.to_bytes(3, "little", signed=True)
    elif sample_width == 4:
        samples = array.array("i")
        if samples.itemsize != 4:
            raise wave.Error("Amostra WAV de 32 bits não suportada neste sistema.")
        samples.frombytes(frames)
        if sys.byteorder != "little":
            samples.byteswap()
        for i, sample in enumerate(samples):
            samples[i] = max(-2147483648, min(2147483647, round(sample * volume)))
        if sys.byteorder != "little":
            samples.byteswap()
        frames = bytearray(samples.tobytes())
    else:
        raise wave.Error(f"Largura de amostra WAV não suportada: {sample_width}")
    output = io.BytesIO()
    with wave.open(output, "wb") as destination:
        destination.setparams(params)
        destination.writeframes(frames)
    data = output.getvalue()
    _WIN_ASSET_SOUNDS[cache_key] = data
    return data


def play_asset_sound(path: Path, volume: float = 1.0) -> bool:
    volume = max(0.0, min(1.0, volume))
    if volume == 0:
        return True
    if not path.is_file():
        print(f"Arquivo de som não encontrado: {path}", file=sys.stderr)
        return False
    if HAS_PYGAME:
        try:
            sound = _ASSET_SOUNDS.get(path)
            if sound is None:
                sound = pygame.mixer.Sound(str(path))
                _ASSET_SOUNDS[path] = sound
            sound.set_volume(volume)
            sound.play()
        except (OSError, pygame.error) as e:
            print(f"Erro ao reproduzir som {path}: {e}", file=sys.stderr)
            return False
    elif sys.platform.startswith("win"):
        try:
            import winsound
            if volume < 1:
                data = scaled_wav_bytes(path, volume)

                def play_memory_sound():
                    try:
                        winsound.PlaySound(data, winsound.SND_MEMORY)
                    except (OSError, RuntimeError) as e:
                        print(f"Erro ao reproduzir som {path}: {e}", file=sys.stderr)

                threading.Thread(target=play_memory_sound, daemon=True).start()
            else:
                winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC)
        except (OSError, RuntimeError) as e:
            print(f"Erro ao reproduzir som {path}: {e}", file=sys.stderr)
            return False
        except (wave.Error, ValueError) as e:
            print(f"Erro ao ajustar volume do som {path}: {e}", file=sys.stderr)
            return False
    else:
        print(f"Não há um reprodutor de áudio disponível para: {path}", file=sys.stderr)
        return False
    return True


def _wav_bytes(samples):
    a = array.array("h", [int(max(-1.0, min(1.0, s)) * 32000) for s in samples])
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(a.tobytes())
    return buf.getvalue()


def _tone(freq, dur, vol=0.35, kind="sine", decay=3.0, vibrato=0.0):
    n = int(SR * dur)
    out = []
    for i in range(n):
        t = i / SR
        f = freq * (1 + vibrato * math.sin(2 * math.pi * 6 * t))
        ph = 2 * math.pi * f * t
        if kind == "saw":
            s = 2 * ((f * t) % 1.0) - 1
        else:
            s = math.sin(ph) + 0.35 * math.sin(2 * ph) + 0.15 * math.sin(3 * ph)
        env = math.exp(-decay * t / dur) * min(1.0, i / (SR * 0.005))
        out.append(vol * s * env)
    return out


def _mix_into(dst, src, offset):
    need = offset + len(src)
    if len(dst) < need:
        dst.extend([0.0] * (need - len(dst)))
    for i, s in enumerate(src):
        dst[offset + i] += s


def _applause(dur, vol):
    out, block = [], int(SR * 0.012)
    total = int(SR * dur)
    level = 0.5
    for i in range(0, total, block):
        level = 0.6 * level + 0.4 * random.uniform(0.2, 1.0)
        pos = i / total
        env = min(1.0, pos / 0.15) * min(1.0, (1 - pos) / 0.35)
        out.extend(vol * env * level * random.uniform(-1, 1) for _ in range(min(block, total - i)))
    return out


def _make_sound(name):
    buf = []
    if name == "drum":            # rufar de tambores crescente
        total = 3.4
        buf = [0.0] * int(SR * total)
        k = 0
        while k * 0.05 < total:
            t0 = k * 0.05
            amp = 0.25 + 0.6 * (t0 / total)
            start = int(t0 * SR)
            for j in range(int(SR * 0.06)):
                if start + j >= len(buf):
                    break
                env = math.exp(-j / (SR * 0.012))
                buf[start + j] += amp * env * (0.6 * random.uniform(-1, 1) + 0.5 * math.sin(2 * math.pi * 110 * j / SR))
            k += 1
    elif name == "high":          # fanfarra + aplausos
        for i, f in enumerate((523.25, 659.25, 783.99, 1046.5)):
            _mix_into(buf, _tone(f, 0.22, 0.30, decay=2.0), int(SR * 0.11 * i))
        for f in (523.25, 659.25, 783.99, 1046.5):
            _mix_into(buf, _tone(f, 1.3, 0.22, decay=2.5), int(SR * 0.5))
        _mix_into(buf, _applause(2.4, 0.22), int(SR * 0.45))
    elif name == "mid":
        for i, f in enumerate((440.0, 554.37, 659.25)):
            _mix_into(buf, _tone(f, 0.25, 0.30, decay=2.0), int(SR * 0.13 * i))
        for f in (440.0, 554.37, 659.25):
            _mix_into(buf, _tone(f, 0.9, 0.2, decay=3.0), int(SR * 0.42))
        _mix_into(buf, _applause(1.5, 0.16), int(SR * 0.4))
    else:                         # "low": trombone triste
        t = 0.0
        for f, d in ((392.0, 0.32), (370.0, 0.32), (349.2, 0.32), (329.6, 0.9)):
            _mix_into(buf, _tone(f, d, 0.28, kind="saw", decay=1.2, vibrato=0.02 if d > 0.5 else 0.0), int(SR * t))
            t += d
    return _wav_bytes(buf)


def get_sound(name):
    if name not in _SOUNDS:
        _SOUNDS[name] = _make_sound(name)
    return _SOUNDS[name]


def warm_sounds():
    for n in ("drum", "high", "mid", "low"):
        try:
            get_sound(n)
        except Exception:
            pass


def play_sound(name):
    try:
        data = get_sound(name)
        if HAS_PYGAME:
            pygame.mixer.Sound(file=io.BytesIO(data)).play()
        elif sys.platform.startswith("win"):
            import winsound
            winsound.PlaySound(data, winsound.SND_MEMORY | winsound.SND_ASYNC)
    except Exception:
        pass


def stop_sounds():
    try:
        if HAS_PYGAME:
            pygame.mixer.stop()
        elif sys.platform.startswith("win"):
            import winsound
            winsound.PlaySound(None, winsound.SND_PURGE)
    except Exception:
        pass


# ----------------------------------------------------------- Pontuação -----
def random_score(lo: int, hi: int) -> int:
    lo, hi = max(0, min(lo, hi)), min(100, max(lo, hi))
    if lo == hi:
        return lo
    return int(round(random.triangular(lo, hi, lo + (hi - lo) * 0.8)))


def score_tier(score: int):
    """(texto, nº de estrelas, som)"""
    if score >= 95:
        return "PERFEITO!", 5, "high"
    if score >= 85:
        return "INCRÍVEL!", 4, "high"
    if score >= 75:
        return "MUITO BOM!", 3, "mid"
    if score >= 65:
        return "BOA!", 2, "mid"
    return "CONTINUE TENTANDO!", 1, "low"


class ScoreScreen(tk.Canvas):
    """Pontuação com contagem animada, estrelas, confetes e sons."""
    COUNT = 3.4

    def __init__(self, parent, score, song, on_close, background_image=None):
        super().__init__(parent, bg=BG, highlightthickness=0)
        self.score, self.song, self.on_close = score, song, on_close
        self.background_image = background_image
        self.rating_txt, self.nstars, _ = score_tier(score)
        self.score_sound = score_sound_path(score)
        self.score_sound_duration = wav_duration(self.score_sound)
        self.score_sound_ok = True
        self.built = self.revealed = self.closed = False
        self.job = None
        self.parts = []
        self.last_val = -1
        self.place(x=0, y=0, relwidth=1, relheight=1)
        tk.Misc.tkraise(self)
        self.bind("<Button-1>", lambda e: self.skip())
        self.bind("<Configure>", self._first_layout)
        self.update_idletasks()
        if not self.built:
            self._first_layout()

    def _first_layout(self, _e=None):
        if self.built:
            return
        W, H = self.winfo_width(), self.winfo_height()
        if W < 100:
            return
        self.built, self.W, self.H = True, W, H
        if self.background_image is not None:
            image = scale_background_image(self.background_image, W, H)
            self.create_image(W / 2, H / 2, image=image, anchor="center")
            self.background_image = image
        cx, cy, r = W / 2, H * 0.45, H * 0.27
        self.cx, self.cy = cx, cy
        self.ring = [self.create_oval(cx - r, cy - r, cx + r, cy + r, outline=BG, width=w, fill="") for w in (18, 10, 4)]
        self.create_text(cx, H * 0.09, text="PONTUAÇÃO", font=(FONT, -int(H * .06), "bold"), fill=MUTED)
        self.create_text(cx, H * 0.155, text=self.song, font=(FONT, -int(H * .035)), fill=TEXT)
        nf = (FONT, -int(H * .24), "bold")
        self.glow = [self.create_text(cx + dx, cy + dy, text="0", font=nf, fill=BG)
                     for dx, dy in ((-5, 0), (5, 0), (0, -5), (0, 5))]
        self.num = self.create_text(cx, cy, text="0", font=nf, fill="#ffffff")
        self.stars = [self.create_text(cx + (i - 2) * H * 0.11, H * 0.755, text="★",
                                      font=(FONT, -int(H * .09), "bold"), fill="#1c1c38") for i in range(5)]
        self.rating = self.create_text(cx, H * 0.875, text="", font=(FONT, -int(H * .04), "bold"), fill=YELLOW)
        self.hint = self.create_text(cx, H * 0.965, text="", font=(FONT, -int(H * .025)), fill=MUTED)
        self.t0 = time.time()
        play_sound("drum")
        self._tick()

    @staticmethod
    def _ease_out_back(k):
        c1 = 1.70158
        c3 = c1 + 1
        return 1 + c3 * (k - 1) ** 3 + c1 * (k - 1) ** 2

    def _reveal(self):
        self.revealed = True
        stop_sounds()
        self.score_sound_ok = play_asset_sound(self.score_sound)
        self.itemconfig(self.rating, text=self.rating_txt)
        n = 150 if self.score >= 85 else (90 if self.score >= 65 else 0)
        for _ in range(n):
            ang = random.uniform(-math.pi * 0.85, -math.pi * 0.15)
            sp = random.uniform(self.H * 0.012, self.H * 0.03)
            self._spawn(self.W / 2 + random.uniform(-self.W * .1, self.W * .1), self.H * 0.55,
                        math.cos(ang) * sp * 1.4, math.sin(ang) * sp)

    def _spawn(self, x, y, vx, vy):
        s = random.randint(8, 16)
        col = random.choice((CYAN, MAGENTA, LIME, YELLOW, VIOLET, ORANGE, "#ffffff"))
        item = self.create_rectangle(x, y, x + s, y + s * 0.6, fill=col, outline="")
        self.parts.append([item, x, y, vx, vy, s])

    def _tick(self):
        if self.closed:
            return
        t = time.time() - self.t0
        hue = (t * 0.35) % 1.0
        for i, it in enumerate(self.ring):
            self.itemconfig(it, outline=hsv_hex(hue + i * 0.08, 1.0, (0.2, 0.5, 1.0)[i]))
        if t < self.COUNT:
            p = t / self.COUNT
            val = int(self.score * (1 - (1 - p) ** 3))
        else:
            val = self.score
        if val != self.last_val:
            self.last_val = val
            for g in self.glow:
                self.itemconfig(g, text=str(val))
            self.itemconfig(self.num, text=str(val))
        gcol = hsv_hex(hue + 0.5, 1.0, 0.55)
        for g in self.glow:
            self.itemconfig(g, fill=gcol)
        if t >= self.COUNT and not self.revealed:
            self._reveal()
        if self.revealed:
            dt = t - self.COUNT
            lit = min(self.nstars, int(dt / 0.28) + 1)
            for i, s in enumerate(self.stars):
                self.itemconfig(s, fill=YELLOW if i < lit else "#1c1c38")
            k = min(1.0, dt / 0.45)
            self.itemconfig(self.rating, font=(FONT, -int(self.H * (0.04 + 0.07 * self._ease_out_back(k))), "bold"),
                            fill=hsv_hex(hue * 2, 0.9, 1.0))
            if dt > 1.0:
                hint = "ENTER para continuar"
                if not self.score_sound_ok:
                    hint = "Som da pontuação indisponível · " + hint
                self.itemconfig(self.hint, text=hint)
            if self.score >= 85 and dt < 4.0:
                for _ in range(2):
                    self._spawn(random.uniform(0, self.W), -10, random.uniform(-1.5, 1.5), random.uniform(2, 6))
            if dt > max(6.5, self.score_sound_duration):
                self.close()
                return
        grav = self.H * 0.0012
        keep = []
        for p in self.parts:
            item, x, y, vx, vy, s = p
            vy += grav
            vx *= 0.992
            x += vx
            y += vy
            if y > self.H + 30:
                self.delete(item)
                continue
            self.coords(item, x, y, x + s, y + s * 0.6)
            p[1:5] = [x, y, vx, vy]
            keep.append(p)
        self.parts = keep
        self.job = self.after(33, self._tick)

    def skip(self):
        if self.closed or not self.built:
            return
        if not self.revealed:
            self.t0 = time.time() - self.COUNT - 0.001
        else:
            self.close()

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.job:
            try:
                self.after_cancel(self.job)
            except Exception:
                pass
        stop_sounds()
        try:
            self.destroy()
        except Exception:
            pass
        self.on_close()


# ---------------------------------------------------------------- App ------
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Karaokê")
        self.configure(bg=BG)
        self.minsize(860, 620)
        self.geometry("1000x700")
        self.cfg = load_config()
        self.attributes("-fullscreen", bool(self.cfg.get("fullscreen", True)))
        self.protocol("WM_DELETE_WINDOW", self.quit_app)
        self.activated = is_activated()
        self.mode = None
        self.anim_job = self.poll_job = None
        self.info_hide_job = self.info_slide_job = self.video_anim_job = None
        self.anim_on = False
        self.info_bar_y = 0
        self.animation_overlay = self.animation_canvas = None
        self.background_photo = self.background_canvas_item = None
        self.background_scaled = self.background_scaled_size = None
        self.screen_background = None
        self.admin_frame = self.pin_frame = self.score_view = None
        self.playing = self.paused = False
        self.end_event = False
        self.last_position = -1
        self.last_progress_at = 0.0
        self.engine = None
        self.vlc_inst = self.vlc_player = None
        self.video = None
        self.queue = []
        self.play_queue_after_score = False
        self.rows, self.index, self.ready = {}, {}, False
        self.max_code_length = 5
        self.entry_error = False
        self.lib_dirty = False
        self.pin_ok = False
        self.folder_lbl = self.csv_lbl = self.sync_lbl = None
        self.folder_btn = self.open_btn = self.sync_btn = self.go_btn = None
        self.list_lbl = self.list_btn = None
        self.animation_menu = self.background_lbl = None
        self.admin_tabs = None
        self.bind_all("<F10>", lambda e: self.toggle_admin())
        self.bind_all("<F11>", lambda e: self.set_fullscreen(not self.attributes("-fullscreen")))
        self.bind_all("<Escape>", self.on_escape)
        self.bind_all("<space>", self.on_space)
        self.bind_all("<Return>", self.on_return_all)
        self.bind_all("<KP_Enter>", self.on_return_all)
        self.bind_all("<KeyPress>", self.on_playback_key, add="+")
        threading.Thread(target=warm_sounds, daemon=True).start()
        if not self.activated:
            self.show_activation()
        elif self.configured():
            self.show_karaoke()
        else:
            self.show_home()

    # ---------- utilidades
    def configured(self) -> bool:
        f, c = self.cfg.get("folder"), self.cfg.get("csv")
        return bool(f and c and Path(f).is_dir() and Path(c).is_file() and self.cfg.get("synced"))

    def set_video_display_mode(self, label):
        self.cfg["video_display_mode"] = VIDEO_DISPLAY_MODES.get(
            label, "16:9-fill")
        save_config(self.cfg)
        self.apply_video_display_mode()

    def apply_video_display_mode(self):
        """Aplica o modo de exibicao no VLC (inicio e troca de config)."""
        if getattr(self, "vlc_player", None) is None:
            return
        mode = self.cfg.get("video_display_mode", "16:9-fill")
        area_w = area_h = 0
        try:
            area_w = self.video.winfo_width()
            area_h = self.video.winfo_height()
        except Exception:
            pass
        aspect, crop = video_display_vlc_settings(mode, area_w, area_h)
        try:
            # Limpar primeiro: trocar de modo nao pode deixar crop ou
            # aspect do modo anterior grudado no player.
            self.vlc_player.video_set_crop_geometry(None)
            self.vlc_player.video_set_aspect_ratio(None)
            if crop:
                self.vlc_player.video_set_crop_geometry(crop)
            if aspect:
                self.vlc_player.video_set_aspect_ratio(aspect)
            self.vlc_player.video_set_scale(0)  # escala automatica
        except Exception:
            pass

    def set_video_animation(self, label):
        self.cfg["video_animation"] = {
            "Desativada": "off",
            "Central": "center",
            "Contorno": "border",
        }.get(label, "off")
        save_config(self.cfg)
        self.update_video_animation()

    def select_background_image(self):
        path = filedialog.askopenfilename(
            title="Selecionar imagem de fundo",
            filetypes=[("Imagens suportadas", "*.png *.gif *.ppm *.pgm"), ("Todos os arquivos", "*.*")],
        )
        if not path:
            return
        try:
            photo = tk.PhotoImage(master=self, file=path)
        except tk.TclError as e:
            messagebox.showerror("Imagem de fundo", f"Não foi possível abrir a imagem:\n{e}")
            return
        self.cfg["background_image"] = path
        save_config(self.cfg)
        self.background_photo = photo
        self.background_scaled = self.background_scaled_size = None
        self.refresh_background_image()

    def clear_background_image(self):
        self.cfg["background_image"] = ""
        save_config(self.cfg)
        self.load_background_image()
        self.background_scaled = self.background_scaled_size = None
        self.refresh_background_image()

    def refresh_background_image(self):
        path = self.cfg.get("background_image", "")
        if alive(self.background_lbl):
            self.background_lbl.config(
                text=Path(path).name if path else f"Padrão: {DEFAULT_BACKGROUND_IMAGE.name}"
            )
        if self.mode == "karaoke" and alive(getattr(self, "canvas", None)):
            self.layout_neon()
        elif self.mode == "home":
            self.draw_screen_background()

    def load_background_image(self):
        configured_path = self.cfg.get("background_image", "")
        path = Path(configured_path) if configured_path else DEFAULT_BACKGROUND_IMAGE
        self.background_photo = None
        self.background_scaled = self.background_scaled_size = None
        try:
            self.background_photo = tk.PhotoImage(master=self, file=str(path))
        except tk.TclError as e:
            messagebox.showerror("Imagem de fundo", f"Não foi possível abrir {path}:\n{e}")
            if configured_path:
                try:
                    self.background_photo = tk.PhotoImage(
                        master=self, file=str(DEFAULT_BACKGROUND_IMAGE)
                    )
                except tk.TclError as fallback_error:
                    messagebox.showerror(
                        "Imagem padrão",
                        f"Não foi possível abrir {DEFAULT_BACKGROUND_IMAGE}:\n{fallback_error}",
                    )

    def draw_screen_background(self, _event=None):
        canvas = self.screen_background
        if canvas is None or not alive(canvas):
            return
        width, height = canvas.winfo_width(), canvas.winfo_height()
        if width < 2 or height < 2:
            return
        canvas.delete("background")
        if self.background_photo is None:
            return
        size = (width, height)
        if self.background_scaled_size != size:
            self.background_scaled = scale_background_image(self.background_photo, width, height)
            self.background_scaled_size = size
        self.background_canvas_item = canvas.create_image(
            width / 2, height / 2, image=self.background_scaled, anchor="center", tags="background"
        )

    def update_video_animation(self):
        mode = self.cfg.get("video_animation", "off")
        video = self.video
        if (mode not in ("center", "border") or not self.playing or
                self.admin_frame or self.pin_frame or self.score_view or
                video is None or not alive(video)):
            if self.video_anim_job:
                self.after_cancel(self.video_anim_job)
                self.video_anim_job = None
            overlay = self.animation_overlay
            if overlay is not None and alive(overlay):
                overlay.withdraw()
            return
        if self.animation_overlay is None or not alive(self.animation_overlay):
            try:
                overlay = tk.Toplevel(self)
                overlay.withdraw()
                overlay.overrideredirect(True)
                overlay.transient(self)
                overlay.wm_attributes("-transparentcolor", BG)
                canvas = tk.Canvas(overlay, bg=BG, highlightthickness=0, takefocus=0)
                canvas.pack(fill="both", expand=True)
                self.animation_overlay, self.animation_canvas = overlay, canvas
            except tk.TclError as e:
                self.cfg["video_animation"] = "off"
                save_config(self.cfg)
                messagebox.showerror("Animação sobre o vídeo", f"Não foi possível ativar a sobreposição:\n{e}")
                return
        overlay = self.animation_overlay
        canvas = self.animation_canvas
        assert overlay is not None and canvas is not None
        x, y = video.winfo_rootx(), video.winfo_rooty()
        width, height = video.winfo_width(), video.winfo_height()
        if width < 2 or height < 2:
            self.video_anim_job = self.after(100, self.update_video_animation)
            return
        overlay.geometry(f"{width}x{height}{x:+d}{y:+d}")
        overlay.deiconify()
        overlay.lift()
        canvas.delete("all")
        t = time.time() * 0.18
        if mode == "center":
            count = 120
            radius = min(width, height) * 0.22
            cx, cy = width / 2, height / 2
            for i in range(count):
                a0 = 2 * math.pi * i / count + t
                a1 = 2 * math.pi * (i + 0.72) / count + t
                canvas.create_line(cx + radius * math.cos(a0), cy + radius * math.sin(a0),
                                   cx + radius * math.cos(a1), cy + radius * math.sin(a1),
                                   fill=hsv_hex(i / count + t / (2 * math.pi)), width=5, capstyle="round")
        else:
            inset = 16
            x0, y0, x1, y1 = inset, inset, width - inset, height - inset
            perimeter = 2 * ((x1 - x0) + (y1 - y0))
            count = max(100, int(perimeter / 12))
            for i in range(count):
                a0 = perimeter * i / count
                a1 = perimeter * (i + 0.72) / count
                points = []
                for distance in (a0, a1):
                    distance %= perimeter
                    if distance < x1 - x0:
                        points.append((x0 + distance, y0))
                    elif distance < x1 - x0 + y1 - y0:
                        points.append((x1, y0 + distance - (x1 - x0)))
                    elif distance < 2 * (x1 - x0) + y1 - y0:
                        points.append((x1 - (distance - (x1 - x0) - (y1 - y0)), y1))
                    else:
                        points.append((x0, y1 - (distance - 2 * (x1 - x0) - (y1 - y0))))
                canvas.create_line(*points[0], *points[1],
                                   fill=hsv_hex(i / count + t / (2 * math.pi)), width=5, capstyle="round")
        self.video_anim_job = self.after(50, self.update_video_animation)

    def stop_video_animation(self, destroy=False):
        if self.video_anim_job:
            self.after_cancel(self.video_anim_job)
            self.video_anim_job = None
        overlay = self.animation_overlay
        if overlay is not None and alive(overlay):
            if destroy:
                overlay.destroy()
                self.animation_overlay = self.animation_canvas = None
            else:
                overlay.withdraw()

    def set_info_bar_visible(self, visible):
        if not alive(getattr(self, "info_c", None)):
            return
        if visible:
            # V10: o video ocupa a tela inteira e a barra de
            # informacoes e sobreposta a ele (antes o video reservava
            # BAR_H embaixo e, com a barra escondida, sobrava uma
            # faixa vazia/azul no rodape).
            try:
                tk.Misc.tkraise(self.info_c)
            except Exception:
                pass
        if not visible and self.playing and self.entry_var.get():
            self.entry_var.set("")
        if self.info_hide_job:
            self.after_cancel(self.info_hide_job)
            self.info_hide_job = None
        if self.info_slide_job:
            self.after_cancel(self.info_slide_job)
            self.info_slide_job = None
        target = 0 if visible else BAR_H
        step = max(8, BAR_H // 8)

        def move():
            current = self.info_bar_y
            if current == target:
                self.info_slide_job = None
                return
            self.info_bar_y = max(target, current - step) if visible else min(target, current + step)
            self.info_c.place_configure(y=self.info_bar_y)
            if visible:
                try:
                    tk.Misc.tkraise(self.info_c)
                except Exception:
                    pass
            self.info_slide_job = self.after(16, move)

        move()

    def show_info_bar(self):
        self.set_info_bar_visible(True)
        if self.playing:
            self.info_hide_job = self.after(5000, lambda: self.set_info_bar_visible(False))

    def set_fullscreen(self, v: bool):
        self.cfg["fullscreen"] = bool(v)
        save_config(self.cfg)
        self.attributes("-fullscreen", bool(v))

    def quit_app(self):
        try:
            self.stop_playback(silent=True)
        except Exception:
            pass
        stop_sounds()
        self.destroy()

    def clear(self):
        self.stop_playback(silent=True)
        self.stop_video_animation(destroy=True)
        for job in (self.anim_job, self.poll_job, self.info_hide_job, self.info_slide_job):
            if job:
                try:
                    self.after_cancel(job)
                except Exception:
                    pass
        self.anim_job = self.poll_job = self.info_hide_job = self.info_slide_job = None
        self.anim_on = False
        for w in self.winfo_children():
            w.destroy()
        self.admin_frame = self.pin_frame = self.score_view = None
        self.admin_tabs = None
        self.video = None
        self.screen_background = None
        self.mode = None
        self.folder_lbl = self.csv_lbl = self.sync_lbl = None
        self.folder_btn = self.open_btn = self.sync_btn = self.go_btn = None
        self.list_lbl = self.list_btn = None
        self.animation_menu = self.background_lbl = None

    def footer(self, text):
        tk.Label(self, text=f"{text}   ·   Videoke USB {VIDEOKE_VERSION}",
                 bg=BG, fg=MUTED, font=(FONT, 9)).pack(side="bottom", pady=10)

    # ---------- teclas globais
    def on_escape(self, _e=None):
        self.quit_app()

    def on_space(self, _e=None):
        if self.mode == "karaoke" and self.playing and not (self.admin_frame or self.pin_frame or self.score_view):
            self.toggle_pause()

    def on_return_all(self, _e=None):
        if self.playing:
            self.play_code()
            return "break"
        if self.score_view and not self.admin_frame:
            self.score_view.skip()
        return None

    def on_playback_key(self, event):
        if self.mode != "karaoke" or self.admin_frame or self.pin_frame or self.score_view:
            return None
        if event.keysym.lower() == "q":
            self.after_idle(self.advance_queue)
            return "break"
        if not self.playing:
            return None
        if event.char.isdigit():
            if event.widget is self.entry:
                return "break"
            if len(self.entry_var.get()) >= self.max_code_length:
                self.entry_error = True
                current = self.cur_row
                self.set_info(
                    current["codigo"], current["artista"], current["titulo"],
                    f"Código limitado a {self.max_code_length} dígitos", RED,
                )
                self.show_queue_input()
                return "break"
            if not self.play_key_sound():
                current = self.cur_row
                self.set_info(current["codigo"], current["artista"], current["titulo"],
                              "Erro no som da tecla", RED)
            self.entry_var.set(self.entry_var.get() + event.char)
            self.show_queue_input()
            return "break"
        if event.keysym in ("BackSpace", "Delete"):
            if event.widget is self.entry:
                if self.entry_var.get():
                    self.show_queue_input()
                else:
                    self.hide_queue_input()
                return "break"
            if event.keysym == "BackSpace":
                self.entry_var.set(self.entry_var.get()[:-1])
            else:
                self.entry_var.set("")
            if self.entry_var.get():
                self.show_queue_input()
            else:
                self.hide_queue_input()
            return "break"
        return None

    # ---------------- Tela de ativação
    def show_activation(self):
        self.clear()
        self.mode = "activation"
        self.footer(f"Licença do aplicativo  {key_fingerprint()}")
        box = tk.Frame(self, bg=BG)
        box.place(relx=0.5, rely=0.46, anchor="center")
        glow_label(box, "ATIVAÇÃO", CYAN, 30).pack()
        tk.Label(box, text=f"Videoke USB {VIDEOKE_VERSION}", bg=BG,
                 fg=MUTED, font=(FONT, 11, "bold")).pack()
        AnimatedBar(box).pack(fill="x", pady=(0, 18))
        c = tk.Frame(box, bg=PANEL, highlightthickness=1, highlightbackground=mix(CYAN, BG, .4))
        c.pack(ipadx=30, ipady=14)
        inner = tk.Frame(c, bg=PANEL)
        inner.pack(padx=34, pady=20)
        tk.Label(inner, text="SEU ID DE CLIENTE", bg=PANEL, fg=MUTED, font=(FONT, 10, "bold")).pack(anchor="w")
        self.id_box = NeonBox(inner, entry_factory(font=(MONO, 22, "bold"), fg=YELLOW, justify="center"),
                              YELLOW, 66, bg=PANEL)
        self.id_box.pack(fill="x", pady=(4, 12))
        self.id_box.child.insert(0, get_client_id())
        self.id_box.child.config(state="readonly")
        self.copy_btn = NeonButton(inner, "COPIAR ID", self.copy_id, CYAN, 320, 48, 12, PANEL)
        self.copy_btn.pack()
        # Pareamento do gerador sem pendrive (V9): mostra o segredo do
        # aparelho para o dono importar no gerador offline do PC.
        self.pair_btn = NeonButton(inner, "PAREADOR GERADOR (SEM PENDRIVE)",
                                   self.toggle_pairing, VIOLET, 440, 44, 10, PANEL)
        self.pair_btn.pack(pady=(10, 0))
        self.pair_frame = tk.Frame(inner, bg=PANEL)
        self.key_frame = tk.Frame(inner, bg=PANEL)       # aparece depois de copiar
        tk.Label(self.key_frame, text="COLE O CÓDIGO DE 16 DÍGITOS OU A CHAVE DE ATIVAÇÃO", bg=PANEL, fg=MUTED,
                 font=(FONT, 10, "bold")).pack(anchor="w", pady=(22, 0))
        self.key_box = NeonBox(self.key_frame, entry_factory(font=(MONO, 14)), MAGENTA, 50, bg=PANEL)
        self.key_box.pack(fill="x", pady=(4, 12))
        self.key_box.child.bind("<Return>", lambda e: self.activate())
        NeonButton(self.key_frame, "ATIVAR", self.activate, LIME, 320, 50, 13, PANEL).pack()
        self.msg = tk.Label(self.key_frame, text="", bg=PANEL, fg=RED, font=(FONT, 10), wraplength=560, justify="center")
        self.msg.pack(pady=(10, 0))

    def copy_id(self):
        self.clipboard_clear()
        self.clipboard_append(get_client_id())
        self.update()
        self.copy_btn.set_text("ID COPIADO ✓")
        self.key_frame.pack(fill="x")
        self.key_box.child.focus_set()

    def toggle_pairing(self):
        if self.pair_frame.winfo_ismapped():
            self.pair_frame.pack_forget()
            return
        for w in self.pair_frame.winfo_children():
            w.destroy()
        segredo = _segredo_ativacao()
        tk.Label(self.pair_frame,
                 text="SEGREDO DO APARELHO — importe no gerador do PC\n"
                      "(botão Importar segredo do aparelho).\n"
                      "NÃO compartilhe nem fotografe: quem tem o segredo\n"
                      "gera códigos de ativação. Trate como senha.",
                 bg=PANEL, fg=YELLOW, font=(FONT, 9, "bold"),
                 justify="center").pack(pady=(12, 6))
        if segredo:
            agrupado = "-".join(segredo[i:i + 8]
                                 for i in range(0, len(segredo), 8))
            caixa = NeonBox(self.pair_frame,
                            entry_factory(font=(MONO, 10), fg=YELLOW, width=56,
                                          justify="center"),
                            VIOLET, 44, bg=PANEL)
            caixa.pack(fill="x", pady=(2, 8))
            caixa.child.insert(0, agrupado)
            caixa.child.config(state="readonly")
            self._pair_secret = segredo
            NeonButton(self.pair_frame, "COPIAR SEGREDO",
                       self.copy_pair_secret, VIOLET, 320, 42, 11,
                       PANEL).pack()
        else:
            tk.Label(self.pair_frame,
                     text="Segredo ainda não gerado neste aparelho.\n"
                          "Reinicie o sistema instalado (sem ser o Live) "
                          "que ele é criado automaticamente.",
                     bg=PANEL, fg=RED, font=(FONT, 10),
                     justify="center").pack(pady=6)
        self.pair_frame.pack(fill="x")

    def copy_pair_secret(self):
        segredo = getattr(self, "_pair_secret", "")
        if segredo:
            self.clipboard_clear()
            self.clipboard_append(segredo)
            self.update()

    def activate(self):
        # Bloqueio simples: 5 erros seguidos = espera de 60 segundos.
        agora = time.time()
        if agora < getattr(self, "_ativacao_bloqueio_ate", 0):
            restante = int(self._ativacao_bloqueio_ate - agora) + 1
            self.msg.config(
                text=f"✗ Muitas tentativas. Aguarde {restante}s.")
            return
        key = self.key_box.child.get().strip()
        if not key:
            self.msg.config(text="✗ Cole o código de 16 dígitos ou a chave.")
            return
        self.msg.config(text="Verificando...", fg=MUTED)
        server_url = (self.cfg.get("ativacao_server_url") or "").strip()

        def trabalho():
            resultado = tentar_ativar(key, server_url)
            self.after(0, lambda: self._ativacao_resultado(key, resultado))

        threading.Thread(target=trabalho, daemon=True).start()

    def _ativacao_resultado(self, key, resultado):
        ok, why, dados = resultado
        if ok:
            self._ativacao_erros = 0
            save_activation(key, dados)
            self.activated = True
            self.show_home()          # primeira vez: configuração; depois entra direto no karaokê
            return
        self._ativacao_erros = getattr(self, "_ativacao_erros", 0) + 1
        if self._ativacao_erros >= 5:
            self._ativacao_erros = 0
            self._ativacao_bloqueio_ate = time.time() + 60
            why = "Muitas tentativas erradas. Aguarde 60 segundos."
        self.msg.config(text="✗ " + why, fg=RED)

    # ---------------- Biblioteca (usada no assistente e no painel admin)
    def step(self, parent, num, title, color, btn_text, cmd):
        card = tk.Frame(parent, bg=PANEL, highlightthickness=1, highlightbackground=mix(color, BG, .4))
        card.pack(fill="x", pady=6)
        card.columnconfigure(1, weight=1)
        badge = tk.Canvas(card, width=46, height=46, bg=PANEL, highlightthickness=0)
        badge.create_oval(5, 5, 41, 41, outline=mix(color, PANEL, .6), width=5)
        badge.create_oval(5, 5, 41, 41, outline=color, width=2)
        badge.create_text(23, 23, text=str(num), fill=color, font=(FONT, 14, "bold"))
        badge.grid(row=0, column=0, rowspan=2, padx=(16, 12), pady=14)
        tk.Label(card, text=title, bg=PANEL, fg=TEXT, font=(FONT, 12, "bold")).grid(row=0, column=1, sticky="sw", pady=(12, 0))
        sub = tk.Label(card, text="", bg=PANEL, fg=MUTED, font=(FONT, 10), wraplength=380, justify="left", anchor="w")
        sub.grid(row=1, column=1, sticky="nw", pady=(0, 12))
        btn = NeonButton(card, btn_text, cmd, color, 170, 42, 10, PANEL)
        btn.grid(row=0, column=2, rowspan=2, padx=16)
        return sub, btn

    def build_library_steps(self, parent):
        self.folder_lbl, self.folder_btn = self.step(parent, 1, "Pasta de músicas", CYAN, "SELECIONAR", self.pick_folder)
        self.csv_lbl, self.open_btn = self.step(parent, 2, "Banco de dados  bd.csv", YELLOW, "ABRIR bd.csv", self.pick_csv)
        self.sync_lbl, self.sync_btn = self.step(parent, 3, "Sincronizar músicas com o bd.csv", LIME, "SINCRONIZAR", self.do_sync)
        self.list_lbl, self.list_btn = self.step(
            parent, 4, "Integrar lista XLSX ou CSV ao bd.csv", VIOLET,
            "IMPORTAR LISTA", self.pick_list,
        )

    def refresh_library(self):
        folder, csvp = self.cfg.get("folder"), self.cfg.get("csv")
        if alive(self.folder_lbl):
            self.folder_lbl.config(text=folder or "Nenhuma pasta selecionada")
        if alive(self.csv_lbl):
            self.csv_lbl.config(text=csvp or "Nenhum arquivo aberto")
        if alive(self.open_btn):
            self.open_btn.set_enabled(bool(folder))
        if alive(self.sync_btn):
            self.sync_btn.set_enabled(bool(folder and csvp))
        if alive(self.list_btn):
            self.list_btn.set_enabled(bool(folder and csvp))
        if alive(self.go_btn):
            self.go_btn.set_enabled(self.configured())

    def set_sync_text(self, text, color=MUTED):
        if alive(self.sync_lbl):
            self.sync_lbl.config(text=text, fg=color)

    def pick_folder(self):
        d = filedialog.askdirectory(title="Pasta de músicas")
        if d:
            self.cfg.update(folder=d, synced=False)
            default = Path(d) / "bd.csv"
            self.cfg["csv"] = str(default) if default.exists() else None
            save_config(self.cfg)
            self.lib_dirty = True
            self.set_sync_text("")
            self.refresh_library()

    def pick_csv(self):
        folder = self.cfg.get("folder")
        if not folder:
            return
        p = filedialog.askopenfilename(title="Abrir bd.csv", initialdir=folder, initialfile="bd.csv",
                                       filetypes=[("CSV", "*.csv")])
        if not p:
            if messagebox.askyesno("bd.csv", "Criar um novo bd.csv na pasta de músicas?"):
                p = str(Path(folder) / "bd.csv")
                write_db(Path(p), [])
            else:
                return
        self.cfg.update(csv=p, synced=False)
        save_config(self.cfg)
        self.lib_dirty = True
        self.set_sync_text("")
        self.refresh_library()

    def pick_list(self):
        folder, csvp = self.cfg.get("folder"), self.cfg.get("csv")
        if not folder or not csvp:
            self.set_sync_text("Selecione primeiro a pasta de músicas e o bd.csv.", RED)
            return
        path = filedialog.askopenfilename(
            title="Selecionar lista de músicas",
            filetypes=[("Listas de música", "*.xlsx *.csv"), ("Planilhas Excel", "*.xlsx"), ("CSV", "*.csv")],
        )
        if path:
            self.do_import_list(Path(path))

    def do_import_list(self, list_path: Path):
        if not (self.cfg.get("folder") and self.cfg.get("csv")):
            return
        for button in (self.sync_btn, self.list_btn):
            if alive(button):
                button.set_enabled(False)
        self.set_sync_text("Importando lista e sincronizando arquivos…", YELLOW)
        box = {}
        folder, csvp = Path(self.cfg["folder"]), Path(self.cfg["csv"])
        from_admin = bool(self.admin_frame)

        def work():
            try:
                box["result"] = import_music_list(list_path, csvp, folder)
            except Exception as error:
                box["error"] = error

        threading.Thread(target=work, daemon=True).start()
        self.after(150, lambda: self.poll_list_import(box, from_admin))

    def poll_list_import(self, box, from_admin):
        if "result" not in box and "error" not in box:
            self.after(150, lambda: self.poll_list_import(box, from_admin))
            return
        try:
            if "error" in box:
                self.set_sync_text(f"Erro ao importar: {box['error']}", RED)
                self.refresh_library()
                return
            added, updated, media_added, linked, missing, total, rows, index = box["result"]
            self.rows = {
                str(int(row["codigo"])): row
                for row in rows
                if row["codigo"].isdigit()
            }
            if self.playing:
                self.cur_row = self.rows.get(str(int(self.cur_row["codigo"])), self.cur_row)
                self.queue = [
                    (self.rows.get(str(int(row["codigo"])), row), path)
                    for row, path in self.queue
                ]
            self.index = index
            self.max_code_length = max(
                (len(row["codigo"]) for row in self.rows.values()),
                default=5,
            )
            self.ready = True
            self.lib_dirty = False
            self.cfg["synced"] = True
            save_config(self.cfg)
            self.set_sync_text(
                f"✓ Lista integrada · {added} novas · {updated} atualizadas · "
                f"{linked} arquivos associados · {media_added} músicas novas pela pasta · "
                f"{missing} sem arquivo · {total} no total",
                LIME,
            )
            self.refresh_library()
            if self.mode == "home" and not from_admin and not self.admin_frame:
                self.after(1400, self.first_run_done)
        except tk.TclError:
            pass

    def do_sync(self):
        if not (self.cfg.get("folder") and self.cfg.get("csv")):
            return
        if alive(self.sync_btn):
            self.sync_btn.set_enabled(False)
        self.set_sync_text("Sincronizando…", YELLOW)
        box = {}
        folder, csvp = Path(self.cfg["folder"]), Path(self.cfg["csv"])
        from_admin = bool(self.admin_frame)

        def work():
            try:
                index = build_index(folder)
                stats = sync_db(folder, csvp, index)
                rows = {
                    str(int(row["codigo"])): row
                    for row in read_db(csvp)
                    if row["codigo"].isdigit()
                }
                box["result"] = (stats, rows, index)
            except Exception as e:
                box["e"] = e

        threading.Thread(target=work, daemon=True).start()
        self.after(150, lambda: self.poll_sync(box, from_admin))

    def poll_sync(self, box, from_admin):
        if "result" not in box and "e" not in box:
            self.after(150, lambda: self.poll_sync(box, from_admin))
            return
        try:
            if "e" in box:
                self.set_sync_text(f"Erro: {box['e']}", RED)
                if alive(self.sync_btn):
                    self.sync_btn.set_enabled(True)
                return
            (novas, ausentes, total), self.rows, self.index = box["result"]
            self.max_code_length = max(
                (len(row["codigo"]) for row in self.rows.values()),
                default=5,
            )
            self.ready = True
            self.cfg["synced"] = True
            save_config(self.cfg)
            self.lib_dirty = False
            self.set_sync_text(f"✓ {total} músicas  ·  {novas} novas  ·  {ausentes} arquivos ausentes", LIME)
            self.refresh_library()
            if self.mode == "home" and not from_admin and not self.admin_frame:
                self.after(1400, self.first_run_done)          # 1ª configuração concluída -> vai direto ao karaokê
        except tk.TclError:
            pass

    def first_run_done(self):
        if self.mode == "home" and not self.admin_frame and self.configured():
            self.show_karaoke()

    # ---------------- Tela inicial (assistente da 1ª configuração)
    def show_home(self):
        self.clear()
        self.mode = "home"
        self.load_background_image()
        self.screen_background = tk.Canvas(self, bg=BG, highlightthickness=0, takefocus=0)
        self.screen_background.place(x=0, y=0, relwidth=1, relheight=1)
        self.screen_background.bind("<Configure>", self.draw_screen_background)
        tk.Misc.lower(self.screen_background)
        self.draw_screen_background()
        self.footer(f"Licença ativa ✓   ·   ID {get_client_id()}   ·   F10 = painel administrativo")
        wrap = tk.Frame(self, bg=BG)
        wrap.place(relx=0.5, rely=0.47, anchor="center")
        glow_label(wrap, "KARAOKÊ", MAGENTA, 32).pack()
        tk.Label(wrap, text="Configuração inicial", bg=BG, fg=MUTED, font=(FONT, 11)).pack()
        AnimatedBar(wrap).pack(fill="x", pady=(8, 14))
        self.build_library_steps(wrap)
        self.go_btn = NeonButton(wrap, "INICIAR KARAOKÊ  ▶", self.show_karaoke, MAGENTA, 400, 56, 14)
        self.go_btn.pack(fill="x", pady=(16, 0))
        self.refresh_library()

    # ---------------- Tela do karaokê
    def show_karaoke(self):
        self.clear()
        self.mode = "karaoke"
        self.playing = self.paused = False
        self.ready = False
        self.entry_error = False
        self.info_bar_y = 0
        self.info = {"code": "", "artist": "", "title": "", "status": "", "color": MUTED}

        self.canvas = tk.Canvas(self, bg=BG, highlightthickness=0)
        self.canvas.place(x=0, y=0, relwidth=1, relheight=1, height=-BAR_H)
        self.info_c = tk.Canvas(self, bg=BG, highlightthickness=0)
        self.info_c.place(x=0, rely=1.0, anchor="sw", relwidth=1, height=BAR_H, y=self.info_bar_y)
        self.info_c.bind("<Configure>", lambda e: self.draw_info())
        self.info_code_font = tkfont.Font(family=FONT, size=-int(BAR_H * .43), weight="bold")
        self.info_artist_font = tkfont.Font(family=FONT, size=-int(BAR_H * .25), weight="bold")
        self.info_song_font = tkfont.Font(family=FONT, size=-int(BAR_H * .21))
        self.info_queue_font = tkfont.Font(family=FONT, size=-int(BAR_H * .12))
        self.video = tk.Frame(self, bg="black")
        self.load_background_image()

        self.entry_var = tk.StringVar()
        vcmd = (
            self.register(lambda s: s == "" or (s.isdigit() and len(s) <= self.max_code_length)),
            "%P",
        )
        ivcmd = (self.register(self.on_invalid_code_input), "%P")
        self.entry = tk.Entry(self, textvariable=self.entry_var, validate="key", validatecommand=vcmd,
                              invalidcommand=ivcmd,
                              justify="center", font=(FONT, 44, "bold"), bg=BG, fg="#ffffff",
                              insertbackground="#ffffff", relief="flat", bd=0, highlightthickness=0, width=10)
        self.entry.place(x=-1000, y=-1000, width=1, height=1)
        self.entry.bind("<Return>", self.play_code)
        self.entry.bind("<KP_Enter>", self.play_code)
        self.entry.bind("<KeyPress>", self.on_key_sound, add="+")
        self.entry_var.trace_add("write", self.on_entry_change)
        self.entry_font = tkfont.Font(family=FONT, size=64, weight="bold")

        self.N = 240
        self.lines = []
        self.flash_until = 0
        self.canvas.bind("<Configure>", self.layout_neon)
        self.canvas.bind("<Button-1>", lambda _e: self.focus_entry())
        self.layout_neon()
        self.focus_entry()
        self.start_animation()
        self.set_info(status="Carregando biblioteca…")
        if not self.ready or self.lib_dirty:
            self.load_library()

    def focus_entry(self):
        if self.mode == "karaoke" and alive(self.entry):
            self.entry.focus_force()
            self.entry.icursor("end")

    def on_key_sound(self, event):
        if event.char.isdigit() and not self.play_key_sound() and self.playing:
            current = self.cur_row
            self.set_info(current["codigo"], current["artista"], current["titulo"],
                          "Erro no som da tecla", RED)

    def play_key_sound(self):
        volume = float(self.cfg.get("key_volume", DEFAULTS["key_volume"])) / 100
        return play_asset_sound(KEY_SOUND, volume)

    def show_queue_input(self):
        if self.playing:
            self.show_info_bar()
            self.draw_info()

    def hide_queue_input(self):
        if self.mode == "karaoke" and alive(self.info_c):
            self.draw_info()

    def load_library(self):
        self.ready = False
        box = {}
        folder, csvp = self.cfg.get("folder"), self.cfg.get("csv")

        def work():
            try:
                rows = {
                    str(int(row["codigo"])): row
                    for row in read_db(Path(csvp))
                    if row["codigo"].isdigit()
                }
                index = build_index(Path(folder))
                box["result"] = (rows, index)
            except Exception as e:
                box["err"] = e

        threading.Thread(target=work, daemon=True).start()
        self.after(150, lambda: self.poll_library(box))

    def poll_library(self, box):
        if self.mode != "karaoke":
            return
        if "result" not in box and "err" not in box:
            self.after(150, lambda: self.poll_library(box))
            return
        if "err" in box:
            self.set_info(status=f"Erro ao carregar: {box['err']}", color=RED)
            return
        self.rows, self.index = box["result"]
        self.max_code_length = max(
            (len(row["codigo"]) for row in self.rows.values()),
            default=5,
        )
        self.ready = True
        self.lib_dirty = False
        self.on_type()

    # ---- barra de informações (parte de baixo)
    def set_info(self, code="", artist="", title="", status="", color=MUTED):
        self.info = {"code": code, "artist": artist, "title": title, "status": status, "color": color}
        if self.mode == "karaoke" and alive(self.info_c):
            self.draw_info()

    def draw_info(self):
        c = self.info_c
        c.delete("all")
        W, H = c.winfo_width(), c.winfo_height()
        if W < 50 or H < 30:
            return

        def fit_text(text, font, width):
            text = str(text or "")
            while text and font.measure(text) > width:
                text = text[:-2] + "…" if len(text) > 1 else ""
            return text

        def draw_song_panel(left, right, artist, title):
            panel_left, panel_right = int(left), int(right)
            if panel_right - panel_left < 100:
                return
            c.create_rectangle(
                panel_left, int(H * .28), panel_right, H - 10,
                fill=PANEL, outline=CYAN, width=2,
            )
            center_x = (panel_left + panel_right) / 2
            text_width = panel_right - panel_left - 28
            artist_font = tkfont.Font(family=FONT, size=-int(H * .22), weight="bold")
            song_font = tkfont.Font(family=FONT, size=-int(H * .19), weight="bold")
            c.create_text(
                center_x, H * .47,
                text=fit_text(artist or "Cantor não informado", artist_font, text_width),
                anchor="center", font=artist_font, fill="#ffffff",
            )
            c.create_text(
                center_x, H * .75,
                text=fit_text(title or "Música não informada", song_font, text_width),
                anchor="center", font=song_font, fill=YELLOW,
            )

        for width, k in ((8, .85), (4, .6), (1, 0)):
            c.create_line(0, 2, W, 2, fill=mix(MAGENTA, BG, k), width=width)
        c.create_text(W - 12, H * .14, text=f"Videoke USB {VIDEOKE_VERSION}",
                      anchor="e", font=(FONT, -int(H * .12), "bold"),
                      fill=MUTED)
        d = self.info
        if self.playing:
            split = int(W * 0.60)
            entered_code = self.entry_var.get()
            preview_row = self.rows.get(str(int(entered_code))) if entered_code.isdigit() else None
            shown_code = entered_code or d["code"]
            shown_artist = preview_row["artista"] if preview_row else (
                d["artist"] if not entered_code else ""
            )
            shown_title = preview_row["titulo"] if preview_row else (
                d["title"] if not entered_code else "Código não encontrado"
            )
            code_size = int(H * .43)
            code_font = self.info_code_font
            code_limit = max(100, int(split * .43))
            measured_code = code_font.measure(shown_code)
            if measured_code > code_limit:
                code_size = max(18, int(code_size * code_limit / measured_code))
                code_font = tkfont.Font(family=FONT, size=-code_size, weight="bold")
            c.create_text(24, H * .52, text=shown_code, anchor="w", font=code_font, fill=CYAN)
            artist_x = 24 + code_font.measure(shown_code) + 24
            draw_song_panel(artist_x - 10, split - 14, shown_artist, shown_title)
            status = d["status"]
            if entered_code:
                has_media = preview_row and preview_row["arquivo"].lower() in self.index
                status = (
                    d["status"] if self.entry_error
                    else f"RESERVA: {entered_code} · ENTER adiciona"
                )
                if preview_row and not has_media:
                    status = f"ARQUIVO AUSENTE · {entered_code}"
                c.create_text(split / 2, H * .14, text=status, anchor="center",
                              font=(FONT, -int(H * .16), "bold"),
                              fill=RED if self.entry_error or (preview_row and not has_media) else CYAN)
            else:
                c.create_text(24, H * .14, text=status or "▶ TOCANDO", anchor="w",
                              font=(FONT, -int(H * .12), "bold"), fill=d["color"])

            c.create_line(split, H * .14, split, H * .86, fill=mix(CYAN, BG, .5), width=2)
            queue_x = split + 14
            queue_width = W - queue_x - 20
            queue_count = len(self.queue)
            heading = f"RESERVA · {queue_count}" if queue_count else "RESERVA · VAZIA"
            c.create_text(queue_x, H * .17, text=heading, anchor="w",
                          font=(FONT, -int(H * .14), "bold"), fill=CYAN)
            code_col_width = min(100, max(76, int(queue_width * .34)))
            queue_font = self.info_queue_font
            title_width = max(40, queue_width - code_col_width - 8)
            for i, (queued_row, _path) in enumerate(self.queue[:3]):
                y = H * (.37 + i * .20)
                c.create_text(queue_x, y, text=f"{i + 1:02d} · {queued_row['codigo']}",
                              anchor="w", font=(FONT, -int(H * .11), "bold"), fill=YELLOW)
                queued_title = f"{queued_row['artista']} — {queued_row['titulo']}" if queued_row["artista"] else queued_row["titulo"]
                while queued_title and queue_font.measure(queued_title) > title_width:
                    queued_title = queued_title[:-2] + "…"
                c.create_text(queue_x + code_col_width, y, text=queued_title,
                              anchor="w", font=queue_font, fill=TEXT)
            if queue_count > 3:
                c.create_text(queue_x, H * .91, text=f"+ {queue_count - 3} música(s)",
                              anchor="w", font=(FONT, -int(H * .10)), fill=MUTED)

            y = H - 4
            c.create_line(0, y, W, y, fill="#25253d", width=4)
            if self.engine == "vlc" and self.vlc_player is not None:
                length = self.vlc_player.get_length()
                position = self.vlc_player.get_time()
                fraction = max(0.0, min(1.0, position / length)) if length > 0 and position >= 0 else 0.0
                x = W * fraction
                c.create_line(0, y, x, y, fill=MAGENTA, width=4)
                c.create_oval(x - 4, y - 4, x + 4, y + 4, fill=CYAN, outline="")
            else:
                segment = max(30, int(W * 0.18))
                start = int((time.time() * W * 0.45) % (W + segment)) - segment
                c.create_line(max(0, start), y, min(W, start + segment), y, fill=MAGENTA, width=4)
        elif d["code"]:
            px = -int(H * .46)
            fcode = tkfont.Font(family=FONT, size=px, weight="bold")
            c.create_text(40, H * .54, text=d["code"], anchor="w", font=fcode, fill=CYAN)
            x = 40 + fcode.measure(d["code"]) + 40
            draw_song_panel(max(x - 20, int(W * .16)), int(W * .82), d["artist"], d["title"])
            if d["status"]:
                c.create_text(W - 30, H * .22, text=d["status"], anchor="e", font=(FONT, -int(H * .14), "bold"), fill=d["color"])
        else:
            c.create_text(W / 2, H * .55, text=d["status"] or
                          "Digite o código · ENTER tocar/reservar · Q próxima · ESC sair",
                          font=(FONT, -int(H * .21)), fill=d["color"] if d["status"] else MUTED)

    def on_type(self):
        if self.mode != "karaoke" or not self.ready:
            return
        text = self.entry_var.get()
        if self.playing:
            if text:
                current = self.cur_row
                self.entry_error = False
                self.set_info(current["codigo"], current["artista"], current["titulo"])
                self.show_queue_input()
            return
        if self.score_view or self.admin_frame:
            return
        if not text:
            self.entry_error = False
            self.set_info()
            return
        row = self.rows.get(str(int(text)))
        if not row:
            self.set_info(code=text, title="Código não encontrado", status="✗", color=RED)
        elif row["arquivo"].lower() not in self.index:
            self.set_info(row["codigo"], row["artista"], row["titulo"], "arquivo ausente", ORANGE)
        else:
            self.set_info(row["codigo"], row["artista"], row["titulo"], "ENTER para cantar ▶", LIME)

    def on_entry_change(self, *_args):
        self.entry_error = False
        self.update_entry_display()
        self.on_type()

    def on_invalid_code_input(self, attempted):
        if attempted.isdigit() and len(attempted) > self.max_code_length:
            self.entry_error = True
            if self.playing:
                current = self.cur_row
                self.set_info(
                    current["codigo"], current["artista"], current["titulo"],
                    f"Código limitado a {self.max_code_length} dígitos", RED,
                )
                self.show_queue_input()
            else:
                self.set_info(
                    code=attempted[:self.max_code_length],
                    title="Código excede o limite",
                    status=f"Use até {self.max_code_length} dígitos",
                    color=RED,
                )

    def update_entry_display(self):
        if not alive(getattr(self, "canvas", None)):
            return
        text_item = getattr(self, "entry_display_item", None)
        caret_item = getattr(self, "entry_caret_item", None)
        if text_item is None or caret_item is None:
            return
        text = self.entry_var.get()
        self.canvas.itemconfigure(text_item, text=text)
        center_x = self.canvas.winfo_width() / 2
        center_y = self.canvas.winfo_height() / 2
        text_width = self.entry_font.measure(text)
        caret_x = center_x + text_width / 2 + 5
        line_height = self.entry_font.metrics("linespace")
        self.canvas.coords(caret_item, caret_x, center_y - line_height / 2 + 8,
                           caret_x, center_y + line_height / 2 - 8)

    # ---- campo neon animado
    def layout_neon(self, _e=None):
        c = self.canvas
        W, H = max(c.winfo_width(), 400), max(c.winfo_height(), 300)
        w, h = min(580, W - 80), 112
        x0, y0 = (W - w) / 2, (H - h) / 2
        self.pts = rounded_rect_points(x0, y0, x0 + w, y0 + h, h / 2, self.N)
        c.delete("all")
        self.lines = []
        if self.background_photo is not None:
            image = self.background_photo
            size = (W, H)
            if self.background_scaled_size != size:
                self.background_scaled = scale_background_image(image, W, H)
                self.background_scaled_size = size
            self.background_canvas_item = c.create_image(
                W / 2, H / 2, image=self.background_scaled, anchor="center"
            )
        for width in (16, 9, 3):            # camadas: brilho externo -> linha nítida
            layer = []
            for i in range(self.N):
                a, b = self.pts[i], self.pts[(i + 1) % self.N]
                layer.append(c.create_line(*a, *b, width=width, capstyle="round"))
            self.lines.append(layer)
        self.entry_display_item = c.create_text(W / 2, H / 2, text="", font=self.entry_font, fill="#ffffff")
        self.entry_caret_item = c.create_line(0, 0, 0, 0, fill="#ffffff", width=3)
        self.update_entry_display()

    def start_animation(self):
        self.anim_on = True
        if self.anim_job is None:
            self.animate()

    def animate(self):
        if not self.anim_on or self.mode != "karaoke":
            self.anim_job = None
            return
        t = time.time() * 0.25
        flashing = time.time() < self.flash_until
        for li, layer in enumerate(self.lines):
            sat, val = (1.0, 1.0) if li == 2 else (1.0, 0.45 if li == 1 else 0.18)
            for i, item in enumerate(layer):
                col = "#ff1e3c" if flashing else hsv_hex(t + i / self.N, sat, val)
                self.canvas.itemconfig(item, fill=col)
        self.anim_job = self.after(33, self.animate)

    # ---- reprodução embutida (VLC)
    def ensure_player(self) -> bool:
        if vlc is None:
            return False
        if self.vlc_player is None:
            try:
                self.vlc_inst = vlc.Instance("--quiet", "--no-video-title-show", "--no-osd")
                self.vlc_player = self.vlc_inst.media_player_new()
                self.vlc_player.video_set_key_input(False)
                self.vlc_player.video_set_mouse_input(False)
                try:
                    events = self.vlc_player.event_manager()
                    events.event_attach(
                        vlc.EventType.MediaPlayerEndReached,
                        lambda _e: setattr(self, "end_event", True))
                except Exception:
                    pass
            except Exception:
                self.vlc_inst = self.vlc_player = None
                return False
        return self.vlc_player is not None

    def play_code(self, _e=None):
        if self.mode != "karaoke" or self.score_view or self.admin_frame or not self.ready:
            return
        queueing = self.playing
        text = self.entry_var.get()
        if not text:
            return
        row = self.rows.get(str(int(text)))
        path = self.index.get(row["arquivo"].lower()) if row else None
        self.entry_var.set("")
        self.draw_info()
        self.hide_queue_input()
        if not path:
            if queueing:
                current = self.cur_row
                self.set_info(current["codigo"], current["artista"], current["titulo"],
                              "Código não encontrado" if not row else "Arquivo não encontrado na pasta", RED)
            else:
                self.flash_until = time.time() + 0.6
                self.set_info(code=text, title="Código não encontrado" if not row else "Arquivo não encontrado na pasta",
                              status="✗", color=RED)
            return
        if queueing:
            self.queue.append((row, path))
            current = self.cur_row
            self.set_info(current["codigo"], current["artista"], current["titulo"],
                          f"▶ TOCANDO · {len(self.queue)} NA RESERVA", MAGENTA)
            self.focus_force()
            return "break"
        self.start_playback(row, path)

    def start_playback(self, row, path: Path):
        is_audio = path.suffix.lower() in AUDIO_EXT
        vol = int(self.cfg.get("volume", 100))
        if self.ensure_player():
            self.engine = "vlc"
        elif is_audio and HAS_PYGAME:
            self.engine = "pygame"
        else:
            self.set_info(row["codigo"], row["artista"], row["titulo"],
                          "VLC não encontrado — instale o VLC e: pip install python-vlc", RED)
            return False
        self.anim_on = False
        self.playing, self.paused, self.seen_playing = True, False, False
        self.end_event = False
        self.last_position = -1
        self.last_progress_at = time.time()
        self.play_started = time.time()
        self.cur_row = row
        self.entry_var.set("")
        self.hide_queue_input()
        # V10: video na tela INTEIRA (sem reservar BAR_H): a barra de
        # informacoes desliza sobre o video e, escondida, nao sobra
        # faixa azul/vazia embaixo nem bordas laterais no 16:9.
        self.video.place(x=0, y=0, relwidth=1, relheight=1)
        self.video.lift()
        self.update_idletasks()
        try:
            if self.engine == "vlc":
                wid = self.video.winfo_id()
                if sys.platform.startswith("win"):
                    self.vlc_player.set_hwnd(wid)
                elif sys.platform == "darwin":
                    self.vlc_player.set_nsobject(wid)
                else:
                    self.vlc_player.set_xwindow(wid)
                self.vlc_player.set_media(self.vlc_inst.media_new(str(path)))
                self.vlc_player.play()
                self.vlc_player.audio_set_volume(vol)
                # Modo de exibicao (padrao 16:9 sem bordas): aplica ja
                # e de novo apos o VLC abrir o video, pois ele pode
                # resetar aspect/crop ao comecar a reproducao.
                self.apply_video_display_mode()
                self.after(300, self.apply_video_display_mode)
                self.after(900, self.apply_video_display_mode)
            else:
                pygame.mixer.music.load(str(path))
                pygame.mixer.music.set_volume(vol / 100)
                pygame.mixer.music.play()
        except Exception as e:
            self.stop_playback(silent=True)
            self.set_info(row["codigo"], row["artista"], row["titulo"], f"Erro ao reproduzir: {e}", RED)
            return False
        self.set_info(row["codigo"], row["artista"], row["titulo"], "▶ TOCANDO", MAGENTA)
        self.set_info_bar_visible(False)
        self.update_video_animation()
        self.focus_force()
        self.poll_job = self.after(100, self.poll_player)
        return True

    def poll_player(self):
        self.poll_job = None
        if not self.playing:
            return
        ended = errored = False
        try:
            self.draw_info()
            if self.engine == "vlc":
                st = self.vlc_player.get_state()
                state_name = getattr(st, "name", str(st))
                if st == vlc.State.Playing:
                    self.seen_playing = True
                position = self.vlc_player.get_time()
                length = self.vlc_player.get_length()
                now = time.time()
                if position is not None and position > self.last_position:
                    self.last_position = position
                    self.last_progress_at = now
                stalled = (now - self.last_progress_at
                           if self.seen_playing and not self.paused else 0.0)
                ended = playback_has_ended(
                    state_name, self.seen_playing, position, length,
                    stalled_seconds=stalled, end_event=self.end_event)
                if not ended and (
                        st == vlc.State.Error
                        or (not self.seen_playing
                            and now - self.play_started > 10
                            and st not in (vlc.State.Opening,
                                           vlc.State.Buffering,
                                           vlc.State.Playing))):
                    errored = True
            else:
                if pygame.mixer.music.get_busy():
                    self.seen_playing = True
                elif self.seen_playing and not self.paused:
                    ended = True
        except Exception as exc:  # V10: excecao no poll nao mata a cadeia
            print(f"[karaoke] poll_player: {exc}", file=sys.stderr)
        if errored:
            row = self.cur_row
            self.stop_playback(silent=True)
            self.set_info(row["codigo"], row["artista"], row["titulo"],
                          "Erro ao reproduzir o arquivo", RED)
            return
        if ended:
            # V10: fim natural tambem segue a reserva apos a pontuacao
            # (antes so o Q continuava a fila; o fim travava/voltava
            # sem tocar a proxima).
            self.finish_playback(continue_queue=bool(self.queue))
            return
        self.poll_job = self.after(100, self.poll_player)

    def _halt_engine(self):
        try:
            if self.engine == "vlc" and self.vlc_player is not None:
                self.vlc_player.stop()
            elif self.engine == "pygame" and HAS_PYGAME:
                pygame.mixer.music.stop()
        except Exception:
            pass

    def stop_playback(self, silent=False):
        was = self.playing
        self.playing = self.paused = False
        self.update_video_animation()
        if self.poll_job:
            try:
                self.after_cancel(self.poll_job)
            except Exception:
                pass
            self.poll_job = None
        self._halt_engine()
        self.hide_queue_input()
        if silent and not was:
            return
        if alive(self.video):
            self.video.place_forget()
        if not silent and self.mode == "karaoke":
            self.back_to_field()

    def toggle_pause(self):
        try:
            if self.engine == "vlc":
                self.vlc_player.pause()
            elif self.paused:
                pygame.mixer.music.unpause()
            else:
                pygame.mixer.music.pause()
        except Exception:
            return
        self.paused = not self.paused
        r = self.cur_row
        self.set_info(r["codigo"], r["artista"], r["titulo"], "⏸ PAUSADO" if self.paused else "▶ TOCANDO",
                      YELLOW if self.paused else MAGENTA)

    def finish_playback(self, continue_queue=False, force_score=False):
        """Finaliza a reprodução e mostra a pontuação conforme o fluxo solicitado."""
        if self.score_view is not None:
            return  # idempotente: evento + watchdog podem coincidir
        row = self.cur_row
        self.stop_playback(silent=True)
        if alive(self.video):
            self.video.place_forget()
            self.update_idletasks()
        if force_score or self.cfg.get("score_enabled", True):
            score = random_score(int(self.cfg.get("score_min", 60)), int(self.cfg.get("score_max", 100)))
            song = f"{row['artista']} — {row['titulo']}" if row["artista"] else row["titulo"]
            self.set_info(row["codigo"], row["artista"], row["titulo"], "", MUTED)
            self.play_queue_after_score = continue_queue
            self.score_view = ScoreScreen(self, score, song, self.after_score, self.background_photo)
            tk.Misc.tkraise(self.score_view)
            # Rede de seguranca: se a animacao da pontuacao travar,
            # fecha sozinha e segue o fluxo (reserva/tela inicial).
            view = self.score_view
            self.after(25000, lambda: view.close()
                       if self.score_view is view else None)
            self.update_idletasks()
        elif continue_queue:
            self.play_next_reserved()
        else:
            self.back_to_field()

    def after_score(self):
        self.score_view = None
        if self.play_queue_after_score:
            self.play_queue_after_score = False
            self.play_next_reserved()
        else:
            self.back_to_field()

    def advance_queue(self):
        if self.playing:
            self.finish_playback(continue_queue=bool(self.queue), force_score=True)
        elif self.queue:
            self.play_next_reserved()
        else:
            self.show_home()

    def play_next_reserved(self):
        if not self.queue:
            self.show_home()
            return
        row, path = self.queue.pop(0)
        if not self.start_playback(row, path):
            self.queue.insert(0, (row, path))
            self.start_animation()
            self.focus_entry()

    def back_to_field(self):
        if self.mode != "karaoke":
            return
        self.set_info_bar_visible(True)
        self.entry_var.set("")
        self.set_info()
        self.start_animation()
        self.focus_entry()

    # ---------------- Painel administrativo (F10)
    def toggle_admin(self):
        if not self.activated:
            return
        if self.pin_frame:
            self.close_pin()
        elif self.admin_frame:
            self.close_admin()
        elif not self.score_view:
            if self.cfg.get("pin_hash") and not self.pin_ok:
                self.ask_pin()
            else:
                self.open_admin()

    def ask_pin(self):
        f = tk.Frame(self, bg=BG)
        f.place(x=0, y=0, relwidth=1, relheight=1)
        f.lift()
        self.pin_frame = f
        self.update_video_animation()
        box = tk.Frame(f, bg=BG)
        box.place(relx=0.5, rely=0.45, anchor="center")
        glow_label(box, "SENHA DO PAINEL", MAGENTA, 24).pack()
        e = NeonBox(box, entry_factory(show="•", font=(FONT, 22, "bold"), justify="center"), CYAN, 62)
        e.pack(fill="x", padx=40, pady=(10, 6))
        msg = tk.Label(box, text="ENTER confirma · ESC sai do programa", bg=BG, fg=MUTED, font=(FONT, 10))
        msg.pack()

        def ok(_ev=None):
            if pin_hash(e.child.get()) == self.cfg.get("pin_hash"):
                self.pin_ok = True
                self.close_pin(open_after=True)
            else:
                e.child.delete(0, "end")
                msg.config(text="PIN incorreto", fg=RED)

        e.child.bind("<Return>", ok)
        e.child.focus_force()

    def close_pin(self, open_after=False):
        if alive(self.pin_frame):
            self.pin_frame.destroy()
        self.pin_frame = None
        if open_after:
            self.open_admin()
        elif self.mode == "karaoke":
            self.focus_entry()

    def open_admin(self):
        self._resume_after_admin = False
        if self.mode == "karaoke" and self.playing and not self.paused:
            self.toggle_pause()
            self._resume_after_admin = True
        f = tk.Frame(self, bg=BG)
        f.place(x=0, y=0, relwidth=1, relheight=1)
        f.lift()
        self.admin_frame = f
        self.update_video_animation()
        self.go_btn = None

        top = tk.Frame(f, bg=BG)
        top.pack(fill="x", padx=40, pady=(16, 0))
        glow_label(top, "PAINEL ADMINISTRATIVO", CYAN, 24).pack(side="left")
        tk.Label(top, text="F10 fecha o painel · ESC sai do programa",
                 bg=BG, fg=MUTED, font=(FONT, 10)).pack(side="right")
        AnimatedBar(f).pack(fill="x", padx=40, pady=(2, 8))

        body = tk.Frame(f, bg=BG)
        body.pack(fill="both", expand=True, padx=40, pady=(0, 4))
        style = ttk.Style(self)
        style.configure("Admin.TNotebook", background=BG, borderwidth=0)
        style.configure("Admin.TNotebook.Tab", background=PANEL, foreground=TEXT,
                        padding=(18, 9), font=(FONT, 10, "bold"))
        style.map("Admin.TNotebook.Tab",
                  background=[("selected", BG), ("active", mix(CYAN, PANEL, .65))],
                  foreground=[("selected", CYAN), ("active", TEXT)])
        tabs = ttk.Notebook(body, style="Admin.TNotebook")
        tabs.pack(fill="both", expand=True)
        self.admin_tabs = tabs
        library_tab = tk.Frame(tabs, bg=BG)
        score_tab = tk.Frame(tabs, bg=BG)
        audio_tab = tk.Frame(tabs, bg=BG)
        appearance_tab = tk.Frame(tabs, bg=BG)
        security_tab = tk.Frame(tabs, bg=BG)
        for tab, title in (
            (library_tab, "Biblioteca"),
            (score_tab, "Pontuação"),
            (audio_tab, "Áudio"),
            (appearance_tab, "Aparência"),
            (security_tab, "Segurança e sistema"),
        ):
            tabs.add(tab, text=title)

        # --- biblioteca
        tk.Label(library_tab, text="BIBLIOTECA DE MÚSICAS", bg=BG, fg=CYAN,
                 font=(FONT, 12, "bold")).pack(anchor="w", padx=24, pady=(22, 4))
        self.build_library_steps(library_tab)
        self.refresh_library()

        # --- cartões das abas
        def card(parent, title, color):
            c = tk.Frame(parent, bg=PANEL, highlightthickness=1, highlightbackground=mix(color, BG, .4))
            c.pack(fill="x", padx=24, pady=(18, 4))
            tk.Label(c, text=title, bg=PANEL, fg=color, font=(FONT, 11, "bold")).pack(anchor="w", padx=16, pady=(10, 4))
            inner = tk.Frame(c, bg=PANEL)
            inner.pack(fill="x", padx=16, pady=(0, 12))
            return inner

        vcmd = (self.register(lambda s: s == "" or (s.isdigit() and len(s) <= 3)), "%P")

        c1 = card(score_tab, "PONTUAÇÃO", MAGENTA)
        r1 = tk.Frame(c1, bg=PANEL)
        r1.pack(fill="x", pady=3)
        tk.Label(r1, text="Pontuação ao final do vídeo", bg=PANEL, fg=TEXT, font=(FONT, 10)).pack(side="left")
        self.score_btn = NeonButton(r1, "", self.toggle_score, LIME, 150, 34, 10, PANEL)
        self.score_btn.pack(side="right")
        r2 = tk.Frame(c1, bg=PANEL)
        r2.pack(fill="x", pady=3)
        self.num_boxes = {}
        for key, label in (("score_min", "Nota mín."), ("score_max", "Nota máx.")):
            col = tk.Frame(r2, bg=PANEL)
            col.pack(side="left", expand=True, fill="x", padx=3)
            tk.Label(col, text=label, bg=PANEL, fg=MUTED, font=(FONT, 9)).pack(anchor="w")
            nb = NeonBox(col, entry_factory(justify="center", validate="key", validatecommand=vcmd,
                                            font=(FONT, 13, "bold")), CYAN, 42, bg=PANEL)
            nb.pack(fill="x")
            nb.child.insert(0, str(self.cfg.get(key, DEFAULTS[key])))
            self.num_boxes[key] = nb

        c_audio = card(audio_tab, "VOLUME E SONS", VIOLET)
        volume_row = tk.Frame(c_audio, bg=PANEL)
        volume_row.pack(fill="x", pady=3)
        tk.Label(volume_row, text="Volume da música", bg=PANEL, fg=TEXT,
                 font=(FONT, 10)).pack(side="left")
        volume_box = NeonBox(volume_row, entry_factory(justify="center", validate="key",
                                                       validatecommand=vcmd, font=(FONT, 13, "bold")),
                             CYAN, 38, bg=PANEL)
        volume_box.pack(side="right", padx=(8, 0))
        volume_box.child.insert(0, str(self.cfg.get("volume", DEFAULTS["volume"])))
        self.num_boxes["volume"] = volume_box

        key_volume_row = tk.Frame(c_audio, bg=PANEL)
        key_volume_row.pack(fill="x", pady=(7, 2))
        tk.Label(key_volume_row, text="Volume das teclas", bg=PANEL, fg=TEXT,
                 font=(FONT, 10)).pack(side="left")
        self.key_volume_var = tk.IntVar(value=int(self.cfg.get("key_volume", DEFAULTS["key_volume"])))
        self.key_volume_value = tk.Label(key_volume_row, text=f"{self.key_volume_var.get()}%",
                                         bg=PANEL, fg=CYAN, font=(FONT, 10, "bold"))
        self.key_volume_value.pack(side="right")
        tk.Scale(
            c_audio, from_=0, to=100, resolution=5, orient="horizontal",
            variable=self.key_volume_var, command=self.update_key_volume_label,
            bg=PANEL, fg=TEXT, troughcolor=BG, activebackground=CYAN,
            highlightthickness=0, showvalue=False, bd=0,
        ).pack(fill="x")
        tk.Label(c_audio, text="Volume independente da música · ajuste salvo ao clicar no botão",
                 bg=PANEL, fg=MUTED, font=(FONT, 8)).pack(anchor="w", pady=(0, 5))
        save_row = tk.Frame(c_audio, bg=PANEL)
        save_row.pack(fill="x", pady=(5, 2))
        NeonButton(save_row, "SALVAR AJUSTES", self.save_numbers, LIME, 170, 38, 10, PANEL).pack(side="left")
        self.adm_msg = tk.Label(c_audio, text="", bg=PANEL, fg=LIME, font=(FONT, 9))
        self.adm_msg.pack(anchor="w", pady=(4, 0))

        c_visual = card(appearance_tab, "APARÊNCIA DA TELA", CYAN)
        animation_row = tk.Frame(c_visual, bg=PANEL)
        animation_row.pack(fill="x", pady=3)
        tk.Label(animation_row, text="Sobreposição no vídeo", bg=PANEL, fg=TEXT,
                 font=(FONT, 10)).pack(side="left")
        animation_labels = ("Desativada", "Central", "Contorno")
        current_animation = {
            "off": "Desativada",
            "center": "Central",
            "border": "Contorno",
        }.get(self.cfg.get("video_animation", "off"), "Desativada")
        self.animation_var = tk.StringVar(value=current_animation)
        self.animation_menu = tk.OptionMenu(
            animation_row, self.animation_var, *animation_labels, command=self.set_video_animation
        )
        self.animation_menu.config(bg=PANEL, fg=CYAN, activebackground=BG,
                                   activeforeground=TEXT, highlightthickness=0, width=14)
        self.animation_menu["menu"].config(bg=PANEL, fg=TEXT, activebackground=CYAN,
                                           activeforeground=BG)
        self.animation_menu.pack(side="right")

        display_row = tk.Frame(c_visual, bg=PANEL)
        display_row.pack(fill="x", pady=(8, 3))
        tk.Label(display_row, text="Exibição do vídeo", bg=PANEL, fg=TEXT,
                 font=(FONT, 10)).pack(side="left")
        display_labels = tuple(VIDEO_DISPLAY_MODES.keys())
        current_display = VIDEO_DISPLAY_LABELS.get(
            self.cfg.get("video_display_mode", "16:9-fill"),
            "16:9 preencher tela (padrão)")
        self.display_var = tk.StringVar(value=current_display)
        self.display_menu = tk.OptionMenu(
            display_row, self.display_var, *display_labels,
            command=self.set_video_display_mode
        )
        self.display_menu.config(bg=PANEL, fg=CYAN, activebackground=BG,
                                 activeforeground=TEXT,
                                 highlightthickness=0, width=34)
        self.display_menu["menu"].config(bg=PANEL, fg=TEXT,
                                         activebackground=CYAN,
                                         activeforeground=BG)
        self.display_menu.pack(side="right")
        tk.Label(c_visual, text="Padrão 16:9 preenche a tela sem bordas · "
                                "Zoom corta sem distorcer · vale na hora e fica salvo",
                 bg=PANEL, fg=MUTED, font=(FONT, 8)).pack(anchor="w")

        background_row = tk.Frame(c_visual, bg=PANEL)
        background_row.pack(fill="x", pady=(8, 3))
        self.background_lbl = tk.Label(background_row, text="", bg=PANEL, fg=MUTED,
                                       font=(FONT, 9), anchor="w")
        self.background_lbl.pack(side="left", fill="x", expand=True, padx=(0, 8))
        NeonButton(background_row, "ESCOLHER IMAGEM", self.select_background_image,
                   CYAN, 150, 34, 9, PANEL).pack(side="left")
        NeonButton(background_row, "USAR PADRÃO", self.clear_background_image,
                   RED, 112, 34, 9, PANEL).pack(side="left", padx=(6, 0))
        tk.Label(c_visual, text="Fundo da tela inicial e da pontuação · PNG, GIF, PPM ou PGM",
                 bg=PANEL, fg=MUTED, font=(FONT, 8)).pack(anchor="w", pady=(2, 0))
        tk.Label(c_visual, text="A animação neon original da tela inicial é mantida",
                 bg=PANEL, fg=MUTED, font=(FONT, 8)).pack(anchor="w")
        self.refresh_background_image()

        c2 = card(security_tab, "SEGURANÇA DO PAINEL (PIN)", ORANGE)
        r4 = tk.Frame(c2, bg=PANEL)
        r4.pack(fill="x")
        self.pin_box = NeonBox(r4, entry_factory(show="•", justify="center", font=(FONT, 13, "bold")), ORANGE, 42, bg=PANEL)
        self.pin_box.pack(side="left", fill="x", expand=True)
        NeonButton(r4, "DEFINIR", self.set_pin, ORANGE, 100, 38, 10, PANEL).pack(side="left", padx=(8, 0))
        NeonButton(r4, "REMOVER", self.clear_pin, RED, 100, 38, 10, PANEL).pack(side="left", padx=(6, 0))
        self.pin_lbl = tk.Label(c2, text="", bg=PANEL, fg=MUTED, font=(FONT, 9))
        self.pin_lbl.pack(anchor="w", pady=(4, 0))
        self.refresh_pin_label()

        c3 = card(security_tab, "SISTEMA", VIOLET)
        vlc_txt = "VLC: ✓ disponível" if vlc is not None else "VLC: ✗ não encontrado (instale o VLC e python-vlc)"
        tk.Label(c3, text=f"ID do cliente:  {get_client_id()}\nLicença: {key_fingerprint()}   ·   {vlc_txt}\n"
                          f"Áudio/sons: {'pygame ✓' if HAS_PYGAME else 'pygame ✗ (usa o som do Windows)'}",
                 bg=PANEL, fg=MUTED, font=(FONT, 9), justify="left").pack(anchor="w")
        self.fs_btn = NeonButton(c3, "", self.toggle_fs, YELLOW, 190, 36, 10, PANEL)
        self.fs_btn.pack(anchor="w", pady=(8, 0))
        self.refresh_toggles()

        bottom = tk.Frame(f, bg=BG)
        bottom.pack(fill="x", padx=40, pady=(6, 12))
        NeonButton(bottom, "FECHAR PAINEL", self.close_admin, CYAN, 220, 46, 11).pack(side="left")
        NeonButton(bottom, "SAIR DO PROGRAMA", self.quit_app, RED, 220, 46, 11).pack(side="right")

    def refresh_toggles(self):
        on = self.cfg.get("score_enabled", True)
        self.score_btn.set_text("ATIVADA ✓" if on else "DESATIVADA")
        self.score_btn.set_color(LIME if on else "#6a6a90")
        fs = self.cfg.get("fullscreen", True)
        self.fs_btn.set_text("TELA CHEIA: SIM" if fs else "TELA CHEIA: NÃO")

    def refresh_pin_label(self):
        self.pin_lbl.config(text="PIN definido: o painel pede senha ao abrir." if self.cfg.get("pin_hash")
                            else "Sem PIN: qualquer pessoa pode abrir o painel com F10.")

    def toggle_score(self):
        self.cfg["score_enabled"] = not self.cfg.get("score_enabled", True)
        save_config(self.cfg)
        self.refresh_toggles()

    def toggle_fs(self):
        self.set_fullscreen(not self.cfg.get("fullscreen", True))
        self.refresh_toggles()

    def update_key_volume_label(self, value):
        self.key_volume_value.config(text=f"{int(float(value))}%")

    def save_numbers(self):
        def val(k, lo, hi):
            try:
                v = int(self.num_boxes[k].child.get())
            except ValueError:
                v = DEFAULTS[k]
            return max(lo, min(hi, v))

        mn, mx = val("score_min", 0, 100), val("score_max", 0, 100)
        if mn > mx:
            mn, mx = mx, mn
        vol = val("volume", 0, 100)
        key_vol = max(0, min(100, int(self.key_volume_var.get())))
        self.cfg.update(score_min=mn, score_max=mx, volume=vol, key_volume=key_vol)
        save_config(self.cfg)
        for k, v in (("score_min", mn), ("score_max", mx), ("volume", vol)):
            self.num_boxes[k].child.delete(0, "end")
            self.num_boxes[k].child.insert(0, str(v))
        try:
            if self.vlc_player is not None:
                self.vlc_player.audio_set_volume(vol)
            if HAS_PYGAME:
                pygame.mixer.music.set_volume(vol / 100)
        except Exception:
            pass
        self.adm_msg.config(text="✓ Ajustes salvos")

    def set_pin(self):
        pin = self.pin_box.child.get()
        if len(pin) < 4:
            self.pin_lbl.config(text="Use pelo menos 4 caracteres.", fg=RED)
            return
        self.cfg["pin_hash"] = pin_hash(pin)
        save_config(self.cfg)
        self.pin_box.child.delete(0, "end")
        self.pin_lbl.config(fg=MUTED)
        self.refresh_pin_label()

    def clear_pin(self):
        self.cfg.pop("pin_hash", None)
        save_config(self.cfg)
        self.refresh_pin_label()

    def close_admin(self):
        if alive(self.admin_frame):
            self.admin_frame.destroy()
        self.admin_frame = None
        self.admin_tabs = None
        self.animation_menu = self.background_lbl = None
        self.pin_ok = False
        self.folder_lbl = self.csv_lbl = self.sync_lbl = None
        self.folder_btn = self.open_btn = self.sync_btn = None
        self.list_lbl = self.list_btn = None
        if self.mode == "home":
            self.go_btn = None
            self.show_home()
            return
        if self.mode == "karaoke":
            if self.lib_dirty and self.cfg.get("folder") and self.cfg.get("csv"):
                self.set_info(status="Carregando biblioteca…")
                self.load_library()
            if self._resume_after_admin and self.playing and self.paused:
                self.toggle_pause()
            self.update_video_animation()
            if self.playing:
                self.set_info_bar_visible(False)
            self.focus_entry()


def rounded_rect_points(x0, y0, x1, y1, r, n):
    """n pontos igualmente espaçados ao longo do perímetro de um retângulo arredondado."""
    dense = []

    def arc(cx, cy, a0):
        for k in range(0, 31):
            a = math.radians(a0 + k * 3)
            dense.append((cx + r * math.cos(a), cy + r * math.sin(a)))

    arc(x1 - r, y0 + r, -90)    # canto superior direito
    arc(x1 - r, y1 - r, 0)      # inferior direito
    arc(x0 + r, y1 - r, 90)     # inferior esquerdo
    arc(x0 + r, y0 + r, 180)    # superior esquerdo
    dense.append(dense[0])
    dist = [0.0]
    for i in range(1, len(dense)):
        dist.append(dist[-1] + math.dist(dense[i - 1], dense[i]))
    total, out, j = dist[-1], [], 0
    for k in range(n):
        target = total * k / n
        while dist[j + 1] < target:
            j += 1
        f = (target - dist[j]) / max(dist[j + 1] - dist[j], 1e-9)
        out.append((dense[j][0] + f * (dense[j + 1][0] - dense[j][0]),
                    dense[j][1] + f * (dense[j + 1][1] - dense[j][1])))
    return out


if __name__ == "__main__":
    App().mainloop()
