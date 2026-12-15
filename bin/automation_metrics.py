"""Private per-ticket measurements. No prompts, tool arguments or logs in summaries."""
from collections import Counter
import hashlib
import json
import time


def day(now):
    return time.strftime("%Y-%m-%d", time.gmtime(now))


def record(root, job, event, **values):
    now = time.time()
    row = dict(issue=job["issue"], ticket=job["ticket"], at=int(now), event=event, **values)
    with (root / f"metrics-{day(now)}.jsonl").open("a") as out:
        out.write(json.dumps(row, sort_keys=True) + "\n")


def summarize(root, date):
    path = root / f"metrics-{date}.jsonl"
    tickets = {}
    if path.exists():
        for line in path.read_text().splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue  # interrupted last append
            ticket = tickets.setdefault(row["ticket"], {"events": Counter(), "tokens": Counter(),
                "calls": Counter(), "seconds": Counter(), "findings": Counter(), "ci_wait_seconds": 0,
                "tool_failures": 0, "elapsed_seconds": 0})
            ticket["events"][row["event"]] += 1
            if row["event"] == "session":
                ticket["tokens"].update(row["tokens"])
                ticket["calls"][row["role"]] += 1
                ticket["seconds"][row["role"]] += row["seconds"]
                ticket["calls"].update(row.get("delegations", {}))
                ticket["seconds"].update(row.get("delegate_seconds", {}))
                ticket["tool_failures"] += row["failures"]
            ticket["ci_wait_seconds"] += row.get("ci_wait_seconds", 0)
            ticket["elapsed_seconds"] = max(ticket["elapsed_seconds"], row.get("elapsed_seconds", 0))
            ticket["findings"].update(row.get("findings", []))
    for ticket in tickets.values():
        hits = ticket.pop("findings")
        ticket.update(findings=sum(hits.values()), duplicate_findings=sum(hits.values()) - len(hits))
    return tickets


def digest(root, date):
    tickets = summarize(root, date)
    totals, tokens = Counter(), Counter()
    for item in tickets.values():
        totals.update(item["events"])
        tokens.update(item["tokens"])
    checked = totals["ci_first_pass"] + totals["ci_first_fail"]
    return (f"Photography {date} UTC · {len(tickets)} tickets · {totals['merged']} merged · "
            f"{totals['ci_first_pass']}/{checked} first CI passes · {totals['repair']} repairs · "
            f"{totals['intervention']} interventions · {totals['regression']} reopened · "
            f"{totals['stalled']} stalls · {tokens['input']} input / {tokens['output']} output tokens")


class Session:
    """Consume only complete lines appended by this process, including during long runs."""

    def __init__(self, path, start, job, role, stage, notify):
        self.path, self.offset = path, start
        self.job, self.role, self.stage, self.notify = job, role, stage, notify
        self.started = self.progress = time.monotonic()
        self.tokens, self.calls, self.seconds = Counter(), Counter(), Counter()
        self.errors = Counter()
        self.text = ""
        self.failed = self.warned = self.loop = False

    def poll(self):
        with self.path.open("rb") as stream:
            stream.seek(self.offset)
            while line := stream.readline():
                if not line.endswith(b"\n"):
                    break
                self.offset = stream.tell()
                try:
                    event = json.loads(line)
                except (UnicodeError, ValueError):
                    continue
                if isinstance(event, dict):
                    self.observe(event)

    def observe(self, event):
        part = event.get("part") or {}
        kind = event.get("type")
        if kind == "error":
            self.failed = True
        if kind == "step_finish":
            values = part.get("tokens") or {}
            for key in ("input", "output", "reasoning"):
                self.tokens[key] += values.get(key, 0)
            for key, value in (values.get("cache") or {}).items():
                self.tokens["cache_" + key] += value
        if kind == "text":
            self.text = part.get("text", "").strip()
        if kind != "tool_use":
            return
        state = part.get("state") or {}
        if state.get("status") == "completed":
            self.progress = time.monotonic()
            self.warned = False
        elif state.get("status") == "error":
            key = hashlib.sha256(str((part.get("tool"), state.get("input"), state.get("error"))).encode()).hexdigest()
            self.errors[key] += 1
            if self.errors[key] == 3 and not self.loop:
                self.loop = True
                self.notify("repeated identical tool failures")
        if part.get("tool") in {"task", "subagent"} and state.get("status") in {"completed", "error"}:
            fields = state.get("input", {})
            role = fields.get("subagent_type") or fields.get("agent") or "delegate"
            if role not in {"frontend-builder", "backend-builder", "platform-architect"}:
                role = "delegate"
            self.calls[role] += 1
            times = state.get("time", {})
            self.seconds[role] += max(0, times.get("end", 0) - times.get("start", 0)) // 1000

    def heartbeat(self):
        self.poll()
        idle = int(time.monotonic() - self.progress)
        if idle >= 1800 and not self.warned:
            self.warned = True
            self.notify(f"no completed tool step in {idle // 60} minutes")

    def finish(self, root, code):
        self.poll()
        record(root, self.job, "session", role=self.role, stage=self.stage,
               seconds=int(time.monotonic() - self.started), tokens=self.tokens,
               delegations=self.calls, delegate_seconds=self.seconds, failures=sum(self.errors.values()),
               ok=code == 0 and not self.failed)
