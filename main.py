import sys
from PySide6.QtCore import Qt, QEasingCurve, QRectF, QVariantAnimation
from PySide6.QtGui import QPainter, QPen, QColor, QFont
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication, QWidget, QLabel, QPushButton, QVBoxLayout, QHBoxLayout, QGridLayout, QFrame, QStackedWidget, QGraphicsEffect, QMainWindow, QScrollArea
from pathlib import Path
from pup_panel.app_profile import test_directory
from pup_panel.funds import FundsPage
from pup_panel.modules import MODULES, STIPEND_TITLE
from pup_panel.stipend_calculator import StipendTrainingPlanner
from pup_panel.stipend_internship import StipendInternshipPlanner
from pup_panel.stipend_rates import StipendRatesPage
from pup_panel.stipend_schedule import STIPEND_LAYOUTS, TRAINING_LAYOUT
from pup_panel.ui_theme import stylesheet

class Icon(QWidget):
    def __init__(self, kind, color="#ffffff"):
        super().__init__()
        self.kind, self.color = kind, color
        icon_path = Path(__file__).parent / "pup_panel" / "assets" / "icons" / f"{kind}.svg"
        self.svg_renderer = QSvgRenderer(str(icon_path)) if icon_path.is_file() else None
        self.setFixedSize(112, 112)
        self.hover_progress = 0.0
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor(self.color), 3)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.translate(self.width() / 2, self.height() / 2)
        scale = 1.65 + 0.08 * self.hover_progress
        p.scale(scale, scale)
        p.translate(-28, -28)
        if self.svg_renderer is not None and self.svg_renderer.isValid():
            self.svg_renderer.render(p, QRectF(0, 0, 56, 56))
        elif self.kind == "wallet":
            p.drawRoundedRect(QRectF(3,10,49,36),5,5)
            p.drawRoundedRect(QRectF(34,22,18,14),3,3)
            p.drawPoint(40,29)
            p.drawLine(8,10,40,3)
        elif self.kind == "file":
            p.drawRoundedRect(QRectF(10,3,36,49),3,3)
            p.drawLine(17,15,38,15)
            p.drawLine(17,23,32,23)
            p.drawLine(19,36,26,43)
            p.drawLine(26,43,41,29)
        else:
            p.drawRoundedRect(QRectF(9,3,39,50),4,4)
            p.drawRect(QRectF(15,9,27,10))
            for y in (28,38,46):
                for x in (19,29,39):
                    p.drawPoint(x,y)

