# PUP Panel – wersja testowa Windows x64

1. Rozpakuj cały ZIP w katalogu, do którego masz dostęp. Otwórz rozpakowany folder.
2. Uruchom `PUP-Panel.exe`. Folder `_internal` musi zostać obok programu. Python nie jest potrzebny.
3. Pasek tytułu pokaże „PROFIL TESTOWY”. Dane testowe zapisują się w `%LOCALAPPDATA%\PUP Panel\Test` i pozostają po zamknięciu programu oraz po wymianie paczki.

Aplikacja działa offline. Używaj tylko fikcyjnych danych i zrzutów. Lokalny OCR wymaga składnika rozpoznawania tekstu w Windows. Instrukcje dotyczące bibliotek są w folderze `Licencje`.

W nowym profilu stawki startowe są już dostępne w „Sprawdź stypendium” → „Stawki i wskaźniki”. Źródło i podstawę zobaczysz po najechaniu na nazwę wskaźnika. Stopa wypadkowa z zestawienia ministerialnego ma status „W edycji” i wymaga potwierdzenia wartości właściwej dla urzędu.

## Co sprawdzić

- Otwórz „Angażowanie środków” i arkusz „Szkolenia – faktury”. Wpisz fikcyjną pozycję, zapisz ją, zamknij aplikację i sprawdź po ponownym otwarciu, czy pozycja pozostała w tabeli.
- Sprawdź zmianę daty zapłaty, checkbox „Zapłacono”, filtrowanie i eksport fikcyjnej tabeli do Excel oraz PDF.
- W module „Sprawdź stypendium” otwórz „Stawki i wskaźniki”, wklej fikcyjny zrzut i sprawdź przypisanie kwot, dat oraz podgląd przed zapisem.
- W kalkulatorze planowania wpisz fikcyjne parametry i sprawdź harmonogram miesięczny i komunikaty o brakujących stawkach.
- W module „Planowanie stypendium” otwórz „Stypendium stażowe”. Porównaj maksymalny i skrócony wymiar, okres obejmujący część miesiąca oraz zmianę liczby osób ubezpieczonych. Zapisz kalkulację i otwórz ją ponownie.
- Wybierz „Prawo do zasiłku…”. Dla fikcyjnej grupy podaj okres, rodzaj zasiłku oraz stawkę przed lub po pierwszych 90 dniach. Porównaj kolumnę „Podwyższenie” dla różnych wymiarów stażu, a następnie wyczyść jedną z dat i sprawdź oznaczenie kosztu niepełnego w kalkulatorze oraz raportach Excel i PDF.
