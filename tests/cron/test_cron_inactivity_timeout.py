"""Tests for cron job inactivity-based timeout.

Tests cover:
- Active agent runs indefinitely (no inactivity timeout)
- Idle agent triggers inactivity timeout with diagnostic info
- Unlimited timeout (HERMES_CRON_TIMEOUT=0)
- Backward compat: HERMES_CRON_TIMEOUT env var still works
- Error message includes activity summary
- In-flight-response grace window (HERMES_CRON_TIMEOUT_GRACE) for
  "waiting for ..." activity descriptions
"""

import concurrent.futures
import os
import sys
import time
from pathlib import Path


# Ensure project root is importable
sys.path.insert(0, str(Path(__file__).parent.parent.parent))


class FakeAgent:
    """Mock agent with controllable activity summary for timeout tests."""

    def __init__(self, idle_seconds=0.0, activity_desc="tool_call",
                 current_tool=None, api_call_count=5, max_iterations=90):
        self._idle_seconds = idle_seconds
        self._activity_desc = activity_desc
        self._current_tool = current_tool
        self._api_call_count = api_call_count
        self._max_iterations = max_iterations
        self._interrupted = False
        self._interrupt_msg = None

    def get_activity_summary(self):
        return {
            "last_activity_ts": time.time() - self._idle_seconds,
            "last_activity_desc": self._activity_desc,
            "seconds_since_activity": self._idle_seconds,
            "current_tool": self._current_tool,
            "api_call_count": self._api_call_count,
            "max_iterations": self._max_iterations,
        }

    def interrupt(self, msg):
        self._interrupted = True
        self._interrupt_msg = msg

    def run_conversation(self, prompt):
        """Simulate a quick agent run that finishes immediately."""
        return {"final_response": "Done", "messages": []}


class SlowFakeAgent(FakeAgent):
    """Agent that runs for a while, simulating active work then going idle."""

    def __init__(self, run_duration=0.5, idle_after=None, **kwargs):
        super().__init__(**kwargs)
        self._run_duration = run_duration
        self._idle_after = idle_after  # seconds before becoming idle
        self._start_time = None

    def get_activity_summary(self):
        summary = super().get_activity_summary()
        if self._idle_after is not None and self._start_time:
            elapsed = time.time() - self._start_time
            if elapsed > self._idle_after:
                # Agent has gone idle
                idle_time = elapsed - self._idle_after
                summary["seconds_since_activity"] = idle_time
                summary["last_activity_desc"] = "api_call_streaming"
            else:
                summary["seconds_since_activity"] = 0.0
        return summary

    def run_conversation(self, prompt):
        self._start_time = time.time()
        time.sleep(self._run_duration)
        return {"final_response": "Completed after work", "messages": []}


class InFlightGraceAgent(FakeAgent):
    """Simulates: active -> waiting on a provider response -> (maybe) resumes.

    Timeline relative to run start:
      [0, active_until)          idle=0,  desc="tool_call"
      [active_until, resume_at)  idle grows, desc=waiting_desc ("waiting for ...")
      [resume_at, run_duration)  idle=0,  desc="tool_call"  (response arrived)

    If ``resume_at`` is None, activity never resumes — idle grows unbounded
    with ``waiting_desc`` for the life of the run (models the dead-provider
    case where grace also expires).
    """

    def __init__(self, active_until, resume_at, run_duration,
                 waiting_desc="waiting for non-streaming API response", **kwargs):
        super().__init__(**kwargs)
        self._active_until = active_until
        self._resume_at = resume_at
        self._run_duration = run_duration
        self._waiting_desc = waiting_desc
        self._start_time = None

    def get_activity_summary(self):
        summary = super().get_activity_summary()
        if self._start_time is None:
            return summary
        elapsed = time.time() - self._start_time
        if elapsed < self._active_until:
            summary["seconds_since_activity"] = 0.0
            summary["last_activity_desc"] = "tool_call"
        elif self._resume_at is not None and elapsed >= self._resume_at:
            summary["seconds_since_activity"] = 0.0
            summary["last_activity_desc"] = "tool_call"
        else:
            summary["seconds_since_activity"] = elapsed - self._active_until
            summary["last_activity_desc"] = self._waiting_desc
        return summary

    def run_conversation(self, prompt):
        self._start_time = time.time()
        time.sleep(self._run_duration)
        return {"final_response": "Completed after grace", "messages": []}


