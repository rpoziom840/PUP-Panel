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


    def test_refund_layout_tranches_persist_and_keep_original_invoices(self):
        from pup_panel.funds import FundsDetail
        from pup_panel.funds_store import monitor_layout
        from pup_panel.refund_sheet import RefundSheet, TrancheEditor, TranchesButton
        from pup_panel.report_export import verify_report, write_report

        task_id = self.task['id']
        rows = self.store.apply_edits(2026, 1, [(task_id, {'monitor_layout': 'refunds'})])
        task = next(row for row in rows if row['id'] == task_id)
        self.assertEqual(monitor_layout(task), 'refunds')
        self.assertEqual(task['ledger_grosze'], 0)
        detail = FundsDetail(task, 'Fikcyjne źródło', self.store, lambda *_: None)
        self.addCleanup(detail.close)
        sheet = detail.sheet
        self.assertIsInstance(sheet, RefundSheet)
        blank = sheet.table.topLevelItem(0)
        blank.setText(1, 'R/TEST/1')
        blank.setText(2, '2 000,00')
        blank.setText(4, '01.12.2026')
        blank.setText(6, 'Fikcyjny beneficjent')
        blank.setText(7, 'Fikcyjny uczestnik')
        button = sheet.table.itemWidget(blank, 8)
        self.assertIsInstance(button, TranchesButton)
        QTest.mouseDClick(button, Qt.MouseButton.LeftButton)
        self.assertTrue(blank.isExpanded())
        editor = sheet.table.itemWidget(blank.child(0), 0)
        self.assertIsInstance(editor, TrancheEditor)
        self.assertEqual(editor.table.rowCount(), 6)
        editor.table.item(0, 0).setText('12.2026')
        editor.table.item(0, 1).setText('1 234,56')
        self.assertEqual(editor.table.item(0, 2).text(), '20.01.2027')
        self.assertEqual(editor.table.item(0, 5).text(), '09.02.2027')
        editor.table.item(0, 3).setText('10.01.2027')
        self.assertEqual(editor.table.item(0, 5).text(), '30.01.2027')
        self.assertEqual(editor.table.item(0, 6).checkState(), Qt.CheckState.Checked)
        editor.table.item(0, 4).setText('21.01.2027')
        self.assertEqual(editor.table.item(0, 5).text(), '10.02.2027')
        self.assertEqual(editor.table.item(0, 7).checkState(), Qt.CheckState.Checked)
        editor.table.item(0, 8).setCheckState(Qt.CheckState.Checked)
        next(button for button in editor.findChildren(QPushButton) if button.text() == 'Dodaj transzę').click()
        editor.table.item(6, 0).setText('05.2027')
        editor.table.item(6, 1).setText('200,00')
        self.assertEqual(editor.table.rowCount(), 7)
        self.assertIn('1 234,56', sheet.figures[2].text().replace('\xa0', ' '))
        editor_filter = sheet.filter_header.filter_widgets[3][1]
        editor_filter.setText('inna nazwa')
        self.assertTrue(blank.isHidden())
        self.assertTrue(sheet.visible_count.text().endswith('0 z 1'))
        self.assertIn('1 234,56', sheet.figures[2].text().replace('\xa0', ' '))
        sheet.clear_filters()
        self.assertFalse(blank.isHidden())
        self.assertTrue(blank.isExpanded())
        self.assertTrue(sheet.visible_count.text().endswith('1 z 1'))
        original_width = sheet.table.columnWidth(3)
        sheet.table.setColumnWidth(3, original_width + 40)
        self.assertEqual(sheet.filter_header.filter_widgets[3][0].width(), original_width + 40)
        sheet.reset_widths()
        self.assertEqual(sheet.table.columnWidth(3), original_width)
        reopened_store = FundsStore(self.store.path)
        agreement, = reopened_store.refund_rows(task_id)
        first, seventh = agreement['tranches'][0], agreement['tranches'][-1]
        self.assertEqual(agreement['amount_grosze'], 1200000)
        self.assertEqual((first['position'], first['paid_amount_grosze'], first['correction_on']), (1, 123456, '2027-01-21'))
        self.assertEqual((first['submitted'], first['corrected'], first['paid']), (1, 1, 1))
        self.assertEqual((seventh['position'], seventh['refund_month']), (7, '2027-05'))
        for extension in ('xlsx', 'pdf'):
            path = Path(self.temp.name) / f'refund.{extension}'
            write_report(path, detail.report(), extension)
            verify_report(path, extension)
        clone_id = reopened_store.add_source('Drugie fikcyjne źródło')
        reopened_store.clone_year_tasks(2026, 1, clone_id)
        cloned = next(row for row in reopened_store.tasks(2026, clone_id) if row['name'] == self.task['name'])
        self.assertEqual(monitor_layout(cloned), 'refunds')
        self.assertEqual(len(reopened_store.refund_rows(cloned['id'])[0]['tranches']), 7)
        restored = reopened_store.apply_edits(2026, 1, [(task_id, {'monitor_layout': 'invoices'})])
        self.assertEqual(next(row for row in restored if row['id'] == task_id)['ledger_grosze'], 10000)
        self.assertEqual(len(reopened_store.refund_rows(task_id)), 1)


    def test_refund_schedule_uses_contract_rate_and_prorates_boundaries(self):
        from pup_panel.refund_schedule import planned_refund_tranches

        full = planned_refund_tranches(430000, '2027-01-01', 6)
        self.assertEqual([row['amount_grosze'] for row in full], [430000] * 6)
        partial = planned_refund_tranches(430000, '2027-01-16', 6)
        self.assertEqual((partial[0]['refund_month'], partial[0]['amount_grosze']), ('2027-01', 215000))
        self.assertEqual((partial[-1]['refund_month'], partial[-1]['amount_grosze']), ('2027-07', 215000))
        self.assertEqual([row['amount_grosze'] for row in partial[1:-1]], [430000] * 5)
        self.assertEqual(partial[-1]['period_end'], '2027-07-15')
        with self.assertRaises(ValueError):
            planned_refund_tranches(430000, '2027-01-01', 2)
        with self.assertRaisesRegex(ValueError, '4806'):
            planned_refund_tranches(490000, '2026-12-01', 3)
        self.assertEqual(len(planned_refund_tranches(490000, '2027-01-01', 3)), 3)

    def test_refund_schedule_rebalances_legacy_automatic_amounts_and_preserves_payments(self):
        task_id = self.task['id']
        self.store.apply_edits(2026, 1, [(task_id, {'monitor_layout': 'refunds'})])
        agreement_id, = self.store.apply_refund_edits(task_id, [(None, {'monthly_rate_grosze': 430000,
                                                                     'starts_on': '2026-12-02', 'refund_months': 6})])
        with self.store.transaction() as db:
            db.execute('UPDATE refund_tranches SET amount_grosze=430000, paid=1 WHERE agreement_id=? AND position=1', (agreement_id,))
            db.execute('ALTER TABLE refund_tranches DROP COLUMN paid_amount_grosze')
            db.execute('ALTER TABLE refund_tranches DROP COLUMN correction_on')
        migrated = FundsStore(self.store.path).refund_rows(task_id)[0]
        tranche = migrated['tranches'][0]
        self.assertEqual((tranche['amount_grosze'], tranche['paid_amount_grosze'], tranche['paid']), (415667, 430000, 1))
        self.assertEqual(sum(row['amount_grosze'] for row in migrated['tranches']), 2580000)

    def test_correction_updates_payment_warning_for_tranche_and_collapsed_agreement(self):
        from datetime import date
        from pup_panel.refund_sheet import RefundSheet, TRANCHE_GRID_FIELDS, TRANCHES_COLUMN

        task_id = self.task['id']
        tasks = self.store.apply_edits(2026, 1, [(task_id, {'monitor_layout': 'refunds'})])
        task = next(row for row in tasks if row['id'] == task_id)
        agreement_id, = self.store.apply_refund_edits(task_id, [(None, {'monthly_rate_grosze': 430000,
                                                                     'starts_on': '2027-02-01', 'refund_months': 3})])
        self.store.save_refund_tranche(task_id, agreement_id, 1, {'submitted_on': '2027-03-12'})
        with patch('pup_panel.training_sheet.date', wraps=date) as clock:
            clock.today.return_value = date(2027, 4, 19)
            sheet = RefundSheet(task, self.store)
            self.addCleanup(sheet.close)
            row = sheet.table.topLevelItem(0)
            self.assertFalse(row.isExpanded())
            self.assertEqual(row.background(0).color().name(), '#58383d')
            QTest.mouseDClick(sheet.table.itemWidget(row, TRANCHES_COLUMN), Qt.MouseButton.LeftButton)
            pane = sheet.table.itemWidget(row.child(0), 0)
            pane.table.item(0, TRANCHE_GRID_FIELDS.index('correction_on')).setText('01.04.2027')
            self.assertEqual(pane.table.item(0, TRANCHE_GRID_FIELDS.index('planned_payment_date')).text(), '21.04.2027')
            self.assertEqual(pane.table.item(0, 0).background().color().name(), '#59472d')
            self.assertEqual(row.background(0).color().name(), '#59472d')
            pane.table.item(0, TRANCHE_GRID_FIELDS.index('paid')).setCheckState(Qt.CheckState.Checked)
            self.assertEqual(pane.table.item(0, 0).background().style(), Qt.BrushStyle.NoBrush)
            self.assertEqual(row.background(0).style(), Qt.BrushStyle.NoBrush)
        self.assertEqual(self.store.refund_rows(task_id)[0]['tranches'][0]['correction_on'], '2027-04-01')


    def test_refund_period_change_and_migration_separate_history_from_current_plan(self):
        from pup_panel.refund_schedule import split_refund_tranches
        from pup_panel.refund_sheet import RefundSheet, TRANCHES_COLUMN

        task_id = self.task["id"]
        tasks = self.store.apply_edits(2026, 1, [(task_id, {"monitor_layout": "refunds"})])
        task = next(row for row in tasks if row["id"] == task_id)
        agreement_id, = self.store.apply_refund_edits(task_id, [(None, {
            "monthly_rate_grosze": 430000, "starts_on": "2026-10-20", "refund_months": 6,
        })])
        self.store.save_refund_tranche(task_id, agreement_id, 1, {"submitted_on": "2026-11-18"})
        self.store.save_refund_tranche(task_id, agreement_id, 2, {"correction_on": "2026-12-22"})
        self.store.save_refund_tranche(task_id, agreement_id, 3, {"submitted_on": "2027-01-20", "paid": 1})
        self.store.apply_refund_edits(task_id, [(agreement_id, {"starts_on": "2026-12-15"})])
        agreement, = self.store.refund_rows(task_id)
        active, history = split_refund_tranches(agreement)
        self.assertEqual(active[0]["amount_grosze"], 229333)
        self.assertEqual(len(history), 2)

        # The previous version sometimes left the first paid month at the full
        # rate and marked it as manually edited, retaining its original period end.
        with self.store.transaction() as db:
            db.execute("UPDATE refund_tranches SET generated=0, amount_grosze=430000 "
                       "WHERE agreement_id=? AND refund_month='2026-12'", (agreement_id,))
            db.execute("DELETE FROM app_settings WHERE key='refund_schedule_reconciled_0_3_16'")
        reopened = FundsStore(self.store.path)
        agreement, = reopened.refund_rows(task_id)
        active, history = split_refund_tranches(agreement)
        self.assertEqual([(row["refund_month"], row["amount_grosze"]) for row in active],
                         [("2026-12", 229333), *((f"2027-{month:02d}", 430000) for month in range(1, 6)),
                          ("2027-06", 200667)])
        self.assertEqual(sum(row["amount_grosze"] for row in active), 2580000)
        self.assertEqual((active[0]["paid_amount_grosze"], active[0]["submitted_on"]), (430000, "2027-01-20"))
        self.assertEqual([(row["refund_month"], row["submitted_on"], row["correction_on"]) for row in history],
                         [("2026-10", "2026-11-18", None), ("2026-11", None, "2026-12-22")])

        sheet = RefundSheet(task, reopened)
        self.addCleanup(sheet.close)
        item = sheet.table.topLevelItem(0)
        QTest.mouseDClick(sheet.table.itemWidget(item, TRANCHES_COLUMN), Qt.MouseButton.LeftButton)
        editor = sheet.table.itemWidget(item.child(0), 0)
        self.assertEqual(editor.table.rowCount(), 7)
        self.assertEqual(editor.table.item(0, 0).text(), "12.2026")
        self.assertEqual(editor.table.item(0, 1).text().replace("\xa0", " "), "2 293,33")
        self.assertEqual(editor.history_button.text(), "Pozycje poza okresem (2)")
        self.assertNotIn("Plan transz różni się", sheet.plan_note.text())

    def test_refund_receipt_checkboxes_require_and_follow_dates(self):
        from pup_panel.refund_sheet import RefundSheet, TRANCHES_COLUMN, TRANCHE_GRID_FIELDS
        from pup_panel.training_sheet import DatePicker

        task_id = self.task["id"]
        tasks = self.store.apply_edits(2026, 1, [(task_id, {"monitor_layout": "refunds"})])
        task = next(row for row in tasks if row["id"] == task_id)
        agreement_id, = self.store.apply_refund_edits(task_id, [(None, {
            "monthly_rate_grosze": 430000, "starts_on": "2027-01-01", "refund_months": 3,
        })])
        for flag in ("submitted", "corrected"):
            with self.assertRaisesRegex(ValueError, "Wpisz datę"):
                self.store.save_refund_tranche(task_id, agreement_id, 1, {flag: 1})
        sheet = RefundSheet(task, self.store)
        self.addCleanup(sheet.close)
        item = sheet.table.topLevelItem(0)
        QTest.mouseDClick(sheet.table.itemWidget(item, TRANCHES_COLUMN), Qt.MouseButton.LeftButton)
        table = sheet.table.itemWidget(item.child(0), 0).table

        def cell(field):
            return table.item(0, TRANCHE_GRID_FIELDS.index(field))

        checked, unchecked = Qt.CheckState.Checked, Qt.CheckState.Unchecked
        opened = []

        def respond(value):
            dialog = self.app.activeModalWidget()
            opened.append(isinstance(dialog, DatePicker))
            if dialog is not None:
                if value and isinstance(dialog, DatePicker):
                    dialog.editor.setText(value)
                    dialog.accept()
                else:
                    dialog.reject()

        QTimer.singleShot(0, lambda: respond(None))
        cell("submitted").setCheckState(checked)
        self.assertEqual(cell("submitted").checkState(), unchecked)
        self.assertEqual(cell("submitted_on").text(), "")

        QTimer.singleShot(0, lambda: respond("10.02.2027"))
        cell("submitted").setCheckState(checked)
        self.assertEqual(cell("submitted_on").text(), "10.02.2027")
        self.assertEqual(cell("submitted").checkState(), checked)
        self.assertEqual(cell("planned_payment_date").text(), "02.03.2027")

        QTimer.singleShot(0, lambda: respond("12.02.2027"))
        cell("corrected").setCheckState(checked)
        self.assertEqual(cell("correction_on").text(), "12.02.2027")
        self.assertEqual(cell("planned_payment_date").text(), "04.03.2027")
        self.assertEqual(opened, [True, True, True])
        cell("correction_on").setText("")
        self.assertEqual(cell("corrected").checkState(), unchecked)
        self.assertEqual(cell("planned_payment_date").text(), "02.03.2027")
        cell("correction_on").setText("13.02.2027")
        self.assertEqual(cell("corrected").checkState(), checked)
        self.assertEqual(cell("planned_payment_date").text(), "05.03.2027")
        saved = FundsStore(self.store.path).refund_rows(task_id)[0]["tranches"][0]
        self.assertEqual((saved["submitted"], saved["corrected"], saved["submitted_on"], saved["correction_on"]),
                         (1, 1, "2027-02-10", "2027-02-13"))


    def test_refund_summary_displays_contract_actual_paid_amount_and_next_year(self):
        from pup_panel.funds import FundsPage
        from pup_panel.funds_grid import ENGAGED, ENGAGED_GAP, EXPENSE_GAP, LEDGER, NEXT_YEAR, UPDATED
        from pup_panel.refund_sheet import TRANCHES_COLUMN, TRANCHE_GRID_FIELDS

        task_id = self.task["id"]
        self.store.apply_edits(2026, 1, [(task_id, {"monitor_layout": "refunds", "limit_grosze": 3000000})])
        agreement_id, = self.store.apply_refund_edits(task_id, [(None, {
            "monthly_rate_grosze": 430000, "starts_on": "2026-12-15", "refund_months": 6,
        })])
        page = FundsPage(path=self.store.path)
        self.addCleanup(page.close)
        page.year.setValue(2026)
        page.activate()
        index = next(page.proxy.index(i, 0) for i in range(len(page.model.rows))
                     if page.task_at(page.proxy.index(i, 0))["id"] == task_id)
        details = []
        page.detail_requested.connect(details.append)
        page.open_task(index)
        detail, = details
        self.addCleanup(detail.close)
        item = detail.sheet.table.topLevelItem(0)
        QTest.mouseDClick(detail.sheet.table.itemWidget(item, TRANCHES_COLUMN), Qt.MouseButton.LeftButton)
        pane = detail.sheet.table.itemWidget(item.child(0), 0)
        pane.table.item(0, TRANCHE_GRID_FIELDS.index("paid")).setCheckState(Qt.CheckState.Checked)
        row = page.task_at(index)
        self.assertEqual(self.store.refund_rows(task_id)[0]["id"], agreement_id)
        self.assertEqual([page.model.row_value(row, column) for column in
                          (ENGAGED, ENGAGED_GAP, LEDGER, EXPENSE_GAP, NEXT_YEAR)],
                         [2580000, 420000, 229333, 2770667, 2350667])
        self.assertIsNotNone(page.model.row_value(row, UPDATED))
        self.assertEqual(page.model.totals[ENGAGED], 2580000)

    def test_stipend_sheet_calculator_round_trip_and_monthly_payment_monitoring(self):
        from datetime import date
        from pup_panel.funds_grid import ENGAGED, LEDGER, NEXT_YEAR
        from pup_panel.report_export import verify_report, write_report
        from pup_panel.stipend_calculator import StipendStore
        from pup_panel.stipend_internship import StipendInternshipPlanner
        from pup_panel.stipend_sheet import LISTS_COLUMN

        values = {"benefit_grosze": {"value": "200000"}, "internship_percent": {"value": "160"}}
        with patch.dict(os.environ, {"PUP_PANEL_DATA_DIR": self.temp.name}), \
                patch.object(StipendStore, "rates_for", return_value=values), \
                patch("pup_panel.training_sheet.date", wraps=date) as clock:
            clock.today.return_value = date(2027, 2, 18)
            window = Panel()
            self.addCleanup(window.close)
            window.show()
            page = window.funds_page
            page.year.setValue(2026)
            window.navigate(window.stack.indexOf(page.parentWidget()))
            page.set_monitor_layout(self.task["id"], "stipends")
            index = next(page.proxy.index(i, 0) for i in range(len(page.model.rows))
                         if page.task_at(page.proxy.index(i, 0))["id"] == self.task["id"])
            page.open_task(index)
            detail = window.funds_detail
            sheet = detail.sheet
            item = sheet.table.topLevelItem(0)
            item.setText(1, "TEST/STAŻ/1")
            item.setText(4, "Fikcyjna firma")
            item.setText(6, "Osoba Testowa")
            sheet.save_agreement(item, {"starts_on": "2026-12-15", "ends_on": "2027-02-10"})
            button = sheet.table.itemWidget(item, LISTS_COLUMN)
            QTest.qWait(260)
            QTest.mouseClick(button, Qt.MouseButton.LeftButton)
            self.assertIs(window.stack.currentWidget(), detail)
            self.assertTrue(item.isExpanded())
            pane = sheet.table.itemWidget(item.child(0), 0)
            QTest.mouseDClick(pane.calculator, Qt.MouseButton.LeftButton)
            planner = window.stack.currentWidget()
            self.assertIsInstance(planner, StipendInternshipPlanner)
            self.assertEqual((planner.agreement["contract"], planner.inputs()["start"], planner.inputs()["end"]),
                             ("TEST/STAŻ/1", "2026-12-15", "2027-02-10"))
            with patch.object(QMessageBox, "warning") as warn:
                planner.engage_calculation()
                warn.assert_called_once()
            self.assertIs(window.stack.currentWidget(), planner)
            planner.benefit_groups = []
            planner.calculate()
            predicted = {row["key"]: row["stipends"] for row in planner.rows}
            inputs = planner.inputs()
            next(button for button in planner.findChildren(QPushButton) if button.text() == "Angażuj").click()
            self.assertIs(window.stack.currentWidget(), detail)
            self.assertTrue(item.isExpanded())

            editor = pane.editor
            self.assertEqual([editor.item(i, 0).text() for i in range(3)], ["12.2026", "01.2027", "02.2027"])
            self.assertEqual(editor.item(2, 2).text(), "20.03.2027")
            self.assertEqual(editor.item(1, 0).background().color().name(), "#59472d")
            self.assertEqual(editor.item(0, 0).background().color().name(), "#58383d")
            editor.item(1, 1).setText("999,25")
            editor.item(1, 3).setCheckState(Qt.CheckState.Checked)
            self.assertEqual(editor.item(1, 0).background().style(), Qt.BrushStyle.NoBrush)
            editor.item(2, 2).setText("05.03.2027")
            self.assertEqual(editor.item(2, 2).text(), "05.03.2027")
            sheet.list_days.setValue(5)
            self.assertEqual(editor.item(0, 2).text(), "05.01.2027")
            self.assertEqual(editor.item(2, 2).text(), "05.03.2027")
            for year_column, expected in ((ENGAGED, predicted["2026-12"] + 99925 + predicted["2027-02"]),
                                          (LEDGER, 99925), (NEXT_YEAR, 99925 + predicted["2027-02"])):
                self.assertEqual(page.model.row_value(page.task_at(index), year_column), expected)
            reopened = FundsStore(page.store.path)
            agreement, = reopened.stipend_rows(self.task["id"])
            self.assertEqual(reopened.setting("stipend_list_days", None), "5")
            self.assertEqual(agreement["lists"][1]["amount_grosze"], 99925)
            self.assertEqual(agreement["lists"][1]["paid"], 1)
            self.assertEqual(agreement["lists"][2]["payment_override"], "2027-03-05")
            reopened.engage_stipend_lists(self.task["id"], agreement["id"], inputs,
                                          {month: 123000 for month in predicted})
            self.assertEqual(reopened.stipend_rows(self.task["id"])[0]["lists"][1]["amount_grosze"], 99925)
            for extension in ("xlsx", "pdf"):
                path = Path(self.temp.name) / f"stipend-lists.{extension}"
                write_report(path, detail.report(), extension)
                verify_report(path, extension)


    def test_training_stipends_use_training_calculator_and_support_reengagement(self):
        from pup_panel.funds_grid import ENGAGED, LEDGER
        from pup_panel.report_export import verify_report, write_report
        from pup_panel.stipend_calculator import StipendStore, StipendTrainingPlanner
        from pup_panel.stipend_schedule import INTERNSHIP_LAYOUT, TRAINING_LAYOUT

        rates = {key: {"value": value} for key, value in (("benefit_grosze", "200000"),
                 ("training_percent", "120"), ("training_min_percent", "20"), ("training_min_hours", "150"))}
        with patch.dict(os.environ, {"PUP_PANEL_DATA_DIR": self.temp.name}), \
                patch.object(StipendStore, "rates_for", return_value=rates):
            window = Panel()
            self.addCleanup(window.close)
            window.show()
            page = window.funds_page
            page.year.setValue(2026)
            window.navigate(window.stack.indexOf(page.parentWidget()))
            task_id = self.task["id"]
            page.set_monitor_layout(task_id, INTERNSHIP_LAYOUT)
            preserved_id, = page.store.apply_stipend_edits(task_id, [(None, {"contract": "TEST/STAŻ"})])
            page.set_monitor_layout(task_id, TRAINING_LAYOUT)
            self.assertEqual(page.store.stipend_rows(task_id, TRAINING_LAYOUT), [])
            index = next(page.proxy.index(i, 0) for i in range(len(page.model.rows))
                         if page.task_at(page.proxy.index(i, 0))["id"] == task_id)
            page.open_task(index)
            detail = window.funds_detail
            sheet = detail.sheet
            self.assertEqual([sheet.table.headerItem().text(i) for i in range(sheet.table.columnCount())],
                             ["Lp.", "Nr umowy", "Kwota", "Miesiące", "Uczestnik", "Termin szkolenia", "Listy"])
            item = sheet.table.topLevelItem(0)
            item.setText(1, "TEST/SZKOLENIE")
            item.setText(4, "Osoba Testowa")
            sheet.save_agreement(item, {"starts_on": "2027-01-01", "ends_on": "2027-02-28"})
            QTest.mouseClick(sheet.table.itemWidget(item, sheet.lists_column), Qt.MouseButton.LeftButton)
            self.assertTrue(item.isExpanded())
            pane = sheet.table.itemWidget(item.child(0), 0)
            QTest.mouseDClick(pane.calculator, Qt.MouseButton.LeftButton)
            planner = window.stack.currentWidget()
            self.assertIsInstance(planner, StipendTrainingPlanner)
            self.assertEqual(planner.agreement["contract"], "TEST/SZKOLENIE")
            self.assertEqual(planner.start.date().toString("yyyy-MM-dd"), "2027-01-01")
            with patch.object(QMessageBox, "warning") as warn:
                planner.save_button.click()
                warn.assert_called_once()
            self.assertIs(window.stack.currentWidget(), planner)
            planner.schedule.cellWidget(0, 3).setValue(150)
            planner.schedule.cellWidget(1, 3).setValue(100)
            original = [row["total_grosze"] for row in planner.last_calculation["month_rows"]]
            planner.save_button.click()
            self.assertIs(window.stack.currentWidget(), detail)
            pane.editor.item(0, 3).setCheckState(Qt.CheckState.Checked)
            pane.editor.item(1, 1).setText("999,25")

            QTest.mouseDClick(pane.calculator, Qt.MouseButton.LeftButton)
            planner = window.stack.currentWidget()
            self.assertEqual([planner.schedule.cellWidget(i, 3).value() for i in range(2)], [150, 100])
            planner.schedule.cellWidget(0, 3).setValue(90)
            planner.schedule.cellWidget(1, 3).setValue(120)
            next_amount = planner.last_calculation["month_rows"][1]["total_grosze"]

            def replace_manual():
                dialog = self.app.activeModalWidget()
                if isinstance(dialog, QMessageBox):
                    next(button for button in dialog.buttons() if button.text() == "Zastąp kwoty").click()

            QTimer.singleShot(0, replace_manual)
            planner.save_button.click()
            self.assertIs(window.stack.currentWidget(), detail)
            reopened = FundsStore(page.store.path)
            agreement, = reopened.stipend_rows(task_id, TRAINING_LAYOUT)
            self.assertEqual([row["amount_grosze"] for row in agreement["lists"]], [original[0], next_amount])
            self.assertEqual(reopened.stipend_rows(task_id, INTERNSHIP_LAYOUT)[0]["id"], preserved_id)
            self.assertEqual(page.model.row_value(page.task_at(index), ENGAGED), original[0] + next_amount)
            self.assertEqual(page.model.row_value(page.task_at(index), LEDGER), original[0])
            for extension in ("xlsx", "pdf"):
                path = Path(self.temp.name) / f"training-stipend-lists.{extension}"
                write_report(path, detail.report(), extension)
                verify_report(path, extension)

    def test_agreement_row_deletion_can_be_cancelled_and_removes_linked_rows(self):
        from pup_panel.funds import FundsDetail
        from pup_panel.stipend_schedule import INTERNSHIP_LAYOUT, TRAINING_LAYOUT

        task_id = self.task["id"]
        for layout in ("refunds", INTERNSHIP_LAYOUT, TRAINING_LAYOUT):
            with self.subTest(layout=layout):
                tasks = self.store.apply_edits(2026, 1, [(task_id, {"monitor_layout": layout})])
                task = next(row for row in tasks if row["id"] == task_id)
                if layout == "refunds":
                    agreement_id, = self.store.apply_refund_edits(task_id, [(None, {
                        "contract": "TEST/REFUNDACJA", "monthly_rate_grosze": 430000,
                        "starts_on": "2027-01-01", "refund_months": 3,
                    })])
                    self.store.save_refund_tranche(task_id, agreement_id, 1, {"paid": 1})
                    read_rows = lambda: self.store.refund_rows(task_id)
                    child_table = "refund_tranches"
                else:
                    agreement_id, = self.store.apply_stipend_edits(task_id, [(None, {
                        "contract": "TEST/STYPENDIUM", "starts_on": "2027-01-01", "ends_on": "2027-01-31",
                    })], layout=layout)
                    self.store.save_stipend_list(task_id, agreement_id, "2027-01",
                                                {"amount_grosze": 150000, "paid": 1}, layout=layout)
                    read_rows = lambda: self.store.stipend_rows(task_id, layout)
                    child_table = "stipend_lists"
                detail = FundsDetail(task, "Źródło testowe", self.store, lambda *_: None)
                self.addCleanup(detail.close)
                detail.show()
                sheet = detail.sheet
                item = sheet.table.topLevelItem(0)

                def choose_confirmation(text):
                    dialog = self.app.activeModalWidget()
                    if isinstance(dialog, QMessageBox):
                        next(button for button in dialog.buttons() if button.text() == text).click()

                QTimer.singleShot(0, lambda: choose_confirmation("Anuluj"))
                sheet.delete_agreement(item)
                self.assertEqual(len(read_rows()), 1)

                def choose_menu_action():
                    menu = self.app.activePopupWidget()
                    if menu:
                        menu.setActiveAction(menu.actions()[0])
                        QTest.keyClick(menu, Qt.Key.Key_Enter)

                QTimer.singleShot(0, choose_menu_action)
                QTimer.singleShot(80, lambda: choose_confirmation("Usuń wiersz"))
                point = sheet.table.visualItemRect(item).center()
                sheet.table.customContextMenuRequested.emit(point)
                self.assertEqual(read_rows(), [])
                self.assertEqual(sheet.table.topLevelItemCount(), 1)
                with self.store.transaction() as db:
                    self.assertIsNone(db.execute(f"SELECT 1 FROM {child_table} WHERE agreement_id=?",
                                                 (agreement_id,)).fetchone())
                summary = next(row for row in self.store.summary_rows(2026, 1) if row["id"] == task_id)
                self.assertEqual((summary["engaged_grosze"], summary["ledger_grosze"]), (0, 0))
                self.assertIsNotNone(summary["ledger_updated_at"])
                detail.close()

    def test_internship_agreements_survive_migration_from_shared_stipends_layout(self):
        from pup_panel.stipend_schedule import INTERNSHIP_LAYOUT, TRAINING_LAYOUT

        task_id = self.task["id"]
        self.store.apply_edits(2026, 1, [(task_id, {"monitor_layout": INTERNSHIP_LAYOUT})])
        agreement_id, = self.store.apply_stipend_edits(task_id, [(None, {
            "starts_on": "2027-01-01", "ends_on": "2027-01-31",
        })])
        self.store.save_stipend_list(task_id, agreement_id, "2027-01", {"amount_grosze": 50000, "paid": 1})
        with self.store.transaction() as db:
            db.execute("DROP INDEX stipends_by_layout")
            db.execute("ALTER TABLE stipend_agreements DROP COLUMN layout")
        reopened = FundsStore(self.store.path)
        self.assertEqual(reopened.stipend_rows(task_id, INTERNSHIP_LAYOUT)[0]["lists"][0]["amount_grosze"], 50000)
        self.assertEqual(reopened.stipend_rows(task_id, TRAINING_LAYOUT), [])

    def test_refund_deadlines_follow_the_period_and_receipt(self):
        from datetime import date
        from pup_panel.refund_schedule import refund_deadlines

        part = {'refund_month': '2027-02', 'period_end': '2027-02-28'}
        self.assertEqual(refund_deadlines(part, None, 20, 20), (date(2027, 3, 20), date(2027, 4, 9)))
        self.assertEqual(refund_deadlines(part | {'submitted_on': '2027-03-12'}, None, 20, 20),
                         (date(2027, 3, 20), date(2027, 4, 1)))
        self.assertEqual(refund_deadlines(part, None, 5, 15), (date(2027, 3, 5), date(2027, 3, 20)))


    def test_new_task_can_be_entered_and_reports_amounts_for_each_layout(self):
        from PySide6.QtWidgets import QLineEdit
        from pup_panel.funds import FundsPage
        from pup_panel.funds_grid import ENGAGED, LEDGER, NAME
        from pup_panel.screenshot_capture import CaptureValue

        page = FundsPage(path=self.store.path)
        self.addCleanup(page.close)
        page.resize(1500, 670)
        page.show()
        page.year.setValue(2026)
        page.activate()
        opened = []
        page.detail_requested.connect(opened.append)

        def add_draft(name, method):
            proxy = page.proxy
            page.table.sortByColumn(NAME, Qt.SortOrder.DescendingOrder)
            draft = proxy.index(proxy.rowCount() - 1, NAME)
            self.assertTrue(page.table.is_draft(draft))
            if method == "button":
                QTest.mouseClick(page.add_task_button, Qt.MouseButton.LeftButton)
            else:
                point = page.table.visualRect(draft).center()
                QTest.mouseClick(page.table.viewport(), Qt.MouseButton.LeftButton, pos=point)
                if method == "double":
                    QTest.mouseDClick(page.table.viewport(), Qt.MouseButton.LeftButton, pos=point)
                else:
                    key = Qt.Key.Key_F2 if method == "f2" else Qt.Key.Key_Return
                    QTest.keyClick(page.table, key)
            editor = page.table.focusWidget()
            self.assertIsInstance(editor, QLineEdit)
            self.assertEqual(editor.text(), "")
            QTest.keyClicks(editor, name)
            QTest.keyClick(editor, Qt.Key.Key_Return)
            match = next(row for row in self.store.summary_rows(2026, 1) if row["name"] == name)
            self.assertEqual(len([row for row in page.model.rows if row["name"] == name]), 1)
            return match["id"]

        layouts = ("invoices", "refunds", "stipends", "training_stipends", "grants")
        for layout, method in zip(layouts, ("double", "f2", "enter", "button", "button")):
            with self.subTest(layout=layout):
                task_id = add_draft(f"Test {layout}", method)
                page.set_monitor_layout(task_id, layout)

                def row_index():
                    return next(page.proxy.index(i, NAME) for i in range(len(page.model.rows))
                                if page.task_at(page.proxy.index(i, NAME))["id"] == task_id)

                index = row_index()
                page.open_task(index)
                detail = opened[-1]
                self.addCleanup(detail.close)
                if layout == "invoices":
                    detail.sheet.save([(None, {"amount_grosze": 123400, "paid": 1})])
                    expected = 123400, 123400
                elif layout == "refunds":
                    sheet = detail.sheet
                    item = sheet.table.topLevelItem(0)
                    sheet.save_agreement(item, {"monthly_rate_grosze": 250000, "starts_on": "2027-01-01",
                                                "refund_months": 3})
                    item_data = page.store.refund_rows(task_id)[0]
                    sheet.save_tranche(item_data["id"], 1, {"paid": 1}, expected=item_data["tranches"][0])
                    expected = 750000, 250000
                elif layout in ("stipends", "training_stipends"):
                    sheet = detail.sheet
                    item = sheet.table.topLevelItem(0)
                    sheet.save_agreement(item, {"starts_on": "2027-01-01", "ends_on": "2027-01-31"})
                    agreement_id = next(iter(sheet.agreements))
                    sheet.engage(agreement_id, {"start": "2027-01-01", "end": "2027-01-31"}, {"2027-01": 210000})
                    sheet.save_list(agreement_id, "2027-01", "paid", "", True)
                    expected = 210000, 210000
                else:
                    def accept_ocr(_parent, adapter, *, compare):
                        self.assertFalse(compare)
                        adapter.save("amount_grosze", [(None, CaptureValue("TEST", "Dotacja fikcyjna", 500000))])

                    with patch("pup_panel.funds.capture_from_clipboard", side_effect=accept_ocr):
                        detail.capture(False)
                    expected = 500000, None
                row = page.task_at(row_index())
                self.assertEqual(tuple(page.model.row_value(row, col) for col in (ENGAGED, LEDGER)), expected)
                detail.close()

    def test_removing_task_removes_linked_data_and_does_not_restore_default(self):
        task_id = self.task['id']
        self.store.apply_screenshot_edits(task_id, [(None, {'reference': 'TEST', 'label': 'Fikcyjny wpis', 'amount_grosze': 100})])
        self.store.apply_edits(2026, 1, [(task_id, {'monitor_layout': 'refunds'})])
        agreement_id, = self.store.apply_refund_edits(task_id, [(None, {'contract': 'R/TEST', 'monthly_rate_grosze': 12000,
                                                                     'starts_on': '2026-01-01', 'refund_months': 6})])
        self.store.save_refund_tranche(task_id, agreement_id, 1, {'paid': 1})
        source = self.store.add_source('Kopia fikcyjna')
        self.store.clone_year_tasks(2026, 1, source)
        with self.assertRaises(ValueError):
            self.store.delete_task(2027, 1, task_id)
        remaining = self.store.delete_task(2026, 1, task_id)
        self.assertEqual([row['position'] for row in remaining], list(range(1, len(remaining) + 1)))
        self.assertEqual([row['id'] for row in self.store.tasks(2026, 1)], [row['id'] for row in remaining])
        self.assertFalse(self.store.training_rows(task_id))
        self.assertFalse(self.store.refund_rows(task_id))
        self.assertFalse(self.store.screenshot_rows(task_id))
        with self.store.transaction() as db:
            self.assertIsNone(db.execute('SELECT 1 FROM refund_tranches WHERE agreement_id=?', (agreement_id,)).fetchone())
        self.assertEqual(len(self.store.tasks(2026, source)), 6)
        self.assertEqual(len(self.store.tasks(2027, 1)), 6)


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
        self.addCleanup(panel.close)
        self.assertEqual([tile.accessibleName() for tile in employee_tiles], [
            "Angażowanie środków", "Wylicz stypendium", "Monitoring uczestników", "Monitoring ofert pracy",
        ])
        for tile in employee_tiles[2:]:
            tile.click()
            labels = [label.text() for label in panel.stack.currentWidget().findChildren(QLabel)]
            self.assertIn(tile.accessibleName(), labels)
            self.assertTrue(any("w przygotowaniu" in label for label in labels))
            panel.stack.currentWidget().findChild(QPushButton).click()
            self.assertEqual(panel.stack.currentIndex(), 0)
        employee_tiles[1].click()
        self.assertEqual(panel.stack.currentIndex(), panel.stipend_index)

        hub = panel.stack.widget(panel.stipend_index)
        hub_tiles = hub.findChildren(Tile)
        self.assertEqual([tile.accessibleName() for tile in hub_tiles], ["Planowanie stypendium", "Stawki i wskaźniki"])
        hub_tiles[0].click()
        self.assertEqual(panel.stack.currentIndex(), panel.planning_index)
        hub_tiles[1].click()
        self.assertEqual(panel.stack.currentIndex(), panel.stipend_rates_index)
        panel.stipend_rates_page = panel.stack.widget(panel.stipend_rates_index)
        panel.stipend_rates_page.go_back()
        self.assertEqual(panel.stack.currentIndex(), panel.stipend_index)

        planning = panel.stack.widget(panel.planning_index)
        planning_tiles = planning.findChildren(Tile)
        self.assertEqual([tile.accessibleName() for tile in planning_tiles], ["Stypendium za szkolenie", "Stypendium stażowe"])
        for tile, index in zip(planning_tiles, panel.planning_destination_indexes):
            tile.click()
            self.assertEqual(panel.stack.currentIndex(), index)
            detail = panel.stack.currentWidget()
            expected_title = ("Planowanie stypendium szkoleniowego" if index == panel.planning_destination_indexes[0]
                              else "Planowanie stypendium stażowego")
            self.assertIn(expected_title, [label.text() for label in detail.findChildren(QLabel)])
            detail.findChild(QToolButton).click()
            self.assertEqual(panel.stack.currentIndex(), panel.planning_index)



if __name__ == "__main__":
    unittest.main()
