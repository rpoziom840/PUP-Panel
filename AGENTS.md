# PUP Panel
Aplikacja Windows, Python i PySide6, UI po polsku.
- Całkowicie offline w trakcie działania: zakaz HTTP, telemetrii, usług chmurowych, automatycznych aktualizacji.
- Żadnych rzeczywistych danych klientów w kodzie, testach, repozytorium lub poleceniach dla Codexa.
- Moduły dodawaj niezależnie do rejestru w pup_panel/modules.py.
- Animacje krótkie, spokojne; duże kafelki, czytelność, obsługa klawiaturą.
- Rozpoznawanie głosu w przyszłości wyłącznie lokalnie, bez zapisu nagrań, z zatwierdzaniem wyniku przez pracownika.
- Reguły prawne zatwierdza użytkownik; nie implementuj domniemanych reguł.
- Nie oznaczaj prototypu jako gotowego do pracy produkcyjnej.

- Po każdej aktualizacji uruchom najnowszą wersję aplikacji w widocznym oknie i pozostaw ją uruchomioną dla użytkownika.
- Buduj i publikuj paczkę ZIP wyłącznie na wyraźne polecenie użytkownika.
- Każdą wersję PUP Panel przekazywaną testerom przygotuj jako ZIP dla Windows x64 z PUP-Panel.exe i folderem _internal zawierającym Pythona oraz biblioteki. Sprawdź uruchomienie paczki po rozpakowaniu i dołącz instrukcję dla odbiorcy.
- Przed udostępnieniem kolejnej paczki zweryfikuj stawki i okresy w oficjalnych publikacjach wskazanych w pup_panel/official_stipend_rates.py. Dołącz zweryfikowaną kopię danych, aby nowy profil miał stawki również offline.
