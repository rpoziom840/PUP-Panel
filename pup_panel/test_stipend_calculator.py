"""Testy planera na całkowicie fikcyjnych danych i osobnej bazie tymczasowej."""
import os
import sqlite3
import tempfile
from threading import get_ident
import unittest
from datetime import date
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QDate, QEventLoop, QMimeData, QPoint, QSize, QTimer, Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QDateEdit, QDialog, QLineEdit, QMessageBox, QPushButton, QScrollArea, QWidget

from pup_panel.report_export import TableReport, ReportColumn, verify_report, write_report
from pup_panel.stipend_calculator import (
    StipendStore, StipendTrainingPlanner, RATE_UNITS, ceil_to_ten_groszy, months_between,
    training_month_stipend,
)
from pup_panel.local_ocr import RecognizedRow, Word
from pup_panel.official_stipend_rates import OfficialStipendRate, OFFICE_ACCIDENT_RATE, PREVIOUS_ACCIDENT_NOTE
from pup_panel.stipend_engine import internship_stipend
from pup_panel.stipend_internship import StipendInternshipPlanner
from pup_panel.stipend_internship_benefits import InternshipBenefitsDialog
from pup_panel.stipend_rates import (RateEntryDialog, RateImportDialog, StipendRatesPage, display_rate_date, display_rate_value,
                                     display_timestamp, parse_rate_clipboard, parse_rate_ocr_records, recognize_rate_screenshot)


class StipendCalculatorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(__file__).parent / ".test_tmp"
        self.root.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=self.root)
        self.db_path = Path(self.temp.name) / "fixture.sqlite3"
        profile = patch.dict(os.environ, {"PUP_PANEL_DATA_DIR": self.temp.name})
        profile.start()
        self.addCleanup(profile.stop)
        self.store = StipendStore(self.db_path)

    def tearDown(self):
        self.temp.cleanup()

    def test_bundled_rates_start_empty_profile_and_survive_reopening(self):
        fixtures = (
            OfficialStipendRate("benefit_grosze", "1234.56", "2041-06-01", "2042-05-31", "Źródło testowe", "Test"),
            OfficialStipendRate("accident_percent", "0.88", "2041-04-01", "2042-03-31", "Źródło testowe", "Test", True),
        )
        with patch("pup_panel.stipend_calculator.OFFICIAL_STIPEND_RATES", fixtures):
            initial = StipendStore()
            reopened = StipendStore()
        self.assertEqual(initial.path, Path(self.temp.name) / "funds.sqlite3")
        self.assertEqual(len(reopened.rates()), 2)
        self.assertEqual(reopened.rates(), initial.rates())
        current = reopened.rates_for("2041-07-01")
        self.assertEqual(current["benefit_grosze"]["value"], "123456")
        self.assertNotIn("accident_percent", current)
        future = reopened.rates_for("2042-06-01", planning_fallback=True)
        self.assertTrue(future["benefit_grosze"]["estimated"])

    def test_bundled_rates_preserve_conflicting_drafts_and_existing_approved_snapshot(self):
        path = Path(self.temp.name) / "funds.sqlite3"
        existing_store = StipendStore(path)
        existing_store.add_rate("benefit_grosze", "1222.22", "2041-01-01", "2041-12-31",
                                source="Wpis użytkownika", status="Zatwierdzona")
        benefit = existing_store.rates()[0]
        existing_store.set_rate_status(benefit["id"], "W edycji")
        existing_store.update_draft(benefit["id"], key="benefit_grosze", value="1333.33", unit="zł",
                                    valid_from="2042-01-01", valid_to="2042-12-31")
        existing_store.add_rate("training_percent", "112", "2041-04-01", "", source="Szkic użytkownika")
        before = {rate["key"]: rate for rate in existing_store.rates()}
        fixtures = (
            OfficialStipendRate("benefit_grosze", "1456.78", "2041-06-01", "2041-12-31", "Źródło testowe", "Test"),
            OfficialStipendRate("training_percent", "113", "2041-06-01", "2042-05-31", "Źródło testowe", "Test"),
            OfficialStipendRate("pension_percent", "15.55", "2041-06-01", None, "Źródło testowe", "Test"),
        )
        with patch("pup_panel.stipend_calculator.OFFICIAL_STIPEND_RATES", fixtures):
            reopened = StipendStore()
        rates = reopened.rates()
        self.assertEqual(len(rates), 3)
        after = {rate["key"]: rate for rate in rates}
        for key in before:
            self.assertEqual(after[key], before[key])
        current = reopened.rates_for("2041-07-01")
        self.assertEqual(current["benefit_grosze"]["value"], "122222")
        self.assertEqual(current["pension_percent"]["value"], "15.55")

    def test_existing_office_accident_draft_is_approved_for_its_year(self):
        previous = replace(OFFICE_ACCIDENT_RATE, requires_review=True, legal_basis=PREVIOUS_ACCIDENT_NOTE)
        with patch("pup_panel.stipend_calculator.OFFICIAL_STIPEND_RATES", (previous,)):
            old = StipendStore()
        previous_row, = old.rates()
        self.assertEqual(previous_row["status"], "W edycji")
        updated = StipendStore()
        accident = updated.rates_for("2027-03-31")["accident_percent"]
        self.assertEqual((accident["id"], accident["value"], accident["requires_review"]),
                         (previous_row["id"], "0.67", 0))
        self.assertNotIn("accident_percent", updated.rates_for("2027-04-01"))

    def test_both_calculators_name_expired_accident_rate(self):
        self.seed_rates()
        self.store.add_rate("accident_percent", "0.67", "2027-01-01", "2027-03-31", status="Zatwierdzona")
        self.store.add_rate("internship_percent", "160", "2027-01-01", None, status="Zatwierdzona")
        training = self.make_planner(date(2027, 4, 1), date(2027, 4, 30), [150])
        self.addCleanup(training.close)
        self.assertIn("Brak zatwierdzonej stawki składki wypadkowej", training.calculation_status.text())
        self.assertEqual(training.schedule.item(0, 9).text(), "brak stawki")
        internship = StipendInternshipPlanner(store_path=self.db_path)
        self.addCleanup(internship.close)
        internship.set_inputs({"start": "2027-04-01", "end": "2027-04-30", "participants": 1,
                               "insured": 1, "accident_insured": 1, "hours": "40.00", "benefit_groups": []})
        internship.calculate()
        self.assertIn("składka wypadkowa", internship.notes.text())
        self.assertIsNone(internship.rows[0]["accident"])
        self.assertIsNotNone(internship.rows[0]["stipends"])

    def test_internship_stipend_full_shortened_norm_and_partial_month(self):
        self.assertEqual(internship_stipend(111111, 40, 40, percent=160), 177780)
        self.assertEqual(internship_stipend(111111, 35, 35, percent=160), 177780)
        self.assertEqual(internship_stipend(111111, 25, 35, percent=160), 126990)
        self.assertEqual(internship_stipend(111111, 40, 40, percent=160, days_in_period=13), 77040)
        with self.assertRaises(ValueError):
            internship_stipend(111111, 19, 40, percent=160)

    def test_internship_uses_each_months_rates_and_handles_missing_accident_rate(self):
        for key, value in (("benefit_grosze", "1000"), ("internship_percent", "160"),
                           ("pension_percent", "19"), ("disability_percent", "7")):
            end = "2031-05-31" if key == "benefit_grosze" else ""
            self.store.add_rate(key, value, "2031-05-01", end, status="Zatwierdzona")
        self.store.add_rate("benefit_grosze", "1200", "2031-06-01", "", status="Zatwierdzona")
        self.store.add_rate("accident_percent", "1.10", "2031-05-01", "2031-05-31", status="Zatwierdzona")
        planner = StipendInternshipPlanner(store_path=self.db_path)
        planner.set_inputs({"start": "2031-05-20", "end": "2031-06-30", "title": "Fikcyjny staż",
                            "participants": 2, "insured": 1, "accident_insured": 1, "hours": "40.00", "limit": 40,
                            "benefit_groups": []})
        planner.calculate()
        first, second = planner.rows
        self.assertEqual(first["days"], 12)
        self.assertEqual((first["person"], first["stipends"], first["pension"], first["accident"]),
                         (64000, 128000, 12160, 704))
        self.assertEqual(second["stipends"], 384000)
        self.assertEqual(second["disability"], 13440)
        self.assertIsNone(second["accident"])
        self.assertIsNone(second["cost"])
        self.assertIn("częściowo", planner.summary_labels["cost"].text())
        planner.accident_insured.setValue(0)
        self.assertEqual(planner.rows[1]["cost"], 433920)
        planner.close()

    def test_internship_saved_snapshot_is_separate_from_training_and_exports(self):
        for key, value in (("benefit_grosze", "1250"), ("internship_percent", "160")):
            self.store.add_rate(key, value, "2032-01-01", "", status="Zatwierdzona")
        self.store.save_calculation(None, "Fikcyjne szkolenie", "2032-02-01", "2032-02-29", {"type": "szkolenie"})
        planner = StipendInternshipPlanner(store_path=self.db_path)
        planner.set_inputs({"start": "2032-02-01", "end": "2032-02-29", "title": "Fikcyjny staż",
                            "participants": 3, "insured": 0, "accident_insured": 0, "hours": "20.00", "limit": 40})
        planner.calculate()
        self.assertEqual(planner.rows[0]["days"], 29)
        self.assertEqual(planner.rows[0]["cost"], 300000)
        planner.save_calculation()
        self.assertEqual(self.store.calculations()[0]["title"], "Fikcyjne szkolenie")
        self.assertEqual(self.store.calculations(kind="internship")[0]["title"], "Fikcyjny staż")
        reopened = StipendInternshipPlanner(store_path=self.db_path)
        reopened.open_saved(1)
        self.assertEqual(reopened.rows, planner.rows)
        for extension in ("xlsx", "pdf"):
            output = self.db_path.with_suffix(f".{extension}")
            write_report(output, reopened.report(), extension)
            verify_report(output, extension)
        reopened.close()
        planner.close()

    def internship_with_benefit_fixtures(self, **overrides):
        rates = {"benefit_grosze": "1000", "benefit_after_90_grosze": "700",
                 "benefit_increased_grosze": "1200", "benefit_increased_after_90_grosze": "840",
                 "internship_percent": "160", "pension_percent": "19", "disability_percent": "7",
                 "accident_percent": "1"}
        for key, value in rates.items():
            self.store.add_rate(key, value, "2032-01-01", "2032-04-30", status="Zatwierdzona")
        planner = StipendInternshipPlanner(store_path=self.db_path)
        planner.set_inputs({"start": "2032-02-01", "end": "2032-02-29", "title": "Fikcyjny staż",
                            "participants": 3, "insured": 2, "accident_insured": 1,
                            "hours": "20.00", "limit": 40} | overrides)
        planner.calculate()
        self.addCleanup(planner.close)
        return planner

    @staticmethod
    def benefit_group(**overrides):
        return {"participants": 1, "insured": 1, "accident_insured": 1, "start": "2032-02-01",
                "end": "2032-02-29", "variant": "increased", "phase": "first", "transition": None} | overrides

    def test_internship_benefit_floor_groups_insurance_and_reports(self):
        high = self.benefit_group()
        partial = self.benefit_group(insured=0, accident_insured=0, variant="basic",
                                     start="2032-02-10", end="2032-02-19")
        planner = self.internship_with_benefit_fixtures(benefit_groups=[high, partial])
        row = planner.rows[0]
        self.assertEqual((row["person"], row["stipends"], row["benefit_adjustment"]), (80000, 286670, 46670))
        self.assertEqual((row["pension"], row["disability"], row["accident"], row["cost"]), (38000, 14000, 1200, 339870))
        self.assertFalse(row["benefit_incomplete"])
        planner.save_calculation()
        planner.open_saved(1)
        self.assertEqual(planner.benefit_groups, [high, partial])
        self.assertEqual(planner.rows[0], row)
        for extension in ("xlsx", "pdf"):
            output = self.db_path.with_suffix(f".{extension}")
            write_report(output, planner.report(), extension)
            verify_report(output, extension)

    def test_internship_benefit_phase_transition_and_end(self):
        group = self.benefit_group(start="2032-01-01", end="2032-04-10", variant="basic",
                                   phase="both", transition="2032-03-16")
        planner = self.internship_with_benefit_fixtures(start="2032-03-01", end="2032-04-30",
                                                         benefit_groups=[group])
        self.assertEqual([row["stipends"] for row in planner.rows], [250000, 240000])
        self.assertEqual([row["benefit_adjustment"] for row in planner.rows], [10000, 0])
        self.assertTrue(all(not row["benefit_incomplete"] for row in planner.rows))

    def test_internship_unknown_benefit_is_incomplete_and_keeps_base_result(self):
        planner = self.internship_with_benefit_fixtures(benefit_groups=[self.benefit_group(end=None)])
        self.assertEqual(planner.rows[0]["stipends"], 240000)
        self.assertIsNone(planner.rows[0]["benefit_adjustment"])
        self.assertIn("koszt niepełny", planner.summary_labels["cost"].text())
        self.assertEqual(dict(planner.report().metadata)["Kompletność"], "Koszt niepełny")

        dialog = InternshipBenefitsDialog(planner, planner.inputs())
        dialog.none.setChecked(True)
        dialog.apply_groups()
        self.assertEqual(dialog.groups, [])
        planner.benefit_groups = dialog.groups
        planner.calculate()
        self.assertFalse(planner.rows[0]["benefit_incomplete"])
        self.assertEqual(planner.rows[0]["benefit_adjustment"], 0)
        self.assertNotIn("niepełny", planner.summary_labels["cost"].text())

    def test_internship_missing_approved_allowance_does_not_use_expired_rate(self):
        group = self.benefit_group(start="2032-05-01", end="2032-05-31", phase="later", insured=0, accident_insured=0)
        planner = self.internship_with_benefit_fixtures(start="2032-05-01", end="2032-05-31",
                                                         benefit_groups=[group], insured=0, accident_insured=0)
        self.assertTrue(planner.rows[0]["benefit_incomplete"])
        self.assertEqual(planner.rows[0]["stipends"], 240000)
        self.assertNotIn("benefit_increased_after_90_grosze", planner.rows[0]["rates"])
        self.assertIn("Podwyższona kwota zasiłku po pierwszych 90 dniach", " ".join(planner.rows[0]["issues"]))

    def test_internship_form_and_schedule_fit_after_resizing_and_editing(self):
        from pup_panel.ui_theme import stylesheet

        # Nie utrwalaj chwilowych wskazówek rozmiaru sprzed pełnego ułożenia widoku.
        with patch.object(QLineEdit, "sizeHint", return_value=QSize(150, 450)), \
             patch.object(QDateEdit, "sizeHint", return_value=QSize(128, 450)):
            planner = StipendInternshipPlanner(store_path=self.db_path)
        planner.setStyleSheet(stylesheet())
        self.addCleanup(planner.close)
        scroll = planner.findChild(QScrollArea, "internshipScroll")
        upper = planner.findChild(QWidget, "internshipUpper")
        viewport = scroll.viewport()
        planner.resize(840, 480)
        planner.show()
        self.app.processEvents()
        self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
        scroll.ensureWidgetVisible(planner.benefit_button)
        self.assertTrue(viewport.rect().contains(planner.benefit_button.mapTo(viewport, QPoint(0, 0))))

        planner.resize(1820, 860)
        planner.title.setText("Fikcyjny staż")
        planner.calculate()
        planner.save_calculation()
        planner.open_saved(1)
        self.app.processEvents()
        self.assertEqual(scroll.verticalScrollBar().maximum(), 0)
        self.assertLess(upper.height(), 400)
        self.assertTrue(viewport.rect().contains(planner.schedule.mapTo(viewport, QPoint(0, 0))))

    def test_internship_assigns_statutory_weekly_limit_from_reduced_norm(self):
        planner = self.internship_with_benefit_fixtures(benefit_groups=[])
        self.assertEqual((planner.hours.minimum(), planner.hours.maximum()), (20, 40))
        planner.hours.setValue(30)
        self.assertEqual(planner.rows[0]["person"], 120000)
        planner.reduced_norm.setChecked(True)
        self.assertEqual((planner.hours.minimum(), planner.hours.maximum()), (20, 35))
        self.assertEqual(planner.hours.value(), 30)
        self.assertEqual(planner.rows[0]["person"], 137150)
        planner.hours.setValue(19)
        self.assertEqual(planner.hours.value(), 20)
        planner.hours.setValue(36)
        self.assertEqual(planner.hours.value(), 35)
        self.assertEqual(planner.rows[0]["person"], 160000)
        self.assertEqual(planner.inputs()["limit"], 35)
        planner.save_calculation()
        planner.clear_form()
        self.assertEqual(planner.inputs()["limit"], 40)
        planner.open_saved(1)
        self.assertTrue(planner.reduced_norm.isChecked())
        self.assertEqual(planner.hours.value(), 35)

    def seed_rates(self):
        for key, value in (("benefit_grosze", "1662,00"), ("training_percent", "120"),
                           ("training_min_percent", "20"), ("training_min_hours", "150")):
            self.store.add_rate(key, value, "2027-01-01", "", "test fikcyjny", status="Zatwierdzona")

    def seed_complete_rates(self):
        for key,value in (("benefit_grosze","1783.90"),("benefit_after_90_grosze","1400.90"),
            ("training_percent","120"),("training_min_percent","20"),("training_min_hours","150"),
            ("pension_percent","19.52"),("disability_percent","8.00"),("accident_percent","0.67")):
            self.store.add_rate(key,value,"2027-01-01","","wyłącznie fikcyjny fixture",status="Zatwierdzona")

    def make_planner(self, start, end, hours, *, participants=1, eligible=0):
        planner = StipendTrainingPlanner(store_path=self.db_path)
        planner._suspend_recalc = True
        planner.start.blockSignals(True); planner.end.blockSignals(True)
        planner.start.setDate(QDate(start.year, start.month, start.day))
        planner.end.setDate(QDate(end.year, end.month, end.day))
        planner.start.blockSignals(False); planner.end.blockSignals(False)
        planner._valid_start = planner.start.date(); planner._valid_end = planner.end.date()
        planner.participants.setValue(participants); planner.benefit_count.setValue(eligible)
        planner.title.setText("Kurs fikcyjny")
        planner.rebuild_months()
        for row, value in enumerate(hours):
            planner.schedule.cellWidget(row, 3).setValue(value)
        planner._suspend_recalc = False
        planner.calculate(show_messages=False)
        return planner

    def test_art234_formula_minimum_and_art254_rounding(self):
        self.assertEqual(training_month_stipend(166_200, 150), 199_440)
        self.assertEqual(training_month_stipend(166_200, 120), 159_560)
        self.assertEqual(training_month_stipend(166_200, 0), 0)
        self.assertEqual(training_month_stipend(166_200, 0, eligible_for_benefit=True), 0)
        self.assertEqual(ceil_to_ten_groszy(166_201), 166_210)

    def test_controlled_calculation_examples_a_to_d(self):
        self.seed_complete_rates()
        expected=((150,1,0,214070,41786,17126,1434,60346,274416),
                  (75,1,0,107040,20894,8563,717,30174,137214),
                  (15,1,0,35680,6965,2854,239,10058,45738),
                  (150,10,0,2140700,417860,171260,14340,603460,2744160))
        for hours,count,eligible,stipend,pension,rent,accident,zus,cost in expected:
            with self.subTest(hours=hours,participants=count):
                planner=self.make_planner(date(2027,3,1),date(2027,3,31),[hours],participants=count,eligible=eligible)
                result=planner.last_calculation["month_rows"][0]
                self.assertEqual(result["total_grosze"],stipend)
                self.assertEqual(result["pension_grosze"],pension)
                self.assertEqual(result["disability_grosze"],rent)
                self.assertEqual(result["accident_grosze"],accident)
                self.assertEqual(result["zus_grosze"],zus)
                self.assertEqual(result["cost_grosze"],cost)
                planner.close()

    def test_hour_total_updates_320_to_330_without_manual_calculate(self):
        self.seed_rates()
        planner=self.make_planner(date(2027,1,1),date(2027,3,31),[150,150,20])
        self.assertEqual(planner.schedule.item(3,3).text(),"320 h")
        planner.schedule.cellWidget(2,3).setValue(30)
        self.assertEqual(planner.schedule.item(3,3).text(),"330 h")
        self.assertEqual(planner.last_calculation["total_hours"],330)
        self.assertEqual(planner.participant_note.text().split("Godziny: ")[-1],"330")
        planner.close()

    def test_saved_hours_are_recomputed_from_the_month_rows_on_open(self):
        self.seed_rates()
        planner=self.make_planner(date(2027,1,1),date(2027,3,31),[150,150,20])
        payload={"title":"Test godzin","start":"2027-01-01","end":"2027-03-31","participants":1,"benefit_count":0,"benefit_after_90_count":0,
                 "months":[row.copy() for row in planner.month_data],"rates_snapshot":planner.last_calculation["rates"],
                 "month_rows":planner.last_calculation["month_rows"],"stipends_grosze":planner.last_calculation["stipends_grosze"],
                 "total_hours":270,"status":"test"}
        calc_id=self.store.save_calculation(None,"Test godzin","2027-01-01","2027-03-31",payload)
        planner.reload_saved(); planner.saved_combo.setCurrentIndex(planner.saved_combo.findData(calc_id))
        self.assertEqual(planner.total_training_hours(),320)
        self.assertEqual(planner.schedule.item(3,3).text(),"320 h")
        self.assertEqual(planner.participant_note.text().split("Godziny: ")[-1],"320")
        planner.close()

    def test_benefit_rate_group_after_first_90_days_uses_its_own_floor(self):
        self.seed_complete_rates()
        planner=self.make_planner(date(2027,3,1),date(2027,3,31),[15],participants=3,eligible=2)
        planner.benefit_after_90_count.setValue(1)
        result=planner.last_calculation["month_rows"][0]
        self.assertEqual(result["eligible_grosze"],178390)
        self.assertEqual(result["eligible_after_90_grosze"],140090)
        self.assertEqual(result["total_grosze"],354160)
        planner.close()

    def test_missing_after_90_rate_keeps_other_groups_visible(self):
        self.seed_complete_rates()
        with self.store.connection() as db:
            db.execute("DELETE FROM stipend_rates WHERE key='benefit_after_90_grosze'")
        planner=self.make_planner(date(2027,3,1),date(2027,3,31),[15],participants=3,eligible=2)
        planner.benefit_after_90_count.setValue(1)
        row=planner.last_calculation["month_rows"][0]
        self.assertEqual(row["regular_grosze"],35680)
        self.assertEqual(row["eligible_grosze"],178390)
        self.assertIsNone(row["eligible_after_90_grosze"])
        self.assertIsNone(row["total_grosze"])
        self.assertTrue(any("po pierwszych 90 dniach" in issue for issue in row["issues"]))
        planner.close()

    def test_saved_recalculation_creates_new_version_without_overwriting_old_snapshot(self):
        first={"engine_version":"0.3.4","stipends_grosze":100}
        first_id=self.store.save_calculation(None,"Wersjonowany kurs","2027-01-01","2027-01-31",first)
        second={"engine_version":"0.3.4","stipends_grosze":200}
        second_id=self.store.save_calculation(first_id,"Wersjonowany kurs","2027-01-01","2027-01-31",second)
        self.assertNotEqual(first_id,second_id)
        self.assertEqual(self.store.calculation(first_id),first)
        rows={row["id"]:row for row in self.store.calculations()}
        self.assertEqual(rows[second_id]["version_no"],2)
        self.assertEqual(rows[second_id]["previous_id"],first_id)

    def test_existing_calculation_schema_is_backed_up_before_migration(self):
        legacy_path=Path(self.temp.name)/"legacy.sqlite3"
        legacy_db=sqlite3.connect(legacy_path)
        with legacy_db as db:
            db.execute("CREATE TABLE stipend_calculations(id INTEGER PRIMARY KEY,title TEXT,start_date TEXT,end_date TEXT,payload TEXT,created_at TEXT,updated_at TEXT)")
            db.execute("INSERT INTO stipend_calculations VALUES(1,'Stary zapis','2026-01-01','2026-01-31','{}','2026-01-01','2026-01-01')")
        legacy_db.close()
        migrated=StipendStore(legacy_path)
        self.assertTrue(legacy_path.with_name("legacy.sqlite3.pre-0.3.4.bak").is_file())
        self.assertEqual(migrated.calculations()[0]["title"],"Stary zapis")

    def test_future_estimates_use_only_the_last_central_rate(self):
        for key, value in (("benefit_grosze", "1662,00"), ("training_percent", "120"),
                           ("training_min_percent", "20"), ("training_min_hours", "150")):
            self.store.add_rate(key, value, "2027-01-01", "2027-12-31", "test", status="Zatwierdzona")
        planner=self.make_planner(date(2028,2,1),date(2028,2,29),[150])
        self.assertEqual(planner.last_calculation["rates"][0]["training_percent"]["value"],"120")
        self.assertTrue(planner.last_calculation["estimated_rates"])
        self.assertFalse(hasattr(planner,"forecast_assumptions"))
        self.assertNotIn("Założenia przyszłych", [button.text() for button in planner.findChildren(QPushButton)])
        planner.close()

    def test_schedule_covers_all_months_and_year_boundary(self):
        months = list(months_between(date(2026, 12, 15), date(2027, 2, 10)))
        self.assertEqual([row["key"] for row in months], ["2026-12", "2027-01", "2027-02"])
        self.assertEqual([row["year"] for row in months], [2026, 2027, 2027])
        self.assertEqual([row["full_month"] for row in months], [False, True, False])
        self.assertEqual(len(list(months_between(date(2026, 12, 1), date(2026, 12, 12)))), 1)
        self.assertEqual(len(list(months_between(date(2026, 12, 15), date(2027, 1, 15)))), 2)
        self.assertEqual(len(list(months_between(date(2027, 1, 1), date(2027, 12, 31)))), 12)
        self.assertFalse(list(months_between(date(2027, 1, 2), date(2027, 2, 28)))[0]["full_month"])

    def test_calendar_changes_regenerate_months_and_preserve_existing_hours(self):
        planner = StipendTrainingPlanner(store_path=self.db_path)
        planner.end.setDate(QDate(2027, 2, 10))
        planner.start.setDate(QDate(2026, 12, 15))
        self.assertEqual([row["key"] for row in planner.month_data], ["2026-12", "2027-01", "2027-02"])
        self.assertTrue(all(row["hours"] is None for row in planner.month_data))
        self.assertEqual(planner.schedule.cellWidget(0, 3).text().strip(), "")
        self.assertGreater(planner.schedule.horizontalScrollBar().maximum(), 0)
        planner.schedule.cellWidget(0, 3).setValue(120)
        planner.schedule.cellWidget(1, 3).setValue(80)
        planner.end.setDate(QDate(2027, 1, 15))
        self.assertEqual([row["key"] for row in planner.month_data], ["2026-12", "2027-01"])
        self.assertEqual([row["hours"] for row in planner.month_data], [120, 80])
        self.assertIsNone(planner.schedule.cellWidget(2,3))
        self.assertEqual(planner.schedule.item(2, 3).text(), "200 h")
        with patch("pup_panel.stipend_calculator.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
            planner.end.setDate(QDate(2026, 12, 31))
        self.assertEqual(planner.end.date(), QDate(2027, 1, 15))
        self.assertEqual(len(planner.month_data), 2)
        planner.close()

    def test_rates_keep_history_and_saved_calculation_snapshots(self):
        self.seed_rates()
        original = self.store.rates_for("2027-03-01")
        self.assertEqual(original["training_percent"]["value"], "120")
        self.store.add_rate("training_percent", "125", "2028-01-01", "", "fikcyjna zmiana", status="Zatwierdzona")
        self.assertEqual(self.store.rates_for("2027-03-01")["training_percent"]["value"], "120")
        self.assertEqual(self.store.rates_for("2028-02-01")["training_percent"]["value"], "125")
        payload = {"rates_snapshot": [{key: value.copy() for key, value in original.items()}], "months": []}
        calculation_id = self.store.save_calculation(None, "Testowy kurs", "2027-03-01", "2027-03-31", payload)
        self.assertEqual(self.store.calculation(calculation_id), payload)

    def test_new_rate_defaults_to_working_draft(self):
        self.store.add_rate("training_percent", "123", "2027-01-01", "", "draft by default")
        row = self.store.rates()[0]
        self.assertEqual(row["status"], "W edycji")
        self.assertNotIn("training_percent", self.store.rates_for("2027-02-01"))

    def test_rate_updates_close_previous_period_without_overwriting_value(self):
        self.store.add_rate("training_percent", "120", "2027-01-01", "", "fikcyjny", source="test", status="Zatwierdzona")
        self.store.add_rate("training_percent", "125", "2028-01-01", "", "fikcyjna aktualizacja", source="test", status="Zatwierdzona")
        rows = [row for row in self.store.rates() if row["key"] == "training_percent"]
        self.assertEqual([(row["value"], row["valid_from"], row["valid_to"]) for row in rows],
                         [("125", "2028-01-01", None), ("120", "2027-01-01", "2027-12-31")])
        self.assertEqual(self.store.rates_for("2027-06-01")["training_percent"]["value"], "120")
        self.assertEqual(self.store.rates_for("2028-02-01")["training_percent"]["value"], "125")
        with self.assertRaisesRegex(ValueError, "nakłada się"):
            self.store.add_rate("training_percent", "130", "2027-06-01", "2027-08-01", "konflikt", status="Zatwierdzona")

    def test_approving_a_new_draft_closes_prior_open_period_and_keeps_history(self):
        self.store.add_rate("training_percent","120","2027-01-01","","stara",status="Zatwierdzona")
        old=next(row for row in self.store.rates() if row["key"]=="training_percent")
        self.store.add_rate("training_percent","125","2028-01-01","","nowa",status="W edycji")
        draft=next(row for row in self.store.rates() if row["key"]=="training_percent" and row["status"]=="W edycji")
        self.store.set_rate_status(draft["id"],"Zatwierdzona")
        old_after=next(row for row in self.store.rates() if row["id"]==old["id"])
        self.assertEqual((old_after["valid_to"],old_after["status"]),("2027-12-31","Archiwalna"))
        self.assertEqual(self.store.rates_for("2027-06-01")["training_percent"]["value"],"120")
        self.assertEqual(self.store.rates_for("2028-06-01")["training_percent"]["value"],"125")

    def test_editing_future_rate_does_not_change_open_approved_rate(self):
        self.store.add_rate("training_percent", "120", "2027-01-01", "", "zatwierdzona", status="Zatwierdzona")
        self.store.add_rate("training_percent", "130", "2028-01-01", "", "oczekuje", status="W edycji")
        current = self.store.rates_for("2029-01-01")["training_percent"]
        self.assertEqual(current["value"], "120")
        self.assertFalse(current.get("estimated", False))

    def test_bulk_rate_import_is_atomic_when_a_period_conflicts(self):
        self.store.add_rate("training_percent", "120", "2026-01-01", "2026-12-31", "test", status="Zatwierdzona")
        self.store.add_rate("training_percent", "130", "2028-01-01", "", "test", status="Zatwierdzona")
        with self.assertRaisesRegex(ValueError, "nakłada się"):
            self.store.add_rates([
                ("training_percent", "125", "2027-01-01", "2027-12-31", "test", "OCR", "Zatwierdzona"),
                ("training_percent", "130", "2028-01-01", "", "test", "OCR", "Zatwierdzona"),
            ])
        rows = [row for row in self.store.rates() if row["key"] == "training_percent"]
        self.assertEqual(len(rows), 2)
        self.assertEqual({row["valid_from"] for row in rows}, {"2026-01-01", "2028-01-01"})

    def test_editing_keeps_approved_snapshot_until_confirmation_then_archives_it(self):
        self.store.add_rate("training_percent", "120", "2027-01-01", "", "test", status="Zatwierdzona")
        row = next(item for item in self.store.rates() if item["key"] == "training_percent")
        self.store.set_rate_status(row["id"], "W edycji")
        self.store.update_draft(row["id"], key="training_percent", value="125", unit="%",
                                valid_from="2028-03-01", valid_to="", requires_review=False)
        self.assertEqual(self.store.rates_for("2028-05-01")["training_percent"]["value"], "120")
        self.assertEqual(self.store.rates_for("2027-04-01")["training_percent"]["value"], "120")
        self.store.set_rate_status(row["id"], "Zatwierdzona")
        self.assertEqual(self.store.rates_for("2028-02-28")["training_percent"]["value"], "120")
        self.assertEqual(self.store.rates_for("2028-03-01")["training_percent"]["value"], "125")
        self.assertEqual(self.store.rate_history()[0]["status"], "Zatwierdzona")
        archived = [item for item in self.store.rate_history() if item.get("status") == "Archiwalna"]
        self.assertEqual(archived[0]["valid_to"], "2028-02-29")

    def test_cancel_draft_restores_the_published_value(self):
        self.store.add_rate("training_percent", "120", "2027-01-01", "", "test", status="Zatwierdzona")
        row = next(item for item in self.store.rates() if item["key"] == "training_percent")
        self.store.set_rate_status(row["id"], "W edycji")
        self.store.update_draft(row["id"], key="training_percent", value="150", unit="%",
                                valid_from="2027-01-01", valid_to="", requires_review=False)
        self.store.cancel_rate_edit(row["id"])
        self.assertEqual(self.store.rates_for("2027-06-01")["training_percent"]["value"], "120")
        restored = next(item for item in self.store.rates() if item["id"] == row["id"])
        self.assertEqual(restored["status"], "Zatwierdzona")
        self.assertEqual(restored["value"], "120")

    def test_unit_mismatch_and_suspicious_percent_are_never_used_by_calculator(self):
        self.store.add_rate("training_percent", "2140.1", "2027-01-01", "", "test",
                            unit="%", requires_review=True, status="W edycji")
        self.assertNotIn("training_percent", self.store.rates_for("2027-02-01"))
        self.assertTrue(next(item for item in self.store.rates() if item["key"] == "training_percent")["requires_review"])
        with self.assertRaisesRegex(ValueError, "wymaga weryfikacji"):
            self.store.set_rate_status(1, "Zatwierdzona")

    def test_calendar_allows_past_and_future_and_optional_end(self):
        dialog = RateEntryDialog(None, valid_from="2001-02-03", valid_to="2099-12-31")
        self.assertEqual(dialog.start.date().toString("yyyy-MM-dd"), "2001-02-03")
        self.assertEqual(dialog.end.date().toString("yyyy-MM-dd"), "2099-12-31")
        self.assertEqual(dialog.end.maximumDate(), QDate(2099,12,31))
        dialog.end.setDate(QDate(2027,5,31))
        self.assertEqual(dialog.end.date().toString("yyyy-MM-dd"),"2027-05-31")
        dialog.end.setDate(QDate(2030,12,31))
        self.assertEqual(dialog.end.date().toString("yyyy-MM-dd"),"2030-12-31")
        dialog.no_end.setChecked(True)
        self.assertEqual(dialog.values()[3], "")
        self.assertFalse(dialog.end.isEnabled())
        dialog.no_end.setChecked(False)
        self.assertTrue(dialog.end.isEnabled())
        self.assertEqual(dialog.start.displayFormat(), "dd.MM.yyyy")
        dialog.close()

    def test_legacy_rate_migration_preserves_values_and_flags_suspicious_percent(self):
        legacy_path = Path(self.temp.name) / "legacy.sqlite3"
        legacy = sqlite3.connect(legacy_path)
        try:
            db = legacy
            db.execute("CREATE TABLE stipend_rates (id INTEGER PRIMARY KEY,key TEXT NOT NULL,value TEXT NOT NULL,valid_from TEXT NOT NULL,valid_to TEXT,legal_basis TEXT NOT NULL DEFAULT '',created_at TEXT NOT NULL,source TEXT NOT NULL DEFAULT 'Wprowadzono ręcznie',status TEXT NOT NULL DEFAULT 'Zatwierdzona',updated_at TEXT,UNIQUE(key,valid_from))")
            db.execute("INSERT INTO stipend_rates(key,value,valid_from,created_at,status) VALUES(?,?,?,?,?)", ("training_percent", "2140.1", "2027-01-01", "2026-01-01T10:00:00", "Zatwierdzona"))
            legacy.commit()
        finally:
            legacy.close()
        migrated = StipendStore(legacy_path)
        row = migrated.rates()[0]
        self.assertEqual(row["value"], "2140.1")
        self.assertEqual(row["unit"], "%")
        self.assertEqual(row["status"], "Zatwierdzona")
        self.assertEqual(row["requires_review"], 1)
        self.assertNotIn("training_percent", migrated.rates_for("2027-02-01"))

    def test_localized_rate_dates_and_uncertain_import_units(self):
        self.assertEqual(display_rate_date("2026-12-12"), "12.12.2026")
        self.assertEqual(display_timestamp("2026-12-12T22:19:13"), "12.12.2026, 22:19")
        parsed = parse_rate_clipboard("Stypendium szkoleniowe (% zasiłku)\t2140,1 zł\t01.01.2027")
        self.assertEqual(parsed[0]["key"], "training_percent")
        self.assertTrue(parsed[0]["requires_review"])

    def test_rate_page_unlocks_fields_and_publishes_only_after_approval(self):
        self.store.add_rate("training_percent", "120", "2027-01-01", "", "test", status="Zatwierdzona")
        page = StipendRatesPage(store_path=self.db_path)
        self.assertIsNone(page.table.cellWidget(1, 1))
        self.assertIsNone(page.table.cellWidget(1, 5))
        self.assertEqual(page.table.item(1,5).text(),"Bezterminowo")
        self.assertEqual(page.table.item(1,2).text(),"120")
        self.assertEqual(page.table.item(1,3).text(),"%")
        page.change_status(1,"W edycji")
        self.assertEqual(self.store.rates_for("2027-06-01")["training_percent"]["value"], "120")
        with patch("pup_panel.stipend_rates.RateEntryDialog") as dialog_class:
            dialog=dialog_class.return_value
            dialog.exec.return_value=QDialog.DialogCode.Accepted
            dialog.values.return_value=("training_percent","125","2027-01-01","","test basis","test source","%","Wskaźnik testowy")
            page.edit_rate_row(1)
        self.assertEqual(self.store.rates_for("2027-06-01")["training_percent"]["value"], "120")
        with patch("pup_panel.stipend_rates.QMessageBox.information"):
            page.change_status(1,"Zatwierdzona")
        self.assertEqual(self.store.rates_for("2027-06-01")["training_percent"]["value"], "125")
        self.assertEqual(next(row for row in self.store.rates() if row["key"] == "training_percent")["display_name"], "Wskaźnik testowy")
        page.close()

    def test_rate_form_persists_future_end_date_and_indefinite_null(self):
        dialog=RateEntryDialog(None, key="training_percent", valid_from="2027-01-01", valid_to="2027-05-31")
        dialog.value.setText("120")
        dialog.end.setDate(QDate(2030,12,31))
        values=dialog.values()
        self.store.add_rate(values[0],values[1],values[2],values[3],values[4],source=values[5],unit=values[6],display_name=values[7])
        reloaded=StipendStore(self.db_path)
        current=reloaded.rates()[0]
        self.assertEqual(current["valid_to"],"2030-12-31")
        draft_id=current["id"]
        self.store.update_draft(draft_id,key=current["key"],value="125",unit="%",valid_from="2027-01-01",valid_to="",display_name="Test")
        self.assertIsNone(StipendStore(self.db_path).rates()[0]["valid_to"])
        dialog.close()

    def test_after_90_field_is_hidden_until_eligible_participant_exists(self):
        planner=StipendTrainingPlanner(store_path=self.db_path)
        self.assertTrue(planner.benefit_after_90_label.isHidden())
        planner.benefit_count.setValue(1)
        self.assertFalse(planner.benefit_after_90_label.isHidden())
        planner.benefit_count.setValue(0)
        self.assertTrue(planner.benefit_after_90_count.isHidden())
        planner.close()

    def test_fake_ocr_rows_map_to_canonical_rate_without_inventing_dates(self):
        recognized = [RecognizedRow("Stypendium szkoleniowe 120%", "", "Stypendium szkoleniowe", "120")]
        parsed = parse_rate_ocr_records(recognized)
        self.assertEqual(parsed[0]["key"], "training_percent")
        self.assertEqual(parsed[0]["value"], "120")
        self.assertEqual(parsed[0]["valid_from"], "")
        self.assertEqual(display_rate_value("benefit_grosze", "166200"), "1 662,00")
        self.assertEqual(display_rate_value("training_percent", "120.00"), "120")

    def test_rate_ocr_reads_integer_values_dates_and_preserves_unmatched_rows(self):
        raw = (
            "1 | Podstawowa kwota zasilku po pierwszych 90 dniach | 1 200,50 | zl | 01.03.2027 | 30.04.2027",
            "Minimalne stypendium szkoleniowe | 25 | % | 1.03.2027",
            "Miesieczny prog godzin szkolenia | 160 | godz. | 01.03.2027 | Bezterminowo | 13.12.2026",
            "Wskaźnik do ręcznej weryfikacji | 18,52 | %",
            "Składka rentowa | 01.03.2027 | 30.04.2027",
        )
        rows = parse_rate_ocr_records([RecognizedRow(text, "", "", "") for text in raw])
        self.assertEqual([row["key"] for row in rows], ["benefit_after_90_grosze", "training_min_percent",
                         "training_min_hours", None, "disability_percent"])
        self.assertEqual([row["value"] for row in rows], ["1200,50", "25", "160", "18,52", ""])
        self.assertEqual((rows[0]["valid_from"], rows[0]["valid_to"]), ("2027-03-01", "2027-04-30"))
        self.assertTrue(rows[2]["indefinite"])
        self.assertEqual(rows[2]["valid_to"], "")
        self.assertEqual(rows[3]["raw"], raw[3])

    def test_screenshot_columns_recover_dates_and_comma_without_shifting_empty_cells(self):
        image = QImage(800, 360, QImage.Format.Format_RGB32)
        image.fill(Qt.GlobalColor.white)
        header = [Word(text, x, 55, 55, 10) for text, x in (
            ("Nazwa", 12), ("Wartość", 260), ("Jedn.", 360), ("Obowiązuje", 420),
            ("Obowiązuje", 560), ("Status", 720))]
        columns = [
            [[(95, "Składka emerytalna"), (127, "Stypendium szkoleniowe"), (159, "Pozycja nieznana")]],
            [[(95, "1731"), (159, "52")], [(95, "17,31"), (159, "52")]],
            [[]],
            [[(95, "02022028"), (127, "03022028"), (159, "04022028")]],
            [[(95, "Bezterm i nowo"), (127, "29022028"), (159, "29022028")]],
        ]
        with (patch("pup_panel.stipend_rates.image_words", return_value=(header, image)),
              patch("pup_panel.stipend_rates._column_ocr", side_effect=columns)):
            results = recognize_rate_screenshot(image)
        self.assertEqual([(row["key"], row["value"], row["valid_from"], row["valid_to"]) for row in results],
                         [("pension_percent", "17,31", "2028-02-02", ""),
                          ("training_percent", "", "2028-02-03", "2028-02-29"),
                          (None, "52", "2028-02-04", "2028-02-29")])
        self.assertEqual([row["requires_review"] for row in results], [False, True, True])

    def test_pasting_rate_screenshot_runs_ocr_outside_the_gui_thread(self):
        page = StipendRatesPage(store_path=self.db_path)
        page.show()
        image = QImage(80, 40, QImage.Format.Format_RGB32)
        image.fill(Qt.GlobalColor.white)
        mime = QMimeData()
        mime.setImageData(image)
        gui_thread = get_ident()
        worker_threads = []
        reviewed = []

        def recognize(_image):
            worker_threads.append(get_ident())
            return parse_rate_ocr_records([RecognizedRow("Podstawowa kwota zasiłku | 1662,00 zł", "",
                                                        "Podstawowa kwota zasiłku", "1662,00")])

        def reject_review(dialog):
            self.assertFalse(dialog.add_image.isEnabled())
            loop = QEventLoop()
            timer = QTimer()
            timer.setSingleShot(True)
            timer.timeout.connect(loop.quit)
            poll = QTimer()
            poll.timeout.connect(lambda: loop.quit() if dialog.worker is None else None)
            poll.start(10)
            timer.start(5000)
            loop.exec()
            self.assertIsNone(dialog.worker)
            reviewed.append((dialog.table.item(0, 4).text(), get_ident()))
            self.assertEqual(dialog.selection_header.state, Qt.CheckState.Unchecked)
            dialog.select_all(True)
            dialog.read_clipboard()
            loop.exec()
            self.assertIsNone(dialog.worker)
            self.assertEqual(dialog.table.rowCount(), 2)
            self.assertEqual(dialog.selection_header.state, Qt.CheckState.PartiallyChecked)
            dialog.select_source(1, 1)
            self.assertEqual(dialog.preview.image_selector.currentIndex(), 1)
            return QDialog.DialogCode.Rejected

        with (patch.object(QApplication, "clipboard") as clipboard,
              patch("pup_panel.stipend_rates.recognize_rate_screenshot", side_effect=recognize),
              patch.object(RateImportDialog, "exec", reject_review)):
            clipboard.return_value.mimeData.return_value = mime
            clipboard.return_value.image.return_value = image
            page.paste_tile.click()

        self.assertEqual(len(worker_threads), 2)
        self.assertTrue(all(thread != gui_thread for thread in worker_threads))
        self.assertEqual(reviewed, [("1662,00", gui_thread)])
        self.assertTrue(page.paste_tile.isEnabled())
        self.assertEqual(page.store.rates(), [])
        page.close()

    def test_rate_clipboard_parser_accepts_html_and_plain_text(self):
        html = "<table><tr><th>Nazwa</th><th>Wartość</th></tr><tr><td>Stypendium szkoleniowe (% zasiłku)</td><td>120%</td><td>01.01.2027</td></tr></table>"
        parsed_html = parse_rate_clipboard("", html)
        self.assertEqual(parsed_html[0]["key"], "training_percent")
        self.assertEqual(parsed_html[0]["value"], "120")
        self.assertEqual(parsed_html[0]["valid_from"], "2027-01-01")
        parsed_text = parse_rate_clipboard("Podstawowa kwota zasiłku (zł)\t1662,00\t01.01.2027")
        self.assertEqual(parsed_text[0]["key"], "benefit_grosze")
        self.assertEqual(parsed_text[0]["value"], "1662.00")
        self.assertEqual(parsed_text[0]["valid_from"], "2027-01-01")

    def test_screenshot_import_saves_selected_drafts_and_blocks_exact_duplicates(self):
        rows = parse_rate_ocr_records([
            RecognizedRow("Składka rentowa | 6,25 | % | 02.03.2027 | Bezterminowo", "", "", ""),
            RecognizedRow("Próg godzin szkolenia | 175 | godz. | 02.03.2027 | Bezterminowo", "", "", ""),
        ])
        dialog = RateImportDialog(None, self.store)
        dialog.append_rows(rows, image_number=1)
        self.assertEqual(dialog.selection_header.state, Qt.CheckState.Checked)
        dialog.table.item(1, 0).setCheckState(Qt.CheckState.Unchecked)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            dialog.commit()
        rates = self.store.rates()
        self.assertEqual(len(rates), 1)
        self.assertEqual((rates[0]["key"], rates[0]["value"], rates[0]["status"], rates[0]["source"]),
                         ("disability_percent", "6.25", "W edycji", "Schowek (lokalny OCR)"))
        self.assertIsNone(rates[0]["valid_to"])
        second = RateImportDialog(None, self.store, rows=rows[:1])
        self.assertEqual(second.table.item(0, 8).text(), "Duplikat")
        second.select_all(True)
        with patch.object(QMessageBox, "warning") as warning:
            second.commit()
        self.assertEqual(warning.call_args.args[1], "Duplikat")
        self.assertEqual(len(self.store.rates()), 1)

    def test_planner_calculates_groups_and_keeps_unapproved_zus_unknown(self):
        self.seed_rates()
        planner = self.make_planner(date(2027, 3, 1), date(2027, 4, 30), [150, 120], participants=5, eligible=1)
        self.assertGreater(planner.last_calculation["stipends_grosze"], 0)
        self.assertEqual(planner.zus_total.text(), "—")
        self.assertEqual(planner.cost_total.text(), "niepełny")
        self.assertIn("Brak zatwierdzonej stawki składki emerytalnej", planner.calculation_status.text())
        self.assertEqual(planner.last_calculation["stipends_grosze"], 1_801_640)
        planner.close()

    def test_one_full_month_and_hours_under_and_over_150_keep_results_without_zus(self):
        self.seed_rates()
        planner = self.make_planner(date(2027, 3, 1), date(2027, 3, 31), [150])
        full_month = planner.last_calculation["month_rows"][0]["total_grosze"]
        self.assertEqual(full_month, 199_440)
        planner.schedule.cellWidget(0, 3).setValue(80)
        self.assertIsNotNone(planner.last_calculation["month_rows"][0]["total_grosze"])
        self.assertLess(planner.last_calculation["month_rows"][0]["total_grosze"], full_month)
        self.assertIn("1 063,70", planner.scholarship_total.text().replace("\u00a0", " "))
        planner.close()

    def test_three_month_calculation_skips_missing_rate_month_only(self):
        for key, value in (("benefit_grosze", "1662"), ("training_percent", "120"), ("training_min_percent", "20"), ("training_min_hours", "150")):
            self.store.add_rate(key, value, "2027-01-01", "2027-01-31", "test", status="Zatwierdzona")
            self.store.add_rate(key, value, "2027-03-01", "", "test", status="Zatwierdzona")
        planner = self.make_planner(date(2027, 1, 1), date(2027, 3, 31), [150, 150, 150])
        rows = planner.last_calculation["month_rows"]
        self.assertEqual(len(rows), 3)
        self.assertIsNotNone(rows[0]["total_grosze"])
        self.assertIsNotNone(rows[1]["total_grosze"])
        self.assertIsNotNone(rows[2]["total_grosze"])
        self.assertEqual(planner.last_calculation["calculated_months"], 3)
        self.assertIn("luty 2027", planner.calculation_status.text().casefold())
        planner.close()

    def test_partial_month_does_not_block_adjacent_full_month(self):
        self.seed_rates()
        planner = self.make_planner(date(2027, 1, 15), date(2027, 2, 28), [100, 150])
        rows = planner.last_calculation["month_rows"]
        self.assertIsNotNone(rows[0]["total_grosze"])
        self.assertIsNotNone(rows[1]["total_grosze"])
        self.assertIn("17 dni okresu", planner.calculation_status.text())
        self.assertIn("art. 237", planner.calculation_status.text())
        self.assertEqual(planner.last_calculation["stipend_estimate_details"], [])
        plan = []
        planner.engage = lambda _, amounts: plan.append(amounts)
        planner.engage_calculation()
        self.assertEqual(plan, [{row["key"]: row["total_grosze"] for row in rows}])
        planner.close()

    def test_engagement_warning_identifies_month_rate_and_expiry_and_can_be_cancelled(self):
        self.seed_complete_rates()
        planner = self.make_planner(date(2027, 4, 1), date(2027, 4, 30), [150])
        self.addCleanup(planner.close)
        rates = planner._month_rates(planner.month_data[0])
        rates["benefit_grosze"] = rates["benefit_grosze"] | {"estimated": True, "valid_to": "2027-03-31"}
        saved = []
        seen = []
        planner.engage = lambda _, amounts: saved.append(amounts)

        def answer(caption):
            dialog = self.app.activeModalWidget()
            if isinstance(dialog, QMessageBox):
                seen.append(dialog.informativeText())
                next(button for button in dialog.buttons() if button.text() == caption).click()

        with patch.object(planner, "_month_rates", return_value=rates):
            QTimer.singleShot(0, lambda: answer("Wróć do kalkulatora"))
            planner.engage_calculation()
            self.assertEqual(saved, [])
            self.assertIn("Kwiecień 2027", seen[0])
            self.assertIn("podstawowa kwota zasiłku", seen[0])
            self.assertIn("31.03.2027", seen[0])
            QTimer.singleShot(0, lambda: answer("Zapisz plan"))
            planner.engage_calculation()
            self.assertEqual(saved, [{"2027-04": planner.last_calculation["stipends_grosze"]}])

    def test_rate_change_by_month_and_recalculation_refresh(self):
        self.seed_rates()
        planner = self.make_planner(date(2027, 2, 1), date(2027, 2, 28), [150])
        before = planner.last_calculation["stipends_grosze"]
        self.store.add_rate("training_percent", "150", "2027-02-01", "", "test waloryzacji", status="Zatwierdzona")
        with patch("PySide6.QtWidgets.QDialog.exec", return_value=QDialog.DialogCode.Rejected):
            planner.open_rates()
        self.assertNotEqual(planner.last_calculation["stipends_grosze"], before)
        self.assertEqual(planner.last_calculation["rates"][0]["training_percent"]["value"], "150")
        planner.close()

    def test_input_changes_recalculate_and_plan_reports_write_both_formats(self):
        self.seed_rates()
        planner = self.make_planner(date(2027, 3, 1), date(2027, 3, 31), [150])
        initial = planner.last_calculation["stipends_grosze"]
        planner.participants.setValue(3)
        self.assertGreater(planner.last_calculation["stipends_grosze"], initial)
        planner.schedule.cellWidget(0, 3).setValue(120)
        self.assertLess(planner.last_calculation["stipends_grosze"], initial * 3)
        for extension in ("xlsx", "pdf"):
            path = Path(self.temp.name) / f"plan.{extension}"
            write_report(path, planner.report(), extension)
            verify_report(path, extension)
        planner.close()

    def test_date_range_changes_rebuild_and_recalculate_months_automatically(self):
        self.seed_rates()
        planner = self.make_planner(date(2027, 3, 1), date(2027, 3, 31), [150])
        first_value = planner.last_calculation["stipends_grosze"]
        planner.end.setDate(QDate(2027, 4, 30))
        self.assertEqual(len(planner.month_data), 2)
        self.assertEqual(planner.month_data[0]["hours"], 150)
        self.assertIsNone(planner.month_data[1]["hours"])
        self.assertEqual(planner.last_calculation["month_rows"][0]["total_grosze"], first_value)
        planner.schedule.cellWidget(1, 3).setValue(120)
        self.assertIsNotNone(planner.last_calculation["month_rows"][1]["total_grosze"])
        planner.close()

    def test_save_and_reopen_calculation_keeps_month_values(self):
        self.seed_rates()
        planner = self.make_planner(date(2027, 3, 1), date(2027, 3, 31), [150])
        expected = planner.last_calculation["stipends_grosze"]
        with patch("pup_panel.stipend_calculator.QMessageBox.information"):
            planner.save_calculation()
        reopened = StipendTrainingPlanner(store_path=self.db_path)
        index = reopened.saved_combo.findData(planner.calculation_id)
        reopened.saved_combo.setCurrentIndex(index)
        self.assertEqual(reopened.last_calculation["stipends_grosze"], expected)
        self.assertEqual(reopened.schedule.item(0, 6).text(), planner._format_money(expected))
        planner.close(); reopened.close()

    def test_staged_report_builders_open_as_xlsx_and_pdf(self):
        report = TableReport("Test fikcyjny", (("Podsumowanie", "przykładowe dane"),),
                             (ReportColumn("Miesiąc", 16), ReportColumn("Kwota", 12, True)),
                             (("Marzec 2027", 12345),), ("RAZEM", 12345))
        for extension in ("xlsx", "pdf"):
            path = Path(self.temp.name) / f"raport.{extension}"
            write_report(path, report, extension)
            verify_report(path, extension)
            self.assertGreater(path.stat().st_size, 0)


if __name__ == "__main__":
    unittest.main()
