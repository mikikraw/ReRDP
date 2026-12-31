"""Stable, human-friendly log names derived from the machine, never the real user name."""
import hashlib
import os
import re
import socket

MACHINE_ID_PATHS = ("/etc/machine-id", "/var/lib/dbus/machine-id")
UUID_PATH = "/sys/class/dmi/id/product_uuid"
ALIAS_RE = re.compile(r"[A-Za-z]{4,64}")

_WORDS1 = (
    "Amber", "Arctic", "Autumn", "Azure", "Bold", "Brave", "Bright", "Bronze", "Calm", "Cobalt",
    "Copper", "Cosmic", "Crisp", "Daring", "Dawn", "Deep", "Dusty", "Eager", "Ember", "Fancy",
    "Fast", "Fierce", "Flying", "Foggy", "Frosty", "Gentle", "Giant", "Glowing", "Golden", "Grand",
    "Green", "Happy", "Hidden", "Honey", "Hot", "Humble", "Icy", "Iron", "Jade", "Jolly",
    "Keen", "Kind", "Lively", "Lucky", "Lunar", "Magic", "Marble", "Mellow", "Mighty", "Misty",
    "Modern", "Mossy", "Neon", "Nimble", "Noble", "Northern", "Ocean", "Olive", "Orange", "Pearl",
    "Pink", "Plucky", "Polar", "Proud", "Purple", "Quick", "Quiet", "Rapid", "Red", "River",
    "Royal", "Rustic", "Sandy", "Scarlet", "Sharp", "Shiny", "Silver", "Sleepy", "Small", "Snowy",
    "Solar", "Spicy", "Spotted", "Starry", "Steady", "Stone", "Stormy", "Sunny", "Swift", "Teal",
    "Tiny", "Turbo", "Velvet", "Violet", "Warm", "Wild", "Wise", "Yellow",
)
_WORDS2 = (
    "Ant", "Badger", "Bear", "Beaver", "Bee", "Beetle", "Bird", "Bison", "Camel", "Cat",
    "Cheetah", "Chicken", "Cobra", "Cow", "Crab", "Crane", "Crow", "Deer", "Dingo", "Dolphin",
    "Duck", "Eagle", "Eel", "Falcon", "Ferret", "Finch", "Fox", "Frog", "Gecko", "Goat",
    "Goose", "Gopher", "Hawk", "Hedgehog", "Heron", "Horse", "Hound", "Ibex", "Iguana", "Jackal",
    "Jaguar", "Jay", "Koala", "Lamb", "Lark", "Lemur", "Leopard", "Lion", "Llama", "Lobster",
    "Lynx", "Magpie", "Mole", "Moose", "Mouse", "Newt", "Ocelot", "Orca", "Otter", "Owl",
    "Panda", "Panther", "Parrot", "Pelican", "Penguin", "Pigeon", "Pony", "Puffin", "Quail", "Rabbit",
    "Raccoon", "Raven", "Robin", "Salmon", "Seal", "Shark", "Sheep", "Shrimp", "Sloth", "Snail",
    "Snake", "Sparrow", "Spider", "Squid", "Swan", "Tiger", "Toad", "Toucan", "Turtle", "Walrus",
    "Whale", "Wolf", "Wombat", "Yak", "Zebra", "Comet", "Furnace", "Pebble", "Rocket", "Willow",
)
_TAILS = ("January", "March", "April", "May", "June", "July", "August", "September",
          "October", "November", "December", "Monday", "Friday", "Sunday")


def _read_text(path):
    try:
        with open(path, encoding="utf-8", errors="ignore") as stream:
            value = stream.read().strip()
            return value if value else ""
    except OSError:
        return ""


def machine_key():
    """Stable per-machine value that survives ReRDP reinstalls and macro redownloads."""
    for path in MACHINE_ID_PATHS:
        value = _read_text(path)
        if value:
            return "machine:" + value
    value = _read_text(UUID_PATH)
    if value:
        return "dmi:" + value
    return "host:" + socket.gethostname() + ":" + str(os.getuid())


def fingerprint():
    return hashlib.sha256(machine_key().encode("utf-8")).hexdigest()[:32]


def candidates(limit=24):
    """Deterministic candidate list; the Worker picks the first unused one."""
    seed = fingerprint()
    out = []
    for index in range(limit):
        digest = hashlib.sha256(f"{seed}:{index}".encode()).digest()
        a = _WORDS1[digest[0] % len(_WORDS1)]
        b = _WORDS2[digest[1] % len(_WORDS2)]
        c = _TAILS[digest[2] % len(_TAILS)]
        out.append(a + b + c)
    return out


def valid(value):
    return isinstance(value, str) and bool(ALIAS_RE.fullmatch(value))


def current():
    """The name shown in Settings. Saved once the Worker has confirmed it."""
    try:
        from . import settings
        value = settings.load().get("log_alias", "")
    except Exception:
        value = ""
    if valid(value):
        return value
    return candidates(1)[0]


def remember(value):
    if not valid(value):
        return False
    try:
        from . import settings
        state = settings.load()
        if state.get("log_alias") != value:
            state["log_alias"] = value
            settings.save(state)
    except OSError:
        return False
    return True


def session_label(user):
    """Public label for a session account; never send the real Linux user name."""
    match = re.fullmatch(r"rerdp(\d+)", str(user or ""))
    if match:
        return "Session " + match.group(1)
    return "Session"
