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
}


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
        if number is not None and number == number and number >= 0:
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
