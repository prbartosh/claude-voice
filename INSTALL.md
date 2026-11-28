# Instalacja claude-voice: instrukcja dla agenta

Użytkownik poprosił Cię (np. Claude Code) o instalację claude-voice. Wykonaj kroki po kolei.

1. **System.** `uname -sm` musi zwrócić `Darwin arm64`. W innym przypadku przerwij i powiedz użytkownikowi, że claude-voice działa tylko na macOS z Apple Silicon.
2. **Repozytorium.** Jeśli jeszcze go nie ma: `git clone https://github.com/prbartosh/claude-voice.git`. Jeśli jest: `git pull`. Dalej pracuj w jego katalogu.
3. **Zgoda.** Zanim cokolwiek zmienisz, pokaż użytkownikowi krótko, co zrobi instalator (sekcja „Co zmienia instalator” w README.md), i poproś o zgodę.
4. **Instalacja.** Uruchom `bash install.sh` z limitem czasu co najmniej 10 minut (pobiera ok. 130 MB). Nie edytuj ręcznie konfiguracji Claude: instalator sam je scala i robi kopie zapasowe. Gdy przerwie się z komunikatem (np. brak `uv` i Homebrew, cudzy serwer MCP `voice`, niepoprawny JSON w konfiguracji), przekaż go użytkownikowi i nie obchodź problemu bez jego zgody.
5. **Test.** Na końcu instalator mówi zdanie testowe. Zapytaj użytkownika, czy je usłyszał.
6. **Koniec.** Powiedz użytkownikowi, żeby:
   - uruchomił ponownie Claude Code i Claude Desktop (dopiero nowe sesje widzą serwer `voice`);
   - w Claude Desktop przy pierwszym użyciu zatwierdził narzędzia;
   - poprosił „odpowiedz głosem” albo „rozmawiajmy”.

## Gdy coś nie działa

- Test silnika bez MCP: `~/.claude-voice/.venv/bin/python ~/.claude-voice/server.py say "test"`
- Stan wspólnego procesu: `~/.claude-voice/.venv/bin/python ~/.claude-voice/server.py status`
- Log błędów: `~/.claude-voice/voice.log`
- Aktualizacja: `git pull` i ponownie `bash install.sh`
- Odinstalowanie: `bash install.sh --uninstall`
