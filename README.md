# PUP Panel 0.3.20
Prototyp aplikacji okienkowej dla Powiatowego Urzędu Pracy w Policach.
Panel zawiera kafelki „Angażowanie środków”, „Wylicz stypendium”, „Monitoring uczestników” i „Monitoring ofert pracy”. Dwa moduły monitoringu są w przygotowaniu. W module „Angażowanie środków” można prowadzić lokalną ewidencję zadań, limitów i wydatków według roku i źródła finansowania. Każda para rok–źródło zaczyna od sześciu domyślnych zadań. Zadania są uporządkowane według zapisanej liczby porządkowej. Dwukrotne kliknięcie wiersza otwiera niezależny arkusz zadania, a dwuklik nazwy w nagłówku umożliwia jej zmianę. W arkuszu „Szkolenia – faktury” można edytować pozycje i okresy szkoleń oraz zaznaczać płatności. Zaangażowanie i wydatki z ewidencji aktualizują się na podstawie arkusza „Szkolenia – faktury”. Zestawienie pokazuje wydatki z ewidencji, datę ich aktualizacji oraz różnice względem limitu. Termin szkolenia można edytować za pomocą kalendarza. Excel i PDF są dostępne w zestawieniu i w arkuszach szczegółowych. Baza SQLite znajduje się w katalogu danych lokalnych użytkownika, w pliku `PUP Panel/funds.sqlite3`. Pozostałe moduły są ekranami prototypowymi.

## Windows
1. Rozpakuj ZIP do lokalnego folderu, np. C:\Projekty\PUP_Panel.
2. Otwórz folder w Codexie.
3. Przy zainstalowanym Pythonie i PySide6 uruchom START.bat lub python main.py.
Zależności należy wcześniej przygotować. Jednorazowe przygotowanie środowiska deweloperskiego: python -m pip install -r requirements.txt. Na komputerze bez internetu zainstaluj zatwierdzone pakiety z lokalnego katalogu: python -m pip install --no-index --find-links wheels -r requirements.txt.
Aplikacja nie pobiera zależności podczas uruchomienia. Nie zawiera funkcji sieciowych, bazy klientów ani obsługi mikrofonu. Model głosowy oraz instalator EXE będą oddzielnym etapem.

## Zrzuty ekranu
Po skopiowaniu obrazu do schowka wybierz Wklej dane lub Porównaj dane. Aplikacja używa systemowego OCR Windows z zainstalowanymi lokalnie danymi językowymi. Wiersze należy sprawdzić, poprawić i zaznaczyć przed zatwierdzeniem. Przyciski są dostępne w widokach szczegółowych. W arkuszach bez zdefiniowanego układu ręcznie potwierdzone pozycje są zapisywane jako identyfikator, opis i kwota. Porównanie pozwala dołączyć kilka zrzutów i nie zapisuje zmian. Obrazy są przetwarzane w pamięci, a w bazie przechowywane są wyłącznie zatwierdzone dane.

## Historia zmian

### 0.3.20

- Zmieniono kolejność kafelków w panelu pracownika i nazwę „Wylicz stypendium”. Dodano zapowiedzi modułów „Monitoring uczestników” i „Monitoring ofert pracy”. W węższym oknie kafelki przechodzą do kolejnego wiersza.
- Zweryfikowano stawki startowe do paczki testowej Windows x64, z uwzględnieniem okresu obowiązywania stopy wypadkowej potwierdzonej dla PUP w Policach.

### 0.3.19

- Przycisk „Dodaj zadanie” i dwuklik w pustym wierszu rozpoczynają wpisywanie nowej nazwy. Zestawienie aktualizuje kwoty nowego zadania po wyborze układu i zapisie w arkuszu. W „Dotacjach” ujmuje sumę zatwierdzonych pozycji OCR jako zaangażowanie.
- Niepełny miesiąc szkolenia jest opisywany liczbą dni i proporcją z art. 237 ustawy. Samo rozliczenie za część miesiąca nie wywołuje ostrzeżenia o wyniku szacunkowym.
- Przy angażowaniu list szkoleniowych i stażowych ostrzeżenie wymienia miesiące i wcześniejsze stawki wykorzystane do oszacowania stypendiów. Okno pozwala zapisać plan lub wrócić do kalkulatora.

