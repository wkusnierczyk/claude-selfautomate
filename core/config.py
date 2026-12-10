"""The settings: the manifest's `userConfig` fields, as the mod or a command hook hands them to the core."""
import json
import os

DEFAULTS = {
    "keep_days": 90,
    "ignore_repos": "",
    "draft_model": "haiku",
    "library_dir": "~/.claude/selfautomate-library",
    "replace_unasked": False,
    "show_at": 0.5,
    "predictions": "shadow",
    "tie_breaker": False,
    "min_predictions": 10,
    "min_precision": 0.9,
    "countdown_seconds": 8,
    "library_cap": 25,
}
# The bounds the manifest states, held here too: a setting can come from a file nobody looked at.
LIMITS = {"keep_days": (7, 365), "show_at": (0.2, 0.99), "min_predictions": (5, 200), "min_precision": (0.7, 1.0), "countdown_seconds": (3, 60), "library_cap": (5, 200)}


def version():
    """This plugin's version, from its manifest; '?' when that cannot be read."""
    try:
        manifest = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".claude-plugin", "plugin.json")
        with open(manifest, encoding="utf-8") as f:
            return str(json.load(f)["version"])
    except (OSError, ValueError, KeyError):
        return "?"


def load(environ=None):
    """Defaults, then CLAUDE_PLUGIN_OPTION_<KEY> (command hooks), then SELFAUTOMATE_CONFIG, a JSON object (the mod).

    A value of the wrong type is ignored, so a broken setting falls back to the default rather than to anything laxer.
    """
    environ = os.environ if environ is None else environ
    values = dict(DEFAULTS)
    for key in DEFAULTS:
        text = environ.get("CLAUDE_PLUGIN_OPTION_" + key.upper())
        if text is not None:
            _take(values, key, text)
    try:
        given = json.loads(environ.get("SELFAUTOMATE_CONFIG") or "{}")
    except ValueError:
        given = {}
    for key, value in given.items() if isinstance(given, dict) else ():
        if key in DEFAULTS:
            _take(values, key, value)
    return values


def _take(values, key, value):
    default = DEFAULTS[key]
    if isinstance(default, bool):
        if isinstance(value, str) and value.lower() in ("true", "false", "1", "0"):
            value = value.lower() in ("true", "1")
        if isinstance(value, bool):
            values[key] = value
    elif isinstance(default, (int, float)):
        try:
            number = type(default)(float(value)) if not isinstance(value, bool) else None
        except (TypeError, ValueError, OverflowError):
            return
        low, high = LIMITS[key]
        if number is not None and low <= number <= high:
            values[key] = number
    elif isinstance(value, str):
        values[key] = value


def is_ignored(repo, config):
    """Whether the person asked for nothing to be kept of this repository: a list of folders, with `~`."""
    for entry in str(config["ignore_repos"]).split(","):
        entry = os.path.expanduser(entry.strip()).rstrip("/")
        if entry and (repo == entry or repo.startswith(entry + "/")):
            return True
    return False
