"""Bounded recovery of observed session exits while the controller is open."""


class Policy:
    def __init__(self):
        self.running = {}
        self.attempts = {}
        self.suppressed = set()

    def suppress(self, user):
        self.running[user] = False
        self.suppressed.add(user)

    def arm(self, user):
        self.running[user] = False
        self.suppressed.discard(user)

    def update(self, sessions, enabled, now, busy=()):
        actions = []
        present = {s["username"] for s in sessions}
        self.suppressed.intersection_update(present)
        self.attempts = {u: [t for t in times if now - t < 600]
                         for u, times in self.attempts.items() if u in present}
        for session in sessions:
            user = session["username"]
            if (enabled and self.running.get(user) and not session["running"]
                    and user not in busy and user not in self.suppressed):
                times = self.attempts.setdefault(user, [])
                allowed = len(times) < 3
                if allowed:
                    times.append(now)
                actions.append((user, allowed))
        self.running = {s["username"]: s["running"] for s in sessions}
        return actions