### 0.3.18

- W arkuszach stypendiów i refundacji wynagrodzeń menu wiersza umożliwia usunięcie umowy wraz z powiązanymi listami lub transzami, po potwierdzeniu.
- Układ „Stypendia” zmienił nazwę na „Stypendia stażowe”. Nowy układ „Stypendia szkoleniowe” ma oddzielną ewidencję i korzysta z kalkulatora szkoleniowego.
- Kliknięcie „Listy” rozwija wiersze z przyciskiem „Kalkulator”. Dwuklik przycisku otwiera kalkulator z danymi umowy i poprzednimi parametrami. Ponowne „Angażuj” aktualizuje plan wypłat i umożliwia zastąpienie ręcznych korekt niezapłaconych list po potwierdzeniu.

### 0.3.17

- Zestawienie angażowania środków uwzględnia umowy refundacji wynagrodzeń oraz listy stypendiów. Pokazuje zaangażowanie, wydatki z ewidencji, datę zmiany wydatków oraz część zaangażowania zaplanowaną na następny rok.
- Układ „Stypendia” obsługuje umowy stażowe, miesięczne listy wypłat, ustawienie „Na listę” i ostrzeżenia o terminach. Termin domyślny wynika z końca miesiąca listy, także gdy staż zakończył się wcześniej.
- Kliknięcie „Listy” otwiera kalkulator stażowy z danymi umowy, a dwuklik rozwija listy. Przycisk „Angażuj” zapisuje kwoty stypendiów dla każdego miesiąca. Kwoty, terminy i status zapłaty można korygować w arkuszu.

### 0.3.16

- Po zmianie początku refundacji plan obejmuje bieżący okres umowy. Zapisane pozycje spoza okresu są dostępne po rozwinięciu transz, pod przyciskiem „Pozycje poza okresem”.
- Korekta planu przelicza pierwszą transzę i zachowuje kwotę wcześniej zapisaną jako zapłaconą.
- Pola „Złożony” i „Korekta” są powiązane z odpowiednimi datami wpływu. Kliknięcie checkboxa bez daty otwiera kalendarz. Wpisanie lub usunięcie daty aktualizuje checkbox i termin zapłaty.

### 0.3.15

- Miesiące brzegowe planu refundacji dzielą pozostałą stawkę umowną. Krótszy okres jest liczony według stawki dziennej, a pozostała część uzupełnia drugi miesiąc brzegowy. Wygenerowane transze sumują się do zaangażowania.
- Dodano datę wpływu korekty wniosku. Planowany termin zapłaty wynika w pierwszej kolejności z wpływu korekty, następnie z wpływu wniosku albo z planowanego terminu jego złożenia.
- Ostrzeżenie o terminie zapłaty obejmuje transzę i jej umowę. Aktualizacja planu zachowuje wcześniej zapisaną kwotę zapłaconą i ręcznie zmienione transze.

### 0.3.14

- Plan refundacji powstaje z daty rozpoczęcia, liczby miesięcy (3–6) i miesięcznej stawki wpisanej z umowy. Pełne miesiące mają całą stawkę, a niepełne są liczone według stawki podzielonej przez 30 i liczby dni refundacji.
- Zaangażowanie jest iloczynem stawki i liczby miesięcy. Arkusz sygnalizuje różnicę między zaangażowaniem a sumą transz oraz brak opublikowanego limitu wynagrodzenia dla roku ujętego w planie.
- Terminy złożenia i zapłaty można konfigurować. Domyślne wartości to po 20 dni kalendarzowych. Po wpisaniu daty wpływu termin płatności jest liczony od tej daty. Arkusz wyróżnia zbliżające się i przekroczone terminy.

### 0.3.13

