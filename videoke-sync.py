#!/usr/bin/env python3
"""Sincronizacao automatica da particao VIDEOKE (V10).

Problema que resolve: o aparelho ja tem o sistema instalado no disco
interno (com a sua particao VIDEOKE), mas o segredo.txt / licenca /
bd.csv / musicas estao numa VIDEOKE externa (pendrive/HD). Antes era
preciso copiar na mao pelo terminal. Agora, ao bootar o sistema
instalado com a VIDEOKE externa plugada, esta sincronizacao roda
antes do karaoke (chamada pela sessao kiosk via sudo restrito):

1. Identifica a VIDEOKE INTERNA: particao com label VIDEOKE no mesmo
   disco que contem a raiz "/" do sistema instalado. Se a raiz nao
   estiver num disco (modo Live, overlay), nao ha "interna" e nada e
   copiado -- no Live quem copia e o instalador.
2. Identifica VIDEOKE(s) EXTERNA(s): label VIDEOKE em outro disco.
3. Mescla externa -> interna sem sobrescrever arquivo mais novo da
   interna: .karaoke_app/segredo.txt, license.json, config.json,
   bd.csv e musicas/ (musicas so ate caber, com reserva de espaco).
4. Grava copia oculta do segredo fora da particao de dados, em
   /etc/videoke/.ativacao/segredo.txt (640 root:videoke), que o
   programa usa como fallback. ATENCAO: e ocultacao, nao cofre --
   quem tem acesso root ao aparelho consegue ler o arquivo.
5. Deixa a VIDEOKE interna montada em /mnt/videoke-dados, para a
   sessao usar a interna como KARAOKE_APP_DIR. Assim, bootar UMA vez
   com o pendrive plugado deixa o aparelho independente dele.

Log em /tmp/videoke-sync.log. Nunca apaga nada.

Modo de teste (sem dispositivos): 
  videoke-sync.py --source-dir EXT --dest-dir INT --hidden-dir DIR
"""
import argparse
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path

DATA_MNT = Path("/mnt/videoke-dados")
INTERNAL_MNT = Path("/mnt/videoke-interno")
EXTERNAL_MNT = Path("/mnt/videoke-externo")
LIBRARY_MNT = Path("/media/videoke-externo")
LIBRARY_FSTYPES = {"exfat", "ntfs", "ntfs3", "vfat", "fat32", "fat"}
HIDDEN_DIR = Path("/etc/videoke/.ativacao")
LOG_FILE = Path("/tmp/videoke-sync.log")
RESERVE_BYTES = 200 * 1024 * 1024  # nao encher a VIDEOKE interna
APP_FILES = ("segredo.txt", "license.json", "config.json")


def log(msg):
    line = f"[videoke-sync] {msg}"
    print(line, flush=True)
    try:
        with LOG_FILE.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def run(cmd, check=False):
    return subprocess.run(cmd, text=True, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, check=check)


# ------------------------------------------------------------------ mescla
def copy_if_newer(src, dst, label):
    """Copia src->dst se dst nao existe ou src e mais novo."""
    if not src.is_file():
        return False
    if dst.is_file() and dst.stat().st_mtime >= src.stat().st_mtime:
        log(f"  mantido (interna igual/mais nova): {label}")
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    log(f"  copiado: {label}")
    return True


def sync_musicas(src_dir, dst_dir):
    """Copia musicas novas/mais novas, parando antes de encher o disco."""
    if not src_dir.is_dir():
        return
    dst_dir.mkdir(parents=True, exist_ok=True)
    copied = skipped_space = 0
    for src in sorted(p for p in src_dir.rglob("*") if p.is_file()):
        rel = src.relative_to(src_dir)
        dst = dst_dir / rel
        if dst.is_file() and dst.stat().st_mtime >= src.stat().st_mtime \
                and dst.stat().st_size == src.stat().st_size:
            continue
        free = shutil.disk_usage(dst_dir).free
        if src.stat().st_size > free - RESERVE_BYTES:
            skipped_space += 1
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        copied += 1
    log(f"  musicas/: {copied} arquivo(s) copiado(s)"
        + (f", {skipped_space} sem espaco na interna" if skipped_space
           else ""))


