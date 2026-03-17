import os
from dotenv import load_dotenv
from datetime import datetime
from decimal import Decimal, InvalidOperation

from flask import Flask, flash, jsonify, redirect, render_template, request, url_for
from flask_apscheduler import APScheduler

from gad_store import BudgetStore, make_store
from sheets_sync import SheetsSync

load_dotenv()


APP_NAME = "GAD Budget Monitoring"
DB_FILENAME = "gad_budget.db"

# Path to your Google service-account credentials JSON.
# Loaded from GOOGLE_APPLICATION_CREDENTIALS in .env
CREDENTIALS_FILE = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "credentials.json")


def create_app() -> Flask:
    app = Flask(__name__)
    app.config["SECRET_KEY"] = os.environ.get("FLASK_SECRET_KEY", "dev-secret-change-me")
    app.config["DATABASE"] = os.path.join(app.root_path, DB_FILENAME)

    store = make_store(app.config["DATABASE"])
    app.extensions["budget_store"] = store

    # Google Sheets sync helper (credentials loaded lazily on first use)
    sync = SheetsSync(CREDENTIALS_FILE)
    app.extensions["sheets_sync"] = sync

    # --- Background Scheduler for 5-minute Auto-Sync ---
    scheduler = APScheduler()
    app.config["SCHEDULER_API_ENABLED"] = False # We don't need the API
    scheduler.init_app(app)

    @scheduler.task("interval", id="do_full_sync", minutes=5, misfire_grace_time=900)
    def scheduled_sync():
        with app.app_context():
            print(f"[{datetime.now()}] Starting background sync...")
            try:
                # Use a fresh sync instance if needed or the extension one
                res = sync.full_sync(app.config["DATABASE"])
                if res["ok"]:
                    print(f"[{datetime.now()}] Background sync complete.")
                else:
                    print(f"[{datetime.now()}] Background sync failed: {res.get('error')}")
            except Exception as e:
                print(f"[{datetime.now()}] Background sync error: {e}")

    scheduler.start()

    @app.get("/")
    def welcome():
        return render_template("welcome.html", app_name=APP_NAME)

    @app.get("/dashboard")
    def dashboard():
        s = get_store(app)
        data = s.dashboard()
        rows = data["by_category"]
        totals = data["totals"]
        recent = data["recent"]

        # Get summary data for the dashboard cards
        summary = s.get_summary()

        return render_template(
            "dashboard.html",
            app_name=APP_NAME,
            rows=rows,
            totals=totals,
            recent=recent,
            summary=summary,
        )

    @app.get("/tables")
    def tables():
        s = get_store(app)
        filters = {
            "office": (request.args.get("office") or "").strip(),
            "status": (request.args.get("status") or "").strip(),
            "q": (request.args.get("q") or "").strip(),
        }
        items = s.list_items(filters=filters)
        distinct = s.distinct()

        return render_template(
            "tables.html",
            app_name=APP_NAME,
            items=items,
            distinct=distinct,
            filters=filters,
        )

    @app.post("/tables/add")
    def add_budget():
        data = parse_budget_form(request.form)
        if not data["ok"]:
            flash(data["error"], "danger")
            return redirect(url_for("tables"))

        s = get_store(app)
        new_id = s.add_item(data)

        # Push new row to Google Sheets (non-blocking: warn on failure)
        sync = get_sync(app)
        if sync and new_id:
            try:
                sync.push_budget_row(app.config["DATABASE"], new_id)
            except Exception as exc:
                flash(f"Record saved locally but Sheets sync failed: {exc}", "warning")

        flash("Record added successfully.", "success")
        return redirect(url_for("tables"))

    @app.get("/tables/<int:item_id>/edit")
    def edit_budget(item_id: int):
        s = get_store(app)
        row = s.get_item(item_id)
        if row is None:
            flash("Item not found.", "warning")
            return redirect(url_for("tables"))
        return render_template("edit.html", app_name=APP_NAME, item=row)

    @app.post("/tables/<int:item_id>/edit")
    def edit_budget_post(item_id: int):
        s = get_store(app)
        existing = s.get_item(item_id)
        if existing is None:
            flash("Item not found.", "warning")
            return redirect(url_for("tables"))

        data = parse_budget_form(request.form)
        if not data["ok"]:
            flash(data["error"], "danger")
            return redirect(url_for("edit_budget", item_id=item_id))

        s.update_item(item_id, data)

        # Push updated row to Google Sheets
        sync = get_sync(app)
        if sync:
            try:
                sync.push_budget_row(app.config["DATABASE"], item_id)
            except Exception as exc:
                flash(f"Record saved locally but Sheets sync failed: {exc}", "warning")

        flash("Record updated successfully.", "success")
        return redirect(url_for("tables"))

    @app.post("/tables/<int:item_id>/delete")
    def delete_budget(item_id: int):
        s = get_store(app)
        row = s.get_item(item_id)
        obl_no = (row or {}).get("obligation_number", "")
        row_no = (row or {}).get("no", "")
        s.delete_item(item_id)

        # Remove row from Google Sheets
        sync = get_sync(app)
        if sync and (obl_no or row_no):
            try:
                sync.delete_budget_row(app.config["DATABASE"], row_no, obl_no)
            except Exception as exc:
                flash(f"Record deleted locally but Sheets sync failed: {exc}", "warning")

        flash("Record deleted.", "success")
        return redirect(url_for("tables"))

    # ──────────────────────────────────
    # Google Sheets full sync
    # ──────────────────────────────────
    @app.post("/sync")
    def sheets_sync():
        sync = get_sync(app)
        if sync is None:
            flash("Google Sheets sync is not configured (credentials.json missing).", "warning")
            return redirect(request.referrer or url_for("dashboard"))
        try:
            result = sync.full_sync(app.config["DATABASE"])
            if result["ok"]:
                tabs = result.get("tabs", {})
                mon  = tabs.get("monitoring", {})
                summ = tabs.get("summary", {})
                exp  = tabs.get("expenditures", {})
                aip  = tabs.get("aip_programs", {})
                flash(
                    f"Sync complete — "
                    f"Monitoring: {mon.get('pulled',0)} pulled / {mon.get('pushed',0)} pushed | "
                    f"Summary: {summ.get('offices',0)} offices | "
                    f"Expenditures: {exp.get('rows',0)} rows | "
                    f"AIP Programs: {aip.get('rows',0)} rows",
                    "success",
                )
            else:
                flash(f"Sync encountered an error: {result.get('error')}", "danger")
        except FileNotFoundError as exc:
            flash(str(exc), "danger")
        except Exception as exc:
            flash(f"Sync failed: {exc}", "danger")
        return redirect(request.referrer or url_for("dashboard"))

    # ──────────────────────────────────
    # NEW: Summary page
    # ──────────────────────────────────
    @app.get("/summary")
    def summary():
        s = get_store(app)
        data = s.get_summary()
        return render_template(
            "summary.html",
            app_name=APP_NAME,
            grand=data["grand"],
            offices=data["offices"],
        )

    # ──────────────────────────────────
    # NEW: Expenditures page (LBP2)
    # ──────────────────────────────────
    @app.get("/expenditures")
    def expenditures():
        s = get_store(app)
        items = s.list_expenditures()
        return render_template(
            "expenditures.html",
            app_name=APP_NAME,
            items=items,
        )

    # ──────────────────────────────────
    # NEW: AIP Programs page (LBP4)
    # ──────────────────────────────────
    @app.get("/aip-programs")
    def aip_programs():
        s = get_store(app)
        items = s.list_aip_programs()
        return render_template(
            "aip_programs.html",
            app_name=APP_NAME,
            items=items,
        )

    # --- Expenditures CRUD ---
    @app.post("/expenditures/add")
    def add_expenditure():
        data = parse_expenditure_form(request.form)
        if not data["ok"]:
            flash(data["error"], "danger")
            return redirect(url_for("expenditures"))
        s = get_store(app)
        new_id = s.add_expenditure(data)
        
        # Push to Google Sheets
        sync = get_sync(app)
        if sync and new_id:
            try:
                sync.push_expenditure_row(app.config["DATABASE"], new_id)
            except Exception as exc:
                flash(f"Expenditure added but Sheets sync failed: {exc}", "warning")

        flash("Expenditure added.", "success")
        return redirect(url_for("expenditures"))

    @app.get("/expenditures/<int:item_id>/edit")
    def edit_expenditure(item_id: int):
        s = get_store(app)
        row = s.get_expenditure(item_id)
        if not row:
            flash("Not found.", "warning")
            return redirect(url_for("expenditures"))
        return render_template("edit_expenditure.html", app_name=APP_NAME, item=row)

    @app.post("/expenditures/<int:item_id>/edit")
    def edit_expenditure_post(item_id: int):
        data = parse_expenditure_form(request.form)
        if not data["ok"]:
            flash(data["error"], "danger")
            return redirect(url_for("edit_expenditure", item_id=item_id))
        s = get_store(app)
        s.update_expenditure(item_id, data)

        # Push to Google Sheets
        sync = get_sync(app)
        if sync:
            try:
                sync.push_expenditure_row(app.config["DATABASE"], item_id)
            except Exception as exc:
                flash(f"Expenditure updated but Sheets sync failed: {exc}", "warning")

        flash("Expenditure updated.", "success")
        return redirect(url_for("expenditures"))

    @app.post("/expenditures/<int:item_id>/delete")
    def delete_expenditure(item_id: int):
        s = get_store(app)
        row = s.get_expenditure(item_id)
        obj_name = (row or {}).get("object_name", "")
        s.delete_expenditure(item_id)
        
        # Remove from Sheets
        sync = get_sync(app)
        if sync and obj_name:
            try:
                sync.delete_expenditure_row(obj_name)
            except Exception as exc:
                flash(f"Expenditure deleted locally but Sheets sync failed: {exc}", "warning")

        flash("Expenditure deleted.", "success")
        return redirect(url_for("expenditures"))

    # --- AIP Programs CRUD ---
    @app.post("/aip-programs/add")
    def add_aip_program():
        data = parse_aip_form(request.form)
        if not data["ok"]:
            flash(data["error"], "danger")
            return redirect(url_for("aip_programs"))
        s = get_store(app)
        new_id = s.add_aip_program(data)

        # Push to Google Sheets
        sync = get_sync(app)
        if sync and new_id:
            try:
                sync.push_aip_program_row(app.config["DATABASE"], new_id)
            except Exception as exc:
                flash(f"AIP Program added but Sheets sync failed: {exc}", "warning")

        flash("AIP Program added.", "success")
        return redirect(url_for("aip_programs"))

    @app.get("/aip-programs/<int:item_id>/edit")
    def edit_aip_program(item_id: int):
        s = get_store(app)
        row = s.get_aip_program(item_id)
        if not row:
            flash("Not found.", "warning")
            return redirect(url_for("aip_programs"))
        return render_template("edit_aip_program.html", app_name=APP_NAME, item=row)

    @app.post("/aip-programs/<int:item_id>/edit")
    def edit_aip_program_post(item_id: int):
        data = parse_aip_form(request.form)
        if not data["ok"]:
            flash(data["error"], "danger")
            return redirect(url_for("edit_aip_program", item_id=item_id))
        s = get_store(app)
        s.update_aip_program(item_id, data)

        # Push to Google Sheets
        sync = get_sync(app)
        if sync:
            try:
                sync.push_aip_program_row(app.config["DATABASE"], item_id)
            except Exception as exc:
                flash(f"AIP Program updated but Sheets sync failed: {exc}", "warning")

        flash("AIP Program updated.", "success")
        return redirect(url_for("aip_programs"))

    @app.post("/aip-programs/<int:item_id>/delete")
    def delete_aip_program(item_id: int):
        s = get_store(app)
        row = s.get_aip_program(item_id)
        desc = (row or {}).get("description", "")
        s.delete_aip_program(item_id)

        # Remove from Sheets
        sync = get_sync(app)
        if sync and desc:
            try:
                sync.delete_aip_program_row(desc)
            except Exception as exc:
                flash(f"AIP Program deleted locally but Sheets sync failed: {exc}", "warning")

        flash("AIP Program deleted.", "success")
        return redirect(url_for("aip_programs"))

    @app.get("/api/dashboard/summary")
    def api_dashboard_summary():
        s = get_store(app)
        data = s.dashboard()
        totals = data["totals"]
        by_category = [
            {"category": r["category"], "allocated": r["allocated"], "disbursed": r["disbursed"]}
            for r in data["by_category"]
        ]
        return jsonify({"totals": totals, "by_category": by_category})

    return app