- Menu kontekstowe zestawienia umożliwia usunięcie zadania i powiązanych danych po potwierdzeniu. Usunięty wiersz nie wraca po otwarciu widoku.
- Okres refundacji wybiera się w kalendarzu od–do. Z zaangażowania i okresu powstaje miesięczny plan transz. Niepełny miesiąc ma wagę liczby dni okresu podzielonej przez 30, zgodnie z instrukcją rozliczenia PUP w Policach. Suma wygenerowanego planu odpowiada zaangażowaniu co do grosza.
- Przeliczenie pozostawia transze rozliczone i ręcznie zmienione. Wpisy z dawnym opisem okresu pozostają dostępne do uzupełnienia w kalendarzu.

### 0.3.12

- Arkusz Refundacje wynagrodzenia korzysta z takiego samego układu jak Szkolenia – faktury: kafelków podsumowania, siatki, filtrów pod nagłówkami oraz zapamiętywanych szerokości kolumn.
- Zapłacone transze zasilają podsumowanie arkusza refundacji. Terminy ich płatności są wyróżniane z użyciem tego samego ustawienia ostrzeżeń co w arkuszu faktur.

### 0.3.11

- Układ monitorowania przypisuje się do zadania przez menu kontekstowe. Dostępne są Faktury, Stypendia, Refundacje wynagrodzenia i Dotacje. Układy Stypendia i Dotacje mają na razie własne oznaczenia w szczegółach.
- Refundacje wynagrodzenia mają osobny arkusz umów. Dwuklik „Transze” rozwija pod umową sześć pozycji z możliwością dodania kolejnych. Kwoty, okresy i statusy zapisują się w SQLite i są uwzględniane w eksporcie Excel oraz PDF.
- Stopa wypadkowa 0,67% jest zatwierdzona dla urzędu na okres od 01.04.2026 do 31.03.2027. Kalkulatory wskazują z nazwy brakujące stawki, również przy planowaniu poza zatwierdzonym okresem.

### 0.3.10

- Pola kalkulatora stażu tworzą zwarte wiersze po otwarciu widoku i zmianie rozmiaru okna.
- Użytkownik podaje planowane godziny tygodniowo. Kalkulator stosuje zakres od 20 do 40 godzin, a dla uczestników z umiarkowanym lub znacznym stopniem niepełnosprawności od 20 do 35 godzin. Zachowano proporcjonalne obliczenia dla krótszego wymiaru.

### 0.3.9

- Ustabilizowano układ kalkulatora stażowego przy zmianie rozmiaru okna. Formularz, harmonogram i przycisk „Prawo do zasiłku” pozostają dostępne przy maksymalizacji oraz w mniejszym oknie.

### 0.3.8

- Plan stażu uwzględnia prawo do zasiłku podstawowego i podwyższonego dla grup o wspólnym okresie uprawnienia. Można wskazać datę zmiany stawki po 90 dniach.
- Stypendium za okres zbiegu uprawnień jest co najmniej równe zasiłkowi za ten sam okres. Podwyższenie uwzględnia się również w podstawie składek właściwej grupy.
- Brak potwierdzenia prawa do zasiłku, dat lub właściwej stawki oznacza koszt niepełny. Dostępne kwoty pozostają widoczne w kalkulatorze oraz raportach Excel i PDF.

### 0.3.7

- W planowaniu stypendiów dostępne są kalkulatory szkolenia i stażu. Z menu usunięto rozliczanie stypendium oraz bon na kształcenie.
- Kalkulator stażowy szacuje świadczenie dla grupy o stałym wymiarze tygodniowym, z normą 40 lub 35 godzin. Stosuje miesięczne stawki z centralnej bazy i pokazuje proporcję za niepełny miesiąc.
- Składki emerytalne, rentowe i wypadkowe zależą od wskazanej liczby ubezpieczonych. Aplikacja sygnalizuje brak zatwierdzonych stawek, a wynik stypendium wyświetla oddzielnie.
- Zapisane kalkulacje szkoleniowe i stażowe mają oddzielne listy. Kalkulację stażu można też wyeksportować do Excel i PDF.

### 0.3.6