def merge_videoke(src_root, dst_root, copy_musicas=True):
    """Mescla uma VIDEOKE externa (src) na interna (dst)."""
    log(f"Sincronizando {src_root} -> {dst_root}")
    for name in APP_FILES:
        copy_if_newer(src_root / ".karaoke_app" / name,
                      dst_root / ".karaoke_app" / name,
                      f".karaoke_app/{name}")
    # Outros arquivos do .karaoke_app que so existam na externa.
    app_src = src_root / ".karaoke_app"
    if app_src.is_dir():
        for src in sorted(app_src.iterdir()):
            if src.is_file() and src.name not in APP_FILES:
                copy_if_newer(src, dst_root / ".karaoke_app" / src.name,
                              f".karaoke_app/{src.name}")
    copy_if_newer(src_root / "bd.csv", dst_root / "bd.csv", "bd.csv")
    if copy_musicas:
        sync_musicas(src_root / "musicas", dst_root / "musicas")
    else:
        log("  musicas/: NAO copiadas (biblioteca externa grande; "
            "config aponta para o disco externo)")
    (dst_root / "musicas").mkdir(parents=True, exist_ok=True)
    (dst_root / ".karaoke_app").mkdir(parents=True, exist_ok=True)


def write_hidden_secret(secret_src, hidden_dir=HIDDEN_DIR,
                        owner=(0, 1000)):
    """Copia oculta do segredo fora da particao de dados.

    /etc/videoke/.ativacao/segredo.txt, diretorio 750, arquivo 640,
    root:videoke (legivel pelo programa, invisivel na VIDEOKE).
    Ocultacao, nao cofre: root le o arquivo.
    """
    if secret_src is None or not Path(secret_src).is_file():
        return False
    secret_src = Path(secret_src)
    hidden_dir = Path(hidden_dir)
    dst = hidden_dir / "segredo.txt"
    try:
        if dst.is_file() and dst.read_bytes() == secret_src.read_bytes():
            log(f"  copia oculta ja atualizada: {dst}")
            return True
        hidden_dir.mkdir(parents=True, exist_ok=True)
        # /etc/videoke e o .ativacao: 750 root:videoke.
        for d in (hidden_dir.parent, hidden_dir):
            try:
                os.chown(d, owner[0], owner[1])
            except OSError:
                pass
            os.chmod(d, 0o750)
        shutil.copy2(secret_src, dst)
        try:
            os.chown(dst, owner[0], owner[1])
        except OSError:
            pass
        os.chmod(dst, 0o640)
        log(f"  copia oculta do segredo gravada: {dst} (640)")
        return True
    except OSError as exc:
        log(f"  aviso: nao gravou copia oculta do segredo: {exc}")
        return False


def _read_secret(path):
    try:
        if path and Path(path).is_file():
            return Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        pass
    return ""


def ensure_secret(internal_root=None, hidden_dir=HIDDEN_DIR,
                  extra_candidates=(), generate=True):
    """Garante um segredo de ativacao no aparelho (V9).

    Ordem: copia oculta -> VIDEOKE interna -> candidatas externas.
    Se existir qualquer um, nunca gera outro: apenas espelha para a
    copia oculta e para a VIDEOKE interna (se faltar). Se nao existir
    nenhum e generate=True (sistema instalado), gera um novo forte
    (secrets.token_hex(32), mesmo formato do gerador) e grava nos
    dois lugares. Retorna (segredo, gerado_agora).
    """
    hidden = Path(hidden_dir) / "segredo.txt"
    internal_secret = (Path(internal_root) / ".karaoke_app" / "segredo.txt"
                       if internal_root else None)
    candidates = [hidden, internal_secret] + list(extra_candidates)
    segredo = ""
    for cand in candidates:
        segredo = _read_secret(cand)
        if segredo:
            break
    gerado = False
    if not segredo:
        if not generate:
            return "", False
        segredo = secrets.token_hex(32)
        gerado = True
        log("Nenhum segredo encontrado: gerado automaticamente um novo "
            "segredo do aparelho (pareie o gerador na tela de ativacao).")
    # Espelha sem sobrescrever conteudo diferente existente.
    if _read_secret(hidden) != segredo:
        tmp_src = internal_secret if _read_secret(internal_secret) == segredo else None
        if tmp_src is None:
            # grava via arquivo temporario ao lado da copia oculta
            Path(hidden_dir).mkdir(parents=True, exist_ok=True)
            tmp = Path(hidden_dir) / ".segredo.tmp"
            tmp.write_text(segredo + "\n", encoding="utf-8")
            write_hidden_secret(tmp, hidden_dir)
            tmp.unlink(missing_ok=True)
        else:
            write_hidden_secret(tmp_src, hidden_dir)
    if internal_secret is not None and not _read_secret(internal_secret):
        try:
            internal_secret.parent.mkdir(parents=True, exist_ok=True)
            internal_secret.write_text(segredo + "\n", encoding="utf-8")
            log(f"  segredo gravado na VIDEOKE interna: {internal_secret}")
        except OSError as exc:
            log(f"  aviso: nao gravou segredo na interna: {exc}")
    return segredo, gerado


