"""
Scheduler Manager — APScheduler Lifecycle
============================================
Manages APScheduler within the FastAPI lifespan.
All cron jobs fire on IST (Asia/Kolkata).

Fixes B5: AsyncIOScheduler MUST receive timezone parameter.
"""
import logging
from typing import Optional

logger = logging.getLogger(__name__)


class SchedulerManager:
    """
    Manages APScheduler lifecycle within FastAPI.

    Usage:
        manager = SchedulerManager()
        manager.configure(jobs)
        manager.start()
        ...
        manager.shutdown()
    """

    def __init__(self, timezone: Optional[str] = None):
        """
        Args:
            timezone: IANA timezone string. Defaults to settings.SCHEDULER_TIMEZONE.
        """
        from config.settings import settings

        self.timezone = timezone or settings.SCHEDULER_TIMEZONE
        self.scheduler = None
        self._jobs_configured = False

    def _create_scheduler(self):
        """Create the APScheduler instance with correct timezone (B5 fix)."""
        from apscheduler.schedulers.background import BackgroundScheduler
        from apscheduler.triggers.cron import CronTrigger

        # B5 fix: explicitly set timezone on the scheduler
        self.scheduler = BackgroundScheduler(timezone=self.timezone)
        logger.info(f"Scheduler created with timezone: {self.timezone}")

    def configure(self, jobs):
        """
        Register all scheduled jobs with cron triggers.

        Args:
            jobs: ScheduledJobs instance with all job methods.
        """
        from apscheduler.triggers.cron import CronTrigger

        if self.scheduler is None:
            self._create_scheduler()

        # ── Daily: AP Aging — every weekday at 8:00 AM IST ────────────
        self.scheduler.add_job(
            jobs.daily_ap_aging,
            CronTrigger(day_of_week="mon-fri", hour=8, minute=0),
            id="daily_ap_aging",
            name="Daily AP Aging Report",
            replace_existing=True,
        )

        # ── Daily: Anomaly Scan — every day at 7:00 AM IST ───────────
        self.scheduler.add_job(
            jobs.daily_anomaly_scan,
            CronTrigger(hour=7, minute=0),
            id="daily_anomaly_scan",
            name="Daily Financial Anomaly Scan",
            replace_existing=True,
        )

        # ── Daily: Activity digest — 6:30 PM IST (email + Daily_Digest sheet) ─
        self.scheduler.add_job(
            jobs.daily_agent_digest,
            CronTrigger(hour=18, minute=30),
            id="daily_agent_digest",
            name="Daily Agent Activity Digest",
            replace_existing=True,
        )

        # ── Weekly: Revenue Summary — every Monday at 9:00 AM IST ────
        self.scheduler.add_job(
            jobs.weekly_revenue_summary,
            CronTrigger(day_of_week="mon", hour=9, minute=0),
            id="weekly_revenue_summary",
            name="Weekly Revenue Summary",
            replace_existing=True,
        )

        # ── Weekly: Forecast Refresh — every Friday at 4:00 PM IST ───
        self.scheduler.add_job(
            jobs.weekly_forecast_refresh,
            CronTrigger(day_of_week="fri", hour=16, minute=0),
            id="weekly_forecast_refresh",
            name="Weekly Forecast Refresh",
            replace_existing=True,
        )

        # ── Monthly: Budget Variance — 1st of each month at 10:00 AM ─
        self.scheduler.add_job(
            jobs.monthly_budget_variance,
            CronTrigger(day=1, hour=10, minute=0),
            id="monthly_budget_variance",
            name="Monthly Budget Variance Report",
            replace_existing=True,
        )

        self._jobs_configured = True
        logger.info(
            f"Configured {len(self.scheduler.get_jobs())} scheduled jobs "
            f"(timezone: {self.timezone})"
        )

    def start(self):
        """Start the scheduler."""
        if self.scheduler is None:
            self._create_scheduler()
        if not self.scheduler.running:
            self.scheduler.start()
            logger.info("Scheduler started")

    def shutdown(self):
        """Gracefully shut down the scheduler."""
        if self.scheduler and self.scheduler.running:
            self.scheduler.shutdown(wait=True)
            logger.info("Scheduler shut down")

    def get_status(self) -> dict:
        """Get scheduler status and all job details."""
        if self.scheduler is None:
            return {"running": False, "jobs": []}

        jobs = []
        for job in self.scheduler.get_jobs():
            jobs.append({
                "id": job.id,
                "name": job.name,
                "next_run_time": (
                    job.next_run_time.isoformat() if job.next_run_time else None
                ),
                "trigger": str(job.trigger),
            })

        return {
            "running": self.scheduler.running,
            "timezone": self.timezone,
            "job_count": len(jobs),
            "jobs": jobs,
        }

    def trigger_job(self, job_id: str) -> dict:
        """Manually trigger a specific job (for testing)."""
        if self.scheduler is None:
            return {"error": "Scheduler not initialized"}

        job = self.scheduler.get_job(job_id)
        if job is None:
            return {"error": f"Job '{job_id}' not found"}

        # Run immediately
        job.modify(next_run_time=__import__("datetime").datetime.now(
            __import__("pytz").timezone(self.timezone)
        ))
        return {"status": "triggered", "job_id": job_id, "name": job.name}

    def pause_all(self):
        """Pause all scheduled jobs."""
        if self.scheduler:
            self.scheduler.pause()
            logger.info("All jobs paused")

    def resume_all(self):
        """Resume all scheduled jobs."""
        if self.scheduler:
            self.scheduler.resume()
            logger.info("All jobs resumed")