- Do paczki dołączono sprawdzone stawki Ministerstwa, ustawy i ZUS. Są dostępne również w pustym profilu. Dane w bazie użytkownika mają pierwszeństwo, w tym szkice i historia.
- Składka wypadkowa 0,67% z tabeli ministerialnej wymaga potwierdzenia stopy właściwej dla urzędu. Źródło i podstawę każdej stawki można odczytać z podpowiedzi w tabeli.
- Przy przygotowaniu kolejnej paczki zweryfikuj źródła i okresy w pup_panel/official_stipend_rates.py. Aplikacja korzysta z dołączonych stawek offline.

### 0.3.5

- Uporządkowano tabelę stawek: wartości są tekstem w trybie przeglądania, jednostka jest osobną kolumną, a status edycji otwiera pojedynczy formularz.
- Formularz stawek pokazuje bezterminowość jako NULL, ma polskie przyciski i obsługuje daty do 31.12.2099; koniec nie może poprzedzać początku.
- Usunięto lokalne założenia stawek z kalkulatora. Prognozy korzystają wyłącznie z ostatnich zatwierdzonych wartości centralnych i są oznaczane jako szacunkowe.
- Poprawiono sumowanie godzin z jednego modelu danych, także po zmianie liczby miesięcy i ponownym otwarciu kalkulacji.
- Uporządkowano proporcje paneli, kompaktowe zestawienie stawek oraz edytory godzin i wiersz RAZEM.

### 0.3.4

- Przeliczanie planera odbywa się automatycznie po zmianie parametrów, dat i godzin; przycisk „Oblicz” wymusza ponowne przeliczenie.
- Każdy miesiąc liczony jest niezależnie. Brak stawek, godzin lub zatwierdzonej reguły dla miesiąca nie blokuje wyników pozostałych miesięcy.
- Brak danych ZUS nie blokuje sumy stypendiów. Składki pozostają nieobliczone bez zatwierdzonej reguły, a łączny koszt jest oznaczony jako niepełny.
- Raporty XLSX/PDF zawierają wyniki dostępnych miesięcy i konkretne komunikaty o brakach; kalkulator odświeża stawki po powrocie z ich edycji.
- Rozszerzono bazę stawek o odrębne identyfikatory i jednostki dla zasiłku po 90 dniach oraz miesięcznego progu godzin; ustawienia ostrzeżeń o wygasaniu są trwałe.
- Dodano terminy bezterminowe, daty końcowe edytowane kalendarzem, automatyczne archiwizowanie wygasłych zatwierdzonych stawek oraz bezpieczną kopię przed migracją schematu.
- Kalkulator liczy stypendium i każdą dostępną składkę oddzielnie, także dla grup z różną wysokością zasiłku; niepełne miesiące mają dzielnik 30 i oznaczenie szacunkowe.
- Harmonogram pokazuje okres i liczbę dni, 12 kolumn kosztów, automatyczną sumę godzin oraz podział kompletnych kosztów według lat.
- Dodano lokalne założenia przyszłych stawek do konkretnej kalkulacji, wersjonowanie zapisów bez nadpisywania poprzednich wyników oraz pełniejsze raporty kosztowe.

### 0.3.3

- Dodano statusy „Zatwierdzona”, „W edycji” i „Archiwalna” oraz odblokowywanie edycji wskaźników w wersji roboczej.
- Wersje robocze i importowane pozycje nie wpływają na kalkulatory; ostatnia zatwierdzona wartość pozostaje aktywna do czasu zatwierdzenia zmian.
- Ponowne zatwierdzenie waliduje wartość, jednostkę i okres, archiwizuje poprzednią wersję oraz zamyka jej otwarty okres przed przyszłą datą wejścia nowej wartości.
- Dodano pole „Jednostka”, oznaczanie wpisów wymagających weryfikacji oraz kontrolę podejrzanych przypisań kwot do procentów; import ze schowka i OCR zapisuje wersje robocze.
- Poprawiono edycję i walidację zakresów dat, w tym możliwość używania dat przeszłych/przyszłych oraz braku daty końcowej.
- Daty i znaczniki czasu są wyświetlane w formacie polskim; zachowano wewnętrzny format ISO w SQLite.
- Kalkulatory wybierają zatwierdzone wskaźniki według okresu i jednostki oraz ostrzegają, gdy poprawnej wartości brakuje lub wymaga ona weryfikacji.

