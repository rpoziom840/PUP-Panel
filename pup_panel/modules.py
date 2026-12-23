from dataclasses import dataclass

@dataclass(frozen=True)
class Module:
    key: str
    title: str
    subtitle: str
    color: str
    icon: str

STIPEND_TITLE = "Wylicz stypendium"


MODULES = (
    Module("funds", "Angażowanie środków", "Planowanie i ewidencja", "#192537", "wallet"),
    Module("stipend", STIPEND_TITLE, "Planowanie kosztów", "#192537", "calculator"),
    Module("participants", "Monitoring uczestników", "W przygotowaniu", "#192537", "participants"),
    Module("job_offers", "Monitoring ofert pracy", "W przygotowaniu", "#192537", "job_offers"),
)
