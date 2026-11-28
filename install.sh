#!/bin/bash
# Lokalny głos dla Claude (serwer MCP dla Claude Code i Claude Desktop), macOS na Apple Silicon.
#   bash install.sh              instalacja / aktualizacja
#   bash install.sh --uninstall  usunięcie (wpisy w konfiguracjach i ~/.claude-voice)
set -euo pipefail

DIR="$HOME/.claude-voice"
SRC="$(cd "$(dirname "$0")" && pwd)"
PY="$DIR/.venv/bin/python"
SETTINGS="$HOME/.claude/settings.json"
DESKTOP="$HOME/Library/Application Support/Claude/claude_desktop_config.json"
PACKAGES=("sherpa-onnx==2.0.3" "mcp==2.3.0")
PINNED_DATE="2026-11-28"  # zależności pośrednie mcp w wersjach z tego dnia (uv --exclude-newer)
MODEL_NAME="sherpa-onnx-supertonic-3-tts-int8-2026-05-11"
MODEL_URL="https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/$MODEL_NAME.tar.bz2"
MODEL_SHA256="82fa96f91c4ef8abaae3a14a3f4153facf88bed821d1f7331cec2700f432c427"

[[ "$(uname)" == "Darwin" ]] || { echo "Ten instalator jest dla macOS."; exit 1; }

CLAUDE="$(command -v claude || true)"
[[ -z "$CLAUDE" && -x "$HOME/.local/bin/claude" ]] && CLAUDE="$HOME/.local/bin/claude"

# Scala ~/.claude/settings.json i konfigurację Claude Desktop: kopia zapasowa, cudze wpisy zostają.
# Tryb check (przed jakąkolwiek zmianą): typy pól, które ruszamy, i cudzy serwer MCP o nazwie voice.
patch_configs() {
  local py=python3
  [[ -x "$PY" ]] && py="$PY"
  "$py" - "$1" "$SETTINGS" "$DESKTOP" "$HOME/.claude.json" "$PY" "$DIR/server.py" <<'PY'
import json, os, shutil, sys, time
mode, settings, desktop, claude_json, py, server = sys.argv[1:]
MARKS = ("/.claude-voice/server.py", "/.claude/voice/speak.py")  # bieżąca i stara (hookowa) wersja


def load(path):
    if not os.path.exists(path):
        return None
    try:
        with open(path) as f:
            data = json.load(f)
    except ValueError as e:
        sys.exit(f"Nie mogę sparsować {path}: {e}. Popraw plik i uruchom ponownie.")
    if not isinstance(data, dict):
        sys.exit(f"{path}: oczekiwany obiekt JSON. Popraw plik i uruchom ponownie.")
    return data


def need(obj, key, typ, path):
    if key in obj and not isinstance(obj[key], typ):
        sys.exit(f"{path}: pole {key!r} ma nieoczekiwany typ. Popraw ręcznie i uruchom ponownie.")


def check():
    s = load(settings) or {}
    need(s, "hooks", dict, settings)
    need(s, "permissions", dict, settings)
    need(s.get("permissions", {}), "allow", list, settings)
    for ev in ("Stop", "UserPromptSubmit"):
        need(s.get("hooks", {}), ev, list, settings)
    for path in (desktop, claude_json):
        d = load(path) or {}
        need(d, "mcpServers", dict, path)
        voice = d.get("mcpServers", {}).get("voice")
        if voice is not None and not any(m in json.dumps(voice) for m in MARKS):
            sys.exit(f"{path}: jest już serwer MCP 'voice' spoza claude-voice. Usuń go albo zmień nazwę i uruchom ponownie.")


def patch(path, change, create):
    path = os.path.realpath(path)
    old = load(path)
    if old is None and not create:
        return
    new = json.loads(json.dumps(old or {}))
    change(new)
    if new == (old or {}):
        return
    if old is not None:
        shutil.copy(path, f"{path}.bak-{time.strftime('%Y%m%d-%H%M%S')}")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(new, f, indent=2, ensure_ascii=False)
        f.write("\n")
    if old is not None:
        shutil.copymode(path, tmp)
    else:
        os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    print(f"  zapisano {path}")


def claude_code(s):
    hooks = s.get("hooks", {})
    for ev in ("Stop", "UserPromptSubmit"):
        if ev not in hooks:
            continue
        for g in hooks[ev]:
            g["hooks"] = [h for h in g.get("hooks", []) if not any(m in h.get("command", "") for m in MARKS)]
        hooks[ev] = [g for g in hooks[ev] if g.get("hooks")]
        if not hooks[ev]:
            del hooks[ev]
    perms = s.get("permissions", {})
    if "mcp__voice" in perms.get("allow", []):
        perms["allow"].remove("mcp__voice")
    if mode == "install":
        # || true: hook nigdy nie blokuje promptu (exit 2 w UserPromptSubmit kasuje wiadomość)
        cmd = '"$HOME/.claude-voice/.venv/bin/python" "$HOME/.claude-voice/server.py" stop 2>/dev/null || true'
        hooks.setdefault("UserPromptSubmit", []).append({"hooks": [{"type": "command", "command": cmd, "timeout": 5}]})
        s.setdefault("permissions", {}).setdefault("allow", []).append("mcp__voice")
        if str(s.get("language", "polish")).lower() not in ("pl", "polish", "polski"):
            print(f"  Uwaga: language = {s['language']!r}, dyktowanie /voice będzie w tym języku.")
        s.setdefault("language", "polish")
        if isinstance(s.setdefault("voice", {}), dict):
            s["voice"].setdefault("enabled", True)
            s["voice"].setdefault("mode", "tap")
    if hooks:
        s["hooks"] = hooks
    else:
        s.pop("hooks", None)
    if "permissions" in s and s["permissions"].get("allow") == []:
        del s["permissions"]["allow"]
        if not s["permissions"]:
            del s["permissions"]


def claude_desktop(d):
    servers = d.setdefault("mcpServers", {})
    servers.pop("voice", None)
    if mode == "install":
        servers["voice"] = {"command": py, "args": [server]}
    if not servers:
        del d["mcpServers"]


if mode == "check":
    check()
else:
    patch(settings, claude_code, create=mode == "install")
    patch(desktop, claude_desktop, create=mode == "install" and os.path.isdir(os.path.dirname(desktop)))
PY
}