### 0.3.2

- Dodano w menu „Sprawdź stypendium” kafelek „Stawki i wskaźniki” oraz osobny widok centralnej bazy.
- Centralna tabela pokazuje okres obowiązywania, czas aktualizacji i status; kolumny można zmieniać, a filtry wpisywać w wierszu bezpośrednio pod nagłówkami.
- Ręczne i wklejane aktualizacje wymagają potwierdzenia. Wartości historyczne pozostają w bazie; wcześniejszy otwarty okres kończy się dzień przed zatwierdzoną zmianą, a sprzeczne nakładające się okresy są odrzucane.
- Rozszerzono lokalną bazę SQLite o źródło, status zatwierdzenia i datę aktualizacji. Dotychczasowe wpisy zostały zachowane jako zatwierdzone.
- Dodano podgląd tekstu/HTML ze schowka oraz lokalne OCR obrazu z edytowalną tabelą weryfikacyjną; żadne dane nie są zapisywane przed zatwierdzeniem.
- Kafelek źródła pokazuje oficjalny adres i kopiuje go do schowka; aplikacja nie pobiera strony ani nie łączy się z internetem.
- Kalkulator planistyczny korzysta z centralnej bazy według okresu miesiąca. Dla nieznanych przyszłych stawek może użyć ostatniej zatwierdzonej wartości, wyraźnie oznaczając wynik jako szacunkowy.
- Wartości zasiłku pozostają w bazie jako grosze, a widok prezentuje kwoty i procenty osobno.

### 0.3.1

- Przywrócono proporcje tabel angażowania środków, ręczną zmianę szerokości kolumn oraz zapis ustawień; dodano przywracanie szerokości domyślnych.
- Zwiększono wysokość nagłówków i wiersza filtrów, poprawiono marginesy, kolory kontrolek i wyrównanie licznika pozycji.
- Harmonogram planera odświeża miesiące natychmiast po zmianie dat, zachowuje godziny w nadal obecnych miesiącach i pyta przed usunięciem godzin z wypadającego miesiąca.
- Nowe miesiące nie otrzymują domyślnie godzin; suma godzin aktualizuje się w wierszu RAZEM, a poprzednie wyniki są czyszczone po zmianie parametrów.
- Poprawiono układ pól parametrów, szerokości kolumn harmonogramu, wiersz RAZEM i ukryto systemową numerację wierszy.
- Rozszerzono testy przełomu lat, liczby miesięcy, zachowania godzin i anulowania skrócenia okresu.

### 0.3.0

- Wprowadzono wspólną ciemną paletę Midnight Blue i Fluent Dark w panelu, tabelach, polach edycyjnych, kalendarzach i przyciskach.
- Dodano lokalny planer stypendium szkoleniowego z kalendarzem, grupami uczestników, miesięcznym harmonogramem i podziałem podsumowania na lata budżetowe.
- Dodano historyczne stawki i wskaźniki w SQLite oraz zapis kalkulacji z migawką wykorzystanych stawek.
- Dodano eksport XLSX/PDF planera przez wspólny mechanizm raportowania.
- Algorytm wylicza świadczenie dla pełnych miesięcy według zatwierdzonych stawek i zasad art. 234 oraz zaokrąglenia art. 254; niepełne miesiące i składki ZUS pozostają oznaczone jako wymagające zatwierdzenia.
- Kalkulacja nie zapisuje ani nie aktualizuje zaangażowania w module „Angażowanie środków”.

### 0.2.14

- Skorygowano pozycję wiersza filtrów względem rzeczywistej geometrii nagłówka i obszaru tabeli; widok rezerwuje miejsce pod filtrem, więc nie zasłania Lp. 1.

### 0.2.13

- Przeniesiono korektę przewijania Lp. 1 na moment pokazania arkusza i powtórzono ją po zakończeniu układania widoku.

### 0.2.12

