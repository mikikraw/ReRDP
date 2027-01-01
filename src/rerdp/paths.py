"""Install paths. Atomic rpm-ostree systems cannot write /usr, so use /var and /etc."""
import os


def build(atomic):
    if atomic:
        base = "/var/lib/rerdp"
        return {
            "atomic": True,
            "lib": base + "/app",
            "libexec": base + "/libexec",
            "bin": base + "/bin/rerdp",
            "policy": "/etc/polkit-1/actions/org.rerdp.policy",
            "profile_policy": "/etc/polkit-1/actions/org.rerdp.profiles.policy",
            "polkit_rule": "/etc/polkit-1/rules.d/50-rerdp-sessions.rules",
        }
    return {
        "atomic": False,
        "lib": "/usr/lib/rerdp",
        "libexec": "/usr/libexec/rerdp",
        "bin": "/usr/bin/rerdp",
        "policy": "/usr/share/polkit-1/actions/org.rerdp.policy",
        "profile_policy": "/usr/share/polkit-1/actions/org.rerdp.profiles.policy",
        "polkit_rule": "/etc/polkit-1/rules.d/50-rerdp-sessions.rules",
    }


def is_atomic():
    return os.path.exists("/run/ostree-booted")


def package_managed():
    return os.path.exists(os.path.join(LIB, "package-managed"))


_PATHS = build(is_atomic())
ATOMIC = _PATHS["atomic"]
LIB = _PATHS["lib"]
LIBEXEC = _PATHS["libexec"]
BIN = _PATHS["bin"]
POLICY = _PATHS["policy"]
PROFILE_POLICY = _PATHS["profile_policy"]
POLKIT_RULE = _PATHS["polkit_rule"]