MEDIA_EXTS = {".mp4", ".mkv", ".avi", ".mpg", ".mpeg", ".webm",
              ".mov", ".mp3", ".wav", ".ogg", ".flac"}


def _library_at(root):
    """(pasta_musicas, bd_csv, qtd) se root tem musicas/ + bd.csv."""
    root = Path(root)
    musicas = None
    for cand in (root / "musicas", root / "Musicas", root / "MUSICAS"):
        if cand.is_dir():
            musicas = cand
            break
    bd = root / "bd.csv"
    if musicas is None or not bd.is_file():
        return None
    qtd = sum(1 for f in musicas.rglob("*")
              if f.is_file() and f.suffix.lower() in MEDIA_EXTS)
    return (musicas, bd, qtd)


def find_library(root):
    """Biblioteca na raiz ou numa subpasta obvia (1 nivel)."""
    root = Path(root)
    found = _library_at(root)
    if found:
        return found
    best = None
    try:
        subdirs = [d for d in sorted(root.iterdir()) if d.is_dir()
                   and not d.name.startswith(".")]
    except OSError:
        return None
    for sub in subdirs:
        found = _library_at(sub)
        if found and (best is None or found[2] > best[2]):
            best = found
    return best


def write_library_config(internal_root, folder, csv_path):
    """Aponta config.json (interno) para a biblioteca escolhida."""
    if internal_root is None:
        app = Path("/home/videoke/.karaoke_app")
    else:
        app = Path(internal_root) / ".karaoke_app"
    app.mkdir(parents=True, exist_ok=True)
    cfg_file = app / "config.json"
    try:
        cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
    except Exception:
        cfg = {}
    cfg.update(folder=str(folder), csv=str(csv_path), synced=True)
    cfg_file.write_text(json.dumps(cfg), encoding="utf-8")
    log(f"Biblioteca ativa: pasta={folder} bd={csv_path}")
    return True


def external_partitions(root_disk_dev):
    """Particoes de discos externos exFAT/NTFS/FAT (qualquer label)."""
    out = run(["lsblk", "-J", "-o",
               "NAME,PATH,TYPE,FSTYPE,LABEL,MOUNTPOINTS"]).stdout
    try:
        data = json.loads(out)
    except Exception:
        return []
    found = []

    def walk(node):
        if node.get("type") == "part" and \
                (node.get("fstype") or "").lower() in LIBRARY_FSTYPES:
            found.append(node)
        for child in node.get("children") or []:
            walk(child)

    for node in data.get("blockdevices") or []:
        walk(node)
    return [p for p in found
            if parent_disk(p["path"]) != root_disk_dev]


def mount_readonly(part, mnt):
    existing = mountpoint_of(part)
    if existing:
        return existing, False
    mnt.mkdir(parents=True, exist_ok=True)
    fstype = (part.get("fstype") or "").lower()
    opts = "ro,uid=1000,gid=1000,umask=0222"
    cmd = ["mount", "-o", opts, part["path"], str(mnt)]
    if fstype in ("ntfs", "ntfs3"):
        cmd = ["mount", "-t", "ntfs-3g", "-o", opts,
               part["path"], str(mnt)]
    res = run(cmd)
    if res.returncode != 0:
        log(f"  aviso: mount ro {part['path']} falhou: "
            f"{res.stdout.strip()}")
        return None, False
    return mnt, True