class Tile(QPushButton):
    def __init__(self, module):
        super().__init__()
        self.setAccessibleName(module.title)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(260, 220)
        self.setStyleSheet(f"""
            QPushButton {{background:{module.color};border:1px solid #29394D;border-radius:8px;text-align:left;}}
            QPushButton:hover {{background:#20334C;border:2px solid #3984DD;}}
            QPushButton:pressed {{background:#24466D;border:2px solid #3984DD;}}
            QPushButton:focus {{border:2px solid #3984DD;}}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(23, 12, 23, 20)
        self.icon = Icon(module.icon)
        layout.addStretch()
        layout.addWidget(self.icon, alignment=Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch()
        self.hover_animation = QVariantAnimation(self)
        self.hover_animation.setDuration(140)
        self.hover_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.hover_animation.valueChanged.connect(self.update_icon_scale)
        title = QLabel(module.title)
        title.setWordWrap(True)
        title.setStyleSheet("font-size:23px;font-weight:600;color:#E8EEF5;background:transparent;")
        sub = QLabel(module.subtitle)
        sub.setWordWrap(True)
        sub.setStyleSheet("font-size:13px;color:#9BAEC3;background:transparent;")
        for label in (title,sub):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            layout.addWidget(label)

    def update_icon_scale(self, progress):
        self.icon.hover_progress = progress
        self.icon.update()

    def animate_hover(self, target):
        self.hover_animation.stop()
        self.hover_animation.setStartValue(self.icon.hover_progress)
        self.hover_animation.setEndValue(target)
        self.hover_animation.start()

    def enterEvent(self, event):
        super().enterEvent(event)
        self.animate_hover(1.0)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.animate_hover(0.0)


class EmployeeTiles(QScrollArea):
    def __init__(self, tiles):
        super().__init__()
        self.tiles = tiles
        self.columns = 0
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setWidgetResizable(True)
        self.setStyleSheet("QScrollArea, QWidget#tileGrid {background:#10263d;}")
        content = QWidget(objectName="tileGrid")
        self.grid = QGridLayout(content)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.grid.setSpacing(14)
        self.setWidget(content)
        self.arrange_tiles()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.arrange_tiles()

    def arrange_tiles(self):
        spacing = self.grid.spacing()
        tile_width = self.tiles[0].width()
        capacity = (self.viewport().width() + spacing) // (tile_width + spacing)
        columns = min(4, max(1, capacity))
        if self.columns == columns:
            return
        self.columns = columns
        for index, tile in enumerate(self.tiles):
            self.grid.removeWidget(tile)
            row, column = divmod(index, columns)
            self.grid.addWidget(tile, row, column)

class PageTransition(QGraphicsEffect):
    def __init__(self, scale_page, parent):
        super().__init__(parent)
        self.progress = 0.0
        self.scale_page = scale_page

    def set_progress(self, progress):
        self.progress = progress
        self.update()

    def draw(self, painter):
        center = self.sourceBoundingRect().center()
        scale = 0.97 + 0.03 * self.progress if self.scale_page else 1.0
        painter.save()
        painter.setOpacity(0.25 + 0.75 * self.progress)
        painter.translate(center)
        painter.scale(scale, scale)
        painter.translate(-center)
        self.drawSource(painter)
        painter.restore()


class Panel(QMainWindow):
    def __init__(self):
        super().__init__()
        self.resize(1180,720)
        self.setMinimumSize(920, 600)
        title = "PUP Panel | Powiatowy Urząd Pracy w Policach"
        self.setWindowTitle(title + " | PROFIL TESTOWY" if test_directory() else title)
        self.setStyleSheet(stylesheet())
        root = QWidget(objectName="root")
        self.setCentralWidget(root)
        shell = QVBoxLayout(root)
        shell.setContentsMargins(44,30,44,22)
        top = QHBoxLayout()
        brand = QLabel("PUP  /  POLICE")
        brand.setStyleSheet("font-size:18px;font-weight:700;letter-spacing:2px;color:#a8cee8;")
        top.addWidget(brand)
        top.addStretch()
        status = QLabel("●  TRYB OFFLINE")
        status.setStyleSheet("color:#a1e5c4;font-size:13px;font-weight:600;")
        top.addWidget(status)
        shell.addLayout(top)
        shell.addSpacing(30)
        self.stack = QStackedWidget()
        shell.addWidget(self.stack,1)
        home = QWidget()
        lay = QVBoxLayout(home)
        lay.setContentsMargins(0,0,0,0)
        title = QLabel("Panel pracownika")
        title.setStyleSheet("font-size:42px;font-weight:300;")
        lay.addWidget(title)
        lead = QLabel("Powiatowy Urząd Pracy w Policach  •  Wybierz narzędzie")
        lead.setStyleSheet("font-size:17px;color:#a9bfd3;")
        lay.addWidget(lead)
        lay.addSpacing(26)
        tiles = [Tile(module) for module in MODULES]
        for index, tile in enumerate(tiles, 1):
            tile.clicked.connect(lambda checked=False, target=index: self.navigate(target))
        lay.addWidget(EmployeeTiles(tiles), 1)
        self.stack.addWidget(home)
        self.funds_detail = None
        module_indexes = {}
        for module in MODULES:
            page = QWidget()
            module_indexes[module.key] = self.stack.addWidget(page)
            content = QVBoxLayout(page)
            content.setContentsMargins(0,0,0,0)
            back = QPushButton("←  Panel pracownika")
            back.setCursor(Qt.CursorShape.PointingHandCursor)
            back.setStyleSheet("background:#192537;color:#E8EEF5;border:1px solid #29394D;border-radius:7px;padding:12px 20px;font-size:15px;")
            back.clicked.connect(lambda: self.navigate(0))
            content.addWidget(back,alignment=Qt.AlignmentFlag.AlignLeft)
            content.addSpacing(8 if module.key == "funds" else 26)
            header = QLabel(module.title)
            header.setStyleSheet("font-size:33px;font-weight:500;color:#E8EEF5;")
            content.addWidget(header)
            if module.key == "funds":
                self.funds_page = FundsPage()
                self.funds_page.detail_requested.connect(self.open_funds_detail)
                content.addWidget(self.funds_page, 1)
                continue
            if module.key == "stipend":
                self.stipend_index = module_indexes[module.key]
                content.addSpacing(18)
                content.addWidget(self.make_tile_grid_widget((
                    ("Planowanie stypendium", "Szacowanie kosztów i zabezpieczenie środków", "stipend_plan", "#7054A2"),
                    ("Stawki i wskaźniki", "Aktualizacja stawek i parametrów finansowych", "chart", "#7054A2"),
                )), 1)
                continue
            label = QLabel("Moduł w przygotowaniu. Funkcjonalność zostanie dodana w kolejnym etapie.")
            label.setWordWrap(True)
            label.setStyleSheet("font-size:17px;color:#9BAEC3;padding:20px;background:#151F2E;border:1px solid #29394D;border-radius:8px;")
            content.addWidget(label)
            content.addStretch()
        self.planning_index = self.stack.addWidget(self.make_tile_grid_page(
            "Planowanie stypendium", STIPEND_TITLE, self.stipend_index,
            (
                ("Stypendium za szkolenie", "Planowanie środków na szkolenie", "stipend_training"),
                ("Stypendium stażowe", "Planowanie środków na staż", "stipend_internship"),
            ),
        ))
        self.planning_destination_indexes = [
            self.stack.addWidget(StipendTrainingPlanner(back=lambda: self.navigate(self.planning_index))),
            self.stack.addWidget(StipendInternshipPlanner(back=lambda: self.navigate(self.planning_index))),
        ]
        self.stipend_rates_index = self.stack.addWidget(
            StipendRatesPage(back=lambda: self.navigate(self.stipend_index)))
        stipend_page = self.stack.widget(self.stipend_index)
        stipend_tiles = stipend_page.findChildren(Tile)
        stipend_tiles[0].clicked.connect(lambda: self.navigate(self.planning_index))
        stipend_tiles[1].clicked.connect(lambda: self.navigate(self.stipend_rates_index))
        planning_page = self.stack.widget(self.planning_index)
        for tile, index in zip(planning_page.findChildren(Tile), self.planning_destination_indexes):
            tile.clicked.connect(lambda checked=False, target=index: self.navigate(target))

        footer = QLabel("PUP Panel  •  v0.3.20     |     Prototyp lokalny — bez danych klientów")
        footer.setStyleSheet("font-size:12px;color:#93acbf;")
        shell.addWidget(footer)
        self.animation = QVariantAnimation(self)
        self.animation.setDuration(190)
        self.animation.setStartValue(0.0)
        self.animation.setEndValue(1.0)
        self.animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.animation.valueChanged.connect(self.update_transition)
        self.animation.finished.connect(self.clear_transition)

    def make_tile_grid_page(self, title, back_title, back_index, items):
        page = QWidget()
        content = QVBoxLayout(page)
        content.setContentsMargins(0, 0, 0, 0)
        back = QPushButton(f"←  {back_title}")
        back.setCursor(Qt.CursorShape.PointingHandCursor)
        back.setStyleSheet("background:#192537;color:#E8EEF5;border:1px solid #29394D;border-radius:7px;padding:12px 20px;font-size:15px;")
        back.clicked.connect(lambda checked=False, target=back_index: self.navigate(target))
        content.addWidget(back, alignment=Qt.AlignmentFlag.AlignLeft)
        content.addSpacing(8)
        header = QLabel(title)
        header.setStyleSheet("font-size:33px;font-weight:500;color:#E8EEF5;")
        content.addWidget(header)
        content.addSpacing(18)
        content.addWidget(self.make_tile_grid_widget(items), 1)
        return page

    def make_tile_grid_widget(self, items):
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet("QScrollArea, QWidget#tileGrid {background:#0B111C;}")
        tile_grid = QWidget(objectName="tileGrid")
        grid = QGridLayout(tile_grid)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        grid.setSpacing(14)
        for index, item in enumerate(items):
            tile_title, subtitle, icon = item[:3]
            color = item[3] if len(item) > 3 else "#192537"
            module = type("NavigationTile", (), {"title": tile_title, "subtitle": subtitle,
                                                  "color": color, "icon": icon})
            grid.addWidget(Tile(module), index // 3, index % 3)
        scroll.setWidget(tile_grid)
        return scroll

    def make_placeholder_page(self, title, back_title, back_index, message):
        page = QWidget()
        content = QVBoxLayout(page)
        content.setContentsMargins(0, 0, 0, 0)
        back = QPushButton(f"←  {back_title}")
        back.setCursor(Qt.CursorShape.PointingHandCursor)
        back.setStyleSheet("background:#192537;color:#E8EEF5;border:1px solid #29394D;border-radius:7px;padding:12px 20px;font-size:15px;")
        back.clicked.connect(lambda checked=False, target=back_index: self.navigate(target))
        content.addWidget(back, alignment=Qt.AlignmentFlag.AlignLeft)
        content.addSpacing(8)
        header = QLabel(title)
        header.setStyleSheet("font-size:33px;font-weight:500;color:#E8EEF5;")
        content.addWidget(header)
        info = QLabel(message)
        info.setWordWrap(True)
        info.setStyleSheet("font-size:17px;color:#9BAEC3;padding:20px;background:#151F2E;border:1px solid #29394D;border-radius:8px;")
        content.addWidget(info)
        content.addStretch()
        return page

    def clear_transition(self):
        self.stack.currentWidget().setGraphicsEffect(None)

    def update_transition(self, progress):
        effect = self.stack.currentWidget().graphicsEffect()
        if effect is not None:
            effect.set_progress(progress)

    def navigate(self, index):
        self.animation.stop()
        self.clear_transition()
        self.stack.setCurrentIndex(index)
        page = self.stack.currentWidget()
        if self.funds_page.parentWidget() is page:
            self.funds_page.activate()
        page.setGraphicsEffect(PageTransition(index != 0, page))
        self.animation.start()

    def open_funds_detail(self, detail):
        self.funds_detail = detail
        detail.return_requested.connect(self.close_funds_detail)
        if detail.monitor_layout in STIPEND_LAYOUTS:
            detail.sheet.calculator_requested.connect(self.open_stipend_engagement)
        self.navigate(self.stack.addWidget(detail))

    def open_stipend_engagement(self, agreement):
        detail = self.funds_detail

        def return_to_sheet():
            self.navigate(self.stack.indexOf(detail))
            self.stack.removeWidget(planner)
            planner.deleteLater()

        factory = StipendTrainingPlanner if detail.monitor_layout == TRAINING_LAYOUT else StipendInternshipPlanner
        planner = factory(
            back=return_to_sheet, agreement=agreement,
            engage=lambda inputs, amounts: detail.sheet.engage(agreement["id"], inputs, amounts),
        )
        self.navigate(self.stack.addWidget(planner))

    def close_funds_detail(self):
        detail = self.funds_detail
        funds_index = self.stack.indexOf(self.funds_page.parentWidget())
        self.navigate(funds_index)
        self.funds_page.restore_position()
        self.stack.removeWidget(detail)
        detail.deleteLater()
        self.funds_detail = None

    def keyPressEvent(self,event):
        if event.key() == Qt.Key.Key_Escape:
            current = self.stack.currentWidget()
            if isinstance(current, (StipendInternshipPlanner, StipendTrainingPlanner)) and current.agreement is not None:
                current.go_back()
            elif self.funds_detail is not None and current is self.funds_detail:
                self.close_funds_detail()
            else:
                self.navigate(0)
        else:
            super().keyPressEvent(event)

def main():
    app = QApplication(sys.argv)
    app.setFont(QFont("Segoe UI", 10))
    app.setStyleSheet(stylesheet())
    window = Panel()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
