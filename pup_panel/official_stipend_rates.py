"""Stawki z oficjalnych publikacji, dołączone do paczki działającej offline."""

from dataclasses import dataclass


MINISTRY_RATES_URL = "https://psz.praca.gov.pl/rynek-pracy/stawki-kwoty-wskazniki"
BENEFIT_NOTICE_URL = "https://eli.gov.pl/eli/MP/2026/268/ogl"
LABOUR_MARKET_ACT_URL = "https://eli.gov.pl/eli/DU/2025/620/ogl"
ZUS_RATES_URL = "https://www.zus.pl/baza-wiedzy/skladki-wskazniki-odsetki/skladki/stopy-procentowe-skladek-na-ubezpieczenia-spoleczne"
VERIFIED_ON = "2026-12-23"


@dataclass(frozen=True)
class OfficialStipendRate:
    key: str
    value: str
    valid_from: str
    valid_to: str | None
    source: str
    legal_basis: str
    requires_review: bool = False


VALUATION_FROM = "2026-06-01"
VALUATION_TO = "2027-05-31"
ACT_FROM = "2025-06-01"
BENEFIT_NOTICE = "M.P. z 2026 r. poz. 268"
TRAINING_ARTICLE = "Art. 234 ust. 2 ustawy o rynku pracy i służbach zatrudnienia (Dz.U. z 2025 r. poz. 620)"
INTERNSHIP_ARTICLE = "Art. 235 ust. 2 ustawy o rynku pracy i służbach zatrudnienia (Dz.U. z 2025 r. poz. 620)"
INSURANCE_ARTICLE = "Art. 22 ust. 1 pkt 1 i 2 ustawy o systemie ubezpieczeń społecznych"
PREVIOUS_ACCIDENT_NOTE = "Wartość z zestawienia ministerialnego. Potwierdź stopę właściwą dla urzędu na dany rok składkowy."
OFFICE_ACCIDENT_RATE = OfficialStipendRate(
    "accident_percent", "0.67", "2026-04-01", "2027-03-31", MINISTRY_RATES_URL,
    "Stopa składki wypadkowej potwierdzona dla Powiatowego Urzędu Pracy w Policach.",
)


# Kwoty z waloryzacji mają w paczce zakres do następnego terminu waloryzacji
# z art. 228 ust. 1. Dalsza prognoza jest w kalkulatorze oznaczana jako szacunek.
OFFICIAL_STIPEND_RATES = (
    OfficialStipendRate("benefit_grosze", "1783.90", VALUATION_FROM, VALUATION_TO,
                        BENEFIT_NOTICE_URL, BENEFIT_NOTICE),
    OfficialStipendRate("benefit_after_90_grosze", "1400.90", VALUATION_FROM, VALUATION_TO,
                        BENEFIT_NOTICE_URL, BENEFIT_NOTICE),
    OfficialStipendRate("benefit_increased_grosze", "2140.70", VALUATION_FROM, VALUATION_TO,
                        MINISTRY_RATES_URL, "Art. 224 ust. 2 ustawy o rynku pracy i służbach zatrudnienia"),
    OfficialStipendRate("benefit_increased_after_90_grosze", "1681.10", VALUATION_FROM, VALUATION_TO,
                        MINISTRY_RATES_URL, "Art. 224 ust. 2 ustawy o rynku pracy i służbach zatrudnienia"),
    OfficialStipendRate("training_amount_grosze", "2140.70", VALUATION_FROM, VALUATION_TO,
                        MINISTRY_RATES_URL, TRAINING_ARTICLE),
    OfficialStipendRate("internship_amount_grosze", "2854.30", VALUATION_FROM, VALUATION_TO,
                        MINISTRY_RATES_URL, INTERNSHIP_ARTICLE),
    OfficialStipendRate("training_percent", "120", ACT_FROM, None, MINISTRY_RATES_URL, TRAINING_ARTICLE),
    OfficialStipendRate("training_min_percent", "20", ACT_FROM, None, LABOUR_MARKET_ACT_URL,
                        "Art. 234 ust. 8 ustawy o rynku pracy i służbach zatrudnienia (Dz.U. z 2025 r. poz. 620)"),
    OfficialStipendRate("training_min_hours", "150", ACT_FROM, None, LABOUR_MARKET_ACT_URL, TRAINING_ARTICLE),
    OfficialStipendRate("internship_percent", "160", ACT_FROM, None, MINISTRY_RATES_URL, INTERNSHIP_ARTICLE),
    OfficialStipendRate("pension_percent", "19.52", ACT_FROM, None, ZUS_RATES_URL, INSURANCE_ARTICLE),
    OfficialStipendRate("disability_percent", "8.00", ACT_FROM, None, ZUS_RATES_URL, INSURANCE_ARTICLE),
    OFFICE_ACCIDENT_RATE,
)