class TestInactivityTimeout:
    """Test the inactivity-based timeout polling loop in cron scheduler."""

    def test_active_agent_completes_normally(self):
        """An agent that finishes quickly should return its result."""
        agent = FakeAgent(idle_seconds=0.0)
        _cron_inactivity_limit = 10.0
        _POLL_INTERVAL = 0.1

        pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        future = pool.submit(agent.run_conversation, "test prompt")
        _inactivity_timeout = False

        result = None
        while True:
            done, _ = concurrent.futures.wait({future}, timeout=_POLL_INTERVAL)
            if done:
                result = future.result()
                break
            _idle_secs = 0.0
            if hasattr(agent, "get_activity_summary"):
                _act = agent.get_activity_summary()
                _idle_secs = _act.get("seconds_since_activity", 0.0)
            if _idle_secs >= _cron_inactivity_limit:
                _inactivity_timeout = True
                break

        pool.shutdown(wait=False)
        assert result is not None
        assert result["final_response"] == "Done"
        assert not _inactivity_timeout
        assert not agent._interrupted

    def test_idle_agent_triggers_timeout(self):
        """An agent that goes idle should be detected and interrupted."""
        # Agent will run for 0.3s, then become idle after 0.1s of that
        agent = SlowFakeAgent(
            run_duration=5.0,  # would run forever without timeout
            idle_after=0.1,    # goes idle almost immediately
            activity_desc="api_call_streaming",
            current_tool="web_search",
            api_call_count=3,
            max_iterations=50,
        )

        _cron_inactivity_limit = 0.5  # 0.5s inactivity triggers timeout
        _POLL_INTERVAL = 0.1

        pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        future = pool.submit(agent.run_conversation, "test prompt")
        _inactivity_timeout = False

        result = None
        while True:
            done, _ = concurrent.futures.wait({future}, timeout=_POLL_INTERVAL)
            if done:
                result = future.result()
                break
            _idle_secs = 0.0
            if hasattr(agent, "get_activity_summary"):
                try:
                    _act = agent.get_activity_summary()
                    _idle_secs = _act.get("seconds_since_activity", 0.0)
                except Exception:
                    pass
            if _idle_secs >= _cron_inactivity_limit:
                _inactivity_timeout = True
                break

        pool.shutdown(wait=False, cancel_futures=True)
        assert _inactivity_timeout is True
        assert result is None  # Never got a result — interrupted

    def test_unlimited_timeout(self):
        """HERMES_CRON_TIMEOUT=0 means no timeout at all."""
        agent = FakeAgent(idle_seconds=0.0)
        _cron_inactivity_limit = None  # unlimited

        pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        future = pool.submit(agent.run_conversation, "test prompt")

        # With unlimited, we just await the result directly.
        result = future.result()
        pool.shutdown(wait=False)

        assert result["final_response"] == "Done"

    def _parse_cron_timeout(self, raw_value):
        """Mirror the defensive parsing logic from cron/scheduler.py run_job()."""
        if raw_value:
            try:
                return float(raw_value)
            except (ValueError, TypeError):
                return 600.0
        return 600.0

    def test_timeout_env_var_parsing(self, monkeypatch):
        """HERMES_CRON_TIMEOUT env var is respected."""
        monkeypatch.setenv("HERMES_CRON_TIMEOUT", "1200")
        raw = os.getenv("HERMES_CRON_TIMEOUT", "").strip()
        _cron_timeout = self._parse_cron_timeout(raw)
        assert _cron_timeout == 1200.0

        _cron_inactivity_limit = _cron_timeout if _cron_timeout > 0 else None
        assert _cron_inactivity_limit == 1200.0

    def test_timeout_zero_means_unlimited(self, monkeypatch):
        """HERMES_CRON_TIMEOUT=0 yields None (unlimited)."""
        monkeypatch.setenv("HERMES_CRON_TIMEOUT", "0")
        raw = os.getenv("HERMES_CRON_TIMEOUT", "").strip()
        _cron_timeout = self._parse_cron_timeout(raw)
        _cron_inactivity_limit = _cron_timeout if _cron_timeout > 0 else None
        assert _cron_inactivity_limit is None

    def test_timeout_invalid_value_falls_back_to_default(self, monkeypatch):
        """HERMES_CRON_TIMEOUT=abc should fall back to 600s, not raise ValueError."""
        monkeypatch.setenv("HERMES_CRON_TIMEOUT", "abc")
        raw = os.getenv("HERMES_CRON_TIMEOUT", "").strip()
        _cron_timeout = self._parse_cron_timeout(raw)
        assert _cron_timeout == 600.0
        _cron_inactivity_limit = _cron_timeout if _cron_timeout > 0 else None
        assert _cron_inactivity_limit == 600.0

    def test_timeout_empty_string_uses_default(self, monkeypatch):
        """HERMES_CRON_TIMEOUT='' (empty) should use the 600s default."""
        monkeypatch.setenv("HERMES_CRON_TIMEOUT", "")
        raw = os.getenv("HERMES_CRON_TIMEOUT", "").strip()
        _cron_timeout = self._parse_cron_timeout(raw)
        assert _cron_timeout == 600.0

    def test_timeout_error_includes_diagnostics(self):
        """The TimeoutError message should include last activity info."""
        agent = SlowFakeAgent(
            run_duration=5.0,
            idle_after=0.05,
            activity_desc="api_call_streaming",
            current_tool="delegate_task",
            api_call_count=7,
            max_iterations=90,
        )

        _cron_inactivity_limit = 0.3
        _POLL_INTERVAL = 0.1

        pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        future = pool.submit(agent.run_conversation, "test")
        _inactivity_timeout = False

        while True:
            done, _ = concurrent.futures.wait({future}, timeout=_POLL_INTERVAL)
            if done:
                break
            _idle_secs = 0.0
            if hasattr(agent, "get_activity_summary"):
                try:
                    _act = agent.get_activity_summary()
                    _idle_secs = _act.get("seconds_since_activity", 0.0)
                except Exception:
                    pass
            if _idle_secs >= _cron_inactivity_limit:
                _inactivity_timeout = True
                break

        pool.shutdown(wait=False, cancel_futures=True)
        assert _inactivity_timeout

        # Build the diagnostic message like the scheduler does
        _activity = agent.get_activity_summary()
        _last_desc = _activity.get("last_activity_desc", "unknown")
        _secs_ago = _activity.get("seconds_since_activity", 0)

        err_msg = (
            f"Cron job 'test-job' idle for "
            f"{int(_secs_ago)}s (limit {int(_cron_inactivity_limit)}s) "
            f"— last activity: {_last_desc}"
        )
        assert "idle for" in err_msg
        assert "api_call_streaming" in err_msg

    def test_agent_without_activity_summary_uses_wallclock_fallback(self):
        """If agent lacks get_activity_summary, idle_secs stays 0 (never times out).
        
        This ensures backward compat if somehow an old agent is used.
        The polling loop will eventually complete when the task finishes.
        """
        class BareAgent:
            def run_conversation(self, prompt):
                return {"final_response": "no activity tracker", "messages": []}

        agent = BareAgent()
        _cron_inactivity_limit = 0.1  # tiny limit
        _POLL_INTERVAL = 0.1

        pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        future = pool.submit(agent.run_conversation, "test")
        _inactivity_timeout = False

        while True:
            done, _ = concurrent.futures.wait({future}, timeout=_POLL_INTERVAL)
            if done:
                result = future.result()
                break
            _idle_secs = 0.0
            if hasattr(agent, "get_activity_summary"):
                try:
                    _act = agent.get_activity_summary()
                    _idle_secs = _act.get("seconds_since_activity", 0.0)
                except Exception:
                    pass
            if _idle_secs >= _cron_inactivity_limit:
                _inactivity_timeout = True
                break

        pool.shutdown(wait=False)
        # Should NOT have timed out — bare agent has no get_activity_summary
        assert not _inactivity_timeout
        assert result["final_response"] == "no activity tracker"