def detect_external_library(root_disk_dev):
    """Acha a maior biblioteca externa e monta em LIBRARY_MNT (ro).

    Retorna (pasta_musicas, bd_csv, qtd) ja com caminhos em
    LIBRARY_MNT, ou None. Nao copia nada.
    """
    best = None  # (qtd, part, root_montado, lib, montamos)
    for part in external_partitions(root_disk_dev):
        scan_mnt = Path(f"/media/.videoke-scan-{part['name']}")
        root, mounted = mount_readonly(part, scan_mnt)
        if root is None:
            continue
        lib = find_library(root)
        if lib:
            log(f"Biblioteca externa candidata: {part['path']} "
                f"({part.get('fstype')}, label={part.get('label')}) "
                f"em {lib[0]} com {lib[2]} midia(s)")
            if best is None or lib[2] > best[0]:
                if best and best[4]:
                    run(["umount", str(best[2])])
                best = (lib[2], part, root, lib, mounted)
                continue
        if mounted:
            run(["umount", str(root)])
    if best is None:
        return None
    qtd, part, root, lib, mounted = best
    LIBRARY_MNT.mkdir(parents=True, exist_ok=True)
    current = run(["findmnt", "-no", "SOURCE",
                   str(LIBRARY_MNT)]).stdout.strip().split("[")[0]
    if current != part["path"]:
        if current:
            run(["umount", str(LIBRARY_MNT)])
        # bind mount da raiz ja montada (ro) no caminho estavel
        res = run(["mount", "--bind", str(root), str(LIBRARY_MNT)])
        if res.returncode != 0:
            log(f"  aviso: bind em {LIBRARY_MNT} falhou: "
                f"{res.stdout.strip()}")
            return lib
        run(["mount", "-o", "remount,bind,ro", str(LIBRARY_MNT)])
    rel_musicas = lib[0].relative_to(root)
    rel_bd = lib[1].relative_to(root)
    result = (LIBRARY_MNT / rel_musicas, LIBRARY_MNT / rel_bd, qtd)
    log(f"Biblioteca externa escolhida: {result[0]} ({qtd} midias) "
        f"via {LIBRARY_MNT} (somente leitura, sem copiar)")
    return result


# ------------------------------------------------- atualizacao (patch)
PATCH_MARKER = Path("/etc/videoke/patch-aplicado.json")
PATCH_ALLOWED_PREFIXES = ("opt/karaoke/", "usr/local/bin/videoke-",
                          "etc/videoke/version")


def _version_number(v):
    digits = "".join(ch for ch in str(v) if ch.isdigit())
    return int(digits) if digits else 0


def apply_patch_package(pkg_dir, target_root=Path("/"),
                        marker_file=PATCH_MARKER):
    """Aplica pacote videoke-atualizacao/ (V10) com backup e marcador.

    manifest.json: {"version": "V11", "files": [{"src": "karaoke.py",
    "dst": "opt/karaoke/karaoke.py", "sha256": "..."}]}. So destinos
    na whitelist, hash conferido antes de copiar, backup do arquivo
    anterior e marcador para nao reaplicar em loop. Retorna True se
    aplicou algo.
    """
    pkg_dir = Path(pkg_dir)
    manifest_file = pkg_dir / "manifest.json"
    if not manifest_file.is_file():
        return False
    try:
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    except Exception as exc:
        log(f"  aviso: manifest de atualizacao invalido: {exc}")
        return False
    version = str(manifest.get("version", ""))
    if _version_number(version) <= 0:
        return False
    try:
        applied = json.loads(Path(marker_file).read_text(
            encoding="utf-8")).get("version", "")
    except Exception:
        applied = ""
    # Versao do sistema instalado tambem conta como ja aplicada.
    current = ""
    try:
        current = (Path(target_root) / "etc/videoke/version").read_text(
            encoding="utf-8").strip()
    except OSError:
        pass
    if _version_number(version) <= max(_version_number(applied),
                                       _version_number(current)):
        log(f"  atualizacao {version} ja aplicada/atual; ignorada.")
        return False
    files = manifest.get("files") or []
    staged = []
    for entry in files:
        src = pkg_dir / str(entry.get("src", ""))
        dst_rel = str(entry.get("dst", "")).lstrip("/")
        if not dst_rel.startswith(PATCH_ALLOWED_PREFIXES) or ".." in dst_rel:
            log(f"  aviso: destino nao permitido no patch: {dst_rel}")
            return False
        if not src.is_file():
            log(f"  aviso: arquivo do patch ausente: {src}")
            return False
        digest = hashlib.sha256(src.read_bytes()).hexdigest()
        if entry.get("sha256") and digest != entry["sha256"]:
            log(f"  aviso: hash nao confere no patch: {src.name}")
            return False
        staged.append((src, Path(target_root) / dst_rel))
    stamp = time.strftime("%Y%m%d%H%M%S")
    for src, dst in staged:
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.is_file() and dst.read_bytes() != src.read_bytes():
            backup = dst.with_name(dst.name + f".bak-{stamp}")
            shutil.copy2(dst, backup)
            log(f"  backup: {backup}")
        tmp = dst.with_name(dst.name + ".tmp-patch")
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
        log(f"  atualizado: {dst}")
    try:
        Path(marker_file).parent.mkdir(parents=True, exist_ok=True)
        Path(marker_file).write_text(json.dumps(
            {"version": version, "applied_at": stamp}), encoding="utf-8")
    except OSError as exc:
        log(f"  aviso: nao gravou marcador do patch: {exc}")
    log(f"Atualizacao {version} aplicada ({len(staged)} arquivo(s)).")
    return True