- Arkusz szczegółowy przewija się do pierwszego rekordu po otwarciu, aby Lp. 1 nie pozostawała poza widokiem.
- Licznik opisuje pozycje pasujące do filtrów, bez sugerowania, że wszystkie są w danej chwili w obszarze ekranu.
- Dodano menu kontekstowe wiersza z opcją „Usuń cały wiersz”; usunięcie wymaga potwierdzenia i przelicza podsumowania.

### 0.2.11

- Dodano nawigację modułu „Sprawdź stypendium” do osobnych widoków planowania i rozliczania oraz trzech form planowania; szczegółowe formularze i reguły naliczania pozostają poza zakresem.
- Ujednolicono podsumowania arkusza szczegółowego, zestawienia głównego i raportów na agregatach SQLite odczytywanych z rekordów zadania.
- Dodano licznik widocznych pozycji względem wszystkich rekordów oraz bezpieczne usuwanie zaznaczonych rekordów klawiszem Delete z potwierdzeniem.
- Ustalono, że w lokalnej ewidencji zadania Szkolenia – faktury w roku 2026 i źródle o ID 1 istnieje rekord o wartości 100,00 zł ze statusem „Zapłacono”. Nie znaleziono osieroconych rekordów. Dane zachowano.

### 0.2.10

- Dialog zapisu raportów XLSX i PDF otwiera się domyślnie na Pulpicie.
- Panel boczny dialogu zawiera skróty do Pulpitu, Dokumentów i Pobranych; nazwa raportu jest zaznaczona w katalogu docelowym.

### 0.2.9

- Zmieniono okno wyboru pliku na dialog Qt bez natywnego okna zapisu Windows.
- Raporty XLSX/PDF są generowane i sprawdzane w pliku tymczasowym, a dopiero później kopiowane do wybranej lokalizacji.
- Przywracana jest poprzednia zawartość pliku w razie błędu nadpisywania; komunikat błędu zachowuje szczegóły systemowe i pozwala ponowić wybór lokalizacji.
- Ujednolicono oraz sprawdzono zapis raportów ze wszystkich widoków, także wyników porównania.

### 0.2.8

- Uporządkowano pasek narzędzi widoków szczegółowych w kompaktowe, animowane kafelki z lokalnymi ikonami SVG.
- Uproszczono filtrowanie i zmniejszono wysokość nieruchomego wiersza filtrów.
- Ujednolicono eksport XLSX/PDF z testem zapisu, ponownym wyborem lokalizacji, kontrolą poprawności pliku i pamięcią ostatniego katalogu.

### 0.2.7

- Przeniesiono filtrowanie do nieruchomego wiersza pod nagłówkiem tabeli.
- Przywrócono ręczne rozmiary kolumn z zapisem ustawień użytkownika i poziomym przewijaniem.
- Poprawiono prezentację oraz zatwierdzanie planowanej daty zapłaty.

### 0.2.6

- Dodano niezależne filtry kolumnowe w arkuszu szkoleń oraz szybkie filtry statusu płatności.
- Dodano planowaną datę zapłaty, lokalne ustawienie ostrzeżeń i podświetlanie terminów.
- Raporty arkusza uwzględniają datę zapłaty i kolorystyczne ostrzeżenia; wcześniejsze rezerwacje pozostają w bazie.

### 0.2.5

- Dodano kopiowanie zadań i szczegółowych ewidencji do nowego źródła w wybranym roku.
- Zmieniono kolejność kolumn zestawienia i raportów.
- Umożliwiono zapis niepełnych danych OCR po potwierdzeniu, bez fikcyjnego uzupełniania pól.
- Poprawiono checkbox zbiorczy i eksport raportów z ponownym wyborem lokalizacji po błędzie zapisu.

### 0.2.4

- Dodano różnice względem limitu i odrębną datę aktualizacji wydatków z ewidencji. Dane księgowe zachowano w bazie.
- Przywrócono górne podsumowanie szczegółów i usunięto dolny wiersz podsumowania z widoku.
- Przeniesiono import i porównanie do widoków szczegółowych. OCR szkoleniowy wykorzystuje położenie tekstu, granice tabeli oraz typy pól.
- Raporty Excel i PDF pokazują lokalną datę i godzinę wygenerowania.




