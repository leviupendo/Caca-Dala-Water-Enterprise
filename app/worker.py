"""Background jobs."""
from app.audit import write_audit
from app.timeutil import eat_today


def daily_close(session_factory) -> dict:
    """Runs at 23:55 EAT: records the day's numbers in the audit log."""
    from app.reports_logic import money_report

    with session_factory() as db:
        today = eat_today()
        summary = money_report(db, today, today)
        headline = {"money_in": summary["money_in"]["total"], "expenses": summary["expenses"]["total"], "net_cash": summary["net_cash"], "sales": summary["sales"]["total"], "owed": summary["owed"]["total"]}
        write_audit(db, "worker", "daily_close", "report", str(today), headline)
        db.commit()
        return summary


def weekly_backup(session_factory) -> dict:
    """Sunday 20:00 EAT: save the week's backup and email it."""
    from app.backup import run_backup

    return run_backup(session_factory)


def catch_up_backup(session_factory) -> None:
    from app.backup import needs_catch_up, run_backup

    with session_factory() as db:
        due = needs_catch_up(db)
    if due:
        run_backup(session_factory)