def find_and_apply_patch(roots):
    for root in roots:
        if root is None:
            continue
        for name in ("videoke-atualizacao", "videoke-atualizacao-v10"):
            pkg = Path(root) / name
            if (pkg / "manifest.json").is_file():
                log(f"Pacote de atualizacao encontrado: {pkg}")
                return apply_patch_package(pkg)
    return False


# -------------------------------------------------------------- dispositivos
def parent_disk(dev):
    """Disco pai de uma particao (/dev/mmcblk0p4 -> /dev/mmcblk0)."""
    out = run(["lsblk", "-no", "PKNAME", dev]).stdout.strip()
    if out:
        return "/dev/" + out.splitlines()[0].strip()
    return None


def root_disk():
    """Disco que contem a raiz '/'; None no Live (overlay)."""
    out = run(["findmnt", "-no", "SOURCE", "/"]).stdout.strip()
    src = out.split("[")[0].strip() if out else ""
    if not src.startswith("/dev/"):
        return None
    return parent_disk(src) or src


def videoke_partitions():
    """Particoes exFAT com label VIDEOKE: lista de dicts do lsblk."""
    out = run(["lsblk", "-J", "-o",
               "NAME,PATH,TYPE,FSTYPE,LABEL,MOUNTPOINTS"]).stdout
    try:
        data = json.loads(out)
    except Exception:
        return []

    found = []

    def walk(node):
        if node.get("type") == "part" and node.get("label") == "VIDEOKE":
            found.append(node)
        for child in node.get("children") or []:
            walk(child)

    for node in data.get("blockdevices") or []:
        walk(node)
    return found


def mountpoint_of(part):
    for mnt in part.get("mountpoints") or []:
        if mnt:
            return Path(mnt)
    return None


