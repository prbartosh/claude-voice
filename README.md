# claude-voice

**Claude odpowiada Ci na głos, po polsku. Lokalnie na Twoim Macu, bez chmury i bez opłat.**

Serwer MCP dla Claude Code i Claude Desktop. Claude sam układa krótką wersję mówioną odpowiedzi i czyta ją naturalnym polskim głosem, a pełna odpowiedź zostaje na ekranie. Razem z dyktowaniem `/voice` w Claude Code rozmawiasz z Claude'em jak z człowiekiem.

## Instalacja

Powiedz Claude Code:

> Sklonuj https://github.com/prbartosh/claude-voice i zainstaluj claude-voice według pliku INSTALL.md z tego repozytorium.

Albo ręcznie:

```bash
git clone https://github.com/prbartosh/claude-voice.git
cd claude-voice && bash install.sh
```

Potem uruchom ponownie Claude Code i Claude Desktop. Wymagania: macOS na Apple Silicon, ok. 250 MB na dysku, internet tylko przy instalacji.

## Co potrafi

- **Mówi, kiedy chcesz.** Tylko na prośbę albo w trybie rozmowy. Z własnej inicjatywy milczy.
- **Milknie, gdy piszesz.** Wysłanie nowej wiadomości w Claude Code od razu przerywa mowę.
- **Dobry polski głos.** Model Supertonic 3, lider polskiego rankingu Open TTS Leaderboard (listopad 2026). Poprawnie czyta liczby. 10 głosów (5 żeńskich, 5 męskich), własne mieszanki, regulowane tempo.
- **Szybko.** Pierwsze zdanie po ok. 0,8 s na Apple Silicon, dalsze fragmenty generują się w trakcie mówienia. Krótkie, powtarzalne frazy grają od razu z cache.
- **Uczy się wymowy.** Poprawiasz raz, słownik pamięta na stałe.
- **Kilka sesji naraz.** Wypowiedzi się nie nakładają, przy zmianie mówiącego słychać nazwę projektu, każda sesja ma subtelnie inny wariant głosu. Nieaktualne wypowiedzi wypadają z kolejki.
- **Lekki.** Jeden wspólny proces trzyma model (ok. 390 MB RAM) tylko wtedy, gdy jest potrzebny. Po 10 minutach ciszy sam się wyłącza.

## Jak z tego korzystać

| Powiedz albo napisz | Efekt |
|---|---|
| „odpowiedz głosem” | ta odpowiedź także na głos |
| „rozmawiajmy” / „wyłącz głos” | tryb rozmowy: każda odpowiedź na głos, do odwołania |
| „powtórz” | ostatnia wypowiedź jeszcze raz, bez ponownej syntezy |
| „czytaj Jira jako dżira” | trwały wpis w słowniku wymowy |
| „zmień głos na żeński”, „mów szybciej” | zmiana głosu i tempa, z próbką |
| „mam spotkanie” / „możesz znów mówić” | wyciszenie na godzinę i jego koniec |
| „przestań mówić” | natychmiastowa cisza we wszystkich sesjach |

Wyciszenie działa też z terminala, np. pod skrót klawiszowy: `~/.claude-voice/.venv/bin/python ~/.claude-voice/server.py mute 60` (oraz `unmute`).

## Jak to działa

Claude woła narzędzie `speak` z krótkim tekstem. Lekki serwer MCP w każdej sesji przekazuje go przez Unix socket do jednego wspólnego daemona, który syntetyzuje mowę przez [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) na CPU i odtwarza ją przez `afplay`. Hook `UserPromptSubmit` przerywa mowę, gdy wysyłasz wiadomość.

**Prywatność:** synteza mowy działa w całości lokalnie, tekst nie opuszcza komputera. Dyktowanie `/voice` to osobna funkcja Claude Code i transkrybuje mowę w chmurze Anthropic.

## Co zmienia instalator

- `~/.claude-voice/`: serwer, Python 3.12 przez `uv` (gdy go brak: `brew install uv`), model Supertonic 3 (ok. 130 MB z GitHub releases sherpa-onnx, ze sprawdzeniem SHA-256).
- Claude Code: serwer MCP `voice` (scope user), hook `UserPromptSubmit` przerywający mowę, uprawnienie `mcp__voice`, a jeśli nie były ustawione: język `polish` i dyktowanie `/voice` w trybie tap.
- Claude Desktop: serwer MCP `voice` w `claude_desktop_config.json`.

Każdy zmieniany plik konfiguracyjny dostaje kopię zapasową, cudze wpisy zostają. Odinstalowanie: `bash install.sh --uninstall`.

## Licencja

Kod: [MIT](LICENSE). Model Supertonic 3 (Supertone Inc.) ma licencję OpenRAIL-M, jest pobierany przy instalacji i nie jest częścią repozytorium. Projekt nieoficjalny, niezwiązany z Anthropic ani Supertone.
