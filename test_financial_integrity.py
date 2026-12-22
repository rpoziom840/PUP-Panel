import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")

from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QPushButton, QToolButton

from main import Panel, Tile
from pup_panel.funds_store import FundsStore
from pup_panel.training_sheet import PAID, TrainingSheet


class FinancialIntegrityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pup-panel-test-")
        self.store = FundsStore(Path(self.temp.name) / "fixture.sqlite3")
        tasks = self.store.tasks(2026, 1)
        self.task = next(row for row in tasks if row["template_number"] == 1)
        self.rows = self.store.apply_training_edits(self.task["id"], [
            (None, {"amount_grosze": 10_000, "paid": 1, "title": "Fikcyjne szkolenie A"}),
            (None, {"amount_grosze": 4_000_000, "paid": 0, "title": "Fikcyjne szkolenie B"}),
            (None, {"amount_grosze": 4_259, "paid": 0, "title": "Fikcyjne szkolenie C"}),
        ])

    def tearDown(self):
        self.temp.cleanup()

    def test_paid_100_zl_row_is_retained_and_filter_does_not_change_totals(self):
        sheet = TrainingSheet(self.task, self.store)
        self.assertEqual(len(sheet.model.rows), 3)
        self.assertEqual(sheet.model.task(0)["amount_grosze"], 10_000)
        self.assertEqual(sheet.model.task(0)["paid"], 1)
        self.assertEqual(self.store.training_totals(self.task["id"])["paid_grosze"], 10_000)

        sheet.apply_inline_filter(PAID, "Nie")
        self.assertEqual(sheet.proxy.rowCount(), 3)  # 2 unpaid rows plus the input row
        self.assertEqual(sheet.model.total_paid, 10_000)
        self.assertEqual(sheet.visible_count.text(), "Pozycje pasujące do filtrów: 2 z 3")
        summary = next(row for row in self.store.summary_rows(2026, 1) if row["id"] == self.task["id"])
        self.assertEqual(summary["engaged_grosze"], 4_014_259)
        self.assertEqual(summary["ledger_grosze"], 10_000)

        sheet.clear_filters()
        self.assertEqual(sheet.visible_count.text(), "Pozycje pasujące do filtrów: 3 z 3")
        self.assertEqual(sheet.proxy.mapToSource(sheet.proxy.index(0, 0)).row(), 0)

    def test_opening_sheet_scrolls_to_first_record(self):
        additions = [(None, {"amount_grosze": 1_000, "title": f"Test {i}"}) for i in range(25)]
        self.store.apply_training_edits(self.task["id"], additions)
        sheet = TrainingSheet(self.task, self.store)
        sheet.resize(1000, 500)
        sheet.show()
        sheet.table.verticalScrollBar().setValue(2)
        self.app.processEvents()
        QTest.qWait(260)
        self.assertGreater(sheet.table.verticalScrollBar().maximum(), 0)
        print("GEOM_BEFORE", sheet.table.viewport().geometry(), sheet.filter_bar.geometry())
        sheet.table.adjust_filter_viewport()
        print("GEOM_AFTER", sheet.table.viewport().geometry(), sheet.filter_bar.geometry())
        self.assertGreaterEqual(
            sheet.table.viewport().geometry().top(),
            sheet.filter_bar.geometry().bottom() + 1,
        )
        self.assertEqual(sheet.table.verticalScrollBar().value(), 0)
        first = sheet.proxy.index(0, 0)
        self.assertEqual(first.data(), 1)
        self.assertTrue(sheet.table.visualRect(first).isValid())
        sheet.close()

    def test_context_menu_deletes_the_clicked_record_after_confirmation(self):
        sheet = TrainingSheet(self.task, self.store)
        sheet.resize(1000, 500)
        sheet.show()
        self.app.processEvents()
        self.assertEqual(sheet.table.contextMenuPolicy(), Qt.ContextMenuPolicy.CustomContextMenu)

        def choose_delete():
            menu = QApplication.activePopupWidget()
            if menu is not None:
                menu.setActiveAction(menu.actions()[0])
                QTest.keyClick(menu, Qt.Key.Key_Enter)

        def confirm_delete():
            dialog = QApplication.activeModalWidget()
            if isinstance(dialog, QMessageBox):
                dialog.button(QMessageBox.StandardButton.Yes).click()

        QTimer.singleShot(0, choose_delete)
        QTimer.singleShot(80, confirm_delete)
        rect = sheet.table.visualRect(sheet.proxy.index(0, 0))
        sheet.open_row_menu(rect.center())
        self.app.processEvents()
        remaining_ids = {row["id"] for row in self.store.training_rows(self.task["id"])}
        self.assertNotIn(self.rows[0]["id"], remaining_ids)
        self.assertEqual(self.store.training_totals(self.task["id"])["paid_grosze"], 0)
        sheet.close()

    def test_paid_summary_updates_after_edit_and_delete(self):
        sheet = TrainingSheet(self.task, self.store)
        sheet.model.apply_cells({0: {PAID: "Nie"}})
        totals = self.store.training_totals(self.task["id"])
        self.assertEqual(totals["paid_grosze"], 0)
        main_row = next(row for row in self.store.summary_rows(2026, 1) if row["id"] == self.task["id"])
        self.assertEqual(main_row["ledger_grosze"], 0)

        sheet.model.apply_cells({0: {PAID: "Tak"}})
        deleted = self.store.delete_training_entries(self.task["id"], [self.rows[0]["id"]])
        self.assertEqual(len(deleted), 2)
        self.assertEqual(self.store.training_totals(self.task["id"])["paid_grosze"], 0)
        self.assertEqual(next(row for row in self.store.summary_rows(2026, 1)
                              if row["id"] == self.task["id"])["ledger_grosze"], 0)


class StipendNavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="pup-panel-navigation-")
        self.addCleanup(temp.cleanup)
        profile = patch.dict(os.environ, {"PUP_PANEL_DATA_DIR": temp.name})
        profile.start()
        self.addCleanup(profile.stop)

        bundled_rates = patch("pup_panel.stipend_calculator.OFFICIAL_STIPEND_RATES", ())
        bundled_rates.start()
        self.addCleanup(bundled_rates.stop)

    def test_stipend_routes_are_distinct_and_back_navigation_works(self):
        panel = Panel()
        employee_tiles = panel.stack.widget(0).findChildren(Tile)
        self.assertEqual(len(employee_tiles), 3)
        employee_tiles[2].click()
        self.assertEqual(panel.stack.currentIndex(), panel.stipend_index)

        hub = panel.stack.widget(panel.stipend_index)
        hub_tiles = hub.findChildren(Tile)
        self.assertEqual(len(hub_tiles), 3)
        hub_tiles[0].click()
        self.assertEqual(panel.stack.currentIndex(), panel.planning_index)
        hub_tiles[2].click()
        self.assertEqual(panel.stack.currentIndex(), panel.stipend_rates_index)
        panel.stipend_rates_page = panel.stack.widget(panel.stipend_rates_index)
        panel.stipend_rates_page.go_back()
        self.assertEqual(panel.stack.currentIndex(), panel.stipend_index)

        planning = panel.stack.widget(panel.planning_index)
        planning_tiles = planning.findChildren(Tile)
        self.assertEqual(len(planning_tiles), 3)
        for tile, index in zip(planning_tiles, panel.planning_destination_indexes):
            tile.click()
            self.assertEqual(panel.stack.currentIndex(), index)
            detail = panel.stack.currentWidget()
            expected_title = ("Planowanie stypendium szkoleniowego" if index == panel.planning_destination_indexes[0]
                              else tile.accessibleName())
            self.assertIn(expected_title, [label.text() for label in detail.findChildren(QLabel)])
            if index == panel.planning_destination_indexes[0]:
                detail.findChild(QToolButton).click()
            else:
                detail.findChildren(QPushButton)[0].click()
            self.assertEqual(panel.stack.currentIndex(), panel.planning_index)

        hub_tiles[1].click()
        self.assertEqual(panel.stack.currentIndex(), panel.settlement_index)
        panel.stack.widget(panel.settlement_index).findChildren(QPushButton)[0].click()
        self.assertEqual(panel.stack.currentIndex(), panel.stipend_index)


if __name__ == "__main__":
    unittest.main()