def get_store(app: Flask) -> BudgetStore:
    return app.extensions["budget_store"]


def get_sync(app: Flask) -> SheetsSync | None:
    """Return the SheetsSync instance, or None if credentials file is absent."""
    sync: SheetsSync = app.extensions.get("sheets_sync")
    if sync is None:
        return None
    creds = CREDENTIALS_FILE
    if not os.path.exists(creds):
        return None
    return sync


def parse_budget_form(form) -> dict:
    office = (form.get("office") or "").strip()
    status = (form.get("status") or "").strip() or "Planned"

    if not office:
        return {"ok": False, "error": "Office is required."}

    try:
        ppa_allotted_budget = to_money(form.get("ppa_allotted_budget"))
        proposed_budget = to_money(form.get("proposed_budget"))
        actual_obligation = to_money(form.get("actual_obligation"))
        actual_remaining_budget = to_money(form.get("actual_remaining_budget"))
    except ValueError as e:
        return {"ok": False, "error": str(e)}

    return {
        "ok": True,
        "no": (form.get("no") or "").strip(),
        "date": (form.get("date") or "").strip(),
        "office": office,
        "status": status,
        "particulars": (form.get("particulars") or "").strip(),
        "pow_title": (form.get("pow_title") or "").strip(),
        "pow_date_of_activity": (form.get("pow_date_of_activity") or "").strip(),
        "reference_code": (form.get("reference_code") or "").strip(),
        "ppa_allotted_budget": float(ppa_allotted_budget),
        "ppa_description": (form.get("ppa_description") or "").strip(),
        "accounts": (form.get("accounts") or "").strip(),
        "account_code": (form.get("account_code") or "").strip(),
        "proposed_budget": float(proposed_budget),
        "actual_obligation": float(actual_obligation),
        "payee": (form.get("payee") or "").strip(),
        "caf": (form.get("caf") or "").strip(),
        "obligation_number": (form.get("obligation_number") or "").strip(),
        "venue_food_honorarium": (form.get("venue_food_honorarium") or "").strip(),
        "actual_remaining_budget": float(actual_remaining_budget),
        "remarks": (form.get("remarks") or "").strip(),
    }