class TestInFlightResponseGrace:
    """Tests for the HERMES_CRON_TIMEOUT_GRACE in-flight-response grace window.

    Mirrors the poll loop added in cron/scheduler.py run_job(): when the idle
    limit trips while last_activity_desc starts with "waiting for" (an
    in-flight provider call), the watchdog grants a grace window instead of
    killing immediately; activity resuming (idle_secs dropping back below the
    limit) cancels the grace outright.
    """

    def _run_poll_loop(self, agent, cron_inactivity_limit, cron_grace,
                        poll_interval=0.03, prompt="test prompt"):
        """Mirror of the run_job() inactivity/grace poll loop."""
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        future = pool.submit(agent.run_conversation, prompt)
        result = None
        inactivity_timeout = False
        grace_deadline = None
        while True:
            done, _ = concurrent.futures.wait({future}, timeout=poll_interval)
            if done:
                result = future.result()
                break
            idle_secs = 0.0
            idle_desc = ""
            if hasattr(agent, "get_activity_summary"):
                try:
                    act = agent.get_activity_summary()
                    idle_secs = act.get("seconds_since_activity", 0.0)
                    idle_desc = str(act.get("last_activity_desc") or "")
                except Exception:
                    pass
            if idle_secs < cron_inactivity_limit:
                grace_deadline = None
                continue
            if cron_grace > 0 and idle_desc.startswith("waiting for"):
                if grace_deadline is None:
                    grace_deadline = time.monotonic() + cron_grace
                if time.monotonic() < grace_deadline:
                    continue
            inactivity_timeout = True
            break
        pool.shutdown(wait=False, cancel_futures=True)
        return result, inactivity_timeout, grace_deadline

    def _parse_cron_grace(self, raw_value):
        """Mirror the defensive parsing logic for HERMES_CRON_TIMEOUT_GRACE."""
        if raw_value:
            try:
                return max(0.0, float(raw_value))
            except (ValueError, TypeError):
                return 300.0
        return 300.0

    def test_grace_window_survives_inflight_response_then_resumes(self):
        """Idle hits the limit mid "waiting for" API call — grace holds it
        alive; once activity resumes (response arrives) the run completes
        normally, never flagged as timed out."""
        agent = InFlightGraceAgent(
            active_until=0.06,
            resume_at=0.30,
            run_duration=0.45,
            waiting_desc="waiting for non-streaming API response",
        )
        result, inactivity_timeout, grace_deadline = self._run_poll_loop(
            agent, cron_inactivity_limit=0.15, cron_grace=0.5,
        )
        assert not inactivity_timeout
        assert grace_deadline is None  # cancelled once activity resumed
        assert result is not None
        assert result["final_response"] == "Completed after grace"

    def test_non_waiting_desc_killed_at_limit_no_grace(self):
        """A stuck tool (not an in-flight API call) still gets killed right
        at the base limit — grace only applies to 'waiting for ...' descs."""
        agent = SlowFakeAgent(
            run_duration=5.0,
            idle_after=0.0,
            activity_desc="tool_call",  # stuck tool, not "waiting for ..."
        )
        result, inactivity_timeout, grace_deadline = self._run_poll_loop(
            agent, cron_inactivity_limit=0.1, cron_grace=0.5,
        )
        assert inactivity_timeout is True
        assert result is None
        assert grace_deadline is None  # grace never engaged

    def test_grace_expires_when_no_response_arrives(self):
        """desc stays 'waiting for ...' and idle keeps growing past the
        limit + grace with no resumption — killed once grace also expires,
        and the TimeoutError message says so."""
        agent = InFlightGraceAgent(
            active_until=0.0,
            resume_at=None,  # never resumes
            run_duration=5.0,
            waiting_desc="waiting for non-streaming API response",
        )
        cron_inactivity_limit = 0.1
        cron_grace = 0.15
        result, inactivity_timeout, grace_deadline = self._run_poll_loop(
            agent, cron_inactivity_limit=cron_inactivity_limit, cron_grace=cron_grace,
        )
        assert inactivity_timeout is True
        assert result is None
        assert grace_deadline is not None  # grace was granted, then expired

        # Build the diagnostic message like the scheduler does.
        activity = agent.get_activity_summary()
        last_desc = activity.get("last_activity_desc", "unknown")
        secs_ago = activity.get("seconds_since_activity", 0)
        grace_note = (
            f" + {int(cron_grace)}s in-flight-response grace, no response arrived"
            if grace_deadline is not None else ""
        )
        err_msg = (
            f"Cron job 'test-job' idle for "
            f"{int(secs_ago)}s (limit {int(cron_inactivity_limit)}s"
            f"{grace_note}) — last activity: {last_desc}"
        )
        assert "grace" in err_msg
        assert "no response arrived" in err_msg

    def test_grace_zero_disables_grace_kills_at_limit_mid_api_call(self, monkeypatch):
        """HERMES_CRON_TIMEOUT_GRACE=0 restores the pre-grace behavior: killed
        right at the limit even while a "waiting for ..." call is in flight."""
        monkeypatch.setenv("HERMES_CRON_TIMEOUT_GRACE", "0")
        raw = os.getenv("HERMES_CRON_TIMEOUT_GRACE", "").strip()
        cron_grace = self._parse_cron_grace(raw)
        assert cron_grace == 0.0

        agent = InFlightGraceAgent(
            active_until=0.0,
            resume_at=None,
            run_duration=5.0,
            waiting_desc="waiting for non-streaming API response",
        )
        result, inactivity_timeout, grace_deadline = self._run_poll_loop(
            agent, cron_inactivity_limit=0.1, cron_grace=cron_grace,
        )
        assert inactivity_timeout is True
        assert result is None
        assert grace_deadline is None  # grace disabled — never engaged


class TestSysPathOrdering:
    """Test that sys.path is set before repo-level imports."""

    def test_hermes_time_importable(self):
        """hermes_time should be importable when cron.scheduler loads."""
        # This import would fail if sys.path.insert comes after the import
        from cron.scheduler import _hermes_now
        assert callable(_hermes_now)

    def test_hermes_constants_importable(self):
        """hermes_constants should be importable from cron context."""
        from hermes_constants import get_hermes_home
        assert callable(get_hermes_home)