if [[ "${1:-}" == "--uninstall" ]]; then
  patch_configs check
  [[ -x "$PY" ]] && "$PY" "$DIR/server.py" stop 2>/dev/null || true
  [[ -x "$PY" ]] && "$PY" "$DIR/server.py" shutdown 2>/dev/null || true
  [[ -n "$CLAUDE" ]] && "$CLAUDE" mcp remove -s user voice >/dev/null 2>&1 || true
  patch_configs uninstall
  rm -rf "$DIR"
  pkill -f "$DIR/server.py daemon" 2>/dev/null || true  # daemon wystartowany przez sesję między shutdown a rm
  echo "Usunięto $DIR i wpisy voice (kopie konfiguracji obok plików). Ustawienia dyktowania (language, voice) zostały."
  echo "Claude Desktop: uruchom ponownie aplikację."
  exit 0
fi

echo "1/5 Pliki -> $DIR"
mkdir -p "$DIR"
cp "$SRC/server.py" "$DIR/server.py"
[[ -f "$DIR/config.json" ]] || cp "$SRC/config.json" "$DIR/config.json"

echo "2/5 Python 3.12 + ${PACKAGES[*]}"
if ! command -v uv >/dev/null 2>&1; then
  if [[ -x "$HOME/.local/bin/uv" ]]; then
    export PATH="$HOME/.local/bin:$PATH"
  elif command -v brew >/dev/null 2>&1; then
    brew install uv
  else
    echo "Brak uv. Zainstaluj: brew install uv (albo https://docs.astral.sh/uv/) i uruchom ponownie."
    exit 1
  fi
fi
[[ -x "$PY" ]] || uv venv -q --clear --python 3.12 "$DIR/.venv"
uv pip install -q --exclude-newer "$PINNED_DATE" --python "$PY" "${PACKAGES[@]}"
patch_configs check

echo "3/5 Model Supertonic 3 (int8, ok. 130 MB)"
if [[ ! -f "$DIR/model/voice.bin" ]]; then
  TMP="$(mktemp -d)"
  trap 'rm -rf "$TMP"' EXIT
  curl -fL --progress-bar -o "$TMP/model.tar.bz2" "$MODEL_URL"
  echo "$MODEL_SHA256  $TMP/model.tar.bz2" | shasum -a 256 -c - >/dev/null || { echo "Zła suma kontrolna modelu."; exit 1; }
  tar xjf "$TMP/model.tar.bz2" -C "$TMP"
  rm -rf "$DIR/model"
  mv "$TMP/$MODEL_NAME" "$DIR/model"
else
  echo "  już jest"
fi

echo "4/5 Claude Code: serwer MCP voice (scope user)"
if [[ -n "$CLAUDE" ]]; then
  "$CLAUDE" mcp remove -s user voice >/dev/null 2>&1 || true
  "$CLAUDE" mcp add -s user voice -- "$PY" "$DIR/server.py" >/dev/null
else
  echo "  Uwaga: nie znalazłem CLI claude, dodaj serwer ręcznie:"
  echo "  claude mcp add -s user voice -- \"$PY\" \"$DIR/server.py\""
fi

echo "5/5 Konfiguracja: hook UserPromptSubmit, uprawnienie mcp__voice, Claude Desktop"
patch_configs install

# aktualizacja: działający daemon kończy się (po zmianie pakietów i modelu), następna mowa wystartuje go z nowym kodem
"$PY" "$DIR/server.py" shutdown 2>/dev/null || true

echo
echo "Test głosu..."
"$PY" "$DIR/server.py" say "Cześć, lokalny głos działa."
cat <<EOF

Gotowe. Uruchom ponownie Claude Code (nowa sesja) i Claude Desktop.
  Mówienie:        poproś "odpowiedz głosem" albo "rozmawiajmy" (tryb rozmowy do "wyłącz głos")
  Dyktowanie:      /voice w Claude Code (tap: spacja start, spacja wyślij)
  Głos:            poproś o zmianę albo edytuj $DIR/config.json
  Wyciszenie:      powiedz "mam spotkanie" albo "$PY" "$DIR/server.py" mute [minuty] / unmute
  Log błędów:      $DIR/voice.log
  Odinstalowanie:  bash install.sh --uninstall
EOF
