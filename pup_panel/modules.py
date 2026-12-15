from dataclasses import dataclass

@dataclass(frozen=True)
class Module:
    key: str
    title: str
    subtitle: str
    color: str
    icon: str

MODULES = (
    Module("funds", "Angażowanie środków", "Planowanie i ewidencja", "#192537", "wallet"),
    Module("application", "Sprawdź wniosek", "Weryfikacja dokumentacji", "#192537", "file"),
    Module("stipend", "Sprawdź stypendium", "Weryfikacja naliczeń", "#192537", "calculator"),
)
