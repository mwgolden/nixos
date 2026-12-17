"""Run events for the web UI: one JSON line per play, task and host result,
appended to the file named by NIXLAB_EVENTS_FILE. Does nothing when that
isn't set, so runs from a terminal are unaffected.

The web UI starts ansible-playbook with it set, and draws its run view
(a grid of hosts and tasks) from the file. Results carry only what the
grid needs: status, whether something changed, and a failure's message,
which no_log tasks hide.
"""

import json
import os
import time

from ansible.plugins.callback import CallbackBase

DOCUMENTATION = """
    name: nixlab_events
    type: aggregate
    short_description: Run events for the web UI
    description:
      - Writes plays, tasks and results as JSON lines to NIXLAB_EVENTS_FILE.
"""

MAX_MSG = 2000


class CallbackModule(CallbackBase):
    CALLBACK_VERSION = 2.0
    CALLBACK_TYPE = "aggregate"
    CALLBACK_NAME = "nixlab_events"
    CALLBACK_NEEDS_ENABLED = False

    def __init__(self):
        super().__init__()
        path = os.environ.get("NIXLAB_EVENTS_FILE")
        self.out = open(path, "a", buffering=1, encoding="utf-8") if path else None
        self.seq = 0

    def emit(self, kind, **data):
        if self.out is None:
            return
        self.seq += 1
        self.out.write(json.dumps({"seq": self.seq, "time": round(time.time(), 3), "type": kind, **data},
                                  default=str) + "\n")

    @staticmethod
    def _task(task):
        return {"task": task.get_name().strip(), "task_id": str(task._uuid)}

    def v2_playbook_on_start(self, playbook):
        self.emit("playbook", playbook=os.path.basename(getattr(playbook, "_file_name", "") or ""), pid=os.getpid())

    def v2_playbook_on_play_start(self, play):
        self.emit("play", play=play.get_name().strip())

    def v2_playbook_on_task_start(self, task, is_conditional):
        self.emit("task", **self._task(task))

    def v2_playbook_on_handler_task_start(self, task):
        self.emit("task", handler=True, **self._task(task))

    def v2_runner_on_start(self, host, task):
        self.emit("start", host=host.get_name(), **self._task(task))

    def _result(self, status, result, **extra):
        data = result.result if hasattr(result, "result") else result._result
        msg = None
        if status in ("failed", "unreachable"):
            if result.task.no_log:
                msg = "(hidden: the task has no_log set)"
            else:
                msg = data.get("msg") or data.get("stderr") or data.get("reason")
                if msg is not None and not isinstance(msg, str):
                    msg = json.dumps(msg, default=str)
                if msg and len(msg) > MAX_MSG:
                    msg = msg[:MAX_MSG] + "…"
        # What a deploy changes in the host's application settings
        # (roles/nixos_base), for the run view and the host's panel. Never
        # secret: secret-looking keys can't be saved there.
        facts = data.get("ansible_facts") or {}
        if isinstance(facts.get("nixos_base_app_settings_change"), dict):
            extra = {**extra, "app_settings": facts["nixos_base_app_settings_change"]}
        self.emit("result", status=status, host=result.host.get_name(), changed=bool(data.get("changed")),
                  msg=msg, **self._task(result.task), **extra)

    def v2_runner_on_ok(self, result):
        self._result("ok", result)

    def v2_runner_on_failed(self, result, ignore_errors=False):
        self._result("failed", result, ignored=bool(ignore_errors))

    def v2_runner_on_skipped(self, result):
        self._result("skipped", result)

    def v2_runner_on_unreachable(self, result):
        self._result("unreachable", result)

    def v2_playbook_on_stats(self, stats):
        hosts = {h: stats.summarize(h) for h in sorted(stats.processed)}
        self.emit("stats", hosts=hosts)
        if self.out is not None:
            self.out.close()
            self.out = None
