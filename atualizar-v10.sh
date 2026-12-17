#!/bin/sh
# Atualiza SO o karaoke.py da instalacao atual para a V10, sem
# reinstalar: corrige a barra azul embaixo do video e o travamento
# no fim da musica (pontuacao/reserva). Faz backup do anterior.
# Uso no aparelho (Ctrl+Alt+F2, login videoke/videoke):
#   sudo bash /mnt/videoke-dados/videoke-atualizacao-v10/atualizar-v10.sh
# (ajuste o caminho se a pasta estiver no HD externo montado)
set -eu
DIR="$(cd "$(dirname "$0")" && pwd)"
TARGET="${VIDEOKE_PATCH_TARGET:-/opt/karaoke/karaoke.py}"
VERSION_FILE="${VIDEOKE_PATCH_VERSION_FILE:-/etc/videoke/version}"
if [ ! -f "$DIR/karaoke.py" ]; then
  echo "ERRO: karaoke.py nao encontrado ao lado do script ($DIR)"; exit 1
fi
python3 -m py_compile "$DIR/karaoke.py"
STAMP="$(date +%Y%m%d%H%M%S)"
if [ -f "$TARGET" ]; then
  cp -a "$TARGET" "$TARGET.bak-$STAMP"
  echo "Backup do anterior: $TARGET.bak-$STAMP"
fi
mkdir -p "$(dirname "$TARGET")"
cp "$DIR/karaoke.py" "$TARGET.tmp-patch"
chmod 644 "$TARGET.tmp-patch"
mv "$TARGET.tmp-patch" "$TARGET"
# Sincronizador novo (patch automatico nas proximas versoes), se presente.
SYNC_TARGET="${VIDEOKE_PATCH_SYNC_TARGET:-/usr/local/bin/videoke-sync.py}"
if [ -f "$DIR/videoke-sync.py" ]; then
  python3 -m py_compile "$DIR/videoke-sync.py"
  if [ -f "$SYNC_TARGET" ]; then cp -a "$SYNC_TARGET" "$SYNC_TARGET.bak-$STAMP"; fi
  mkdir -p "$(dirname "$SYNC_TARGET")"
  cp "$DIR/videoke-sync.py" "$SYNC_TARGET.tmp-patch"
  chmod 755 "$SYNC_TARGET.tmp-patch"
  mv "$SYNC_TARGET.tmp-patch" "$SYNC_TARGET"
  echo "Sincronizador atualizado: $SYNC_TARGET"
fi
mkdir -p "$(dirname "$VERSION_FILE")"
printf 'V10\n' > "$VERSION_FILE"
chmod 644 "$VERSION_FILE"
sync
echo "Atualizado para V10: $TARGET"
echo "Reinicie o aparelho: sudo reboot"