def parse_expenditure_form(form) -> dict:
    obj_name = (form.get("object_name") or "").strip()
    if not obj_name:
        return {"ok": False, "error": "Object name is required."}
    try:
        allotted = to_money(form.get("allotted_budget"))
        earnmarked = to_money(form.get("earnmarked"))
        obligated = to_money(form.get("actual_obligated"))
    except ValueError as e:
        return {"ok": False, "error": str(e)}

    return {
        "ok": True,
        "no": (form.get("no") or "").strip(),
        "object_name": obj_name,
        "account_code": (form.get("account_code") or "").strip(),
        "allotted_budget": float(allotted),
        "earnmarked": float(earnmarked),
        "actual_obligated": float(obligated),
    }


def parse_aip_form(form) -> dict:
    desc = (form.get("description") or "").strip()
    if not desc:
        return {"ok": False, "error": "Description is required."}
    try:
        ps = to_money(form.get("ps_budget"))
        mooe = to_money(form.get("mooe_budget"))
        co = to_money(form.get("co_budget"))
        earn = to_money(form.get("earnmarked"))
        obl = to_money(form.get("obligated"))
    except ValueError as e:
        return {"ok": False, "error": str(e)}

    return {
        "ok": True,
        "ref_code": (form.get("ref_code") or "").strip(),
        "office": (form.get("office") or "").strip(),
        "description": desc,
        "ps_budget": float(ps),
        "mooe_budget": float(mooe),
        "co_budget": float(co),
        "earnmarked": float(earn),
        "obligated": float(obl),
        "status": (form.get("status") or "").strip(),
        "quarterly_schedule": (form.get("quarterly_schedule") or "").strip(),
        "is_header": 1 if form.get("is_header") == "on" else 0,
    }


def to_money(val) -> Decimal:
    s = (val or "").strip()
    if not s:
        return Decimal("0")
    s = s.replace(",", "")
    try:
        d = Decimal(s)
    except InvalidOperation:
        raise ValueError("Amounts must be numeric (example: 120000 or 120000.50).")
    return d.quantize(Decimal("0.01"))


app = create_app()


if __name__ == "__main__":
    app.run(debug=True)
