# PUP Panel – wersja testowa Windows x64

1. Rozpakuj cały ZIP w katalogu, do którego masz dostęp. Otwórz rozpakowany folder.
2. Uruchom `PUP-Panel.exe`. Folder `_internal` musi zostać obok programu. Python nie jest potrzebny.
3. Pasek tytułu pokaże „PROFIL TESTOWY”. Dane testowe zapisują się w `%LOCALAPPDATA%\PUP Panel\Test` i pozostają po zamknięciu programu oraz po wymianie paczki.

Aplikacja działa offline. Używaj tylko fikcyjnych danych i zrzutów. Lokalny OCR wymaga składnika rozpoznawania tekstu w Windows. Instrukcje dotyczące bibliotek są w folderze `Licencje`.

W nowym profilu stawki startowe są już dostępne w „Wylicz stypendium” → „Stawki i wskaźniki”. Źródło i podstawę zobaczysz po najechaniu na nazwę wskaźnika. Stopa 0,67% potwierdzona dla PUP w Policach obejmuje okres od 1 kwietnia 2026 r. do 31 marca 2027 r.

## Co sprawdzić

- Sprawdź kolejność kafelków w panelu. „Monitoring uczestników” i „Monitoring ofert pracy” są dostępne jako zapowiedzi.
- W „Angażowaniu środków” kliknij „Dodaj zadanie”, wpisz fikcyjną nazwę, a z menu prawego przycisku wybierz układ „Faktury”. Dodaj fikcyjną pozycję w szczegółach i sprawdź sumy po powrocie do zestawienia. Otwórz aplikację ponownie, aby sprawdzić zapis.
- Sprawdź zmianę daty zapłaty, checkbox „Zapłacono”, filtrowanie i eksport fikcyjnej tabeli do Excel oraz PDF.
- W zestawieniu zadań wybierz prawym przyciskiem „Układ monitorowania” → „Refundacje wynagrodzenia”. Otwórz zadanie dwuklikiem, dodaj fikcyjną umowę i rozwiń „Transze”. Sprawdź uzupełnianie sześciu pozycji i dodawanie następnych.
- W module „Wylicz stypendium” otwórz „Stawki i wskaźniki”, wklej fikcyjny zrzut i sprawdź przypisanie kwot, dat oraz podgląd przed zapisem.
- W układach „Stypendia szkoleniowe” i „Stypendia stażowe” rozwiń „Listy”, otwórz kalkulator dwuklikiem i użyj „Angażuj”. Sprawdź, czy kwoty trafiły na listy i do zestawienia głównego.
- W kalkulatorze planowania wpisz fikcyjne parametry i sprawdź harmonogram miesięczny i komunikaty o brakujących stawkach.
- W module „Planowanie stypendium” otwórz „Stypendium stażowe”. Porównaj maksymalny i skrócony wymiar, okres obejmujący część miesiąca oraz zmianę liczby osób ubezpieczonych. Zapisz kalkulację i otwórz ją ponownie.
- Wybierz „Prawo do zasiłku…”. Dla fikcyjnej grupy podaj okres, rodzaj zasiłku oraz stawkę przed lub po pierwszych 90 dniach. Porównaj kolumnę „Podwyższenie” dla różnych wymiarów stażu, a następnie wyczyść jedną z dat i sprawdź oznaczenie kosztu niepełnego w kalkulatorze oraz raportach Excel i PDF.
