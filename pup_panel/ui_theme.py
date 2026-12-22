"""Wspólna paleta i komponenty Midnight Blue dla widoków PUP Panel."""

from pathlib import Path

PALETTE = {
    "background": "#0B111C", "panel": "#151F2E", "tile": "#192537",
    "border": "#29394D", "accent": "#3984DD", "text": "#E8EEF5",
    "muted": "#9BAEC3", "positive": "#68D5A5", "warning": "#F0B467",
    "error": "#E57373",
}


def stylesheet():
    p = PALETTE
    icon_root = Path(__file__).parent / "assets" / "icons"
    down_arrow = (icon_root / "chevron-down.svg").as_posix()
    up_arrow = (icon_root / "chevron-up.svg").as_posix()
    return f"""
        QWidget {{ color:{p['text']}; font-family:'Segoe UI'; }}
        QMainWindow, QWidget#root, QWidget#tileGrid, QWidget#internshipContent,
        QWidget#stipendInternshipPlanner, QDialog#internshipBenefitsDialog, QScrollArea {{ background:{p['background']}; }}
        QLabel#pageTitle {{ font-size:29px; font-weight:650; }}
        QLabel#pageSubtitle, QLabel#mutedText {{ color:{p['muted']}; }}
        QWidget[panel="true"], QWidget#trainingSummary, QWidget#costCard {{
            background:{p['panel']}; border:1px solid {p['border']}; border-radius:8px;
        }}
        QLabel#sectionTitle {{ font-size:17px; font-weight:650; padding-bottom:7px;
            border-bottom:1px solid {p['border']}; }}
        QLabel#costValue {{ font-size:17px; font-weight:700; }}
        QWidget#costCard[emphasis="true"] {{ background:#173456; border-color:{p['accent']}; }}
        QPushButton, QToolButton {{ background:{p['tile']}; color:{p['text']};
            border:1px solid {p['border']}; border-radius:6px; padding:7px 12px; }}
        QPushButton:hover, QToolButton:hover {{ background:#20334C; border-color:{p['accent']}; }}
        QPushButton:pressed, QToolButton:pressed {{ background:#24466D; border-color:{p['accent']}; }}
        QPushButton:focus, QToolButton:focus {{ border:2px solid {p['accent']}; }}
        QPushButton#primaryAction {{ background:{p['accent']}; border-color:{p['accent']}; font-weight:650; }}
        QPushButton#primaryAction:hover {{ background:#4A96EC; }}
        QPushButton#secondaryAction {{ font-weight:600; }}
        QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit {{ background:#111A28; color:{p['text']};
            border:1px solid #40556F; border-radius:5px; padding:5px 8px; min-height:23px; }}
        QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QDateEdit:focus {{ border-color:{p['accent']}; }}
        QSpinBox, QDoubleSpinBox, QDateEdit {{ padding-right:25px; }}
        QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button,
        QDateEdit::drop-down, QComboBox::drop-down {{
            subcontrol-origin:border; subcontrol-position:right; width:22px;
            background:#192537; border-left:1px solid #29394D; }}
        QSpinBox::up-button, QDoubleSpinBox::up-button {{ subcontrol-position:right top; height:13px; }}
        QSpinBox::down-button, QDoubleSpinBox::down-button {{ subcontrol-position:right bottom; height:13px; }}
        QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image:url("{up_arrow}"); width:10px; height:10px; }}
        QSpinBox::down-arrow, QDoubleSpinBox::down-arrow, QDateEdit::down-arrow, QComboBox::down-arrow {{
            image:url("{down_arrow}"); width:10px; height:10px; }}
        QSpinBox::up-button:hover, QSpinBox::down-button:hover, QDoubleSpinBox::up-button:hover, QDoubleSpinBox::down-button:hover, QDateEdit::drop-down:hover,
        QComboBox::drop-down:hover {{ background:#20334C; }}
        QComboBox QAbstractItemView {{ background:{p['panel']}; color:{p['text']};
            selection-background-color:{p['accent']}; }}
        QCalendarWidget QWidget {{ background:{p['panel']}; color:{p['text']}; }}
        QCalendarWidget QToolButton {{ background:{p['tile']}; }}
        QCheckBox {{ spacing:7px; }} QCheckBox::indicator {{ width:16px; height:16px;
            border:1px solid #687E96; border-radius:3px; background:#101A29; }}
        QCheckBox::indicator:checked {{ background:{p['accent']}; border-color:{p['accent']}; }}
        QTableView, QTableWidget {{ background:{p['panel']}; alternate-background-color:#182536;
            color:{p['text']}; gridline-color:{p['border']}; border:1px solid {p['border']};
            selection-background-color:#27476B; selection-color:{p['text']}; }}
        QTableCornerButton::section {{ background:{p['panel']}; border:0; border-right:1px solid {p['border']};
            border-bottom:1px solid {p['border']}; }}
        QTableView::item:selected, QTableWidget::item:selected {{ background:#27476B; }}
        QHeaderView {{ background:{p['panel']}; }}
        QHeaderView::section {{ background:{p['tile']}; color:{p['text']}; border:0;
            border-right:1px solid {p['border']}; border-bottom:1px solid {p['border']};
            padding:6px; font-weight:600; }}
        QScrollBar:vertical {{ background:{p['background']}; border:none; width:12px; }}
        QScrollBar:horizontal {{ background:{p['background']}; border:none; height:12px; }}
        QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{ background:#40556F; border-radius:4px; min-width:30px; min-height:18px; }}
        QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {{ background:#587493; }}
        QToolButton#toolbarTile {{ min-width:74px; min-height:62px; font-size:11px; }}
    """