def ensure_mounted(part, mnt):
    """Retorna onde a particao esta montada, montando em mnt se preciso."""
    existing = mountpoint_of(part)
    if existing:
        return existing, False
    mnt.mkdir(parents=True, exist_ok=True)
    res = run(["mount", "-o", "rw,uid=1000,gid=1000,umask=0000",
               part["path"], str(mnt)])
    if res.returncode != 0:
        log(f"  aviso: mount {part['path']} em {mnt} falhou: "
            f"{res.stdout.strip()}")
        return None, False
    return mnt, True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-dir", help="teste: VIDEOKE externa")
    parser.add_argument("--dest-dir", help="teste: VIDEOKE interna")
    parser.add_argument("--hidden-dir", help="teste: dir da copia oculta")
    parser.add_argument("--patch-dir", help="teste: pacote de atualizacao")
    parser.add_argument("--patch-target", help="teste: raiz destino do patch")
    parser.add_argument("--library-dir",
                        help="teste: raiz de disco externo p/ detectar "
                             "biblioteca (musicas/ + bd.csv)")
    args = parser.parse_args()

    if args.patch_dir:
        target = Path(args.patch_target) if args.patch_target else Path("/")
        marker = target / "etc/videoke/patch-aplicado.json"
        return 0 if apply_patch_package(Path(args.patch_dir), target,
                                        marker) else 1
    if args.library_dir:
        lib = find_library(Path(args.library_dir))
        if lib:
            log(f"Biblioteca detectada: pasta={lib[0]} bd={lib[1]} "
                f"midias={lib[2]}")
            if args.dest_dir:
                write_library_config(Path(args.dest_dir), lib[0], lib[1])
            return 0
        log("Nenhuma biblioteca (musicas/ + bd.csv) detectada.")
        return 1
    if args.source_dir and args.dest_dir:
        merge_videoke(Path(args.source_dir), Path(args.dest_dir))
        secret = Path(args.dest_dir) / ".karaoke_app" / "segredo.txt"
        if not secret.is_file():
            secret = Path(args.source_dir) / ".karaoke_app" / "segredo.txt"
        ensure_secret(
            Path(args.dest_dir),
            Path(args.hidden_dir) if args.hidden_dir else HIDDEN_DIR,
            extra_candidates=[secret])
        log("Sincronizacao (teste) concluida.")
        return 0

    disk = root_disk()
    if disk is None:
        log("Raiz nao esta num disco (modo Live); sincronizacao "
            "automatica nao se aplica.")
        return 0
    log(f"Disco do sistema instalado: {disk}")

    parts = []
    for _ in range(4):  # pendrive pode demorar a enumerar no boot
        parts = videoke_partitions()
        if len(parts) >= 2:
            break
        time.sleep(1)
    library = detect_external_library(disk)
    if not parts:
        log("Nenhuma particao VIDEOKE encontrada.")
        ensure_secret(None)  # segredo automatico mesmo sem VIDEOKE
        if library:
            write_library_config(None, library[0], library[1])
        return 0

    internal = None
    externals = []
    for part in parts:
        if parent_disk(part["path"]) == disk:
            internal = part
        else:
            externals.append(part)
    log("VIDEOKE interna: "
        + (internal["path"] if internal else "nenhuma")
        + "; externa(s): "
        + (", ".join(p["path"] for p in externals) or "nenhuma"))

    secret_candidates = []
    external_roots = []
    internal_root = None
    if internal is not None:
        internal_root, _ = ensure_mounted(internal, INTERNAL_MNT)
    for ext in externals:
        ext_root, _ = ensure_mounted(ext, EXTERNAL_MNT)
        if ext_root is None:
            continue
        external_roots.append(ext_root)
        secret_candidates.append(ext_root / ".karaoke_app" / "segredo.txt")
        if internal_root is not None:
            try:
                merge_videoke(ext_root, internal_root,
                              copy_musicas=library is None)
            except OSError as exc:
                log(f"  aviso: sincronizacao de {ext['path']} falhou: "
                    f"{exc}")

    if internal_root is not None:
        secret_candidates.insert(
            0, internal_root / ".karaoke_app" / "segredo.txt")
        # A sessao deve usar a INTERNA: se /mnt/videoke-dados esta
        # montada da externa, troca a montagem para a interna.
        current = run(["findmnt", "-no", "SOURCE",
                       str(DATA_MNT)]).stdout.strip().split("[")[0]
        if current != internal["path"]:
            if current:
                run(["umount", str(DATA_MNT)])
            DATA_MNT.mkdir(parents=True, exist_ok=True)
            if internal_root != DATA_MNT:
                run(["umount", str(internal_root)])
            res = run(["mount", "-o", "rw,uid=1000,gid=1000,umask=0000",
                       internal["path"], str(DATA_MNT)])
            if res.returncode == 0:
                log(f"VIDEOKE interna montada em {DATA_MNT}.")
                internal_root = DATA_MNT
            else:
                log(f"  aviso: nao montou interna em {DATA_MNT}: "
                    f"{res.stdout.strip()}")

    # Patch de atualizacao (V10): pacote na VIDEOKE/HD externo e
    # aplicado uma unica vez, com backup (ver apply_patch_package).
    find_and_apply_patch(external_roots + [LIBRARY_MNT, DATA_MNT])
    ensure_secret(internal_root,
                  extra_candidates=secret_candidates)
    # Prioridade da biblioteca: externa completa > interna.
    if library:
        write_library_config(internal_root, library[0], library[1])
    elif internal_root is not None:
        write_library_config(internal_root,
                             "/mnt/videoke-dados/musicas",
                             "/mnt/videoke-dados/bd.csv")
        log("Sem biblioteca externa: usando a VIDEOKE interna.")
    log("Sincronizacao automatica concluida.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