## Praca lokalna i wydania testowe

Repozytorium obejmuje cały katalog `Projekt` z `main.py` i pakietem `pup_panel`. Aplikacja działa offline. GitHub służy do wersjonowania kodu i pobierania paczek testowych.

### Uruchomienie lokalne

Z katalogu głównego uruchom `START.bat` dla profilu roboczego albo `START-TEST.bat` dla oddzielnego profilu testowego. Skrypty używają `.venv\Scripts\python.exe`, lokalnego środowiska `pup_panel\.venv\runtime`, a następnie `python` z konfiguracji Windows.

Jeśli pracujesz ze świeżym klonem, utwórz środowisko Python 3.13 x64:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\START-TEST.bat
```

Użyj fikcyjnej nazwy i kwoty w „Angażowaniu środków” → „Szkolenia – faktury”. Zamknij aplikację, uruchom ją ponownie w tym samym profilu i sprawdź zapisany wiersz. Profil roboczy używa `%LOCALAPPDATA%\PUP Panel\funds.sqlite3`. Profil testowy domyślnie używa `%LOCALAPPDATA%\PUP Panel\Test\funds.sqlite3` i `settings.ini`. Aby wskazać inny katalog testowy, uruchom program z ustawioną zmienną `PUP_PANEL_DATA_DIR` w danym procesie.

### Sprawdzenie i wysłanie zmiany

```powershell
git status --short
.\.venv\Scripts\python.exe -m unittest pup_panel.test_stipend_calculator test_financial_integrity -q
git diff
git add -p
git diff --cached --stat
git diff --cached
git commit -m "Opisz zmianę"
git pull --ff-only
git push
```

Nowy plik źródłowy dodawaj poleceniem `git add -- ścieżka/do/pliku` po sprawdzeniu jego treści. Bazy, raporty, zrzuty, eksporty i kopie zapasowe przechowuj lokalnie. Sprawdź również listę plików paczki przed opublikowaniem wydania.

### Paczka Windows

Do budowania wystarczy Python x64 na Windows, zależności projektu i `PyInstaller==6.22.3`. Przygotuj w katalogu `.venv/release-notices` oficjalne pliki [GPL-3.0.txt](https://www.gnu.org/licenses/gpl-3.0.txt), [LGPL-3.0.txt](https://www.gnu.org/licenses/lgpl-3.0.txt) oraz [PyWinRT-MIT.txt](https://github.com/pywinrt/pywinrt/blob/v3.2.1/LICENSE) zgodny z używanym PyWinRT.

```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller==6.22.3
.\.venv\Scripts\python.exe pup_panel\tools\build_release.py v0.3.5-test.1 --notices .venv\release-notices
```

Gotowy ZIP pojawi się w `pup_panel/dist`. Rozpakuj go do osobnego katalogu i sprawdź `PUP-Panel.exe` zgodnie z `INSTRUKCJA.md`. Po sprawdzeniu opublikuj ZIP jako *pre-release* w GitHub Releases. Tester uruchamia plik EXE z rozpakowanego folderu, który zawiera bibliotekę Pythona i wszystkie wymagane pliki.

Do przekazania odbiorcy zawsze wybierz plik PUP-Panel-…-Windows-x64.zip. Po rozpakowaniu wystarczy uruchomić PUP-Panel.exe. Dołączony folder _internal zawiera Pythona, PySide6 i pozostałe biblioteki. Zachowaj go obok EXE.

Na przygotowanym komputerze możesz zbudować kolejną paczkę z katalogu projektu. Wybierz wolny numer testu.

    .\pup_panel\tools\ZBUDUJ-PACZKE.bat v0.3.5-test.2

Na GitHubie otwórz Actions → Paczka testowa Windows → Run workflow i wpisz numer wydania. Po udanym przebiegu ZIP pojawi się w szkicu Releases. Pobierz go, sprawdź na Windows i opublikuj wydanie. Udostępnij link do wydania albo cały ZIP.
